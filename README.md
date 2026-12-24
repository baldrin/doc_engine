# Document Engine

A general engine for processing files with language models. People build **flows** out of **steps** (model
calls) in a visual editor, run them on files (PDFs, images, text files), and watch them execute. Other
programs run published flows through one HTTP endpoint, `/api/v1`. Underneath, one scheduler decides which
model call goes next, so that many jobs share one model quota without overrunning it and interactive jobs stay
fast while bulk work is running.

The scheduler is built around what was **measured** on the Databricks AI Gateway, not around the gateway's
documentation.

## Status

The application has run on the real Databricks AI Gateway with Haiku 5.5, Sonnet 5.5 and Opus 5.5, and is
hosted on Databricks Apps with Lakebase in a staging workspace. Measured on the real gateway, November 2026:

- Preflight passes for all three models.
- One 150-page record through the sample flow **Medical record summary**: no rejections; 0:55 on production
  limits, and 1:07 hosted on Databricks Apps with Lakebase against staging limits.
- Ten 150-page jobs started together: no rejections. The last job finished at 15:00 on staging limits and at
  3:17 on production limits.
- Prompt caching and the warm-up call work: cache reads were observed on real runs.
- Hosted, a Lakebase round trip takes 2 to 5 ms and admission about 8 ms at the median.

Not yet confirmed on the real system: `ledger.capacity_mode: duration`; `worker.warmup_settle_s` and
`worker.first_wave_size`; recovery after a worker process is killed (tested against the fake gateway only);
several hosted instances sharing one database under load; Opus under heavy load; Lakebase waking from
scale-to-zero; switches and page selection (both tested against the fake gateway only); the cache table of the Results screen (unit tests and the fake gateway only). [Limits and what is not confirmed](docs/operations/limits.md) has the detail.

The tests in this repository run against the fake gateway in `fake_gateway/`. Nothing the fake gateway shows
is evidence about the real gateway. It only shows the code runs.

## Documentation

Everything is in [`docs/`](docs/README.md): a user guide, the API, how the scheduler works, and setup and
operations. Start at the [documentation home](docs/README.md).

| To | Read |
|---|---|
| See what it is and try it | [Overview](docs/start/overview.md), [Quick start](docs/start/quick-start.md) |
| Build a flow | [Build a flow](docs/guide/build-a-flow.md) |
| Run a flow from a program | [Running a flow from code](docs/api/README.md) |
| Understand the scheduler | [How it works](docs/how-it-works/README.md), [Under heavy load](docs/how-it-works/heavy-load.md) |
| Install, configure, deploy | [Setup and operations](docs/operations/README.md) |
| Deploy to Databricks Apps with Lakebase | [Deploying to Databricks Apps](docs/operations/databricks.md) |

## Run it locally

```bash
bash scripts/dev_up.sh          # Postgres, Python environment, config.yaml, schema, sample material
. .venv/bin/activate
export PGPASSWORD=docengine
export DATABRICKS_TOKEN='dapi...'
# set gateway.base_url in config.yaml (the file is not committed)
python -m doc_engine preflight  # cheap checks before spending anything
python -m doc_engine serve      # http://localhost:8000
```

`scripts/dev_up.sh` installs Postgres with `apt-get`, so it suits a Debian or Ubuntu machine or a dev
container. Python 3.11 or newer is needed. `serve` listens on `127.0.0.1` only, unless it runs on Databricks
Apps or in a Docker container (recognised by the file `/.dockerenv`); `DOC_ENGINE_HOST` (or `server.host`) overrides
that, and is needed under other container runtimes.

No secret goes in any file: the token and the Postgres password are read from the environment each time they
are needed. After every pull, run `pip install -r requirements.txt` and `python -m doc_engine db init`.
Details and the manual route: [Local setup](docs/operations/local-setup.md).

To run with no gateway at all:

```bash
python -m fake_gateway --port 8765 --speed 10
DOC_ENGINE_CONFIG=config.fake.yaml FAKE_TOKEN=x python -m doc_engine serve    # port 8100
```

See [The fake gateway](docs/operations/fake-gateway.md).

## Call a published flow

```bash
curl -X POST 'http://localhost:8000/api/v1/flows/check-an-invoice-against-its-order/jobs' \
  -F 'Purchase order=@purchase-order.pdf' -F 'Delivery note=@delivery-note.pdf' -F 'Invoice=@invoice.pdf' \
  -F 'values={"Price tolerance": 10}'
curl 'http://localhost:8000/api/v1/jobs/JOB_ID'            # poll until "status" is "done"
curl 'http://localhost:8000/api/v1/jobs/JOB_ID/results'
```

The **API** button in the flow builder shows these commands for the flow on the canvas.

## Outside clients

`client/` holds three programs that use only `/api/v1`, as any other system would:

