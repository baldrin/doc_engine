[Documentation](../README.md) › Setup and operations

# Setup and operations

This part is for the people who install Document Engine, configure it, deploy it to Databricks Apps with
Lakebase, and keep it running. It covers one machine, the workspace deployment, every setting and command,
what to watch, and what to do when something goes wrong.

**On this page**

- [What the application needs](#what-the-application-needs)
- [The one start command](#the-one-start-command)
- [Pages in this part](#pages-in-this-part)
- [What has been run so far](#what-has-been-run-so-far)

## What the application needs

Document Engine is one Python process. It holds the web server and the workers that make the model calls.
Everything it remembers is in Postgres: [flows](../glossary.md#flow), uploaded files, [jobs](../glossary.md#job),
results, the queue and the [quota ledger](../how-it-works/quota-ledger.md).

| Need | Detail |
|---|---|
| Python | 3.11 or newer. An older Python is refused at start: `Document Engine needs Python 3.11 or newer. This is Python <version>.` It is developed on Python 3.12 and runs on Python 3.11 on Databricks Apps. |
| Python packages | Those in `requirements.txt`: `anthropic`, `psycopg[binary]`, `pypdf`, `pyyaml`, `fastapi`, `uvicorn`, `jsonschema`, `pillow`, `python-multipart`, `databricks-sdk` and `pytest`. `databricks-sdk` is used only when a credential comes from `databricks_oauth`; `pytest` only to run the tests. |
| Postgres | One database the application may create tables and functions in, in the default schema or in a schema of its own. Locally any Postgres; on Databricks, Lakebase. |
| A gateway endpoint | The workspace's Anthropic-style endpoint on the Databricks AI Gateway, set as `gateway.base_url` or `DOC_ENGINE_GATEWAY_URL`. |
| A gateway credential | A token in an environment variable, or, on Databricks Apps, the app's own OAuth token. Never a value in a file. |

Nothing else is needed at run time. The built frontend is committed under `doc_engine/static/`, so there is no
Node.js step, and the screens load nothing from the internet: fonts are bundled.

The token and the Postgres password are never written in a file. A token or password in an environment
variable is read each time it is needed. The app's own OAuth token on Databricks Apps is fetched from the
platform and kept for at most ten minutes. [Settings](settings.md#environment-variables) lists the variables.

## The one start command

```bash
python -m doc_engine serve
```

This starts the web server and, inside the same process, a worker. It prints the address it listens on, on
one machine `http://127.0.0.1:8000`. On each start it creates any missing tables, copies the model limits from
the settings into the database, and installs the sample flows and files if the database has never held
anything.

On one machine the application accepts connections from that machine only. On Databricks Apps and inside a
container it listens on every network interface. See [Commands](commands.md#serve).

Before the first start against a gateway, run the cheap check:

```bash
python -m doc_engine preflight
```

## Pages in this part

| Page | Read it when |
|---|---|
| [Local setup](local-setup.md) | You are installing Document Engine on one machine for the first time. |
| [Deploying to Databricks Apps](databricks.md) | You are putting it on a workspace with Lakebase, or adding instances. |
| [Settings reference](settings.md) | You need the meaning or default of a setting, the start-up validation rules, or want to add or re-size a model. |
| [Commands](commands.md) | You need the options or the output of a `python -m doc_engine ...` command, or want to know which commands can saturate the endpoint. |
| [Monitoring](monitoring.md) | The application is running and you want to know whether it is healthy. |
| [Troubleshooting](troubleshooting.md) | Something failed. The page is organised by symptom and quotes the messages the code prints. |
| [Limits and what is not confirmed](limits.md) | You need a hard limit, want to know what is not built, what was measured on the real gateway, or what has not yet been run there. |
| [The fake gateway](fake-gateway.md) | You want to run the application or its tests with no gateway at all. |
| [The first session on a new gateway](first-real-session.md) | You are about to call a gateway or a workspace that the application has not been run on before. |

## What has been run so far

The application has run on the real Databricks AI Gateway, with Haiku 5.5, Sonnet 5.5 and Opus 5.5, and
hosted on Databricks Apps with Lakebase on a staging workspace. In short (measured on the real gateway,
November 2026):

- Preflight passes for all three models.
- One 150-page file through the sample flow **Medical record summary** finished with no rejections, in 0:55
  on production limits, and in 1:07 hosted on Databricks Apps with Lakebase against staging limits.
- Ten 150-page jobs submitted at once finished with no rejections: the last job after 15:00 on staging
  limits, and after 3:17 on production limits.

[Limits and what is not confirmed](limits.md#measured-on-the-real-gateway) has the full list, with the
numbers. The tests in this repository run against the [fake gateway](fake-gateway.md), which shows that the
code runs and says nothing about the real gateway.

> **Not yet confirmed:** `duration` capacity mode, the two settings against first-wave cache misses, recovery
> after a worker process is killed, several hosted instances under load, Opus under heavy load, the time
> Lakebase takes to wake after it has been idle, image files as input, and two of the sample flows on the real
> gateway. The table is in [Limits and what is not confirmed](limits.md#not-yet-confirmed-on-the-real-system).

Until data handling has been decided, upload only synthetic files. See
[Limits](limits.md#use-only-synthetic-files-for-now).

## See also

- [Quick start](../start/quick-start.md): the shortest route from nothing to a first run.
- [Local setup](local-setup.md): the full installation on one machine.
- [How it works](../how-it-works/README.md): what the scheduler does with the quota you configure here.
- [API reference](../api/reference.md): the public endpoint that callers use once the application is running.
