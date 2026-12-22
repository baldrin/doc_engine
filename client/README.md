# A client for the Document Engine

`docengine_client.py` runs published flows through the public endpoint (`/api/v1`), from outside the
application, as any other program would. It is one file and needs only Python 3.9 or newer: copy it to any
machine that can reach the application.

It is here for two reasons: to check that the endpoint works for callers, not only for someone using the
screens, and to show what calling the engine from another system looks like.

## Where the application is

Give the address with `--url`, or once in a variable:

```bash
export DOC_ENGINE_URL=http://localhost:8000          # PowerShell: $env:DOC_ENGINE_URL = "http://localhost:8000"
```

If a sign-in stands in front of the application, put a bearer token in `DOC_ENGINE_TOKEN`. The client sends it
with every request and never prints it.

## For an agent: the MCP server

`docengine_mcp.py` lets an agent run flows. It is a thin layer over the same public endpoint and uses this
client's code, so the two files must sit side by side. Unlike the client it needs a package and a newer Python:

```
pip install "mcp>=2,<3"                      # Python 3.11 or newer
export DOC_ENGINE_URL=http://localhost:8000
export DOC_ENGINE_MCP_ROOT=/path/to/inbox
python docengine_mcp.py
```

It speaks MCP over standard input and output, so an agent program starts it as a command. It offers six tools:

| Tool | What it does |
|---|---|
| `list_flows` | The published flows: what each needs and what each returns. |
| `describe_flow` | One flow, with an example of its results. |
| `run_flow` | Starts a job on files and answers with the job id. It does not wait. |
| `job_status` | A job's status. With `wait_seconds` (at most 50) it answers as soon as the job ends. |
| `job_results` | A finished job's outputs. Long text is cut to 20,000 characters and long tables to 200 rows, and the reply says so. With `save_to` the full results are also written as files, in a folder named after the job inside the one given, so two jobs saved to one place stay apart. |
| `cancel_job` | Stops a job. |

**Which files it will touch.** The server sends a file, and saves results, only inside the one folder named by
`DOC_ENGINE_MCP_ROOT`. A path outside it is refused, and so is a link inside it that points outside. Without
that setting it reads and writes no file on its machine, and a job can be started only on a file the engine
already holds, by its id. The reason is that an agent reads documents, and a document can hold text that tries
to steer the agent into sending a file nobody meant to send.

`DOC_ENGINE_TOKEN` works as for the client. It is never given to the agent, printed or logged.

## Commands

| Command | What it does |
|---|---|
| `flows` | Lists the published flows, with the files and values each needs. |
| `describe FLOW` | Shows one flow's files, values and outputs. |
| `run FLOW --file "Input=path"` | Starts one job, follows it until it is done, and prints or saves the outputs. |
| `batch FLOW files...` | Starts one job per file and follows them all. |
| `status JOB_ID` | Shows a job's status. |
| `results JOB_ID` | Fetches a finished job's results and prints them as JSON, or saves them with `--out FOLDER`. |
| `cancel JOB_ID` | Stops a job. |

A flow is named as in the builder. Case, spaces and punctuation do not matter, and the flow id works too.

## One job

```bash
python docengine_client.py run "Medical record summary" --file "Patient record=record.pdf" --out results
```

- `--file "Input=path"` gives a file for one of the flow's inputs. Repeat it for a flow with several. In place
  of a path it takes the id of a file the engine already holds.
- `--value "Name=value"` gives a value input. Repeat it for several. The value is sent as typed, and the
  engine reads it as the input's own type (text, a number, yes or no, one of the choices, or JSON).
- `--pages "1-5, 9"` sends only those pages of the file, for a file input that lets a caller choose its pages
  (`page_selection` is `caller` in `describe`). Write `10-` for page 10 to the end. For a flow with several
  file inputs, repeat it as `--pages "Input=1-5, 9"`. When a range runs past the end of the file, the engine
  trims it and the client prints a `note` line.
- `--priority bulk` puts the job behind interactive work. `--label` names it on the Activity screen.
- `--out FOLDER` writes the results under `FOLDER/<job id>/`. Without it the outputs are printed, each cut at
  3,000 characters (`--show`). Characters in the job id that cannot be part of a folder name are replaced, so
  nothing is written outside `FOLDER`.
- `--every SECONDS` sets the time between status checks. The default is 2.

While the job runs, a line is printed whenever its status or its count of calls changes. Ctrl+C stops the
watching, not the job, and prints its id. The command ends with exit code 0 when the job is done, 1 when it
failed or was cancelled, 130 after Ctrl+C, and 3 when the engine could no longer be reached while watching (the
job was started and may still be running; its id is printed). A single failed status request is tried again.

## Many files

```bash
python docengine_client.py batch "Medical record summary" records/*.pdf --out results
```

Each file becomes its own job. The jobs are submitted together, eight requests at a time (`--parallel`), with
priority `bulk` unless `--priority interactive` is given. A line is printed whenever the totals change and
when a job ends, and a summary at the end gives each job's time and the best, median and worst.

- For a flow with several file inputs, say which one takes the files with `--input "Invoice"` and give the
  others with `--file`.
- A file the engine refuses is reported and the rest carry on.
- With `--out FOLDER`, each file's results go under `FOLDER/<file name>_<job id>/`, where the file name is
  written without its extension: one folder per job, so two files with the same name never share a folder, and
  a second run does not write into the first run's folders.
- A file given more than once (directly and through a pattern, say) is submitted once.
- Ctrl+C stops the watching, not the jobs. Their ids are printed so they can be followed with `status`.

The command ends with exit code 0 when every job is done and, with `--out`, every result was saved; with 1
otherwise; and with 130 after Ctrl+C.

## What is written by `--out`

| File | Content |
|---|---|
| `results.json` | The whole reply of the results address. |
| `<output name>.md` | The text of each output that has text. |
| `<output name>.csv` | The table of each output fed by a step with a schema, when it has rows. A cell a spreadsheet would read as a formula (text that starts with `=`, `+`, `-`, `@`, a tab or a carriage return, and is not a plain number) gets a leading apostrophe, so it stays text. `results.json` holds the values unchanged. |
| `all-sections.md` | When a flow returns several text outputs: all of them, one after another in the flow's order. A flow can return its report as one output per section; joining them is the caller's job, and this file is that join. |
