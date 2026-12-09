# Connection check for Databricks Apps with Lakebase

A small stand-alone app to deploy on a workspace before the Document Engine itself. It answers one question:
can an app on this workspace do what the engine needs? It shows one page with a report and two browser checks.
It keeps nothing: the schema it creates (`docengine_check`) is removed at the end of each run.

It prints no secret. Tokens, the client secret and `PGPASSWORD` are never shown, only whether they are set.

The Document Engine runs on Databricks Apps with Lakebase in a staging workspace, with the app's own OAuth
token as both the gateway token and the Postgres password, and its tables in a schema of its own. Use this
check when setting up another workspace, or when a deployment that worked stops connecting.

## What it checks

| Section | What it tells us |
|---|---|
| runtime | The Python version, and which packages the platform installed. The engine needs Python 3.11 or newer. |
| environment | Which connection values the platform gives the app. |
| lakebase: which password works | Which of these connects as the Postgres password: **A**, the app's own OAuth token (what the engine uses with `password_source: databricks_oauth`); **B**, a database credential for a Lakebase project endpoint; **C**, a database credential for a Lakebase instance; **D**, `PGPASSWORD` from the environment, tried only when it is set. |
| lakebase: what the engine needs | The server version and `max_connections`; round trip time, averaged over 20 queries; creating a table in `public` and a schema of its own; tables, an index and `jsonb` in that schema; a function with a row lock; 5 MB of binary data; LISTEN/NOTIFY across two connections; 16 connections at once. Checked with the first password that worked. |
| gateway | Whether the app's own identity may call a model: one small request to `GATEWAY_MODEL`. |
| live events | Whether events reach the browser one at a time, as the Run and Activity screens need: ten events, one a second. |
| upload | Whether 10, 50 and 200 MB uploads get through. |

## Deploying it

1. In the workspace, create a folder and put the three files of this folder into it: `app.py`, `app.yaml`
   and `requirements.txt`.
2. **Databricks Apps**, **Create app**, **Create a custom app**. Give it a name, for example
   `docengine-check`.
3. In the configuration step, add an app resource of the Lakebase database type: choose the project, the
   branch and the database (or the instance and the database). Leave the resource key as the workspace
   proposes it, `database` or `postgres`, and make the `valueFrom:` line in `app.yaml` say the same.
4. Create the app, then **Deploy**, **From workspace**, and choose the folder.
5. Open the app's address. The report takes up to a minute, and is also written to the app's log. Then press
   the upload buttons.

`GATEWAY_PATH` and `GATEWAY_MODEL` in `app.yaml` are set for a workspace whose gateway is at
`/ai-gateway/anthropic`. Change them if yours differs.

Only one run is under way at a time: a reload or a second viewer during a run waits for that run and gets its
report.

## Reading the result

- **Password A passes:** the engine connects to Lakebase with `DOC_ENGINE_PG_PASSWORD_SOURCE` set to
  `databricks_oauth`, as the `app.yaml` in the repository root sets it.
- **Only password B or C passes:** the engine has no setting for a database credential, so it needs a change
  before it can run on that workspace.
- **Password D passes:** the engine can read `PGPASSWORD` from the environment (`password_source: env`).
- **A table in `public` fails but a schema of its own passes:** the engine must keep its tables in its own
  schema. Set `DOC_ENGINE_PG_SCHEMA`, as the `app.yaml` in the repository root does (`docengine`).
- **LISTEN/NOTIFY fails:** the engine falls back to timed checks.
- **The gateway check fails with 401 or 403:** expected unless the app's identity was given access to the
  model. The engine can use a token kept as an app secret instead, or the model can be added to the app as a
  resource.

On the staging workspace the engine runs with password A and its own schema, on Python 3.11, and a Lakebase
round trip takes 2 to 5 ms (measured hosted on Databricks Apps with Lakebase, November 2026). The full
procedure for deploying the engine is in
[Deploying to Databricks Apps](../../docs/operations/databricks.md).
