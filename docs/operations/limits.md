[Documentation](../README.md) › [Setup and operations](README.md) › Limits and what is not confirmed

# Limits and what is not confirmed

Every hard limit in the code, what is not built, what the application does not yet do about access and
retention, the rule about which files may be used for now, what was measured on the real gateway, and what
has not yet been run there. For operators, and for anyone deciding whether Document Engine is ready for a
given use.

**On this page**

- [Hard limits](#hard-limits)
- [What is not built](#what-is-not-built)
- [No sign-in and no job owners](#no-sign-in-and-no-job-owners)
- [Files and results are kept until removed](#files-and-results-are-kept-until-removed)
- [Use only synthetic files for now](#use-only-synthetic-files-for-now)
- [Measured on the real gateway](#measured-on-the-real-gateway)
- [Not yet confirmed on the real system](#not-yet-confirmed-on-the-real-system)

## Hard limits

### Files

| Limit | Value | Set by | What happens beyond it |
|---|---|---|---|
| Size of an uploaded file | 200 MB | Fixed in the code | The upload is refused: `<name> is larger than 200 MB`. The upload stops being read at that size, so an oversized file is never held in memory whole. On the public endpoint the reply is HTTP 413 with the code `file_too_large`. |
| A form upload on the public endpoint | 200 MB for each file input of the flow, plus 4 MB | Fixed in the code | Refused by its declared length before any of it is read: HTTP 413 with the code `file_too_large`. A form upload with no `Content-Length` header is refused with HTTP 411 and the code `length_required`. |
| A JSON body on the job-start address of the public endpoint | 2 MB | Fixed in the code | HTTP 413 with the code `request_too_large`. |
| Any other request that is not a file upload | 20 MB | Fixed in the code | Refused by its declared length: HTTP 413 with the code `request_too_large`. Such a request sent in pieces, with no declared length, is refused with HTTP 411 and the code `length_required`. |
| Size of a text file | 5 MB | Fixed in the code | Refused: `<name> is larger than 5 MB of text. Split it, or send it as a PDF.` |
| Page size of a text file | About 3,000 characters, never under 200 | `documents.text_page_chars` | A longer file gets more pages. A single line longer than a page is split across pages. |
| Size of an image | Scaled down to 1,568 pixels on its long edge | `documents.image_max_px` | The image is scaled when uploaded, and stored as PNG or JPEG. The code aims to keep the stored image under 3.5 MB. |
| Pixels of an image as uploaded | 60 million (width times height) | Fixed in the code | Refused before the image is decoded: `<name> is W by H pixels, which is too large. The limit is 60 million pixels.` |
| Frames of an animated GIF or multi-page TIFF | The first only | Fixed in the code | The other frames are ignored. |
| File kinds | PDF, image (PNG, JPEG, GIF, WebP, BMP, TIFF), text | Fixed in the code | Office files, zip archives and unknown binary files are refused. |
| Files per source | One | Not built | See [What is not built](#what-is-not-built). |

### Flows

| Limit | Value | Set by | What happens beyond it |
|---|---|---|---|
| Page count an estimate is asked for | 100,000 | Fixed in the code | The estimate is refused: `A page count must be between 0 and 100,000.` Runs are not affected. |
| Blocks in one flow | 500 | Fixed in the code | The flow is not saved, estimated or run: `The flow has N blocks and M connections. The most a flow can have is 500 blocks and 2000 connections.` |
| Connections in one flow | 2,000 | Fixed in the code | The same message. |
| **Max output tokens** of a step | 128,000 | Fixed in the code | The flow cannot be saved as a version, published or run: `<step> has Max output tokens above 128,000, the most a step can ask for.` |
| Lines into a [switch](../guide/switches.md) | One, from a step with a schema output | Fixed in the code | The flow cannot be saved as a version, published or run: `<switch> has 2 lines in. A switch takes one, from the step whose result it tests. Remove the others.` |
| Paths of a switch | At least one named path, and at most 300. Every switch also has a last path, **Everything else** | Fixed in the code | A switch with no path is reported: `<switch> needs at least one path. Add a path with a name and a rule.` A line that names no path of the switch is reported: `The line from <switch> to <step> does not say which path it leaves by. It must be one of: <the path names>.` |
| Length of a path's name | 200 characters | Fixed in the code | The flow is not saved. |
| Fields of a step's output, columns of a table field, allowed values of a field | 300 each | Fixed in the code | The flow is not saved, estimated or run. |
| Length of one **System** or **Task** box | 1,000,000 characters | Fixed in the code | The flow is not saved, estimated or run. |
| Folders on the Flows screen | 500 folders, 8 levels deep, names of 80 characters | Fixed in the code | The folder is not made, moved or renamed, with a message that says which limit. |
| Rules in a path of a switch | One | Fixed in the code | See [What is not built](#what-is-not-built). |
| Pages per call of the step before a switch set to **each page** | One | Fixed in the code | The flow cannot be saved as a version, published or run: `<switch> sorts each page, so <step>, the step that decides, must read one page per call.` |
| Length of the pages written for a source, or sent with a run ([page selection](../guide/page-selection.md)) | 2,000 characters | Fixed in the code | The pages are refused: `The pages are N characters long. The most that can be written is 2,000.` |
| File types that pages are selected from | PDF | Fixed in the code | For an image or a text file the pages are not applied. All of the file is sent, and the run says so. |

### Runs

| Limit | Value | Set by | What happens beyond it |
|---|---|---|---|
| Jobs in one submission from the screens, `POST /api/jobs` or the `load` command | 1 to 50 | Fixed in the code | Refused: `submit between 1 and 50 jobs at a time`. |
| Jobs in one submission before confirmation is needed | 4 | `server.saturating_jobs` | The screens ask for confirmation; `load` needs `--confirm-saturation`. A single **Test run** is never asked. |
| Jobs per request on the public endpoint | One | Fixed in the code | Each request starts one job. There is no confirmation and no limit on the number of requests. |
| Pages of a file attached whole to a step as a [reference](../glossary.md#reference) | 100 | `worker.max_reference_pages` | The run is refused before a job is created: `<file> has N pages and is attached whole to every call of <step>; the limit is 100 pages. Summarize it in a step first and use that step as the reference.` |
| PDF pages and tokens in one call | Not limited unless set | `models.<name>.max_pages_per_request`, `models.<name>.context_tokens` | When set, a call that would hold more is refused when it is planned: the run is refused, or, for a later step, the job fails. `<step>: one call would send N PDF pages ... and <model> accepts N in one request.` or `<step>: one call would hold about N tokens ... and <model> holds N.` |
| Input of one call | The model's input tokens per minute | `models.<name>.itpm` | A call that would send more could never be admitted. The run is refused, or, for a later step, the job fails when the step is planned: `<step>: one call would send about N input tokens, and <model> accepts N per minute. ...` |
| Length of a text or JSON [value input](../guide/value-inputs.md) | 20,000 characters | `worker.max_value_chars` | The run is refused: `Input "<name>" is longer than 20,000 characters. Send long content as a file.` |
| Length of a job label on the public endpoint | 200 characters | Fixed in the code | The label is cut. |
| Published flows with the same name | One | Fixed in the code | Publishing is refused until the flow is renamed. Callers run a flow by its name. |

### Model calls

| Limit | Value | Set by | What happens beyond it |
|---|---|---|---|
| Size of one request to the gateway | 16 MB | `gateway.max_request_mb` | The request is not sent. The call fails with `request is N MB; the limit is 16 MB. Use a smaller window.` and the job fails. |
| Duration of one call | 600 seconds | `gateway.request_timeout_s` | The call counts as a timeout and is tried again. |
| Attempts per call for timeouts, gateway errors and replies that do not match their schema | 3 | `worker.max_transient_attempts` | The job fails. Rejections (429) never count. |
| Rejections (429) of one call | 50 | `worker.max_rejections_per_call` | The call fails, and its job with it. `0` means no limit. |
| Calls in flight per process | 128 | `worker.concurrency` | Further calls wait, even if the quota has room. |
| HTTP connections to the gateway per process | 512 | `gateway.max_connections` | Must exceed `worker.concurrency`. |
| Database connections per process | 16 | `postgres.pool_size` | Further database work waits for a free connection. |
| Time an admitted call may hold its place | 900 seconds | `ledger.lease_s` | The call is treated as lost and returned to the queue. |
| Times one call may be returned to the queue after a lost worker or lease | 3 | `ledger.max_recoveries_per_call` | The call is not sent again and its job fails. `0` means no limit. |
| Input tokens, output tokens and queries per model | As shipped, the staging endpoint's limits: 1,000,000 per minute, 100,000 per minute, 360,000 per hour (Haiku: 200,000 and 20,000 per minute). The production endpoint's limits are in [Settings](settings.md#the-shipped-values). | `models.<name>.itpm`, `otpm`, `qph` | The ledger holds calls back to stay under them. |
| Output the ledger lets be outstanding per model | As shipped: 45,000 tokens (Haiku: 20,000), less the 5% safety margin | `models.<name>.bucket_capacity_output`, `ledger.safety_margin_fraction` | Further calls wait. |

The 16 MB guard and the 100-page reference limit are separate. A whole-file reference within 100 pages can
still make a request larger than 16 MB if its pages are heavy, and the job then fails at that call.

### Screens and listings

| Limit | Value |
|---|---|
| Jobs returned by `GET /api/jobs` | 60 by default, at most 300 |
| Jobs listed on **Activity** | The 80 most recent |
| Events loaded for one job on the Run screen and in a replay | The first 30,000 |
| Calls listed for one step of a job | 200 by default |
| Jobs listed by the `jobs` command | 20 by default (`--limit`) |

## What is not built

- **Fold**. The instructions are Map, Reduce and Filter. A flow that uses Fold is refused:
  `Fold is not available yet. Use Map or Reduce.`
- Adaptive reduce.
- More in a [switch](../guide/switches.md) than one line in and one rule for each path: rules joined by "and"
  or "or" in one path, a rule that tests a value input by itself, a switch on a reference line, several lines
  into one switch, and a step fed by two paths. Paths join again by reference. A switch set to **each page**
  after a step that reads several pages per call is not built either.
- The **Run only if** connection. The Switch block replaced it. A flow that still holds one is refused:
  `This flow has a "Run only if" connection, which the Switch block has replaced.`
- More in [page selection](../guide/page-selection.md) than page numbers: selecting pages by what they hold,
  selecting from an image or a text file, a word for "all", pages counted from the end of the file, and
  sending pages in another order or more than once.
- Batches of files as one source: the same flow on each of N files in one submission.
- Comments.
- A shared block library.
- Entitlements.
- Reuse of earlier results.
- A comparison with naive scheduling on the screens.
- An availability period for files and results.
- Job owners.
- Callbacks from the public endpoint. Callers poll the status address.

The public endpoint, once on this list, is built: callers run the published version of a flow by its name,
poll its status and fetch its results under `/api/v1/`. See the [API reference](../api/reference.md).

## No sign-in and no job owners

The application has no sign-in of its own, and a job records no owner.

- Anyone who can reach the application's address can use every screen and every address of the API: build,
  change, publish and delete flows; upload and remove files; submit and cancel any job; read any result.
- The public endpoint under `/api/v1/` asks for no key.
- A value input is written into the prompt as it was sent. Whoever can submit a run can therefore change what
  a step is told, within that one run.
- Nothing limits how many jobs a caller starts, so any caller can saturate the endpoint.

Access therefore has to be controlled around the application, by whatever serves its address.

On one machine `serve` accepts connections from that machine only. On Databricks Apps and inside a container
it listens on every network interface; see [Commands](commands.md#serve).

On Databricks Apps, access is controlled by Databricks, as the owner reports from the staging installation:

- The screens are behind the company's single sign-on (SSO). A person signs in to Databricks before the
  application opens.
- A program that calls the hosted application's addresses, the public endpoint included, has to send a
  Databricks OAuth token. A call without one is answered with HTTP 401 before it reaches the application.
  See [Clients against the hosted app](../../client/README.md).

This decides who can reach the application. It does not change what they can do once inside: the application
still records no owner for a job, and everyone who gets in sees everything.

## Files and results are kept until removed

There is no retention period yet. Everything stays in Postgres until someone removes it.

| What | Where it is kept | How it is removed |
|---|---|---|
| Uploaded files, whole | The `documents` table | One at a time on the [Files screen](../guide/files-screen.md). A file used by a job that has not finished cannot be removed. Sample files cannot be removed. |
| Files sent with a job through the public endpoint | The `documents` table. They are listed on the Files screen. | The same way. A request that is refused keeps none of the files it brought. |
| Jobs, their outputs, every call and every event | The `jobs`, `job_steps`, `tasks`, `calls`, `events` and `reservations` tables | No screen and no command removes one job. `python -m doc_engine db reset --yes` removes everything. |

Removing a file keeps the results of past jobs, but their page views of that file stop working.

Storage only grows. The query in [Monitoring](monitoring.md#how-much-is-stored) shows how much the files
take.

## Use only synthetic files for now

Until data handling has been decided, upload only synthetic files: files that were made up and describe no
real person or organisation. The installed samples are fictional and are safe to use.

The reasons are in the sections above and in how the application works:

- An uploaded file is stored whole in the database and is sent, in parts or whole, to the model gateway.
- The model's outputs, which quote the files, are stored with the job, and `export` writes them to CSV files.
- There is no sign-in: everyone who can reach the application can read every file and every result.
- There is no retention period: nothing is removed unless someone removes it.

## Measured on the real gateway

Everything in this section was measured on the real gateway, November 2026, with Haiku 5.5, Sonnet 5.5 and
Opus 5.5. It is what the scheduler is built around, and what a new deployment can be compared with.
[The first session on a new gateway](first-real-session.md) describes how to make the same measurements
elsewhere.

### How the gateway counts

- The gateway reserves nothing when a request starts. It charges the actual output tokens when a call
  completes.
- The output limit behaves as a token bucket that refills at OTPM/60 per second. It is not a count that
  resets every minute.
- Cache reads do not count against the input tokens per minute. Cache writes do.
- A rejection names the limit only in its message text. It carries no retry timing.
- The largest request the gateway accepts is between 18.3 and 23.5 MB. Above it, the gateway answers with a
  misleading "malformed JSON" error.
- A PDF page costs about 1,832 input tokens in a one-page window and about 1,623 per page in four-page
  windows.

### The three models

| | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 |
|---|---|---|---|
| Preflight, with the model's `thinking_off` form | Passes (`disabled`) | Passes (`between_tools`; the model answers `disabled` with a 400) | Passes (`effort_low`) |
| Measured output bucket | About 22,000 tokens | About 67,000 tokens | About 55,000 tokens |
| Working cap (`bucket_capacity_output`) | 20,000 | 45,000 | 45,000 |
| Staging limits per minute, input / output | 200,000 / 20,000 | 1,000,000 / 100,000 | 1,000,000 / 100,000 |
| Production limits per minute, input / output | 5,000,000 / 500,000 | 5,000,000 / 500,000 | 1,000,000 / 100,000 |

### Runs

| Run | Result |
|---|---|
| One 150-page file through the sample flow **Medical record summary**, production limits | 0:55, no rejections |
| The same, hosted on Databricks Apps with Lakebase, staging limits | 1:07, no rejections |
| Ten 150-page jobs at once, staging limits | The last job done at 15:00, no rejections |
| Ten 150-page jobs at once, production limits | 3:17, no rejections; the peak was 128 calls in flight, the worker's own `worker.concurrency` |

Also seen on these runs:

- Prompt caching and the warm-up call work: cache reads were observed.
- Admission used the learned average output per step.
- A call that hung was recovered by the 600 second request timeout and a retry. This was seen once, on Haiku,
  during the ten-job run.

### The hosted deployment

Document Engine runs on Databricks Apps with Lakebase on a staging workspace: the gateway token and the
database password both come from `databricks_oauth`, the tables are in the schema `docengine`, and the
platform runs Python 3.11. One round trip to Lakebase took 2 to 5 ms, and one admission about 8 ms median.
With `databricks_oauth` the token is kept for up to ten minutes, because fetching it before every call was
slow. See [Deploying to Databricks Apps](databricks.md).

## Not yet confirmed on the real system

What follows has not been run on the real gateway, on Lakebase or on Databricks Apps, or has passed only
against the [fake gateway](fake-gateway.md), which shows that the code runs and nothing more.

| Area | Status |
|---|---|
| `ledger.capacity_mode: duration` | Never run on the real gateway. |
| [Ignore instructions found in documents](../guide/steps.md#ignore-instructions-found-in-documents) | Never run on the real gateway. Whether it changes a result on `Fax with a planted instruction.pdf`, and whether it shifts the results of ordinary files, is not known. It lowers a risk and guarantees nothing. |
| `worker.warmup_settle_s` and `worker.first_wave_size` | Never tried on the real gateway. The first-wave cache misses they address were seen in early runs on the real gateway, on Sonnet 5.5: in 2 of 4 single-job runs, the first 19 to 29 calls after the warm-up did not read the cache. The cause is not known. |
| Recovery after a worker process is killed | Tested against the fake gateway only. |
| Several hosted instances sharing one database under load | Not run. |
| Opus under heavy load | Its bucket was measured; no heavy run has used it. |
| Lakebase waking after it has scaled to zero | The staging database scales to zero after 30 minutes idle. The time it takes to wake has not been measured. |
| Text files as sources | Pass against the fake gateway. No result on the real gateway is recorded. |
| [Switches](../guide/switches.md): the path taken, pages sorted to each path, steps that do not run, outputs not written, a switch of a job that fails, a flow drawn with the earlier gate block, and the estimate with a switch. Also a [Filter that keeps nothing](../guide/instructions.md#when-a-filter-keeps-nothing) | Pass against the fake gateway. Not run on the real gateway. |
| The sample flow [**Medical record summary, screened**](../guide/flows-screen.md#medical-record-summary-screened) | Passes against the fake gateway, which is told the category of each page of its sample files and classifies nothing. Not run on the real gateway. How often Claude Haiku wrongly drops a medical page, or wrongly stops a file as an appeal or a denial, has not been measured. The other six sample flows have run on the real gateway. |
| [Page selection](../guide/page-selection.md): fixed pages and pages a run supplies, trimming, refusals, windows with a gap and the sentence that tells the model so, and the estimate | Pass against the fake gateway. Not run on the real gateway, so how a model reads a window with a gap has not been seen. |
| **Cache use** on the [Results screen](../guide/results-screen.md#cache-use): the cache table and its notes | Pass as unit tests and against the fake gateway. Not looked at on a run on the real gateway. |
| `LISTEN/NOTIFY` on Lakebase | No result is recorded. The engine works without it, on timed checks. |
| Uploads of large files through Databricks Apps | No result is recorded. The [check application](databricks.md#the-check-application) tests 10, 50 and 200 MB. |
| The status codes the gateway returns for a wrong token, address or model name | Not observed. |
| Access control in front of a hosted app, for the screens and the public endpoint | Reported by the owner from staging: single sign-on for the screens, a Databricks OAuth token for calls. Not tested here. See [No sign-in and no job owners](#no-sign-in-and-no-job-owners). |

> **Not yet confirmed:** every row of this table.

## See also

- [The fake gateway](fake-gateway.md): what the stand-in imitates and why it proves nothing about the real one.
- [Deploying to Databricks Apps](databricks.md): the hosted deployment, and what to check on a new workspace.
- [Troubleshooting](troubleshooting.md): the messages a reader sees when a limit is reached.
- [Settings reference](settings.md): the settings behind the limits that can be changed.
- [File types](../guide/file-types.md): what each kind of file becomes when uploaded.
