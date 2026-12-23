[Documentation](../README.md) › [API](README.md) › Reference

# API reference

Every request and reply of the public endpoint, with its fields and error codes. Read
[Running a flow from code](README.md) first for the overall shape.

**On this page**

- [Conventions](#conventions)
- [GET /api/v1/flows](#get-apiv1flows)
- [GET /api/v1/flows/{flow}](#get-apiv1flowsflow)
- [POST /api/v1/flows/{flow}/jobs](#post-apiv1flowsflowjobs)
- [GET /api/v1/jobs/{job_id}](#get-apiv1jobsjob_id)
- [GET /api/v1/jobs/{job_id}/results](#get-apiv1jobsjob_idresults)
- [POST /api/v1/jobs/{job_id}/cancel](#post-apiv1jobsjob_idcancel)
- [POST /api/v1/files](#post-apiv1files)
- [GET /api/v1/files/{file_id}/pages/{n}](#get-apiv1filesfile_idpagesn)
- [Errors](#errors)
- [The internal API](#the-internal-api)

## Conventions

- All addresses begin with `/api/v1`. Replies are JSON in UTF-8, except a page of a file, which is returned in
  its own form.
- A refusal has one shape everywhere under `/api/v1`: `{ "error": "...", "code": "..." }`. See
  [Errors](#errors).
- Times are ISO 8601 with a time zone offset, for example `2026-11-18T12:13:26.108966-06:00`.
- `{flow}` is a flow's **name** or its **flow id**. In a name, case, spacing and punctuation do not matter, so
  a name can be written with hyphens in place of spaces. Letters and digits of every script count, so names in
  non-Latin scripts work and accented letters matter: `cafe` and `café` are different names. Names with other
  characters must be URL-encoded.
- Names of file inputs follow the same rule. Names of value inputs ignore case and extra spaces.
- Only **published** flows exist here. See [Publishing a flow](../guide/publishing.md).

## GET /api/v1/flows

Lists every published flow.

**Reply `200`**

```json
{ "flows": [ { "name": "...", "flow_id": "...", "version": 2, "...": "..." } ] }
```

Each entry is a flow description, as below. The list is in alphabetical order of name.

## GET /api/v1/flows/{flow}

Describes one published flow: what to send and what comes back.

**Reply `200`**

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The flow's name |
| `flow_id` | string | The flow's id. It does not change when the flow is renamed. |
| `version` | number | The published version. This is the version a job will run. |
| `description` | string | The flow's description as stored with the published version, or `""` |
| `files` | array | One entry per source of the flow. Each needs a file on every run. See the next table. |
| `values` | array | The flow's value inputs. See the next table. |
| `outputs` | array | One entry per Output block, in the order the results return them. See the table below. |
| `results_example` | object | A results reply of the shape [`GET /api/v1/jobs/{job_id}/results`](#get-apiv1jobsjob_idresults) gives for this flow, with placeholder values (`"…"`, `0`, `true`). It shows what comes back before anything is run. The list of every flow (`GET /api/v1/flows`) does not carry it. |
| `submit_url` | string | The address that starts a job on this flow, by flow id |

Each entry of `outputs`:

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The Output block's name. The results use the same name. |
| `format` | string | `text` or `table`: how the Results screen shows the output. It does not change what a caller receives. |
| `step` | string | The step that writes this output |
| `result` | string | `fields` when that step has a schema: every item of the output then has `data` with the fields below, and the output has a `table`. `text` otherwise: the items hold text only and there is no table. |
| `fields` | array | Present when `result` is `fields`. One entry per field of the step's schema: `name`, `type` (`string`, `number`, `boolean`, `enum`, `list` or `table`), `description`, `choices` for an `enum`, and `columns` for a `table`. |
| `columns` | array | Present when `result` is `fields`. The columns of the output's `table`, in order: `page` first, then the columns of the table fields, then the other fields. A model's reply can hold a key the schema does not name. Such a key becomes a column after these, so treat this list as what you can count on. |

```json
{ "name": "Page categories", "format": "table", "step": "Classify page", "result": "fields",
  "fields": [
    { "name": "category", "type": "enum", "choices": ["medical", "claim_appeal", "claim_denial", "other"], "description": "What this page is" },
    { "name": "reason", "type": "string", "description": "One short sentence naming what the page is" } ],
  "columns": ["page", "category", "reason"] }
```

Each entry of `files`:

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The file input's name |
| `page_selection` | string | What the input does with pages. `all`: every page is sent. `fixed`: the flow sends the pages in `selected_pages`, and a caller cannot change them. `caller`: a caller may send `pages` with a job. See [Page selection](../guide/page-selection.md). |
| `selected_pages` | string | The flow's own pages, such as `1-5, 9`. For `caller`, the pages sent when the caller sends none. `""` means every page. |

```json
"files": [ { "name": "Record", "page_selection": "caller", "selected_pages": "1-5" } ]
```

Each entry of `values`:

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The input's name |
| `type` | string | `text`, `number`, `choice`, `yesno` or `json` |
| `required` | boolean | `true` when the input has no default and must be sent |
| `default` | any | The value used when the input is not sent, or `null` |
| `choices` | array of strings | Present for `choice`: the allowed values |
| `description` | string | The description written in the builder, or `""` |

**Errors:** `404 flow_not_found`, `404 flow_not_published`, `409 flow_name_ambiguous`.

## POST /api/v1/flows/{flow}/jobs

Starts one job on the published version of a flow. The body is either a form with the files in it, or JSON
naming files that are already stored.

### As a form (`multipart/form-data`)

| Field | Content |
|---|---|
| *the name of a file input* | The file. One field per source of the flow. A file id as plain text is accepted in place of a file. |
| `file` | The file, for a flow with exactly one source. A shorthand, so the caller need not know the input's name. |
| `values` | Optional. A JSON object of value input name to value: `{"Price tolerance": 10}` |
| *the name of a value input* | Optional. One value as plain text, for example `Price tolerance=10`. An alternative to `values`. |
| `pages` | Optional. The pages to send, for a file input whose `page_selection` is `caller`. A JSON object of file input name to pages, `{"Record": "1-5, 9"}`, or the pages alone, `1-5, 9`, for a flow with exactly one source. See [Pages](#pages). When the flow has a value input named `pages`, this field is read as that value. |
| `priority` | Optional. `interactive` (the default) or `bulk` |
| `label` | Optional. A short text shown beside the job on the Activity screen. The default is `API`. A label longer than 200 characters is cut. |

A form request must carry a `Content-Length` header; without one the reply is `411 length_required`. A form
whose declared length is more than 200 MB for each file input of the flow, plus 4 MB, is refused with
`413 file_too_large` before any of it is read.

### As JSON (`application/json`)

```json
{
  "files": { "Purchase order": "doc_c406131a29", "Delivery note": "doc_6d1bb50555", "Invoice": "doc_04decf63b9" },
  "values": { "Price tolerance": 10, "Accept delivery charges": true },
  "pages": { "Invoice": "1-3" },
  "priority": "bulk",
  "label": "March invoices"
}
```

| Field | Type | Meaning |
|---|---|---|
| `files` | object | File input name to file id. For a flow with one source, the key `file` is accepted. |
| `values` | object | Optional. Value input name to value. |
| `pages` | object or string | Optional. File input name to pages, for the file inputs whose `page_selection` is `caller`. For a flow with one source, the pages alone are accepted: `"pages": "1-5, 9"`. See [Pages](#pages). |
| `priority` | string | Optional. `interactive` or `bulk`. |
| `label` | string | Optional. As in a form. |

Any body that is not `multipart/form-data` is read as JSON. A JSON body may be at most 2 MB. A larger one
answers `413 request_too_large`.

### How values are read

| Type | Accepted |
|---|---|
| `text` | Any text |
| `number` | A JSON number, or text such as `10`, `0.5` or `1,250`. A comma is accepted only as a thousands separator (`1,250`, `1,250.5`): `1,5` is refused with a message asking for a decimal point. A number too large to represent is refused. |
| `yesno` | `true` or `false`, or the text `yes`, `no`, `true`, `false`, `y`, `n`, `1`, `0` |
| `choice` | One of the input's choices. Case and spacing do not matter. |
| `json` | Any JSON value. In a form, JSON written as text. In a JSON body, a value sent as a string is read as JSON text and decoded once: `"[1, 2]"` becomes the list, and the text hello is sent as `"\"hello\""`. |

An input that is not sent, or is sent empty, takes its default. An input with no default must be sent. Text
and JSON values are limited to 20,000 characters (`worker.max_value_chars`); longer content belongs in a file.

### Pages

A file input whose `page_selection` is `caller` takes the pages to send with each job. Pages are written as
pages and ranges with commas between them: `1-3`, `1,5,7`, `1-5, 9, 56-60`, and `10-` for page 10 to the end
of the file. Page numbers start at 1. The pages are sent in the file's own order, once each, and keep their own
page numbers in the results. [Page selection](../guide/page-selection.md) has the full rules.

- A file input that is not named in `pages`, or is named with empty pages, uses the flow's own pages
  (`selected_pages` in the flow's description). When the flow has none, every page is sent.
- Pages for a file input whose `page_selection` is `all` or `fixed` are refused.
- Pages that cannot be read are refused: a range written backwards such as `60-56`, page 0, a negative number,
  or anything that is not a page or a range.
- A single page the file does not have is refused. So is a range with both ends that lies wholly past the end
  of the file, such as `45-50` for a file of 40 pages, and a selection that leaves no page of the file.
- A range that starts inside the file and runs past its end is trimmed to the file. The job is accepted, and the reply and the
  job's status carry a note that says so.
- Pages are selected from PDF files only. For an image or a text file the pages are not applied, all of the
  file is sent, and a note says so.

Every one of these refusals answers `400 invalid_pages`, with the reason in `error`.

> **Not yet confirmed:** page selection has been tested against the fake gateway only.

### What is checked

Everything is checked before the job is created. The request is refused, and nothing is kept, when:

- a file input has no file;
- a field is not a file input, a value input, `values`, `pages`, `priority` or `label`;
- pages are sent that cannot be used: see [Pages](#pages);
- a value is missing, has the wrong type, or is not one of the choices;
- a file id does not exist;
- a file is empty, larger than 200 MB, or not a PDF, an image or a text file;
- `priority` is neither `interactive` nor `bulk`.

When several things are wrong with the values, the message lists all of them. Files that the refused request brought are not kept. A file that was already stored stays.

**Reply `202`**

| Field | Type | Meaning |
|---|---|---|
| `job_id` | string | The job's id |
| `status` | string | Always `queued` |
| `flow` | string | The flow's name |
| `flow_version` | number | The version the job runs |
| `notes` | array of strings | Present only when the job has something to say about its pages: a range that was trimmed to the file's length, or pages that were not applied because the file is not a PDF |
| `status_url` | string | Where to poll |
| `results_url` | string | Where the results will be |

**Errors:** `400 invalid_request`, `400 invalid_values`, `400 invalid_pages`, `400 invalid_file`, `400 file_not_found`,
`411 length_required`, `413 file_too_large`, `413 request_too_large`, `404 flow_not_found`, `503 flow_not_runnable`,
`404 flow_not_published`, `409 flow_name_ambiguous`.

## GET /api/v1/jobs/{job_id}

Reports where a job stands. This is the address to poll.

**Reply `200`**

| Field | Type | Meaning |
|---|---|---|
| `job_id` | string | The job's id |
| `status` | string | `queued`, `running`, `done`, `failed` or `cancelled` |
| `flow` | string | The flow's name when the job was started |
| `flow_version` | number | The version the job ran |
| `priority` | string | `interactive` or `bulk` |
| `label` | string | The label sent with the job |
| `submitted_at` | time | When the job was accepted |
| `started_at` | time or null | When its first call was sent |
| `finished_at` | time or null | When it reached `done`, `failed` or `cancelled` |
| `progress` | object | How far the job is. See the next table. |
| `error` | string or null | Why the job failed or was cancelled |
| `files` | array | The files the job ran on. See the next table. |
| `notes` | array of strings | Every note of the files, in one list. Empty when there is none. |
| `values` | object | The values the job ran with, defaults included |
| `status_url`, `results_url` | string | The job's two addresses |

Each entry of `files`:

| Field | Type | Meaning |
|---|---|---|
| `input` | string | The file input's name |
| `file_id` | string | The file's id |
| `name` | string | The file's name |
| `kind` | string | `pdf`, `image` or `text` |
| `pages` | number | How many pages the file has |
| `pages_sent` | number | How many of them the job sends. Equal to `pages` when every page is sent. |
| `selected_pages` | string or null | The pages the job sends, as ranges in the file's order, such as `1-5, 9`. `null` when every page is sent. |
| `notes` | array of strings | What the job says about this file's pages: a range trimmed to the file's length, or pages not applied because the file is not a PDF. Empty when there is nothing to say. |

```json
"files": [
  { "input": "Record", "file_id": "doc_c406131a29", "name": "record.pdf", "kind": "pdf", "pages": 58,
    "pages_sent": 9, "selected_pages": "1-5, 9, 56-58",
    "notes": ["Pages 56-60 were trimmed to 56-58: record.pdf has 58 pages."] }
]
```

> **Not yet confirmed:** [page selection](../guide/page-selection.md), and so `pages_sent`, `selected_pages` and
> `notes`, have been tested against the fake gateway only.

The fields of `progress`:

| Field | Type | Meaning |
|---|---|---|
| `calls_done` | number | Model calls finished, over all steps |
| `calls_planned` | number | Model calls planned so far, over all steps |
| `steps_done` | number | Steps of the flow whose status is `done` or `skipped` |
| `steps_total` | number | Steps the job has |
| `steps` | array | One entry per step, in the order the steps run. See below. |
| `switches` | array | One entry per [switch](../guide/switches.md) of the flow, in the order they are reached. Empty when the flow has none. See below. |

Each entry of `progress.steps`:

| Field | Type | Meaning |
|---|---|---|
| `step` | string | The step's title |
| `instruction` | string | `map`, `reduce` or `filter`: how the step's input arrives |
| `status` | string | `waiting`, `running`, `done`, `skipped`, `failed` or `cancelled` |
| `calls_done` | number | Calls of this step that have finished |
| `calls_planned` | number | Calls of this step planned so far |
| `reason` | string or null | For a `skipped` step: why it did not run, in words. For a `failed` step behind a switch that could not decide: the step that failed, and its error. Otherwise `null`. |

A step is `skipped` when it is behind a path that a switch did not take or sent no pages down, when the Filter into it kept none of the
results, or when the step it works through did not run. It made no calls. A job with skipped steps still ends
as `done`.

For a Filter that kept nothing, the `reason` gives the rule and the count:
`No results matched category is medical (0 of 16), so Summarize page did not run`. A step that works through
that step has a `reason` such as
`Summarize page did not run, because no results matched category is medical (0 of 16)`.

A job that failed before a switch could decide ends as `failed`. That switch and the steps behind its paths
are `failed` too, not `skipped`, and each has a `reason` that names the step that failed, such as
`Did not run, because Classify page failed: Invalid reply: the reply did not match the output schema`.

Each entry of `progress.switches`:

| Field | Type | Meaning |
|---|---|---|
| `switch` | string | The switch's title |
| `status` | string | `waiting` until the step before the switch has finished; `done` when the switch has decided; `skipped` when it took no path, because the step before it produced no result or did not run; `failed` when the job failed before the switch could decide; `cancelled` when the job was cancelled first |
| `mode` | string or null | `document` for a switch that decides for the whole document, `item` for one that sorts each page. `null` until it has decided. |
| `exit` | string or null | The id of the path the switch took; `else` for **Everything else**. `null` for a switch that sorts each page, and when it has not decided or took no path. |
| `path` | string or null | The name of that path, or `null`. |
| `reason` | string or null | For a switch that decides for the whole document: why it took that path, in words, with the rule and how many results met it. For a `skipped` switch, why its rules could not be tested. For a `failed` switch, the step that failed and its error. `null` for a switch that sorts each page. |
| `paths` | array | Every path in order, with **Everything else** last. Each entry has `id`, `name`, `items` (how many items went down the path) and `pages` (their page numbers, in order). Empty until the switch has decided. For a job from before the Switch block, `items` and `pages` are `null`. |

A switch that decided for the whole document:

```json
"switches": [
  { "switch": "Appeal or denial?", "status": "done", "mode": "document", "exit": "stop",
    "path": "Appeal or denial found",
    "reason": "Classify page: category is one of claim_appeal, claim_denial was so for 2 of 2 results, and the rule needs at least one",
    "paths": [ { "id": "stop", "name": "Appeal or denial found", "items": 2, "pages": [1, 2] },
               { "id": "else", "name": "Everything else", "items": 0, "pages": [] } ] }
]
```

A switch that sorted each page:

```json
"switches": [
  { "switch": "Sort pages", "status": "done", "mode": "item", "exit": null, "path": null, "reason": null,
    "paths": [ { "id": "appeals", "name": "Appeals", "items": 0, "pages": [] },
               { "id": "medical", "name": "Medical", "items": 12, "pages": [2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15] },
               { "id": "else", "name": "Everything else", "items": 2, "pages": [7, 8] } ] }
]
```

> **Note:** an earlier version named this list `gates`. Each entry then had the key `gate`, and `exit` was `if`
> or `otherwise`. The list is now `switches`, the key is `switch`, and `exit` holds the id of a path, or `else`.
> A job that ran with the earlier gate block is given in the new form: its exit `otherwise` reads `else`, and
> its one path has the id `if` and the name **If**.

> **Not yet confirmed:** switches, and so the `skipped` status and `progress.switches`, have been tested against
> the fake gateway only.

```json
"progress": {
  "calls_done": 3, "calls_planned": 5, "steps_done": 2, "steps_total": 4,
  "steps": [
    { "step": "Read the order", "instruction": "reduce", "status": "done", "calls_done": 1, "calls_planned": 1 },
    { "step": "Read the delivery", "instruction": "reduce", "status": "done", "calls_done": 1, "calls_planned": 1 },
    { "step": "Check the invoice", "instruction": "map", "status": "running", "calls_done": 1, "calls_planned": 3 },
    { "step": "Verdict", "instruction": "reduce", "status": "waiting", "calls_done": 0, "calls_planned": 0 }
  ]
}
```

`calls_planned` grows while a job runs. The calls of a step are planned when the steps before it have finished,
because a filter decides how many items the next step receives. Treat the call counts as a sign of life, not as a
percentage. The number of steps is fixed from the start, so `steps_done` of `steps_total` is the figure to show
as progress. When a job fails or is cancelled, its steps that were not yet `done` take the status `failed` or
`cancelled`. When a job fails before a [switch](../guide/switches.md) has decided, the switch and the steps behind
its paths are `failed` like the rest, and each also has a `reason` that names the step that failed, such
as `Did not run, because Decide failed: Gateway error (HTTP 503)`. See
[Jobs and tasks](../how-it-works/jobs-and-tasks.md).

| Status | Meaning | Final |
|---|---|---|
| `queued` | Accepted. No call has been sent yet. | no |
| `running` | At least one call has been sent | no |
| `done` | Every step finished. Results are available. | yes |
| `failed` | A step could not be completed. `error` says why. | yes |
| `cancelled` | Stopped by a cancel request or from the Run screen | yes |

**Errors:** `404 job_not_found`.

## GET /api/v1/jobs/{job_id}/results

Returns the outputs of a job whose status is `done`.

**Reply `200`**

| Field | Type | Meaning |
|---|---|---|
| `job_id`, `status`, `flow`, `flow_version`, `finished_at`, `files`, `values` | | As in the status reply |
| `outputs` | array | One entry per Output block of the flow, in the order they are drawn from top to bottom. Every output of the flow is always here, also one that was not written. |
| `switches` | array | As `progress.switches` in the status reply: what each switch decided, and why |

Each entry of `outputs`:

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The Output block's name |
| `format` | string | `text` or `table` |
| `text` | string | The text of every item, joined by blank lines. For most flows this is the answer. |
| `items` | array | The individual results that reached the output. See below. |
| `table` | object | Present when the feeding step has a schema and the output has rows: `{ "columns": [...], "rows": [ {...} ] }`. A skipped output has no `table`. |
| `skipped` | boolean | `true` when the output was not written because the step that feeds it did not run. Its `text` is empty and it has no items. |
| `reason` | string | Present when `skipped` is `true`: why, in words, naming the switch and the path it took or the path no pages went to, or the Filter's rule and how many results it looked at |

A flow with a [switch](../guide/switches.md) does not always run every path. An output behind a path that did not
run is returned with `"skipped": true`:

```json
{ "name": "Routine summary", "format": "text", "text": "", "items": [], "skipped": true,
  "reason": "Routine summary did not run, because Any page urgent? took the path Urgent (Check each page: urgency is URGENT was so for 2 of 30 results, and the rule needs at least one)" }
```

An output behind a [Filter](../guide/instructions.md#when-a-filter-keeps-nothing) that kept nothing is returned
the same way. The job is `done`, and the output says why it holds nothing:

```json
{ "name": "Summary with citations", "format": "text", "text": "", "items": [], "skipped": true,
  "reason": "Final summary did not run, because no results matched category is medical (0 of 16)" }
```

Each entry of `items`:

| Field | Type | Meaning |
|---|---|---|
| `pages` | array of numbers | The pages of the file this result covers. Each can be fetched with [`GET /api/v1/files/{file_id}/pages/{n}`](#get-apiv1filesfile_idpagesn). |
| `input` | string | Present when the flow has several sources: the file input those pages belong to |
| `text` | string | The model's reply |
| `data` | object or null | The reply as structured data, when the step has a schema |
| `truncated` | boolean | `true` when the reply stopped at the step's maximum output |

An output fed by a Reduce step has one item. An output fed by a Map or Filter step has one item per call.

Page references inside `text` look like `[p. 12]` and `[pp. 12-14]`, and carry the input name when the flow
has several sources: `[Invoice p. 2]`. In a `table`, the first column is `page`.

**Errors:** `404 job_not_found`, `409 job_not_finished`, `409 job_failed`, `409 job_cancelled`. The `409`
replies carry `job_status`.

## POST /api/v1/jobs/{job_id}/cancel

Stops a job. Calls that are already with the model finish and are discarded; nothing further is sent.
Cancelling a job that has already ended changes nothing.

**Reply `200`:** the job's status, as from `GET /api/v1/jobs/{job_id}`. For a job that was cancelled this way,
`status` is `cancelled` and `error` is `cancelled by the user`.

**Errors:** `404 job_not_found`.

## POST /api/v1/files

Stores a file and returns its id, for use in later jobs.

Send the file either as the whole request body, with its name in the address:

```bash
curl -X POST 'http://localhost:8000/api/v1/files?name=price-list.pdf' \
  -H 'Content-Type: application/pdf' --data-binary @price-list.pdf
```

or as a form with one part named `file`:

```bash
curl -X POST 'http://localhost:8000/api/v1/files' -F 'file=@price-list.pdf'
```

**Reply `201`**

| Field | Type | Meaning |
|---|---|---|
| `file_id` | string | The file's id |
| `name` | string | The name it was sent with |
| `kind` | string | `pdf`, `image` or `text`, decided from the content |
| `pages` | number | Its pages. An image is one page. |

Sending the same content under the same name again returns the id already held; the file is stored once.

Files sent through the endpoint are listed on the [Files screen](../guide/files-screen.md) with an **API**
tag, and can be removed there. They do not appear in the builder's file pickers, unless someone later uploads
the same file under the same name from a screen.

A form upload must carry a `Content-Length` header, and its declared length may be at most 200 MB plus 4 MB.
A file sent as the request body needs a name: without `?name=` the reply is `400 invalid_request`.

**Errors:** `400 invalid_request` (no name, or a form with no part named `file`), `400 invalid_file`,
`411 length_required` (a form with no `Content-Length` header), `413 file_too_large`.

## GET /api/v1/files/{file_id}/pages/{n}

Returns one page of a stored file, as a person sees it. It lets a caller show the page behind a page reference
in a result: the `file_id` of each file is in the job's status and results, under `files`.

`{n}` is the page number, counted from 1.

```bash
curl 'http://localhost:8000/api/v1/files/doc_04decf63b9/pages/2' -o invoice-page-2.pdf
```

**Reply `200`:** the page itself, not JSON. The `Content-Type` header says which form it has.

| Kind of file | What is returned | `Content-Type` |
|---|---|---|
| `pdf` | A PDF holding that one page | `application/pdf` |
| `image` | The image as the engine stores it, scaled if it was large. An image has page 1 only. | `image/png` or `image/jpeg` |
| `text` | The text of that page | `text/plain; charset=utf-8` |

The reply carries `Cache-Control: no-store`, so that a browser keeps no copy of the page, and
`X-Content-Type-Options: nosniff`.

**Errors:** `404 page_not_found` (the file has no such page, or no file has that id),
`400 invalid_request` (`{n}` is not a whole number).

## Errors

Every error reply has the same shape:

```json
{ "error": "Input \"Price tolerance\" must be a number.", "code": "invalid_values" }
```

`error` is a sentence for a person. `code` is stable and is what a program should test. Some refusals carry
one more field, named in the table.

| Status | Code | Meaning | What to do |
|---|---|---|---|
| 400 | `invalid_request` | A field is missing, unknown or malformed; a form cannot be read; or a part of the address has the wrong type, such as a page number that is not a number | Read the message; compare with the flow's description |
| 400 | `invalid_values` | A value is missing, of the wrong type, or not declared by the flow | Fix the values named in the message |
| 400 | `invalid_pages` | The pages sent with a job cannot be used: they cannot be read, they name a page or a range of pages the file does not have, they leave no page, or the file input does not take pages from a caller | Read the message; see [Pages](#pages) |
| 400 | `invalid_file` | A file is empty or of a type that cannot be read | Send a PDF, an image or a text file |
| 400 | `file_not_found` | No file has the id that was sent | Store the file again, or send it with the job |
| 400 | `invalid_request` | The request holds a NUL character (`\u0000`), in a value, a label or a name | Remove the character and send the request again |
| 403 | `forbidden` | The application runs for one machine only and the request named another host, or a browser sent the request to the screens' own routes from another site | Call the application by the address it is served at. This is not about a job or a flow |
| 404 | `flow_not_found` | No published flow has that name or id | Check the name with `GET /api/v1/flows` |
| 404 | `flow_not_published` | The flow exists but is not published | Publish it in the builder |
| 404 | `job_not_found` | No job has that id | Check the id |
| 404 | `page_not_found` | The file has no page with that number, or no file has that id | Check `pages` and `file_id` in the job's `files` |
| 404 | `not_found` | There is no such address under `/api/v1` | Check the address and the method |
| 405 | `method_not_allowed` | The request used a method the endpoint does not take, for example `GET` on a flow's `/jobs` address | Use `GET` or `POST` as this page shows |
| 409 | `flow_name_ambiguous` | Several published flows match the name. The reply lists `flow_ids`. | Use a flow id |
| 409 | `job_not_finished` | Results were asked for too early. The reply carries `job_status`. | Keep polling the status |
| 409 | `job_failed` | Results were asked for, but the job failed. `error` holds the reason. The reply carries `job_status`. | Read the reason; see [Troubleshooting](../operations/troubleshooting.md) |
| 409 | `job_cancelled` | Results were asked for, but the job was cancelled. The reply carries `job_status`. | Start a new job |
| 411 | `length_required` | A form upload came without a `Content-Length` header, or a request that is not a file upload was sent in pieces (with a `Transfer-Encoding` header) | Send the request with a `Content-Length` header |
| 413 | `file_too_large` | A file is larger than 200 MB, or a form request is larger than 200 MB for each file input of the flow, plus 4 MB | Split the file |
| 413 | `request_too_large` | A JSON body on the job-start address is larger than 2 MB, or another request that is not a file upload is larger than 20 MB | Send long content as a file |

| 503 | `flow_not_runnable` | The published flow cannot run on this installation as it is set up, for example because a model it uses was taken out of the settings | Trying again does not help. Tell whoever looks after the flow |

Any other reply with status `5xx` is a fault in the application, not in the request, and its body may not be JSON. Try
again later. A job id exists only in a `202` reply, so a request that failed this way has no job to poll.

## The internal API

The screens of the application use other addresses under `/api/` (without `v1`), for example `/api/jobs`
and `/api/documents`. They serve the user interface, change with it, and are not described here. Programs
should use only `/api/v1`.

## See also

- [Running a flow from code](README.md): the overview and a first run
- [Examples](examples.md): complete clients to copy
- [Value inputs](../guide/value-inputs.md): how values are declared and used
- [Results screen](../guide/results-screen.md): the same outputs as a person sees them
- [Limits](../operations/limits.md): every size limit in one place
