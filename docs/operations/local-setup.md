[Documentation](../README.md) › [Setup and operations](README.md) › Local setup

# Local setup

How to install Document Engine on one machine: with the setup script, or step by step. For whoever sets up a
development or trial copy. For a workspace deployment see [Deploying to Databricks Apps](databricks.md).

**On this page**

- [Before you start](#before-you-start)
- [Route 1: the setup script](#route-1-the-setup-script)
- [Route 2: by hand](#route-2-by-hand)
- [The token and the Postgres password](#the-token-and-the-postgres-password)
- [Check it before spending anything](#check-it-before-spending-anything)
- [Start it](#start-it)
- [Confirm it is working](#confirm-it-is-working)
- [Run it with no gateway at all](#run-it-with-no-gateway-at-all)
- [After every pull](#after-every-pull)

## Before you start

You need Python (see [what the application needs](README.md#what-the-application-needs)), a Postgres database,
the address of the workspace's Anthropic-style gateway endpoint, and a token for it. A personal access token
works.

## Route 1: the setup script

`scripts/dev_up.sh` prepares a Debian development container in one step. It uses `apt-get`, `sudo` and
`service`, so it is not for other systems. It is safe to run again, and should be run after every re-creation
of the container. Inside a Docker container `serve` listens on every network interface; see [Start it](#start-it).
Under another container runtime, set `DOC_ENGINE_HOST=0.0.0.0`.

```bash
bash scripts/dev_up.sh
```

What it does, in order:

1. Installs the `postgresql` package if Postgres is missing.
2. Starts Postgres if it is not accepting connections on `127.0.0.1`.
3. Creates the role `docengine` and the database `docengine` if they are missing. The role gets a fixed local
   development password, `docengine`.
4. Installs `requirements.txt` into the Python environment that is active (one built into a container image, for
   example). When none is active, it creates `.venv` if missing and installs there.
5. Creates `config.yaml` from `config.example.yaml` if it does not exist, with `postgres.host` set to
   `127.0.0.1`, and `postgres.dbname` and `postgres.user` set to `docengine`. It leaves `gateway.base_url` for
   you to fill in, and prints `created config.yaml: set gateway.base_url in it`. `postgres.sslmode` stays
   empty, as in the example file, so the connection asks for TLS unless `PGSSLMODE` says otherwise.
6. Runs `python -m doc_engine db init` and `python -m doc_engine samples`, with `PGPASSWORD` set to
   `docengine` for those two commands.

It ends by printing what is left to do in your shell.

The script cannot change your shell, so finish in the shell yourself:

```bash
. .venv/bin/activate
export PGPASSWORD=docengine
export DATABRICKS_TOKEN='<your-token>'
```

Then open `config.yaml` and set `gateway.base_url` to the workspace's Anthropic-style endpoint; see
[Settings](settings.md#gateway) for its form. `config.yaml` is not committed.

Continue at [Check it before spending anything](#check-it-before-spending-anything).

## Route 2: by hand

1. Create a Postgres database and a role that may create tables and functions in it.

2. Create the Python environment and install the packages. `requirements.txt` holds everything, including
   `databricks-sdk`, which is used only on Databricks Apps, and `pytest`, which is needed only to run the
   tests.

   ```bash
   python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
   ```

3. Create the settings file.

   ```bash
   cp config.example.yaml config.yaml
   ```

   Fill in the four values marked `FILL-IN`: `gateway.base_url`, `postgres.host`, `postgres.dbname` and
   `postgres.user`. The example leaves `postgres.sslmode` empty, which means `PGSSLMODE` if it is set and
   `require` otherwise; a local Postgres without TLS needs `prefer`. Every other setting has a working
   default. [Settings reference](settings.md) explains each one.

4. Export the token and the Postgres password, as described in
   [the next section](#the-token-and-the-postgres-password).

5. Create the tables. This also installs the database functions that admit and complete calls, and copies each
   model's limits from the settings into the database.

   ```bash
   python -m doc_engine db init
   ```

6. Install the sample material: seven sample flows and fifteen fictional sample files.

   ```bash
   python -m doc_engine samples
   ```

   The command prints the id of every flow and file. The [`load`](commands.md#load) command takes those ids.

> **Note:** steps 5 and 6 are optional if you go straight to `serve`. The application creates missing tables
> on every start, and installs the samples when the database has never held anything: no flows and no files.

## The token and the Postgres password

No secret goes in any file. The settings file holds only the *names* of two environment variables, and the
application reads their values each time it needs them.

| Secret | Variable read by default | Setting that names the variable |
|---|---|---|
| Gateway token | `DATABRICKS_TOKEN` | `gateway.token_env_var` |
| Postgres password | `PGPASSWORD` | `postgres.password_env_var` |

```bash
export DATABRICKS_TOKEN='<your-token>'
export PGPASSWORD='<your-postgres-password>'
```

The token is read for every model call and the password for every new database connection, so a process
started with the new value uses it without any file being edited. Do not write either into `config.yaml`.

If the token variable is not set, the application still starts. The problem shows when a call is made: see
[Troubleshooting](troubleshooting.md#the-token-variable-is-not-set).

## Check it before spending anything

```bash
python -m doc_engine preflight
```

Preflight is cheap: three small calls per model when all is well. It checks the settings file, the database,
and each configured model on the gateway. Fix whatever it reports before going further.
[Commands](commands.md#preflight) describes each line it prints, and
[Troubleshooting](troubleshooting.md#preflight-reports-a-problem) what to do about each failure.

## Start it

```bash
python -m doc_engine serve
```

It prints the address it listens on. How it chooses that address:

| Where it runs | It listens on | It prints |
|---|---|---|
| On one machine, outside a container | `127.0.0.1`: connections from this machine only. | `Document Engine on http://127.0.0.1:8000` |
| Inside a container | Every network interface (`0.0.0.0`). | `Document Engine on http://localhost:8000`, then a warning. |
| On Databricks Apps | Every network interface (`0.0.0.0`). | `Document Engine on http://localhost:<port>` |

Inside a container the application must listen on every interface to be reachable from outside the container
at all. There is no sign-in, so the warning tells you to publish the container's port to your own computer
only:

```bash
docker run -p 127.0.0.1:8000:8000 ...
```

To choose the address yourself, set `server.host` in the settings file, or the environment variable
`DOC_ENGINE_HOST`, which wins over the setting. The port is `server.port`; the environment variables
`DATABRICKS_APP_PORT` and `PORT` override it. [Commands](commands.md#serve) has the full rule.

## Confirm it is working

1. Check the tables.

   ```bash
   python -m doc_engine db check
   ```

   It prints `all tables present`.

2. Ask the running application for its health.

   ```bash
   curl http://localhost:8000/api/health
   ```

   A healthy reply is `{"ok": true, "workers": 1}`. `workers` is the number of worker processes seen in the
   last 30 seconds. With none, the reply is HTTP 503 and nothing will make calls.

3. Open `http://localhost:8000`. The **Flows** screen lists the seven samples: **Medical record summary**,
   **Contract file review**, **Compare two medication lists**, **Check an invoice against its order**,
   **Medical record summary for prior authorization**, **Fax urgency** and
   **Medical record summary, screened**.

4. Open **Medical record summary**, choose **Test run**, and pick the 24-page sample file,
   `Patient record (short, 24 pages).pdf`. The [Run screen](../guide/run-screen.md) shows the job live.
   Expect it to finish with no rejections.

The fifteen sample files are all fictional:

| File | Pages | Used by |
|---|---|---|
| `Patient record.pdf` | 150 | **Medical record summary** |
| `Patient record (short, 24 pages).pdf` | 24 | **Medical record summary**, for a quick run |
| `Vendor contract file.pdf` | 60 | **Contract file review** |
| `Medication list, admission.pdf`, `Medication list, discharge.pdf` | 2 each | **Compare two medication lists** |
| `Purchase order.pdf`, `Delivery note.pdf`, `Invoice.pdf` | 2, 2 and 3 | **Check an invoice against its order** |
| `Purchase order (text export).txt`, `Delivery note, page 1 (scan).png` | The same order as a text file, and its delivery note's first page as an image | No sample flow; they are there to try a text file and an image as a source |
| `Prior authorization record (fictional).pdf` | 30 | **Medical record summary for prior authorization** and **Fax urgency** |
| `Fax with a planted instruction.pdf` | 2 | **Fax urgency**, to try **Ignore instructions found in documents** on and off |
| `Patient record with other pages.pdf` | 16 | **Medical record summary, screened** |
| `Claim appeal letter.pdf`, `Claim denial notice.pdf` | 2 each | **Medical record summary, screened**, to see a run stop at its switch |

On the real gateway, the 150-page sample file through **Medical record summary** finished in 0:55 with no
rejections on production limits (measured on the real gateway, November 2026).

## Run it with no gateway at all

To see the application work without a workspace, a token or any cost, run it against the stand-in in
`fake_gateway/` with the settings file `config.fake.yaml`. [The fake gateway](fake-gateway.md) has the
commands. Nothing seen there is evidence about the real gateway.

## After every pull

Run `python -m doc_engine db init` again after every pull. It is safe to repeat: it adds new tables and
columns, replaces the database functions with the current ones, and keeps all data. Starting the application
with `serve` does the same.

## See also

- [Settings reference](settings.md): every value in `config.yaml`.
- [Commands](commands.md): the options and output of each command used above.
- [Troubleshooting](troubleshooting.md): when a step on this page fails.
- [The fake gateway](fake-gateway.md): the same setup with no workspace.
- [Quick start](../start/quick-start.md): the first flow once the application is running.