- [`client/docengine_client.py`](client/README.md): a command-line client in one file, standard library only.
  It lists flows, runs one job and follows it, and runs one job per file for a set of files.
- [`client/docengine_mcp.py`](client/README.md#for-an-agent-the-mcp-server): an MCP server over the same endpoint, so that an agent can
  list flows, run one on a file and read the results. It needs the `mcp` package and Python 3.11.
- [`client/web/`](client/web/README.md): **Record Review**, a small web application that uploads a medical
  record, follows the job and shows the summary with each page reference opening its source page.

## Layout

| Path | What it holds |
|---|---|
| `doc_engine/` | The application. Its modules are listed below. |
| `doc_engine/static/` | The built frontend, committed, so a deployment needs Python only |
| `sql/` | `001_schema.sql`: the tables and the ledger functions (`de_admit`, `de_release`, `de_reap`). `reset.sql`: removes them. |
| `frontend/` | Frontend source: React, TypeScript, Vite, React Flow |
| `fake_gateway/` | A stand-in for the gateway, for development and tests |
| `client/` | The three outside clients described above |
| `tools/lakebase_check/` | A small stand-alone app that reports whether a Databricks workspace gives an app what the engine needs. See its [README](tools/lakebase_check/README.md). |
| `samples/` | `medical-summary/`: the fictional 30-page prior authorization record and its answer key. `switch/`: a flow to import that uses a [switch](docs/guide/switches.md) |
| `scripts/` | `dev_up.sh`: local Postgres, Python environment, `config.yaml`, schema and sample material |
| `docs/` | The documentation |
| `tests/` | Unit tests and the end-to-end check. See [Tests](#tests). |
| `app.yaml` | The entry point for Databricks Apps |
| `config.example.yaml`, `config.fake.yaml` | The settings file to copy, and the one for the fake gateway |

The modules of `doc_engine/`:

| Module | What it does |
|---|---|
| `cli.py` | The commands: `db`, `samples`, `preflight`, `serve`, `worker`, `jobs`, `load`, `probe`, `export` |
| `config.py` | Reads the settings, the gateway token and the Postgres password |
| `db.py` | The connection to Postgres, and applying the schema |
| `api.py` | The web application and the addresses the screens use |
| `public_api.py` | The public endpoint, `/api/v1` |
| `flows.py` | What a flow is: validation, windows, filter rules, switches, value inputs, the estimate |
| `planner.py` | Turns a job into tasks as its steps finish; decides switches and marks the steps that do not run; works out which pages each source sends; submits and cancels jobs |
| `page_selection.py` | Page selection on a source: reads pages written as `1-5, 9, 56-60` or `10-`, and works them out against a file's length |
| `worker.py` | Sends admitted tasks to the model and records the results |
| `gateway.py` | One call to the gateway, its result and its cost |
| `prompts.py` | Builds the request for a call, the cached part and the warm-up request included |
| `documents.py` | Stores files, cuts them into pages and prepares the pages a call is sent |
| `sent.py` | Rebuilds what one call was sent, for the Run screen's **Sent** view |
| `checks.py` | Checks on a finished run that need no model: whether its page references are sound, which pages nothing refers to, which lines carry no reference, and how the run went |
| `cache_use.py` | The cache table of the Results screen: how each step of a job used the prompt cache, with its warm-up call apart |
| `preflight.py` | The `preflight` checks and the bucket probe |
| `samples.py` | The sample flows and sample files |
| `medical_summary_flow.py` | The sample flow **Medical record summary for prior authorization** |
| `fax_urgency_flow.py` | The sample flow **Fax urgency** |
| `screened_summary_flow.py` | The sample flow **Medical record summary, screened**: a classifying pass, a switch and a Filter in front of the summary, and a table of every page as classified |
| `sample_pa_record.py` | Generates the fictional prior authorization record that **Medical record summary for prior authorization** and **Fax urgency** run on |

## Tests

```bash
python -m pytest -q        # 229 unit tests (one needs the mcp package and is skipped without it; one needs node)
python tests/e2e.py        # the end-to-end check: 234 checks against the fake gateway
```

The end-to-end check needs a reachable Postgres and takes a few minutes. It starts its own fake gateway and
its own copy of the application, and keeps its tables in a separate schema (`de_e2e`). It says nothing about
the real gateway.

## Changing the frontend

```bash
cd frontend && npm install
npm run dev        # http://localhost:5173, proxies /api to port 8100
npm run build      # writes ../doc_engine/static
```

Fonts are bundled. Nothing is loaded from the internet at run time.

## Not built yet

Fold, adaptive reduce, batches of files under one batch id, comments, a shared block library, sign-in and
job owners, an availability period for files and results, reuse of earlier results, and a naive-mode
comparison in the UI. See [Limits and what is not confirmed](docs/operations/limits.md).
