# Record Review

A small web application built on the Document Engine. A person uploads a medical record; the page starts a
job, follows it, and shows the finished summary as a document a reviewer can read, with every page reference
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
| `--allowed-host` | none | Another name or address the page may be opened under. By default it answers only as `localhost` or `127.0.0.1`. |
| `DOC_ENGINE_TOKEN` | none | A bearer token, if a sign-in stands in front of the engine. Added by the server, never sent to the browser. |

## What is in it

| File | What it is |
|---|---|
| `server.py` | Serves the page and passes its requests on to the engine. The browser never sees the engine's address or the token. |
| `index.html` | The whole page: layout, styling and behaviour in one file, with no outside libraries. |

## What it uses from the engine

| Address | Used for |
|---|---|
| `GET /api/v1/flows` | Finding the summary flow and the name of its file input. |
| `POST /api/v1/flows/{flow}/jobs` | Starting a job with the uploaded file. |
| `GET /api/v1/jobs/{job_id}` | Progress, every 1.2 seconds, until the job has ended. |
| `GET /api/v1/jobs/{job_id}/results` | The sections of the summary and the structured data. |
| `GET /api/v1/files/{file_id}/pages/{n}` | The source page shown when a page reference is selected. |
| `POST /api/v1/jobs/{job_id}/cancel` | The Cancel button. |

## How it presents a result

- The header (patient, date of birth, age, requested medication, prescriber, diagnosis) and the identity alert
  come from the flow's structured **Case facts** output, not from parsing prose.
- Each text output of the flow is one section, in the flow's order. The flow returns its document as one
  output per section, and this page is where they are put together.
- Page references in the text become buttons. Selecting one opens that page of the record in a side panel.
- Outputs that are tables appear under **Structured data**, each with a CSV download.
- **Download** saves the sections as one Markdown file. **Print** prints the summary without the controls.
- The address keeps the job id, so reloading the page returns to the same summary.

It works with any published flow that takes one file. With the medical record summary flow it shows the
header and the identity alert as well.

## Limits

- No sign-in of its own, and no list of earlier summaries.
- Use fictional or approved records only: the file is stored by the Document Engine like any other upload.
- Tried against a local engine only.
