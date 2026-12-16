[Documentation](../README.md) › [Setup and operations](README.md) › Deploying to Databricks Apps

# Deploying to Databricks Apps

How Document Engine runs as a Databricks App with Lakebase as its database: the entry file, the environment
variables, how the app signs in to the gateway and to Lakebase, what happens at start, how to bring new
samples to a hosted database, and the small check application that proves the connections on a new
workspace. For whoever deploys and operates it on a workspace.

The deployment described here works. Document Engine runs hosted on Databricks Apps with Lakebase on a staging
workspace, with the `app.yaml` shown below.

**On this page**

- [How the deployment is put together](#how-the-deployment-is-put-together)
- [app.yaml](#appyaml)
- [Environment variables](#environment-variables)
- [Signing in to the gateway](#signing-in-to-the-gateway)
- [Signing in to Lakebase](#signing-in-to-lakebase)
- [What the application does at start](#what-the-application-does-at-start)
- [Installing new samples on a hosted database](#installing-new-samples-on-a-hosted-database)
- [What the hosted application measured](#what-the-hosted-application-measured)
- [The check application](#the-check-application)
- [Running several instances](#running-several-instances)
- [What to check in a new deployment](#what-to-check-in-a-new-deployment)

## How the deployment is put together

The deployment needs Python only. The platform runs Python 3.11 and installs `requirements.txt`. The built
frontend is committed under `doc_engine/static/`, so nothing is compiled on the workspace.

No settings file needs editing on the workspace either. The app runs from the committed `config.example.yaml`
and takes the values that file leaves open from environment variables: the gateway address, the Postgres
connection, the schema, and where the two credentials come from.

Lakebase is attached to the app as a resource. That gives the app the connection values (`PGHOST`, `PGPORT`,
`PGDATABASE`, `PGUSER` and `PGSSLMODE`) and a database role of its own.

## app.yaml

`app.yaml` in the repository root is the entry point:

```yaml
command: ["python", "-m", "doc_engine", "serve"]
env:
  - name: DOC_ENGINE_CONFIG
    value: config.example.yaml
  - name: DOC_ENGINE_GATEWAY_URL
    value: "FILL-IN"
  - name: DOC_ENGINE_TOKEN_SOURCE
    value: databricks_oauth
  - name: DOC_ENGINE_PG_PASSWORD_SOURCE
    value: databricks_oauth
  - name: DOC_ENGINE_PG_SCHEMA
    value: docengine
```

| Entry | What it does |
|---|---|
| `command` | Starts the web server and its in-process worker. |
| `DOC_ENGINE_CONFIG` | Makes the app read `config.example.yaml` instead of looking for `config.yaml`. |
| `DOC_ENGINE_GATEWAY_URL` | Replace `FILL-IN` with the workspace endpoint, in the form `https://<workspace host>/ai-gateway/anthropic`. This is the one value you must edit. |
| `DOC_ENGINE_TOKEN_SOURCE` | `databricks_oauth` makes the app call the models as itself, with its own OAuth token. |
| `DOC_ENGINE_PG_PASSWORD_SOURCE` | `databricks_oauth` makes the app use its own OAuth token as the Lakebase password. |
| `DOC_ENGINE_PG_SCHEMA` | The schema the engine keeps its tables in. The app's database role may not create tables in the default schema, so the engine keeps a schema of its own, `docengine`. It creates the schema at start if it is missing. |

`config.example.yaml` holds the limits of the staging endpoint. To run against an endpoint with other limits,
change each model's `itpm` and `otpm`; see [the shipped values](settings.md#the-shipped-values).

## Environment variables

Every variable the application reads:

| Variable | Purpose | Where it comes from |
|---|---|---|
| `DOC_ENGINE_CONFIG` | Path of the settings file. Without it the app reads `config.yaml` in the repository root. | `app.yaml` |
| `DOC_ENGINE_GATEWAY_URL` | Overrides `gateway.base_url`. | `app.yaml` |
| `DOC_ENGINE_TOKEN_SOURCE` | Overrides `gateway.token_source`. `databricks_oauth` uses the app's own OAuth token. | `app.yaml` |
| `DATABRICKS_TOKEN` | The gateway token, when `gateway.token_source` is `env`. The name is `gateway.token_env_var`. | An app secret, only on that route |
| `DOC_ENGINE_PG_PASSWORD_SOURCE` | Overrides `postgres.password_source`. `databricks_oauth` uses the app's own OAuth token as the password. | `app.yaml` |
| `DOC_ENGINE_PG_SCHEMA` | Overrides `postgres.schema`: the schema that holds the engine's tables. Letters, digits and underscores only. | `app.yaml` |
| `PGPASSWORD` | The Postgres password, when `postgres.password_source` is `env`. The name is `postgres.password_env_var`. | An app secret, only on that route |
| `PGHOST`, `PGDATABASE`, `PGUSER` | Fill `postgres.host`, `postgres.dbname` and `postgres.user`, which the example file leaves as `FILL-IN`. | Lakebase attached to the app as a resource |
| `PGPORT`, `PGSSLMODE` | Fill `postgres.port` and `postgres.sslmode`, which the example file leaves empty. Without them the port is 5432 and the mode is `require`. | Lakebase attached to the app as a resource |
| `DATABRICKS_APP_PORT` | The port the app listens on. Overrides `server.port`. Its presence also tells `serve` that it runs on Databricks Apps, so it listens on every network interface. | The platform |
| `PORT` | Used as the port when `DATABRICKS_APP_PORT` is not set. | Optional |
| `DOC_ENGINE_HOST` | The address `serve` binds, in place of the choice above. | Optional; not needed on Databricks Apps |

## Signing in to the gateway

There are two routes. `app.yaml` uses the first.

| Route | How to set it up | What the app does |
|---|---|---|
| The app's own identity | `DOC_ENGINE_TOKEN_SOURCE` set to `databricks_oauth`. The app's service principal needs access to each model. | Asks the Databricks SDK for the app's own OAuth token, keeps it, and sends it with every model call. |
| A token in an app secret | Remove `DOC_ENGINE_TOKEN_SOURCE` from `app.yaml`, store a token as an app secret resource, and add an entry that maps it to the variable: `name: DATABRICKS_TOKEN`, `valueFrom: <the secret resource's key>`. A personal access token works. | Reads `DATABRICKS_TOKEN` for every model call. |

With `databricks_oauth` the token is kept and reused for up to ten minutes, or until two minutes before it
expires if that is sooner, and never for less than 30 seconds. It is not fetched before every call: on
Databricks Apps each lookup took about 200 ms, and the whole process waited for it, admission and recording
included. [`/api/diag`](monitoring.md#apidiag) shows how often the token was fetched and how long the last
lookup took, never the token itself.

Both `databricks_oauth` routes use the `databricks-sdk` package, which is in `requirements.txt`.

## Signing in to Lakebase

Attach Lakebase to the app as a resource. That provides the connection variables. The password has two routes;
`app.yaml` uses the first.

| Route | How to set it up | What the app does |
|---|---|---|
| The app's OAuth token | `DOC_ENGINE_PG_PASSWORD_SOURCE` set to `databricks_oauth`. | Uses the app's own OAuth token as the password each time it opens a database connection. It is the same kept token as for the gateway. |
| A password in an app secret | Remove `DOC_ENGINE_PG_PASSWORD_SOURCE` from `app.yaml` and map a secret to `PGPASSWORD`. | Reads `PGPASSWORD` each time it opens a database connection. |

Because the password is taken again at every connect, a short-lived token keeps working: when a connection is
refused or lost, the app drops it and opens a new one. If the token cannot be fetched, the attempt counts like
a database that cannot be reached and is tried again; the log shows
`could not get the Postgres credentials (attempt N): ...`.

The engine keeps all its tables in the schema named by `DOC_ENGINE_PG_SCHEMA`. Every connection sets its
search path to that schema, and [`db check`](commands.md#db) and the start-up check look for the tables there.

> **Not yet confirmed:** how long Lakebase takes to wake after it has scaled to zero. The staging database is
> set to scale to zero after 30 minutes idle, and the wake time has not been measured. While the database
> cannot be reached, a connection is tried six times, with pauses that grow from half a second to eight
> seconds.

## What the application does at start

On every start, in this order:

1. Creates the schema named by `DOC_ENGINE_PG_SCHEMA` if it is missing, then applies the database schema. This
   creates any missing table, adds new columns, and installs the current versions of the functions that admit
   and complete calls. It keeps existing data.
2. Copies each model's limits from the settings into the `quota` table. The ledger's running state is kept. A
   model that was taken out of the settings is removed once none of its calls are waiting or in flight.
3. If the database holds no flows and no files, creates the seven sample flows and the fourteen sample files. This
   takes a few seconds. The sample flows are created already published, so the
   [public endpoint](../api/README.md) has something to call from the start.
4. Starts the worker inside the process, unless `worker.enabled` is `false`.
5. Listens on `DATABRICKS_APP_PORT`, on every network interface.

> **Note:** step 3 runs only on a database that has never held anything. A database that already holds flows
> or files gets no samples at start: not the ones that were deleted, and not new ones that arrived with a
> newer version of the code. See the next section.

## Installing new samples on a hosted database

A new version of the code can bring a new sample flow, a new sample file, or a changed version of an existing
sample. A hosted database that already holds anything does not receive them at start. The command that
installs them is [`samples --force`](commands.md#samples):

```bash
python -m doc_engine samples --force
```

On a hosted app there is no shell to run it in, so let the app's start command run it before `serve`. One way
to write that in `app.yaml`:

```yaml
command: ["sh", "-c", "python -m doc_engine samples --force && python -m doc_engine serve"]
```

The command reads the same environment as `serve`, so it uses the same settings file, database and schema.
What it does to a database that already holds samples:

- A sample flow or sample file that is missing is created.
- A sample flow that has changed in the code is added as a new version. It becomes the published version only
  if the version before it was the published one. Nothing is overwritten.
- A sample flow whose draft has unsaved edits, or whose name was changed, is left alone and named in the
  output, which appears in the app's log.
- The sample files are built again under the same ids.

The tables must exist before `samples` runs, and it is `serve` that creates them. On a database that has never
been started, deploy with the plain `serve` command first. On a database that has tables, `samples` brings
them up to date itself before it writes anything, so it is safe to run ahead of `serve` after a code update
that changed the schema.

Running `samples --force` at every start is safe: a sample that is already current is left as it is. It adds a
few seconds to each start, because the sample files are built again. Put the plain `serve` command back when
the samples are in, if you prefer the shorter start.

## What the hosted application measured

On the staging workspace, hosted on Databricks Apps with Lakebase (measured on the real gateway, November
2026):

| Measure | Value |
|---|---|
| Python on the platform | 3.11 |
| One round trip to Lakebase | 2 to 5 ms |
| One admission, database round trip included | About 8 ms median |
| One 150-page file through the sample flow **Medical record summary**, staging limits | 1:07, no rejections |

[`/api/diag`](monitoring.md#apidiag) reports the same timings for a running app, so a new deployment can be
compared with these.

## The check application

`tools/lakebase_check/` holds a small stand-alone app to deploy before Document Engine itself on a workspace
that has not run it. It answers one question: can an app on this workspace do what the engine needs? It shows
one page with a report and two checks made from the browser. It prints no secret, and it keeps nothing: the
schema it creates, `docengine_check`, is removed at the end of each run.

| Section of the report | What it tells you |
|---|---|
| runtime | The Python version, and which packages the platform installed. |
| environment | Which connection values the platform gives the app. Secrets are shown only as set or not set. |
| lakebase: which password works | Whether the app's own OAuth token works as the Postgres password, which is what `password_source: databricks_oauth` uses, or whether a database credential is needed. |
| lakebase: what the engine needs | The round trip time; creating a table in `public` and in a schema of its own; a function with a row lock; 5 MB of binary data; `LISTEN/NOTIFY` across two connections; 16 connections open at once. |
| gateway | Whether the app's own identity may call a model. |
| live events | Whether events reach the browser one at a time, as the Run and Activity screens need. |
| upload | Whether uploads of 10, 50 and 200 MB get through. |

To deploy it:

1. In the workspace, create a folder and put the three files of `tools/lakebase_check/` into it: `app.py`,
   `app.yaml` and `requirements.txt`.
2. Create a custom app in **Databricks Apps** and give it a name.
3. In the configuration step, add an app resource of the Lakebase database type. Leave the resource key as the
   workspace proposes it, `database` or `postgres`, and make the `valueFrom:` line in the check app's
   `app.yaml` say the same.
4. Deploy the app from the workspace folder.
5. Open the app's address. The report takes up to a minute. Then press the upload buttons.

`GATEWAY_PATH` and `GATEWAY_MODEL` in the check app's `app.yaml` are set for a gateway at
`/ai-gateway/anthropic` and for Haiku. Change them if your workspace differs.

How to read the result:

| Result | Meaning |
|---|---|
| Password A passes | The engine connects to Lakebase with `password_source: databricks_oauth`, as `app.yaml` sets it. |
| Only password B or C passes | The app's own token does not work as the password on this workspace; a database credential does. The engine has no setting for that kind of credential, so it needs a change before it can run there. |
| A table in `public` fails, a schema of its own passes | Expected. It is why `app.yaml` sets `DOC_ENGINE_PG_SCHEMA`. |
| The gateway check fails with 401 or 403 | The app's identity has no access to the model. Give its service principal access, or use the secret route under [Signing in to the gateway](#signing-in-to-the-gateway). |
| `LISTEN/NOTIFY` fails | The engine still works: workers fall back to timed checks. |

> **Not yet confirmed:** uploads of large files through the platform. The check application tests 10, 50 and
> 200 MB, and the application itself accepts files up to 200 MB; no result for the hosted application is
> recorded here.

## Running several instances

Several instances can run at once. They share one quota, because the only authority on what may be sent is the
`quota` row per model in Postgres, and admission locks that row. See
[The quota ledger](../how-it-works/quota-ledger.md).

- Each instance runs its own worker, with up to `worker.concurrency` calls in flight and up to
  `postgres.pool_size` database connections, plus one for notifications.
- The live screens read the `events` table, so they show the same thing whichever instance answers.
- If an instance stops without warning, another instance returns its calls to the queue after
  `ledger.dead_worker_after_s` seconds. See [Failures and recovery](../how-it-works/failures-and-recovery.md).
- To run workers apart from the web server, set `worker.enabled: false` and start
  `python -m doc_engine worker` processes separately.
- Every instance must run with the same settings: each start copies the model limits into the shared `quota`
  rows.

> **Not yet confirmed:** several hosted instances sharing one database under load, and recovery after a worker
> process is killed. Both pass against the fake gateway only. The hosted runs so far used one instance.

## What to check in a new deployment

On a workspace that has not run Document Engine before, deploy [the check application](#the-check-application)
first. Then deploy the app and check, in this order:

| # | Check | How |
|---|---|---|
| 1 | The app starts. | The app's address opens the **Flows** screen, which lists the seven sample flows. An import error at start means `requirements.txt` was not installed. |
| 2 | The database is reached and a worker is alive. | `/api/health` answers `{"ok": true, "workers": 1}`. |
| 3 | The tables are in the engine's own schema. | The start completes. A start that fails while applying the schema means the app's role may not create the schema, or tables and functions in it. |
| 4 | The timings are in the expected range. | `/api/diag`: compare `database_ms.read_round_trip` and `worker.admission_ms` with [what the hosted application measured](#what-the-hosted-application-measured). |
| 5 | `LISTEN/NOTIFY` works. | The log has no `notification listener lost` line. If it has, the engine still works on timed checks. |
| 6 | The app's identity may call each model. | Open **Medical record summary**, choose **Test run** and pick the 24-page sample file. The run finishes with no rejections. A call that fails with `Request failed (HTTP 401)` or `(HTTP 403)` means the service principal lacks access to that model. |
| 7 | The token is kept. | `/api/diag`, `sign_in_token`: `lookups` stays small while calls are made. |

Then go on to [The first session on a new gateway](first-real-session.md) for the checks of the gateway
itself, which include runs that saturate a model on purpose.

The application has no sign-in of its own. Who can reach a hosted app is decided by the platform. See
[Limits](limits.md#no-sign-in-and-no-job-owners).

## See also

- [The first session on a new gateway](first-real-session.md): the checks to run once the app is up on a new workspace.
- [Settings reference](settings.md): the settings the environment variables override, and how to re-size a model.
- [Monitoring](monitoring.md): `/api/health`, `/api/diag` and the log lines of a running app.
- [Troubleshooting](troubleshooting.md): when the app does not start or calls fail.
- [Limits and what is not confirmed](limits.md): no sign-in yet, no retention period yet, synthetic files only.
