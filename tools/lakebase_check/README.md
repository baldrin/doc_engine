# Connection check for Databricks Apps with Lakebase

A small stand-alone app to deploy before the Document Engine itself. It answers one question: can an app on
this workspace do what the engine needs? It shows one page with a report and two browser checks. It keeps
nothing: the schema it creates (`docengine_check`) is removed at the end of each run.

It prints no secret. Tokens and the client secret are never shown, only whether they are set.

## What it checks

| Section | What it tells us |
|---|---|
| runtime | The Python version, and which packages the platform installed. |
| environment | Which connection values the platform gives the app. |
| lakebase: which password works | Whether the app's own OAuth token works as the Postgres password (what the engine does today), or whether a database credential is needed. |
| lakebase: what the engine needs | Round trip time; creating tables in `public` and in a schema of its own; functions and row locks; 5 MB of binary data; LISTEN/NOTIFY; 16 connections at once. |
| gateway | Whether the app's own identity may call a model. |
| live events | Whether events reach the browser one at a time, as the Run and Activity screens need. |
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
5. Open the app's address. The report takes up to a minute. Then press the upload buttons.

`GATEWAY_PATH` and `GATEWAY_MODEL` in `app.yaml` are set for a workspace whose gateway is at
`/ai-gateway/anthropic`. Change them if yours differs.

## Reading the result

- **Password A passes:** the engine connects to Lakebase as it is.
- **Only password B or C passes:** the engine needs a small change before it can run on Databricks.
- **A table in `public` fails but a schema of its own passes:** the engine needs to work in its own schema.
- **The gateway check fails with 401 or 403:** expected unless the app's identity was given access to the
  model. The engine can use a token kept as an app secret instead.
