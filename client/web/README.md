# Record Review

A small web application built on the Document Engine. A person uploads a medical record; the page starts a
job, follows it, and shows the finished summary as a report a reviewer can read, with every page reference
opening the source page beside it.

It is here to show what an application that uses the engine looks like. It talks to the engine's public
endpoint (`/api/v1`) and nothing else, exactly as another team's system would.

## Running it

It needs only Python. Start the Document Engine first, then:

```bash
python client/web/server.py --engine http://localhost:8000
```

and open `http://localhost:8200`.

| Option or variable | Default | Meaning |
|---|---|---|
| `--engine`, `DOC_ENGINE_URL` | `http://localhost:8000` | Address of the Document Engine. |
| `--port`, `PORT` | `8200` | Port this application listens on. |
| `--host` | `127.0.0.1` | Address to listen on. The default accepts this machine only. |
| `--allowed-host` | none | Another name or address the page may be opened under. By default it answers only as `localhost`, `127.0.0.1` or `[::1]`. |
| `DOC_ENGINE_TOKEN` | none | A bearer token, if a sign-in stands in front of the engine. Added by the server, never sent to the browser. |

## What is in it

| File | What it is |
|---|---|
| `server.py` | Serves the page and passes its requests on to the engine. The browser never sees the engine's address or the token. Only paths under `/api/v1/` are passed on, and a path with dot segments (`..`), an empty segment (`//`), a backslash or an encoded `.`, `/`, `\` or `%` is refused with 404, so a request cannot be steered to another part of the engine. |
| `index.html` | The whole page: layout, styling and behaviour in one file, with no outside libraries. |

## What it uses from the engine

| Address | Used for |
|---|---|
| `GET /api/v1/flows` | Finding the summary flow and the name of its file input. Among the published flows that take one file, it uses the sample flow **Medical record summary for prior authorization** (`flow_sample_pa_summary`) if it is there, otherwise the first whose name contains "medical" or "record", otherwise the first. |
| `POST /api/v1/flows/{flow}/jobs` | Starting a job with the uploaded file. |
| `GET /api/v1/jobs/{job_id}` | Progress, until the job has ended: one request at a time, 1.2 seconds after the last answer. A failed request is tried again with a growing pause (up to 30 seconds). After 8 failures in a row, or when the engine answers that the job does not exist, the page stops and says why. |
| `GET /api/v1/jobs/{job_id}/results` | The sections of the summary and the structured data, fetched once the status is `done`. |
| `GET /api/v1/files/{file_id}/pages/{n}` | The source page shown when a page reference is selected. |
| `POST /api/v1/jobs/{job_id}/cancel` | The Cancel button. |

## How it presents a result

- The header (patient, date of birth, age, requested medication, prescriber, diagnosis) and the identity alert
  come from the flow's structured **Case facts** output, not from parsing prose.
- Each text output of the flow is one section, in the flow's order. The flow returns its summary as one
  output per section, and this page is where they are put together.
- Page references in the text become buttons. Selecting one opens that page of the record in a side panel. A
  reference to a page the file does not have opens the panel with a note saying so, and shows no page.
- The identity alert follows the identity status in the case facts: it lists differing details only when the
  status says the differences are substantive or the file holds more than one patient.
- Outputs that are tables appear under **Structured data**, each with a CSV download. In the CSV, a cell a
  spreadsheet would read as a formula (text that starts with `=`, `+`, `-`, `@`, a tab or a carriage return, and
  is not a plain number) gets a leading apostrophe, so it stays text.
- While a job runs, the engine names every step of the flow with its state. The ring counts steps (their number
  is known from the start), the page says which steps are running, and it reads "Reading pages" until every step
  that goes through the pages has finished. The ring reaches 100% only when the job is done.
- **Download** saves the sections as one Markdown file. **Print** prints the summary without the controls.
- The address keeps the job id, so reloading the page returns to the same summary.

It works with any published flow that takes one file. With the sample flow **Medical record summary for prior
authorization**, which has the **Case facts** output, it shows the header and the identity alert as well.

## Limits

- No sign-in of its own, and no list of earlier summaries.
- Use fictional or approved records only: the file is stored by the Document Engine like any other upload.
- Tried against a local engine only.
