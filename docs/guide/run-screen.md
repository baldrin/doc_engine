[Documentation](../README.md) › [User guide](README.md) › The Run screen

# The Run screen

The Run screen shows one [job](../glossary.md#job) as it executes: the flow drawn with live progress on every
block, the shared quota of each model the flow uses, and a feed of what the engine is doing. Selecting a step
shows every call it made, with the reply and the request that was sent. A finished run can be replayed. This
page explains every panel and control, and is for anyone who starts or watches runs.

**On this page**

- [Open a run](#open-a-run)
- [The top bar](#the-top-bar)
- [The animated flow](#the-animated-flow)
- [What a step did: Reply and Sent](#what-a-step-did-reply-and-sent)
- [The end-of-run card](#the-end-of-run-card)
- [Checks on a finished run](#checks-on-a-finished-run)
- [The Scheduler panel](#the-scheduler-panel)
- [In flight, Rejections and the Interactive lane](#in-flight-rejections-and-the-interactive-lane)
- [Live events](#live-events)
- [Cancel a run](#cancel-a-run)
- [Replay a finished run](#replay-a-finished-run)
- [Go to the results](#go-to-the-results)

> **Screenshot to add:** `images/run-screen-overview.png`. A run of "Medical record summary" on the 150-page sample, about half way: the Summarize window step in progress with dots moving along its connection, the gauges partly filled, several lines in the Live events feed. Dark theme.

> **Note:** One run of the sample flow **Medical record summary** on the 150-page sample record finished with
> 0 rejections in 0:55 on production limits, and in 1:07 hosted on Databricks Apps with Lakebase against
> staging limits (measured on the real gateway, November 2026).

## Open a run

You arrive here in one of three ways:

- by selecting **Start** in the [Test run dialog](test-runs.md);
- by selecting a row in the Jobs table of the [Activity screen](activity-screen.md);
- from the builder, through **Open that run** in a step's **View last outputs**.

Jobs started by callers of the public endpoint or from the command line are opened the same way, from the
Activity screen.

The screen first loads everything the job has recorded so far, then follows it live. You can leave and come
back, or open the same run in two browsers: the screen is rebuilt from the engine's record of the run, so it
always shows the same thing.

## The top bar

| Part | Meaning |
|---|---|
| The trail above the title | **Activity** (a link to the [Activity screen](activity-screen.md)), then the flow's name (a link to the flow in the builder, while the flow still exists), then the flow version the job was started from (**v2**, or **draft** when no version had been saved), then the job's label, such as **Test run**. |
| The title | The name of the file the run reads. For a run on several files: the number of files and their total pages, for example **3 files · 7 pages**. Hover to read the file names. |
| The status | **Queued**: no call has been sent yet. **Running**. **Complete**. **Failed**. **Cancelled**. During a replay it can also read **Paused**. |
| **Interactive** or **Bulk** | The job's priority. See [Queue and priority](../how-it-works/queue-and-priority.md). |
| **Elapsed** | Time since the job was submitted, in minutes and seconds. It stops when the run ends. |
| **Calls done** | Model calls completed, out of the calls planned so far. |
| **Cancel** | Stops the run, after a confirmation. Shown until the run has ended. |
| **Checks** | Opens the checks on this run: its page references, the pages nothing refers to, and how the run went. Shown once the run has ended. See [Checks on a finished run](#checks-on-a-finished-run). |
| **Replay** | Plays the run back. Shown once the run has ended. |
| **View results** | Opens the [Results screen](results-screen.md). Shown once the run is complete. |

The second number of **Calls done** grows during the run. Document Engine plans a step only when the step
before it has finished, because how much work a step has can depend on the earlier result: a
[Filter](instructions.md) does not know how many pages it keeps until they have been classified. So the total
starts with the first steps and rises as later ones are planned. Calls that warm the prompt cache are not counted,
here or on the Activity screen: both count the calls that do the flow's work.

Directly under the top bar, a thin line across the screen shows the same progress as a bar. It is green when
the run is complete and red when it failed or was cancelled.

## The animated flow

The large area shows the flow as it was when the job was submitted, laid out as in the builder. It cannot be
edited here. Drag the background to move the picture and scroll to zoom.

### Blocks

Each block is marked with its kind, for example **SOURCE**, **STEP** or **OUTPUT**, and shows its name. A
[switch](switches.md) is marked as a switch. On a run with one source, the
source block shows the file's name. On a run with several sources, each source block shows the source's name,
and the file's name appears when you hover over it.

Under the name, a source shows its number of pages and a step shows its model. A source that
[selects pages](page-selection.md) shows how many pages are sent and which, for example
`7 of 24 pages · 1-4, 9-10, 20`. When the run has something to say about its pages, a strip under the top bar
says it: a range that was trimmed to the file's length, or pages that were not applied because the file is not
a PDF. The same words appear as a line in [Live events](#live-events). To the right is the block's
status, and at the bottom a progress bar.

| Block | Status | Meaning |
|---|---|---|
| Any | **Waiting** | Nothing has happened on this block yet. A step waits until the block it works through, and every block it uses as a [reference](several-files.md), is done. |
| Source | **Ready** | The file is loaded and its pages are available to the steps. |
| Step with several calls | **12 / 50** | Calls done out of the calls this step makes. |
| Step with one call | **Working**, then **350 tok** | The call is in flight. Where the reply is streamed, the count of output tokens received so far is shown, and the bar fills towards the output the step is expected to produce. |
| Step | **50 done** | Every call of the step has finished. |
| Step | **Skipped** | The step had no items to work on, and no reason was recorded. Only a run made by an earlier version shows this, where a Filter kept nothing. Such a step now reads **Not run**. |
| Step | **Failed** | A call of this step failed for good, which ends the run. |
| Step or output | **Failed** | The run failed before a [switch](switches.md) in front of this block could decide. Hover over the block for the reason, which names the step that failed and gives its error, for example `Did not run, because Classify page failed: Invalid reply: ...`. |
| Step or output | **Not run** | The block is behind a path that a [switch](switches.md) did not take or sent no pages down, the [Filter](instructions.md#when-a-filter-keeps-nothing) into it kept nothing, or the step it works through did not run. It made no calls. The block is drawn dashed and faded; hover over it for the reason. |
| Output | **Ready** | The output is complete and can be read on the Results screen. |
| Switch set to **whole document** | **Took the path** *name* | The switch tested its rules and took that path. The reason is under it. The names of its paths are listed on the block: the one taken is green, the others are struck through. A switch makes no call, so it has no progress bar. |
| Switch set to **each page** | **Sorted 16 pages** | The switch tested every page by itself. Each path on the block, **Everything else** included, shows how many pages went there, for example **Medical · 12 pages**, and the page numbers under it, as ranges such as `2 to 6, 9 to 15`. A path that received no pages is struck through. |
| Switch | **No path taken** | The switch could not test its rules: the step before it produced no result, or did not run. Every step behind every path is **Not run**. The run still finishes as complete. |
| Switch | **Failed** | The run failed before the switch could decide, because the step before it failed or another step did. The switch names the step that failed and gives its error. Every block behind its paths is **Failed** too, with the same reason. |

A switch block is headed **SWITCH · WHOLE DOCUMENT** or **SWITCH · EACH PAGE**. Select a switch to open a small window with the same facts in full: the path taken and the reason, or every path with its count and all its page numbers.

A switch of a job that ran before the switch block existed shows the path it took and the reason only. Its paths are **If** and **Everything else**, and no counts or pages are shown.

A spinning mark at the top right of a block means it is running, a green tick means it is done, and a warning
sign means it failed.

> **Not yet confirmed:** switches have been tested against the fake gateway only.

### Connections

The label on each connection names the [instruction](instructions.md) and shows its progress.

| Label | Second line | Meaning |
|---|---|---|
| **Map 4 / 1** | **12 / 50 windows**, or **waiting** | The step is applied to [windows](../glossary.md#window) of pages. The two numbers in the title are the window size and the overlap. The second line counts windows done. With a window of one page it counts **pages**. |
| **Reduce** | **50 → 1**, then **merging 50**, then **50 → 1 done** | The step makes one call over everything the block before it produced. |
| **Filter** | **9 of 150 kept**, or **waiting** | The step runs only on the items that match the rule. **0 of 150 kept** means the step did not run: it reads **Not run**. |
| **Reference** (a dotted line) | **waiting for it**, **ready**, **on every call**, **used**, or **did not run** | The block at the start of the line is handed whole to the step on each of its calls. **did not run** means that block was not run, so the reference is sent empty. |
| A line that leaves a [switch](switches.md) | As for its instruction | The line shows the path it leaves by. For a switch set to **whole document**, its counts are those of the step before the switch, whose data it carries. For a switch set to **each page**, they are those of the pages that went to its path. The label starts with the name of the path. A line on a path that was not taken reads **path not taken**, and one on a path that received no pages reads **no pages came this way**. |

The line into a switch carries no instruction.

While a step is running, the connection into it glows and dots travel along it. A connection that has not
started is grey, and one that is finished is dimmed. Dotted reference lines do not animate.

### The legend

Below the flow, a legend gives the colours: blue for **Map**, teal for **Reduce**, orange for **Filter**, and a
glowing dot for **Items in motion**. It also reads **Select a step to see its outputs**; see the next section.
During a replay the right-hand end reads **Replay of a recorded run.**

## What a step did: Reply and Sent

Select a step block to see what that step did in this run. A dialog titled **Outputs of** *step name* **in
this run** opens. It works while the run is going and after it has ended. Sources and outputs cannot be
selected.

> **Screenshot to add:** `images/run-screen-step-outputs.png`. The dialog "Outputs of Summarize window in this run" over a finished run: the line "50 of 50 calls done", two calls with their page and token lines, the first showing Reply and the second switched to Sent with the green "Matches what was sent", the System text and a PDF row with page links.

The first line counts the calls, for example **12 of 50 calls done**. Up to 200 calls of a step are listed,
in order, and the line says so when there are more. Calls that warm the prompt cache are not listed. The list
is read when the dialog opens: during a run, close it and select the step again to bring it up to date. If the
step has no calls yet, the dialog reads **This step has made no calls in this run.**

Each call has a heading line and two views.

| Part | What it shows |
|---|---|
| Heading line | The pages the call covers; then, for a finished call, its output tokens and how long it took, or, for any other call, its state. **cut off at max output** is added when the reply reached the step's **Max output tokens**, and the number of attempts when the call was sent more than once. |
| **Reply** | What the model returned: the text, or for a schema step the JSON. For a call that failed, the error. This is the view shown first. |
| **Sent** | The request the call was sent. See below. |

### The Sent view

**Sent** answers the question "what exactly did the model see?" for one call.

| Part | What it shows |
|---|---|
| First line | Whether the request shown is the one that went out (see below), its size in bytes, and the settings of the request, such as the model name, the maximum output and the thinking setting, as they were sent. |
| **System** | The step's fixed opening: your **System** and **Task** text and what the engine adds to them. **Cached from here up** above it means the text was marked for the prompt cache. See [What the engine adds](steps.md#what-the-engine-adds). |
| **Message** | Every part of the message, in the order it was sent: the references, the pages, the earlier outputs, and the engine's closing text. |
| A file in the message | Shown as one row, not in place: **PDF** or **Image**, the file's name, the pages sent and the size. **pages marked with their numbers** is added when the step has [Mark each page with its number](steps.md#mark-each-page-with-its-number) on. Links **p. 1**, **p. 2** and so on open those pages of the stored file in a new tab; the first twelve pages have a link. Pages of a text file are part of the message text and are shown there. |

Document Engine does not store requests: each one holds its pages, so storing them would keep every file many
times over. It stores everything a request is made from, which is the job's own copy of the flow, the pages
each call covers and the earlier outputs it was handed. The **Sent** view puts the request together again
from those, the way it was built when the call was made, and compares its size in bytes with the size recorded
when the call went out.

| The first line reads | Meaning |
|---|---|
| **Matches what was sent** | The rebuilt request has the size that was recorded. What you see is what was sent. |
| **Differs from what was sent** | The sizes differ, and both are given. The request shown is then not exactly the one that went out. |
| **Sent; the size is checked once the reply is recorded** | The call is in flight. |
| **Not sent yet** | No size has been recorded for the call. For a call that is still waiting in the queue, the view shows what it will be sent. |
| **No size recorded for this call** | The call failed or was cancelled without a size having been recorded. |

When a request cannot be put together again, for example because a file it used has been
[removed](files-screen.md#remove-a-file), the view reads **This request can no longer be rebuilt:** followed
by the reason.

## The end-of-run card

When the run ends, a card appears over the flow. The **×** at its corner hides it, so that the steps behind it
can be seen and selected; its tooltip reads **Hide this card to see the steps behind it**. The card comes back
when the run is opened again.

| Run | The card says |
|---|---|
| **Run complete** | The number of calls, the number of rejections, the time taken and the cost, then how many outputs are ready, for example **2 outputs ready**. When a step did not run, because of a switch or because a Filter kept nothing, it also counts the outputs that were not written: **2 outputs ready · 1 not written (a step did not run)**. A **Results** button opens the [Results screen](results-screen.md). |
| **Run failed** | The same figures, then the error that ended the run. The error starts with the name of the step it happened in. |
| **Run cancelled** | The same figures, then **Cancelled**. |

The cost is worked out from the tokens every call of the job actually used, at the prices configured for each
model. After a failure or a cancellation, the calls that were in flight still finish and are paid for. While
any is still out, the cost reads **so far**, as in **$0.42 so far**, and is read again every few seconds.

## Checks on a finished run

Once a run has ended, whether complete, failed or cancelled, **Checks** in the top bar opens a dialog titled
**Checks on this run**. It answers three questions without calling a model: are the page references sound,
what do the outputs leave out, and how did the run go. The figures are worked out from what the run kept each
time the dialog is opened; nothing is stored.

The dialog states its own limit: **A sound reference names a page the call that wrote it was shown. It does
not say the statement is true: that takes a reader.**

Four figures head the dialog:

| Figure | Meaning |
|---|---|
| **page references sound** | The share of page references that are sound, with the counts, for example **212 of 214**. A reference is sound when the page exists and was among the pages the call that wrote it was given. For a file handed to the step whole as a [reference](several-files.md#references), any page of that file counts. References are counted in text replies, in the bracketed forms the [Results screen](results-screen.md#page-references) recognizes, and also where a page is written without square brackets: in round brackets or in running text ("(p. 22)", "see page 17"), and as bare numbers in the last cell of a table row. Those are counted and judged like the others, though the Results screen does not turn them into buttons. References are also counted in schema replies, in fields named `page` or `pages`. |
| **pages nothing refers to** | How many pages of the run's files no output refers to, out of all their pages. Only the steps connected to an output block count, because those are what a reader sees. |
| **lines without a reference** | How many lines of the text outputs state something and carry no page reference. Headings, table rules and short lines are not counted, and only steps with **Cite pages in the text** on are looked at. Under the figure is a second count: how many more lines **say nothing was found**. Those are counted apart and are not part of the first figure. |
| **calls sent again** | How many calls had to be sent more than once, with the number of replies that were cut off (at the output limit or at the model's context window) and the number of calls that failed. |

A reference that names more than 10 pages in one range, such as `[pp. 1-138]`, points at no page in particular. It is counted as one reference, it is listed under **Pages nothing refers to**, and it does not count as a reference to each page in the range.

**Beside another run of the same file** compares this run with another finished run that read the same file. Choose the other run from the list. It shows the headline figures of both runs side by side, the pages the outputs refer to in one run and not in the other (when a run sent only [some pages](page-selection.md) of the file, out of the pages sent to either run), and a table with one row per step: its references, its output tokens and the pages only one run refers to. A page that a step reading the pages refers to in one run only was read differently; a page the reading steps agree on and a writing step refers to in one run only was left out when writing. Neither says which run is right. When the two runs did not run the same steps and settings, a note says so.

Below them are five lists:

| List | What it holds |
|---|---|
| **Page references that are not sound** | One row per reference: the step, the reference with the words that lead up to it, why it is not sound, and the pages the call was given. The reasons are **the file has no such page**, **this call was not shown that page** and, in a run on several files, **no file of this run has that name**. When there are none it reads **Every reference names a page its call was shown.** |
| **Pages nothing refers to** | One line per file: the pages no output refers to, as ranges, with their number out of the file's pages; or that every one of its pages is referred to. |
| **Lines without a page reference** | The lines, each with the step that wrote it, or **None.** |
| **Lines that say nothing was found** | The lines that carry no page reference and only say that something is not there, each with the step that wrote it, or **None.** |
| **How the run went** | One row per step: **Calls**, **Sent again**, **Replies not matching the schema**, **Cut off**, **Rejections** and **Failed**. |

In the **Sent** view of a call, **Not sent: larger than the gateway accepts** means the request, put together again, is larger than `gateway.max_request_mb`. The worker refuses such a request before sending it, so nothing reached the gateway.

The list of references and the lists of lines show at most 60 entries each, and say so when there are more;
the counts are always complete.

### Lines that say nothing was found

A sentence such as **No pages from another patient were identified.** is correct and has no page to point to.
Counted with the other lines, it made a good summary look as if it lacked references. Such lines are therefore
counted apart. None is hidden: a claim such as **No fracture was found** should point to the page that shows
it, so every one of these lines stays in view, in a list of its own.

A line is counted here only when every sentence in it has one of these forms:

| Form | Examples |
|---|---|
| **No** ... **was identified** | `No pages from another patient were identified.` `No fever, chills or night sweats were reported.` `No abnormality found on imaging.` The last word may be identified, found, documented, noted, reported, present, recorded, seen, mentioned, listed, observed, detected, included, provided, described, available, submitted or stated. |
| **None identified** | `None identified in the records reviewed.` `None were found.` `Other patients: none identified.` |
| **There is no** ... | `There is no biopsy report in the record.` |
| **The record does not** ... | `The record does not mention a prior surgery.` Also the records, the document, the file, the chart, the submission, the pages. |

After the last word, only a short phrase that says where or by whom may follow, such as `in the submitted
records` or `by the patient`. The phrase has at most eight words.

A sentence that goes on to state something stays with the ordinary lines. So does a line whose second sentence
states a finding. The rule is narrow on purpose. When it is unsure, the line is counted as a line without a
reference. These all stay with the ordinary lines:

| What keeps a line with the ordinary lines | Example |
|---|---|
| A word that turns the sentence: but, however, except, although, which, that, where, when and the like | `No fracture was found, but a sprain was treated.` |
| **and** in the thing not found, or **and**, **or**, **with**, **after** or **before** in the phrase after the last word | `No fracture seen on x-ray and sprain diagnosed.` |
| A dash between words | `No abnormality detected on MRI - patient returned to full duty.` |
| A second verb such as was, is or has, or a second word from the list above | `No fracture was seen and a sprain was noted.` |
| A comma, unless it is in a list with **or** in the first form | `The records do not mention a prior surgery, the patient denies one.` `No fever, chills or night sweats were reported.` is still counted here. |
| In the last two forms, more than six words for the thing not found | `There is no fracture of the left wrist the claimant says he broke at work.` |
| **No longer**, **no doubt**, **no question**, **no need**, **no reason** | `No longer present on follow-up imaging.` `There is no doubt the claimant fractured his wrist.` |
| A clinical judgement that is not about the record | `No surgery was indicated.` |

A line of either kind that carries a page reference is in neither list.

The comparison **Beside another run of the same file** shows both counts for each run.

Under the pages, the dialog notes: **A page nothing refers to is not an error. It is a page to glance at: it
may be a cover sheet, or it may hold something the outputs left out.**

## The Scheduler panel

The right-hand side of the screen starts with the **Scheduler** panel. It has one group of gauges for each
model the flow uses.

While the run is live, the line under the heading reads **One shared quota per model, kept just under the
ceiling**, and the gauges show the whole quota of each model, not this run's part of it. Every job running on
Document Engine draws on the same quota, so the gauges of two runs watched side by side are identical. They
update about once a second.

> **Screenshot to add:** `images/run-screen-scheduler-panel.png`. The Scheduler panel during a busy run: gauges for two models, one of them near its mark, the three tiles below, and the Live events feed with a Scheduler line.

### The line above the gauges

Beside the model's name is either **8 in flight · 42 ready** or **paused after a rejection**.

- **in flight**: calls to this model that have been sent and have not finished, from all jobs.
- **ready**: [tasks](../glossary.md#task) for this model that could be sent now and are waiting for room in
  the quota, from all jobs.
- **paused after a rejection**: the gateway rejected a call to this model, and Document Engine is sending it
  nothing for a moment. See [rejections](#rejections).

### The three gauges

| Gauge | What it shows | How to read it |
|---|---|---|
| **Output tokens per minute** | Output tokens of the calls that finished in the last 60 seconds, against the model's output limit per minute. | The model's limit is the full width of the bar. The mark near the right end is the ceiling the scheduler aims to stay under: the limit less a safety margin (5% unless changed in the [settings](../operations/settings.md)). A bar that sits just below the mark means the quota is fully used, which is what the scheduler is for. |
| **Burst budget in use** | The scheduler's own account of the output that counts against the model right now: output recently completed and not yet drained away, plus the expected output of every call in flight. It is set against the most the scheduler allows itself. | This is the gauge that decides whether the next call may be sent. When it is nearly full, ready tasks wait until it drains. It can be full while the per-minute gauge is still low, at the start of a burst. |
| **Input tokens per minute** | Input tokens of the calls that finished in the last 60 seconds, against the model's input limit per minute. Tokens read from the prompt cache are not counted. | Read it like the first gauge. It has the same mark. |

The numbers at the right of each gauge are the current value and the limit, shortened: **42k / 100k**.
Rejected calls add nothing to the per-minute gauges.

The limits and the reasoning behind the burst budget are explained in
[The quota ledger](../how-it-works/quota-ledger.md).

> **Note:** the quota belongs to the endpoint, and other applications may use the same endpoint. Document
> Engine cannot see their use, so the gauges show only what Document Engine itself has sent.

### After the run, and during a replay

Once the run has ended, the line under the heading changes to **This run's share of the quota**. Each model
then has a single gauge, **Output tokens per minute**, headed **last 60 s of this run**. It is worked out from
this run's own calls: the output of the run's calls that finished in the 60 seconds before the moment shown.
The burst budget and input gauges are not shown, because they describe the live state of the whole system.

## In flight, Rejections and the Interactive lane

Three tiles sit under the gauges. Unlike the gauges, the first two describe this run only.

### In flight

The number of this run's calls that have been sent and have not yet come back. It is cleared when the run is
cancelled or fails.

### Rejections

How many of this run's calls the gateway has rejected for exceeding a rate limit. The number is green at zero
and red otherwise.

A rejection does not lose work and does not fail the run. The rejected task goes back to the queue and is sent
again, and the rejection does not count against the task's retries. The model is paused briefly for every job,
and the feed records the rejection. A run with a few rejections still completes with full results; it takes a
little longer. Rejections mean that the endpoint was busier than the scheduler believed, most often because
something outside Document Engine was using it.
[Failures and recovery](../how-it-works/failures-and-recovery.md) describes this in detail.

### Interactive lane

Interactive jobs go before bulk jobs. This tile tells you how that affects the run you are watching.

| The run is | The tile reads | Meaning |
|---|---|---|
| Interactive | **This run** | This run is in the interactive lane: its tasks go ahead of all bulk work. |
| Interactive, ended or replayed | **Clear** | |
| Bulk | **Going first** (highlighted) | Interactive tasks are waiting somewhere in Document Engine, and they are sent before this run's tasks. Expect this run to slow down or pause until they are through. |
| Bulk | **Clear** | No interactive task is waiting. This run is not being held back by priority. |

## Live events

The lower part of the right-hand side is the **Live events** feed. It shows the nine most recent events, the
newest at the top. Each line has the time since the job was submitted, a coloured dot and a short text. Before
anything has happened it reads **Waiting for the first task…**. The small light beside the heading blinks while
the run is running, and turns green or red when it ends.

Not everything the engine records gets a line. The start of each ordinary call, for instance, moves the
counters and the blocks without adding one, so that the feed stays readable.

### The run as a whole

| Line | When it appears |
|---|---|
| **Job submitted · 150 pages · interactive** | The job was created. Pages are the total over all its files. |
| **Run complete · 0 rejections** | Every block has finished. |
| **Run failed ·** and the error | A call failed for good, and the run stopped. |
| **Run cancelled** | Someone selected **Cancel**. |

### Sources, steps and outputs

In these lines, *Name* stands for the name of the block.

| Line | When it appears |
|---|---|
| *Name* **loaded · 150 pages** | A source's file is ready. This comes straight after the job is submitted. For a source that [selects pages](page-selection.md), the number is the pages that are sent. |
| *Name* **· 50 tasks scheduled** | A step has been planned: the block it works through and all its references are done, and its calls have been put in the queue. |
| **Filter · 9 kept (**rule**)** | A step fed by a Filter was planned. The line gives how many items matched the rule, and the rule. **Filter · 0 kept** is followed by a **not run** line for the step. |
| *Name* **· warming the prompt cache** | Before a step with several calls, one small call stores the step's fixed prompt in the model's cache, so the calls that follow can reuse it. The step's own calls wait for it. See [Prompt caching](../how-it-works/prompt-caching.md). |
| *Name* **· cache is warm** | That call finished, and the step's calls are released. |
| *Name* **· pages 5 to 8 done** | One call of a step with several calls finished. The pages are those the call covered. |
| *Name* **· page 12 · lab report** | The same, for a step that returns a schema: the line ends with a few words from the reply, here the page type a classifier chose. For a table it gives the number of rows. |
| *Name* **· 3,950 tokens** | The call of a step that makes only one call finished, with the output tokens it produced. |
| *Name* **· cut off at max output** | A call finished, but its reply reached the step's maximum output and was cut short. The result is kept and marked on the [Results screen](results-screen.md#truncated-output). |
| *Name* **· all 50 done** | Every call of a step has finished. |
| *Name* **· nothing to do** | A step had no items to work on. Only a run made by an earlier version shows this, where a Filter kept nothing. |
| *Name* **· took the path** *path***:** reason | A [switch](switches.md) set to **whole document** tested its rules and took that path. The reason gives the rule and how many results met it. |
| *Name* **·** *path***: 12 pages,** *path***: 4 pages** | A switch set to **each page** sorted the pages. Paths that received no pages are left out. |
| *Name* **· took no path:** reason | A switch could not test its rules, because the step before it produced no result or did not run. |
| *Name* **· not run:** reason | A step on a path that a switch did not take or sent no pages down, a step behind a switch that took no path, or a step whose Filter kept nothing. For a Filter the reason gives the rule and the count, for example `No results matched category is medical (0 of 16), so Summarize page did not run`. Steps and outputs further along are marked **Not run** without a line of their own. |
| *Name* **· ready** | An output is complete. |

### Trouble and recovery

| Line | When it appears | What happens next |
|---|---|---|
| **Gateway rejected a call (**limit**) ·** *Model* **paused 1 s** | The gateway refused a call because a rate limit was exceeded. The text in brackets is the limit that was hit, as the gateway reported it. | The task returns to the queue, and the model is paused for all jobs for the time shown. |
| *Name* **· retrying (**reason**)**, or **· retrying in 5 s (**reason**)** when it waits first | A call failed in a way that may pass: the gateway timed out or returned a server error, or the reply did not match the step's schema. | The task returns to the queue and is tried again, up to a limit (three attempts unless changed in the [settings](../operations/settings.md)). |
| *Name* **·** and an error | A call failed for good: the model declined the request, the reply was empty, the request was refused, or the retries ran out. | The run fails. Calls already in flight finish and their results are discarded. |
| *Switch* **· did not run, because** *step* **failed:** error | The run failed before this [switch](switches.md) could decide. The line names the step that failed. | The switch and every block behind its paths are marked **Failed**, each with this reason. The blocks behind the switch have no line of their own. |
| *Name* **· warm-up failed, continuing without the cache** | The call that warms the prompt cache failed. | The run carries on. The step's calls are sent without the cache, which costs more but changes no result. |
| *Name* **· a lost call was returned to the queue** | The worker process that was making a call stopped responding, or the call ran past its time allowance. | The task is sent again by a working process. |

### Scheduler lines

| Line | When it appears |
|---|---|
| **Scheduler ·** *Model* **output budget at 92%, holding 40 tasks** | A model this run uses has tasks ready to send, and its burst budget is at least 80% full. The scheduler is holding work back on purpose, to stay inside the quota. |
| **Scheduler ·** *Model* **paused after a rejection, 40 tasks waiting** | The same situation while the model is paused after a rejection. |

These lines appear at most once every six seconds. They describe the state of the shared quota at that moment,
counting the tasks of all jobs, and are written by the screen itself while you watch. They are not part of the
run's record, so they are absent when you reload the page and during a replay.

### Colours

| Colour | Used for |
|---|---|
| Blue | The job being submitted, sources, steps being planned, and finished calls of a Map step |
| Teal | Finished calls of a Reduce step |
| Orange | Filters, retries, recovered calls, replies that were cut off, and cancellation |
| Purple | The prompt cache and the scheduler |
| Green | Steps, outputs and runs that finished |
| Red | Rejections and failures |

## Cancel a run

Select **Cancel** in the top bar. The browser asks for confirmation: **Cancel this run? Calls already sent will finish and be paid for; their replies are not used.** Confirm to cancel. The same can be done from the **Jobs** table of the [Activity screen](activity-screen.md#cancel-a-job).

- Tasks that had not been sent are dropped.
- Calls already in flight finish at the gateway, are paid for, and their results are discarded.
- The status becomes **Cancelled**, the feed reads **Run cancelled**, and the card over the flow reads
  **Run cancelled**.

A cancelled run cannot be resumed. It stays in the [Activity screen](activity-screen.md) and can be replayed.
**View results** is not offered for it. To run the flow again, start a new run.

Cancelling a run is also how a file it uses becomes [removable](files-screen.md#remove-a-file).

## Replay a finished run

Once a run has ended, whether complete, failed or cancelled, **Replay** plays it back from the beginning. A
replay sends nothing to the gateway and costs nothing: it re-reads the events the run recorded and shows them
at their original times.

> **Screenshot to add:** `images/run-screen-replay.png`. A replay in progress: the trail ending in "Replay", the label "Replay time", the speed buttons with 2× pressed, and the Pause and Exit replay buttons.

| Control | What it does |
|---|---|
| **Replay** | Starts the replay from the beginning, at 2× speed. Select it again during a replay to start over at the speed you have chosen. |
| **1×**, **2×**, **8×** | The speed. 1× is the speed the run really had. |
| **Pause** / **Resume** | Stops and continues the replay. While paused, the status reads **Paused**. |
| **Exit replay** | Returns to the finished run. |

During a replay:

- the trail above the title ends in **· Replay**, and **Elapsed** becomes **Replay time**;
- the blocks, connections, **Calls done**, the **In flight** and **Rejections** tiles and the feed all show the
  run as it was at that moment;
- the Scheduler panel shows this run's own output per minute, as described
  [above](#after-the-run-and-during-a-replay);
- the replay stops by itself just after the moment the run ended, and the end-of-run card appears, unless you
  have hidden it, without the cost and without its **Results** button. **View results** in the top bar stays
  available for a complete run;
- selecting a step still shows the calls of the run as recorded, not as they stood at the moment shown.

## Go to the results

When the status is **Complete**, open the results in either way:

- **View results** in the top bar;
- **Results** on the end-of-run card.

Both open the [Results screen](results-screen.md) for this job. Results are offered only for a complete run.

## See also

- [The Results screen](results-screen.md): reading what the run produced.
- [The Activity screen](activity-screen.md): every job and the quota of every model in one place.
- [Queue and priority](../how-it-works/queue-and-priority.md): why a bulk run waits for interactive work.
- [The quota ledger](../how-it-works/quota-ledger.md): what the gauges measure and how the scheduler decides.
- [Failures and recovery](../how-it-works/failures-and-recovery.md): rejections, retries and lost calls in depth.
