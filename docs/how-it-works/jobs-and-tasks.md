[Documentation](../README.md) › [How it works](README.md) › Jobs and tasks

# Jobs and tasks

This page follows one job from the moment it is submitted to the moment its results are complete: how a flow becomes model calls, when those calls are created, and what is recorded about each. It is for readers who want to understand what the queue contains before reading how the queue is ordered.

**On this page**

- [From submission to results in brief](#from-submission-to-results-in-brief)
- [Submission](#submission)
- [Steps become tasks](#steps-become-tasks)
- [Why tasks are planned one step at a time](#why-tasks-are-planned-one-step-at-a-time)
- [Switches and steps that do not run](#switches-and-steps-that-do-not-run)
- [Windows](#windows)
- [References](#references)
- [Warm-up tasks](#warm-up-tasks)
- [States](#states)
- [What each call records](#what-each-call-records)

## From submission to results in brief

1. A job is submitted: a flow, one file for each source, and any value inputs.
2. The job gets its own copy of the flow. The tasks of the first steps are created and put in the queue.
3. Workers send the tasks as the [quota ledger](quota-ledger.md) admits them.
4. When the last task of a step finishes, the step is done, and the tasks of the steps that depend on it are created.
5. When every step and output is done, the job is done. The **Results** screen shows each output.

A [task](../glossary.md#task) is one model call within a job. It is the thing the scheduler schedules. A job with 50 windows and one final summary is 51 tasks, plus one warm-up task where [prompt caching](prompt-caching.md) applies.

## Submission

Submitting a job does all of the following in one database transaction, so a job either exists completely or not at all.

1. **The flow is checked.** A flow with errors cannot run, and the message lists them.
2. **Value inputs are filled in.** Each `{{Name}}` in a prompt, a filter rule or the rule of a switch's path is replaced by its value. A missing or wrong value refuses the run before any job is created. See [Value inputs](../guide/value-inputs.md).
3. **Pages are selected.** For each source that [selects pages](../guide/page-selection.md), the pages are worked out against the file: the flow's own pages, or the run's where the flow lets a run choose. A range past the end of the file is trimmed and a note is kept with the job. A single page the file does not have, a selection that leaves no page, or pages sent for a source that does not take them, refuse the run. Only the selected pages become items; the others are never planned, sent or counted.
4. **References are checked for size.** For a source that selects pages, the pages that count are the selected ones. A source that is attached whole to a step as a reference may have at most `worker.max_reference_pages` pages (configured default 100).
5. **The job is stored with its own copy of the flow.** Later edits to the flow do not change a job that is already running, and the copy already holds the values, so nothing later sees a placeholder.
6. **One row is created for each source, step and output.** Sources are done at once: a source offers one [unit](../glossary.md#unit) per page of its file, or per selected page.
7. **The first steps are planned**: their tasks are created. If one of those calls would send more input than its model accepts in a minute, the run is refused here and no job is created. See [Failures and recovery](failures-and-recovery.md#a-call-above-the-models-input-limit).
8. **The workers are woken**, in this process and in every other one.

The job also records its priority, **Interactive** or **Bulk**, and the time it was submitted. Every task of the job carries both. They are what the [ordering rule](queue-and-priority.md#the-ordering-rule) uses.

A test of a single step is an ordinary job that runs only the part of the flow that step needs. See [Test runs](../guide/test-runs.md).

## Steps become tasks

A step works through its input by its [instruction](../guide/instructions.md). The instruction decides how many tasks the step has.

| Instruction | Tasks created | What each call receives |
|---|---|---|
| Map | One per [window](../glossary.md#window) of the items arriving | The pages or earlier outputs in that window |
| Reduce | One | All the items arriving |
| Filter | Over the items whose earlier output matches the rule: one per kept item, one per window of kept items, or one for all of them, as the line's **read** setting says | The pages of those items, their earlier outputs, or both, as set on the line |

An [item](../glossary.md#item) is anything a step can work on: a page of a file, or the output of one call of an earlier step. A step connected to a source receives pages. A step connected to another step receives that step's outputs, and a Filter step receives the pages its kept items cover, their earlier outputs, or both.

When a Filter keeps none of the items, the step behind it has nothing to do. It is marked `skipped` at once with no tasks, and with a reason that gives the rule and the count, for example `No results matched category is medical (0 of 16), so Summarize page did not run`. What comes after it is settled as for any skipped step: see [Switches and steps that do not run](#switches-and-steps-that-do-not-run). The job still finishes as `done`.

Each task records the model, the step's **Max output tokens**, the step's **Expected output tokens per call**, an estimate of its input tokens, and its number in the job's creation order. The expected output and the input estimate are what the [quota ledger](quota-ledger.md) counts when it decides whether the call fits.

A step with one or two calls is sent as a streamed call, so that the **Run** screen can show a long single call, such as a final summary, making progress. This is the behaviour of `gateway.streaming: auto`, the configured default.

## Why tasks are planned one step at a time

The tasks of a step are created only when the step it works through, and every step it references, are done. They are not all created at submission.

The reason is that the number of calls is not always known in advance. A Filter keeps the items whose earlier output matches a rule, and that output does not exist until the earlier step has run. A step that follows a filter may have 3 calls or 300. The same holds for a reference: the text of an earlier step's output is part of every call that references it, so those calls cannot be built before it exists.

Planning happens in the same database transaction that records the last call of the previous step, with the job's row locked. Two calls of one job that finish at the same moment therefore cannot plan the same step twice.

For the queue this means that a job's later steps join the queue while the job is running, not at the start. [Under heavy load](heavy-load.md) shows what that looks like with ten jobs.

## Switches and steps that do not run

A [switch](../guide/switches.md) is decided at the same moment a step would be planned: when the step before it is done. It creates no task and makes no call.

1. The engine reads the structured results of the step before the switch, one per call of that step.
2. A switch that decides for the **whole document** tests its paths in order. A path's rule is met when at least one result matches it, or, when the path is set to **all**, when every result matches. The first path whose rule is met is taken. When none is met, **Everything else** is taken.
3. A switch that sorts **each page** tests each result by itself. The result's item gets the first path whose rule it meets, or **Everything else**. Each item the switch hands on then carries an `exit`: the id of its path.
4. The engine records what was decided in `job_steps.switch_result`: the mode, the path taken and the reason in words, and every path with how many items went there and their pages. The switch is then `done`. The items it hands on are the items of the step before it, unchanged.
5. Each step on a path that received items is planned as an ordinary step, with the instruction and settings of its own line. For the whole document it is planned from all the items. For each page it is planned from the items that carry its path's `exit`, in their original order.
6. Each step on a path that received nothing is marked `skipped`, with a reason. No task is created for it.

The reason of a skipped step depends on how the switch decides:

| Switch | Reason of a step on a path that received nothing |
|---|---|
| Whole document | Names the switch and the path it took, for example `Urgent? took the path Everything else (Decide: route is URGENT was not so)`. |
| Each page | `No pages went to <path> at <switch>`. Blocks further along say `<step> did not run, because no pages went to <path> at <switch>`. |

A path with no line leads to nothing. A job that ends on such a path is `done`, not `failed`.

When a step on a path of a switch that sorts each page reads several pages in one call, those pages may not be neighbours in the file. The request then says which pages are missing, in the sentence that [page selection](../guide/page-selection.md) uses. The planner decides it for each call from the call's own pages, so a later step that reads the same pages is told too, as is a step behind a Filter.

A skipped step is settled, like a done one, so what comes after it is not left waiting:

- A step or an output that **works through** a skipped step is skipped too, with a reason that leads back to the switch, or to the Filter that kept nothing.
- A step that only **references** a skipped step is planned as usual. That reference is sent empty. This is how paths join again.

When the step before a switch has no result to test, because it made no calls or did not run, the switch itself is `skipped` and takes no path. Its reason is `<step> produced no result to test`, or the reason that step did not run. Every step on every path is then skipped, with `<switch> took no path, because <reason>`. The items are not sent down **Everything else**.

When that step fails, the job fails as for any failed step. "Fails" means a real failure after the retries are used up: a connection error every time, a reply cut off at the token limit, a reply that is not valid JSON every time, or a refusal. A switch that had not decided by then is marked `failed`, like every other block that did not finish, and so is every block behind its paths. It is not marked `skipped` and it takes no path. Each of these blocks is given a reason that names the step that failed and its error, for example `Did not run, because Decide failed: Invalid reply: ...`, so the cause can be traced upstream. The reason names the step that really failed, also when that is another step than the one before the switch. `fail_job` does this before it marks the other unfinished blocks `failed`; those carry no reason of their own, and the job's `error` says what happened. A cancelled job is not treated this way: all its unfinished blocks are `cancelled`.

A job whose remaining steps are all `done` or `skipped` is `done`.

A job submitted with the earlier gate block runs as a job with a switch: the gate becomes a switch for the whole document with one path named **If**, and its Otherwise exit becomes **Everything else**. The job keeps the converted flow.

> **Not yet confirmed:** switches have been tested against the fake gateway only.

## Windows

A Map step groups consecutive items into windows of a given size, with a given overlap between neighbours. Each window is one call.

- A window of 1 with no overlap gives one call per item.
- 150 pages at a window of 4 with an overlap of 1 gives 50 windows: each window starts 3 pages after the one before, and shares 1 page with it.
- The overlap must be smaller than the window. A flow whose overlap is not smaller than its window is reported as a problem and cannot run.
- The last window may be shorter than the others.

A window of pages is sent in the form of its file: a small PDF holding those pages, the image, or the text with each page marked by its number. When the step setting **Mark each page with its number** is on, every page of a PDF window also gets a strip along its top edge that reads `[ORIGINAL DOCUMENT PAGE N]`, and the request tells the model to cite by that number only. See [File types](../guide/file-types.md) and [Steps](../guide/steps.md).

## References

A step has exactly one input, which it works through, and any number of [references](../glossary.md#reference). A reference is handed to the step whole, on every call.

- A reference from another step is that step's complete output.
- A reference from a source is the complete file.

A step waits for its references: its tasks are created only when its input and every reference are done. In the request, references come after the step's static prompt and before the window or the earlier outputs. They are part of the input estimate of every call of the step, and they are not cached, so a large reference on a step with many calls is paid for on every call. See [Several files in one flow](../guide/several-files.md).

## Warm-up tasks

When a step's static prompt is long enough to be cached and the step has at least `worker.warmup_min_tasks` calls (configured default 3), the planner creates one extra task before the step's calls: the warm-up. It sends the static prompt with a one-word message so that the prompt is written to the model's cache.

The step's calls are created in state `waiting` and become `ready` when the warm-up finishes. If another job warmed the same prompt on the same model recently, no warm-up is created and the calls are `ready` at once. If another job's warm-up for the same prompt is already sent, or sits ahead of this job in the queue, no second warm-up is created and the calls wait for that one. If the warm-up fails, or the job that owns it is cancelled or fails, the calls are released anyway and run without the cache.

A warm-up is a task like any other: it waits in the same queue, is admitted by the same ledger, and has a row in `calls`. It is not counted in a step's progress. [Prompt caching](prompt-caching.md) has the details.

## States

### Job

| State | Meaning |
|---|---|
| `queued` | Submitted. No call has been admitted yet. |
| `running` | At least one call has been admitted. |
| `done` | Every step and output is done. |
| `failed` | A call failed in a way that cannot be retried, ran out of attempts, or was returned to the queue too often after lost workers. The job's error names the step and the cause. |
| `cancelled` | A user cancelled the job. |

### Step

| State | Meaning |
|---|---|
| `waiting` | None of its tasks has been admitted yet. Its tasks may not exist yet. |
| `running` | At least one of its tasks, or its warm-up, has been admitted. |
| `done` | All its tasks are done. Its output items are fixed. |
| `skipped` | It did not run: it is behind a path that a switch did not take or sent no items down, the Filter into it kept nothing, or what it works through did not run. It has no tasks, and a reason in words. |
| `failed` | The job failed before this step was done. A switch that had not decided, and each block behind its paths, also holds a reason that names the step that failed. |
| `cancelled` | The job was cancelled before this step was done. |

Sources, outputs and switches have rows too. A source is done from the start. An output is done as soon as the step it shows is done, and skipped when that step is skipped. A switch is done when it has decided, skipped when it took no path, and failed when the job failed before it could decide. See [Switches and steps that do not run](#switches-and-steps-that-do-not-run).

### Task

| State | Meaning |
|---|---|
| `waiting` | Created, but held back until the warm-up it waits for finishes or, when `worker.first_wave_size` is set, until the first call released after the warm-up finishes. Not in the queue. |
| `ready` | In the queue. |
| `running` | Admitted by the ledger. A worker holds a lease on it and the call is in flight. |
| `lost` | Returned to the queue more than `ledger.max_recoveries_per_call` times after a lost worker or lease. Not sent again. A worker then marks it failed and fails its job. |
| `done` | The call succeeded and its output is stored. |
| `failed` | The call failed for good. |
| `cancelled` | The job failed or was cancelled before this task finished. |

A task goes from `running` back to `ready` when the gateway rejects the call with a 429, when a transient error or an invalid reply is retried, and when its worker is lost. A task that is retried after a transient error is `ready` but is not sent again before its waiting time is over; until then the queue passes over it. A task that comes back after its job has ended goes to `cancelled` instead, unless it is a warm-up. [Failures and recovery](failures-and-recovery.md) covers each case.

Each task counts two things separately: **attempts** (transient errors and invalid replies, which are limited) and **rejections** (429s, which never use an attempt).

## What each call records

Every model call writes one row to the `calls` table, whether it succeeded or not.

| Recorded | Notes |
|---|---|
| Job, step, task, model | Which call this was |
| Kind | A step's call or a warm-up |
| Thinking level | As sent for this call |
| Sent and finished times | Also the time of the first token, for streamed calls |
| Request size in bytes | Checked against `gateway.max_request_mb` before sending |
| HTTP status and outcome | `ok`, `429`, `transient`, `permanent`, `refusal`, `empty` or `invalid` |
| Limit named by a 429 | Output, input or queries, read from the message text |
| Stop reason, and whether the reply was cut off | A reply that stops at max output tokens, or at the model's context limit (`model_context_window_exceeded`), is marked truncated |
| Input tokens, output tokens, cache read, cache write | As the gateway reported them |
| Cost | In US dollars, at the prices configured when the call was made. A later change of prices does not change it. |
| Gateway request id and error body | For following up a failed call |

The task keeps the reply itself: the text, and for a step with an output schema the parsed and validated data. On the **Run** screen, selecting a step shows every call of the step with its **Reply** and, under **Sent**, the request, built again from the job's records and checked against the size that was sent. See [Run screen](../guide/run-screen.md).

Every state change also writes a row to the `events` table: job submitted, step planned, filter applied, call admitted, call done, call rejected, retry, failure, recovery, step done, job done. The **Run** screen and the replay of a finished run are built from these rows. `python -m doc_engine export --job ID --out DIR` writes a job's rows to CSV files; see [Commands](../operations/commands.md).

A successful call of a step also updates the step's profile: a running average of the output tokens, the counted input tokens and the duration of its calls. The ledger and the [estimate](estimates.md) both use it.

## See also

- [The queue and priority](queue-and-priority.md): the order in which ready tasks are sent.
- [The quota ledger](quota-ledger.md): how a task's expected output decides whether it is admitted.
- [Prompt caching](prompt-caching.md): the warm-up task in full.
- [Steps](../guide/steps.md): the step settings that become task settings.
- [Run screen](../guide/run-screen.md): where these states and events are shown.
