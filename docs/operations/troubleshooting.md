[Documentation](../README.md) › [Setup and operations](README.md) › Troubleshooting

# Troubleshooting

Symptoms, their causes in the code, and what to do. The messages are quoted as the application prints them,
so you can search this page for the text you see. For whoever installs or operates Document Engine.

**On this page**

- [The application will not start](#the-application-will-not-start)
- [Preflight reports a problem](#preflight-reports-a-problem)
- [A model refuses its "thinking off" form](#a-model-refuses-its-thinking-off-form)
- [Image input is refused](#image-input-is-refused)
- [Rejections appear](#rejections-appear)
- [Jobs stay queued](#jobs-stay-queued)
- [A job failed](#a-job-failed)
- [A run is refused before it starts](#a-run-is-refused-before-it-starts)
- [An upload is refused](#an-upload-is-refused)
- [A file cannot be removed](#a-file-cannot-be-removed)
- [A hosted app on Databricks Apps](#a-hosted-app-on-databricks-apps)
- [The frontend has not been built](#the-frontend-has-not-been-built)

## The application will not start

### The settings file is missing

```text
config file not found: <path>
Copy config.example.yaml to config.yaml and fill it in, or set DOC_ENGINE_CONFIG.
```

The application looks for the file named by `--config`, then by `DOC_ENGINE_CONFIG`, then for `config.yaml`
in the repository root. Create it as [Local setup](local-setup.md#route-2-by-hand) describes. A relative path
in `DOC_ENGINE_CONFIG` is relative to the directory the command is run from.

### The settings break a rule

```text
config problems in <path>:
  - ledger.lease_s must exceed gateway.request_timeout_s
```

Each line names one problem.

| Message | What to do |
|---|---|
| `missing section: <name>` | Restore the section from `config.example.yaml`. |
| `models: at least one model is required` | Add a model under `models`. |
| `models.<name>.<field> is missing` | Add the field. `gateway_name`, `itpm`, `otpm`, `bucket_capacity_output` and `pricing` are required for every model. |
| `models.<name>.thinking_off must be disabled, between_tools or effort_low` | Use one of the three forms. |
| `ledger.safety_margin_fraction is <value>; it must be 0 or more and below 1` | Set a value from 0 up to, but not including, 1. |
| `ledger.lease_s must exceed gateway.request_timeout_s` | Raise `lease_s` or lower `request_timeout_s`. |
| `gateway.max_connections must exceed worker.concurrency` | Raise `max_connections` or lower `concurrency`. |

See [Rules enforced at start](settings.md#rules-enforced-at-start).

### The database cannot be reached

The log shows the attempts, then the start fails:

```text
postgres connect failed (attempt 1): ...
...
could not connect to Postgres after retries: ...
```

Six attempts are made, with pauses that grow from half a second to eight seconds. The text after the colon is
the database driver's own message. Common causes:

| Cause | What to do |
|---|---|
| The password variable is not exported in this shell. | `export PGPASSWORD=...`, or the variable named by `postgres.password_env_var`. Without it the connection is attempted with no password. |
| `postgres.host`, `dbname` or `user` is still `FILL-IN` and the matching `PGHOST`, `PGDATABASE` or `PGUSER` is not set. | Fill in the values, or set the variables. |
| The connection asks for TLS and the server has none, as with a plain local Postgres. `postgres.sslmode` is empty in `config.example.yaml`, which means `PGSSLMODE` if set and `require` otherwise. | Set `postgres.sslmode: prefer`. |
| The port is wrong. A `postgres.port` written in the file wins over `PGPORT`. | Correct `postgres.port`, or leave it empty to use `PGPORT`. |
| Postgres is not running. | Start it. In the development container, run `bash scripts/dev_up.sh` again. |
| `password_source` is `databricks_oauth` and the app's OAuth token cannot be obtained: outside Databricks, or with the `databricks-sdk` package absent. | The log shows `could not get the Postgres credentials (attempt N): ...` with the SDK's own error, six times, then the start fails. Use `env` outside Databricks. |
| The database is waking up after being idle, as Lakebase does when it has scaled to zero. | The six attempts are spread over about 24 seconds of pauses, plus the time each attempt takes (up to 15 seconds). If the start still fails, start the app again. |

A different failure is a schema name that is not allowed. `postgres.schema` or `DOC_ENGINE_PG_SCHEMA` may hold
only letters, digits and underscores; with any other name the command fails with
`the schema name '<name>' may hold only letters, digits and underscores`.

> **Not yet confirmed:** how long Lakebase takes to wake after it has scaled to zero, and so whether the
> connection attempts outlast it.

While the application is running, a lost connection is retried by itself: the log shows
`database operation failed (attempt N): ...`, and broken connections are replaced.

### Tables are missing

`serve` creates missing tables by itself on every start, so it does not stop for this. If the start fails
while applying the schema, the database role lacks permission to create tables or functions where the engine
keeps them. On Lakebase from a Databricks App the role may not create tables in the default schema: name a
schema of the engine's own with `postgres.schema` or `DOC_ENGINE_PG_SCHEMA`, as `app.yaml` does. See
[Deploying to Databricks Apps](databricks.md#appyaml).

Other commands do not create tables:

| Command | What you see |
|---|---|
| `db check` | `missing tables: ...` |
| `preflight` | ``tables missing (...). Run `python -m doc_engine db init`.`` |
| `load`, `samples`, `jobs`, `export`, `worker` | ``the database is not set up. Run `python -m doc_engine db init` first.`` |

In every case, run `python -m doc_engine db init`.

## Preflight reports a problem

Preflight ends with `preflight found problems (see above)`. Find the line that caused it.

| Line | Cause | What to do |
|---|---|---|
| `FILL-IN values remain: ...` | The named settings are still `FILL-IN`, and for a `postgres` setting its `PG*` variable is not set either. | Fill them in, or set the variable. |
| `FAILED: could not connect to Postgres after retries: ...` | The database cannot be reached. | See [The database cannot be reached](#the-database-cannot-be-reached). |
| `tables missing (...)` | The schema has not been applied. | `python -m doc_engine db init` |
| `LISTEN/NOTIFY: not available (...)` | The database does not support notifications on this connection. | Nothing is required. Workers then notice new work by timed checks, at most a second late. This line does not make preflight fail. |
| `skipped: gateway.base_url is not set` | `gateway.base_url` is `FILL-IN` and `DOC_ENGINE_GATEWAY_URL` is not set. | Set one of them. |
| `thinking off as '<form>': transient HTTP None: could not get a gateway token: RuntimeError: environment variable DATABRICKS_TOKEN is not set (gateway token)` | The token variable is not exported. | See [The token variable is not set](#the-token-variable-is-not-set). |
| `thinking off as '<form>': permanent HTTP 400: ...` | The model refuses the configured form. | See [the next section](#a-model-refuses-its-thinking-off-form). |
| `thinking off as '<form>': permanent HTTP <401, 403 or 404>: ...` | The token is not accepted, or `gateway.base_url` or the model's `gateway_name` is wrong. The gateway's own message follows the colon. | Check the token, the address and the model name. Every model fails the same way when the token or address is at fault. |
| `thinking off as '<form>': transient ...` | A timeout, a connection failure, or a server error from the gateway. | Check that the address is reachable from this machine, then try again. |
| `thinking off as '<form>': 429 HTTP 429: ...` | The endpoint is saturated right now, by this or another application. | Wait a minute and run preflight again. |
| `adaptive thinking, low effort: <not ok> ...` | The model refuses the form used for thinking levels low, medium and high. | Steps on this model must keep thinking **off** until this is resolved. |
| `image input: ...` not `OK` | The model refuses image input. | See [Image input is refused](#image-input-is-refused). The line counts as a problem unless `worker.send_images_as` is `pdf`. |

With the settings in `config.example.yaml`, preflight passes for Haiku 5.5, Sonnet 5.5 and Opus 5.5 (measured
on the real gateway, November 2026).

> **Not yet confirmed:** the status codes the real gateway returns for a wrong token, address or model name
> have not been observed.

## A model refuses its "thinking off" form

**Symptom.** Preflight prints `thinking off as '<form>': permanent HTTP 400: ...`. In a job, every call of a
step that has thinking off on that model fails with `Request failed (HTTP 400): ...`.

**Cause.** Models differ in how thinking can be turned off, and each model's entry says which form to send:

| `thinking_off` | What is sent | Shipped for |
|---|---|---|
| `disabled` | `{"type": "disabled"}` | Haiku |
| `between_tools` | `{"type": "between_tools"}`. The engine sends no tools, so this amounts to off. | Sonnet, which answers `disabled` with a 400 |
| `effort_low` | Adaptive thinking at the lowest effort. Thinking cannot be turned off on such a model. | Opus |

Each of the three models accepts the form shipped for it (measured on the real gateway, November 2026).

**What to do.** After the failing line, preflight tries the other two forms and prints the remedy:

```text
      trying 'between_tools': ok
      -> set models.haiku.thinking_off: between_tools
```

Set that line in the settings file, restart, and run preflight again. If no form works, preflight prints no
remedy: steps on that model can then only run with a thinking level of low, medium or high, provided the
`adaptive thinking, low effort` line is `ok`.

## Image input is refused

**Symptom.** Preflight prints:

```text
    image input: permanent HTTP 400: ...
      -> image files cannot be sent as images to this model. Set worker.send_images_as: pdf
```

In a job, the calls of a step that reads an image file fail with `Request failed (HTTP ...): ...`.

**What to do.** Set `worker.send_images_as: pdf` and restart. Every image is then wrapped in a one-page PDF
before it is sent. The setting applies to all models. Nothing needs uploading again.

If preflight prints `image input: not checked, because no "thinking off" form was accepted. Fix that first.`,
set a `thinking_off` form the model accepts and run preflight again.

If preflight prints `image input: OK (reply '...', expected 742, ...)`, the model accepted the image but did
not read the number in it. Nothing is refused; look at the reply before relying on image files with that
model.

## Rejections appear

**Symptom.** **Rejections, last 60 s** on **Activity** is above zero; the Run screen shows
`Gateway rejected a call (output) · <model> paused 1 s`; `load` reports `rejections N`.

**What a rejection does.** The gateway answered a call with HTTP 429. The call returns to the queue without
using one of its attempts, and admission for that model pauses for every worker: `ledger.hold_on_429_s` seconds at first, doubling
while rejections continue, up to `ledger.hold_on_429_max_s`. A few rejections are harmless; a steady stream means the ledger's picture of
the quota is wrong. A job fails because of rejections only when one call is rejected
`worker.max_rejections_per_call` times (50): see [A job failed](#a-job-failed).

With the settings in `config.example.yaml`, one 150-page job, and ten 150-page jobs submitted at once, finished
with no rejections, on staging limits and on production limits (measured on the real gateway, November 2026).
The gateway charges a call's actual output when the call completes, against a bucket that refills at OTPM/60
per second, and reserves nothing when a call starts (measured on the real gateway, November 2026). That is
why calls that are accepted now can cause rejections a little later.

| Cause | How to tell | What to do |
|---|---|---|
| Another application is using the same endpoint. The ledger cannot see its use. | Rejections come and go without relation to your own load. | Raise `ledger.safety_margin_fraction`, or agree on times with the other users. |
| A saturating run or a bucket probe finished less than a minute ago, or the application was restarted during heavy use. | Rejections at the start of a run, then none. | Leave at least a minute between saturating runs. |
| The limits in the settings are higher than the endpoint's. | Rejections whenever the load is high. | Correct `itpm`, `otpm` and `qph`, then [re-size the model](settings.md#re-sizing-a-model). |
| The model's budget does not match the endpoint. | The model was added without a probe, or the endpoint's limits changed. | Run `probe bucket` for it. |
| `capacity_mode` is `fixed` and the calls are much shorter than the 9 seconds the fixed cap is tuned for. With much shorter calls the fixed cap admits too much. | Rejections on steps with short calls. | Raise `ledger.safety_margin_fraction`, or try `duration` mode, which adapts to the call length. |
| A step is new, so the ledger still counts its calls at the step's configured expected output. | Rejections in the first calls of a new step that writes more than expected. | Nothing: after three calls the learned figure is used. |

To see which limit is being hit, read `limit_type` in the `calls` table: `output`, `input` or `queries`. The
query is in [Monitoring](monitoring.md#rejections-in-the-last-hour).

> **Not yet confirmed:** `duration` mode has not run on the real gateway. The runs measured there used `fixed`
> mode.

## Jobs stay queued

A job is **Queued** until its first call is admitted. Work through these in order.

| Check | Cause | What to do |
|---|---|---|
| `/api/health` answers 503 with `"workers": 0`. | No worker is running: `worker.enabled` is `false` and no `python -m doc_engine worker` process is up, or the worker cannot reach the database. | Start a worker, or set `worker.enabled: true` and restart. Look for `heartbeat failed` and `admission failed` in the log. |
| The job was submitted with `load --no-worker`. | That option only submits. | Start the application or a worker. |
| Other jobs are ahead of it. | The queue is strict: interactive jobs before bulk jobs, then the job submitted earlier. Nothing behind the call at the head of a model's queue is sent before it. | Wait. A bulk job waits for as long as interactive work keeps arriving. See [Queue and priority](../how-it-works/queue-and-priority.md). |
| The model shows **paused after a rejection** repeatedly. | Rejections keep pausing admission. | See [Rejections appear](#rejections-appear). |
| **Burst budget in use** stays full with nothing in flight. | The ledger believes the bucket is full, for example straight after a saturating run. The level drains at OTPM/60 per second. | Wait about a minute. |
| The log shows `admission failed: ...`. | The database is unreachable or the admission function is missing. | See [The database cannot be reached](#the-database-cannot-be-reached); run `python -m doc_engine db init`. |

To see what is waiting and why, use the queries under
[The tables in Postgres](monitoring.md#the-tables-in-postgres): open jobs, the ledger per model, and what is
waiting per model.

A job that is **Running** or **Queued** but makes no progress while its calls are `waiting` is waiting for a
warm-up call, its own or that of another job with the same prompt. If the warm-up fails, or the job that owns
it is cancelled or fails, the calls are released and run without the cache.

## A job failed

The job's error is shown on the Run screen as `Run failed · ...`, in the **Jobs** table, in the `load`
summary after `ERROR:`, and in the `error` column of the `jobs` table. It has the form
`<step title>: <kind of failure>: <detail>`.

When a job fails, its calls that have not started are cancelled, and calls in flight finish and are
discarded. Nothing resumes a failed job: fix the cause and run it again.

| The error contains | Cause | What to do |
|---|---|---|
| `Request failed (HTTP <status>): ...` | The gateway refused the request for good. It is not retried. A 400 usually means a request form the model does not accept; see the two sections above. Other statuses point at the token, the address or the model name. | Run `python -m doc_engine preflight`: it makes the same kind of call and names the problem. |
| `Request failed: request is N MB; the limit is 16 MB. Use a smaller window.` | The request was larger than `gateway.max_request_mb` and was not sent. | Use a smaller window on the step, or a smaller whole-file reference. |
| `Request failed: worker error: ...` | The worker could not build or record the call. The log has a traceback under `task N failed inside the worker`. One cause is a file that was removed from the database while the job needed it. | Read the traceback. |
| `Gateway error (HTTP <status>): ...` | The gateway answered 408, 409, 500, 502, 503, 504 or 529, `worker.max_transient_attempts` times in a row for the same call. | Try again later. Raise `max_transient_attempts` if the endpoint is often unsteady. |
| `Gateway error: APITimeoutError: ...` | The call took longer than `gateway.request_timeout_s`, on every attempt. One call that hangs does not fail a job: it is ended by the timeout and tried again. This was seen once, on Haiku, during a run of ten jobs, and the call was recovered by the 600 second timeout and a retry (measured on the real gateway, November 2026). | Reduce what the step is asked to write, or its window. |
| `Gateway error: APIConnectionError: ...` | The gateway could not be reached, on every attempt. | Check `gateway.base_url` and the network. |
| `Gateway error: the streamed reply ended before it was complete`, or `... before any message was received` | A streamed reply stopped part-way, or brought nothing at all, on every attempt. An error the gateway reports inside a streamed reply, or a connection lost while one is read, is retried the same way. | Try again later. |
| `Gateway error: could not get a gateway token: RuntimeError: environment variable DATABRICKS_TOKEN is not set (gateway token)` | See [below](#the-token-variable-is-not-set). | Export the token and restart. |
| `Invalid reply: the reply did not match the output schema: ...` | A step with a schema output got a reply that was not valid for the schema, on every attempt. | Simplify the schema or make the prompt more explicit. |
| `Invalid reply: the reply was cut off at this step's max output tokens (N), so it is not complete. Raise Max output tokens for the step, or use a smaller window.` | A step with a schema output got a reply that reached the step's maximum output, so it could not be read. It is not retried: the same call would be cut off again. | Raise the step's maximum output, or use a smaller window. |
| `The gateway rejected this call N times (output limit). The call may be larger than the model allows per minute (it sends about N input tokens), or other work is using the model's quota.` | One call was rejected `worker.max_rejections_per_call` times (50). | See [Rejections appear](#rejections-appear). If the call itself is too large for the model's limits, use a smaller window. |
| `<step>: one call would send about N input tokens, and <model> accepts N per minute. Use a smaller window, attach less as a reference, or summarize the input in an earlier step.` | A call planned for a later step would send more input than the model's `itpm`, so it could never be admitted. The job fails when that step is planned. For a first step the same message refuses the run before a job is created. | Do what the message says. |
| `Empty reply: the model used all of this step's max output tokens (N) before it wrote an answer, on thinking. ...` | Thinking counts toward the step's maximum output, and it used all of it. Not retried: the same call would end the same way. The builder warns about a step with thinking on and a maximum output under 2,000. | Raise the step's maximum output, or lower its thinking level. |
| `Empty reply: the reply held no text (stop_reason ..., blocks [...])` | The model returned no text for another reason. Not retried. | Read the reason the model stopped. |
| `this call was lost N times (returned to the queue N-1 times) because the worker sending it stopped each time. It was not sent again.` | The same call lost its worker, or outlived its lease, more than `ledger.max_recoveries_per_call` times (3). The error has the form `<step title>: this call was lost ...`. | Look in the log for why workers stop while they send this call. Then run the job again. |
| `The model declined this request` | The model stopped with a refusal. Not retried. | Review the step's prompt and the file. The `error` column of the job's row in `calls` holds the category and explanation, when the gateway gave them. |
| `cancelled by the user` | Someone chose **Cancel**, called the cancel address, or stopped a `load` run with Ctrl+C. The job's state is **Cancelled**, not **Failed**. | Nothing. |

A failed warm-up call does not fail a job. The Run screen shows
`warm-up failed, continuing without the cache`, and the step runs without the prompt cache.

A reply cut off at the maximum output does not fail a job either, unless the step has a schema output. It is
marked as truncated: the Run screen shows `cut off at max output`, and the `calls` table has `truncated` set.

For the full detail of a failure, query the job's calls that did not succeed:
[Monitoring](monitoring.md#the-calls-of-a-job-that-did-not-succeed).
[Failures and recovery](../how-it-works/failures-and-recovery.md) explains the rules behind this table.

### The token variable is not set

The application starts without a token. A call that cannot get a token counts as a gateway error and is tried
again. When its attempts run out, the job fails:

```text
Gateway error: could not get a gateway token: RuntimeError: environment variable DATABRICKS_TOKEN is not set (gateway token)
```

Export the variable named by
`gateway.token_env_var` in the shell or the deployment that starts the application, and restart. The token is
read for every call, so the variable must be present in the application's own environment.

## A run is refused before it starts

These are answers to a submission, not failures of a job. No job is created.

| Message | Cause |
|---|---|
| `submit between 1 and 50 jobs at a time` | More than 50 jobs, or none, in one submission from the screens. The `load` command refuses the same way for `--jobs` plus `--bulk`. |
| `<N> jobs at once can saturate the endpoint and slow other applications in the workspace. Confirm to start.` | `server.saturating_jobs` jobs or more. The screens ask **Start a saturating run?**; confirm to go on. A single **Test run** is never asked. |
| `choose a flow`, `choose a file for <source>`, `the file chosen for <source> was not found` | Something needed was not chosen, or the file has been removed. |
| `this flow cannot run yet: ...` | The flow has problems; each is listed. One of them is a step that `uses a model that is not configured`, after a model was renamed or removed in the settings. Another is a step that `has Max output tokens above 128,000, the most a step can ask for`. |
| `The flow has N blocks and M connections. The most a flow can have is 500 blocks and 2000 connections.` | The flow is larger than the limit. It cannot be saved, estimated or run. |
| `<step>: one call would send about N input tokens, and <model> accepts N per minute. ...` | A call of a first step would send more input than the model's `itpm`. |
| `<file> has N pages and is attached whole to every call of <step>; the limit is 100 pages. Summarize it in a step first and use that step as the reference.` | A [reference](../glossary.md#reference) to a whole file longer than `worker.max_reference_pages`. |
| `<N> pages of <file> are selected, and they are attached to every call of <step>; the limit is 100 pages. ...` | The same limit, for a source that [selects pages](../guide/page-selection.md): more than `worker.max_reference_pages` pages are selected. Select fewer pages. |
| `Pages for "<source>": ...`, `Page N was asked for, and <file> has M pages.`, `Pages N-M were asked for, and <file> has K pages.`, `The pages asked for (...) select no page: ...` | The pages of a source cannot be used on this file: they cannot be read, they name a single page the file does not have, they name a range that lies wholly past the end of the file, or they leave no page. Correct the pages. See [Page selection](../guide/page-selection.md#what-is-refused). |
| `The file input "<source>" does not take pages from a run: ...` | Pages were sent for a source that is set to **Every page** or **Fixed pages**. Send none, or set the source to **Run chooses** in the builder. |
| `Input "<name>" ...` | A [value input](../guide/value-inputs.md) is missing, of the wrong type, not on its list of choices, or `longer than 20,000 characters` (`worker.max_value_chars`). |

## An upload is refused

The message names the file. The kind of a file is decided from its content first and its name second.

| Message | Cause | What to do |
|---|---|---|
| `the upload was empty`, `<name> is empty` | The file has no content. | Check the file. |
| `<name> is larger than 200 MB` | Over the upload limit. The upload stops being read at that size. | Split the file. |
| `<name> is an office file, which is not supported. Save it as a PDF and upload that.` | A Word, Excel, PowerPoint or similar file. | Save it as a PDF. |
| `<name> is a zip archive, which is not supported. Upload the files inside it one at a time.` | A zip archive that is not an office file. | Unpack it and upload the files. |
| `<name> could not be read as a PDF` | The name ends in `.pdf` but the content is not a PDF, or the PDF is damaged. | Open and re-save the file. |
| `<name> has no pages` | A PDF with no pages. | Check the file. |
| `<name> could not be read as an image` | The name has an image ending but the content is not a readable image. | Re-export the image. |
| `<name> is an empty image` | The image has no width or height. | Check the file. |
| `<name> is W by H pixels, which is too large. The limit is 60 million pixels.` | The image is larger than 60 million pixels. | Scale the image down and upload it again. |
| `<name> is not a file type this can read. Send a PDF, an image (PNG, JPEG, GIF, WebP, BMP, TIFF) or a text file.` | Binary content of an unknown kind. | Convert it. |
| `<name> is larger than 5 MB of text. Split it, or send it as a PDF.` | A text file over the text limit. | Split it or convert it. |
| `<name> holds no text` | A text file with only blank lines. | Check the file. |

Uploading the same content under the same name again is not an error: the file already stored is used, and
the screen says `<name> is already here`.

See [File types](../guide/file-types.md) for what is accepted, and [Limits](limits.md#hard-limits) for the
numbers.

## A file cannot be removed

| Message | Cause |
|---|---|
| `sample files cannot be removed` | The file is one of the installed samples. |
| `<name> is in use by N runs that have not finished. Remove it when they are done.` | A queued or running job uses the file. |

## A hosted app on Databricks Apps

| Symptom | Cause | What to do |
|---|---|---|
| The app does not start, and its log shows `could not get the Postgres credentials` or `postgres connect failed`. | Lakebase is not attached to the app as a resource, the app's token is not accepted as the password, or the database is waking up. | See [The database cannot be reached](#the-database-cannot-be-reached) and [Signing in to Lakebase](databricks.md#signing-in-to-lakebase). The [check application](databricks.md#the-check-application) shows which password works. |
| The app does not start, and the log shows a database error about permission while the schema is applied. | The app's database role may not create tables in the default schema. | Keep `DOC_ENGINE_PG_SCHEMA` in `app.yaml`. |
| Every call fails with `Request failed (HTTP 401): ...` or `(HTTP 403): ...`. | The gateway does not accept the app's identity for the model. | Give the app's service principal access to each model, or use a token in an app secret. Check `DOC_ENGINE_GATEWAY_URL` too. See [Signing in to the gateway](databricks.md#signing-in-to-the-gateway). |
| A sample flow that came with a newer version of the code is not on the **Flows** screen. | Samples install by themselves only on a database that has never held anything. | See [Installing new samples on a hosted database](databricks.md#installing-new-samples-on-a-hosted-database). |
| The app is slower than expected. | The database is far away or slow, or the process is short of processor time. | Read [`/api/diag`](monitoring.md#apidiag) and compare it with [what the hosted application measured](databricks.md#what-the-hosted-application-measured). |

## The frontend has not been built

**Symptom.** Opening the application in a browser shows:

```json
{"error": "the frontend has not been built. See README: Frontend."}
```

**Cause.** `doc_engine/static/index.html` is missing. The built frontend is committed, so this happens only
when the directory was removed or the checkout is incomplete. The API still works.

**What to do.** Restore `doc_engine/static/` from the repository, or build it. Building needs Node.js:

```bash
cd frontend && npm install
npm run build      # writes ../doc_engine/static
```

## See also

- [Monitoring](monitoring.md): where the symptoms on this page are seen, and the queries to look closer.
- [Commands](commands.md#preflight): every line preflight prints.
- [Settings reference](settings.md): the settings named in the remedies.
- [Failures and recovery](../how-it-works/failures-and-recovery.md): why some failures are retried and others are not.
- [Limits and what is not confirmed](limits.md): the limits behind the refusals.
