[Documentation](../README.md) › [User guide](README.md) › The Results screen

# The Results screen

The Results screen shows what a job produced: each output of the flow, as text or as a table, with page
references that open the page they point at beside the result. This page explains how to read the outputs,
how to check them against the files, and how to take them away. It is for anyone who reads or reviews results.

**On this page**

- [Open the results](#open-the-results)
- [The top bar](#the-top-bar)
- [When the run happened](#when-the-run-happened)
- [Pages sent](#pages-sent)
- [Ran with: the values of the run](#ran-with-the-values-of-the-run)
- [Outputs](#outputs)
- [Text outputs](#text-outputs)
- [Table outputs](#table-outputs)
- [Page references](#page-references)
- [The page viewer](#the-page-viewer)
- [Truncated output](#truncated-output)
- [Download an output](#download-an-output)
- [Cost by kind of token](#cost-by-kind-of-token)
- [Cache use](#cache-use)

> **Screenshot to add:** `images/results-screen-overview.png`. Results of "Medical record summary": the output tabs, the "Summary with citations" output as text with several page references, one reference selected, and the page viewer open at the right showing that PDF page.

## Open the results

On the [Run screen](run-screen.md) of a complete run, select **View results** in the top bar, or **Results**
on the card that appears when the run ends. To reach an older run, find it on the
[Activity screen](activity-screen.md), select its row, and go on from its Run screen.

While the page loads it reads **Loading results…**.

Results are offered for complete runs. If the screen is opened for a run that is not complete, a notice at the
top says so, for example **This run is failed. Results shown here may be incomplete.**, and whatever outputs
had finished are shown.

## The top bar

| Part | Meaning |
|---|---|
| The trail above the title | **Activity** (a link to the [Activity screen](activity-screen.md)), then the job's label, such as **Test run** (a link to its [Run screen](run-screen.md)), then **Results**. |
| The title | The name of the file the job read. For a job on several files, the names of the flow's inputs, such as **Purchase order, Delivery note, Invoice**; hover to read the file names. |
| The tag beside the title | The flow's name and the version the job was started from, for example **Medical record summary · v1**. |
| **Back to the run** | Opens the [Run screen](run-screen.md) of this job, wherever you came from. |

## When the run happened

A line under the top bar gives the times of the run, in your browser's time zone:

| Label | Meaning |
|---|---|
| **Submitted** | When the job was accepted. |
| **Started** | When its first call was let through. The gap after **Submitted** is time spent waiting in the queue. |
| **Finished** | When the job ended. A dash while it is still going. |
| **Took** | From **Submitted** to **Finished**. Shown once the job has ended. |

Each time is shown with its date, for example **3 Dec, 14:02:11**, written the way your browser writes dates,
with the year when it is not this year.

## Pages sent

When a source [selects pages](page-selection.md), a line that starts **Pages sent** names the pages the job
sent from its file, for example **1-5, 9, 56-58 (9 of 58)**. With several sources, each entry starts with the
source's name. A note follows when a range was trimmed to the file's length, or when pages were not applied
because the file is not a PDF. A job that sent every page has no such line.

Page references and the **Page** column use the file's own page numbers, so `[p. 56]` is page 56 of the file
whichever pages were sent.

> **Not yet confirmed:** page selection has been tested against the fake gateway only.

## Ran with: the values of the run

When the flow declares [value inputs](value-inputs.md), a line that starts **Ran with** lists every input and
the value this job used, for example **Price tolerance: 10** and **Accept delivery charges: yes**.

The line shows all the flow's inputs, not only those that were filled in: an input that was left empty appears
with its default, because that is the value the job ran with. Yes / no values read **yes** or **no**. A long
value is cut short on screen; hover over it to read it in full.

These values were fixed when the job was submitted. Two jobs on the same files can differ only in this line,
so read it before comparing their results. A flow without value inputs has no **Ran with** line.

## Outputs

A flow has one or more output blocks, and each is one output here.

- With one output, it is shown directly.
- With several, a row of tabs appears, one per output, named after the output blocks and in the order the
  blocks are drawn in the flow from top to bottom. Select a tab to read that output.

Under the tabs is the output's name as a heading and, at the right, its
[download buttons](#download-an-output). The output then appears in one of two forms, which is set on the
output block in the [builder](builder.md): text or table.

An output that received nothing reads **This output is empty. No items reached it.**

When a [Filter](instructions.md#when-a-filter-keeps-nothing) kept nothing, the step behind it did not run. An
output fed by that step, or by a step that works through it, still has its tab. It reads **This output was not
written.** followed by the reason, for example
`Final summary did not run, because no results matched category is medical (0 of 16).`

When the flow has a [switch](switches.md), the screen says above the outputs what each switch decided:

| The switch | The line reads |
|---|---|
| Set to **whole document** | **Switch** *name* **took the path** *path***.** followed by the reason. |
| Set to **whole document**, and nothing is connected to the path it took | **Switch** *name***: this document went to** *path***. No steps are on that path, so nothing ran after it.** followed by the reason. The run is finished, not failed. Steps that are not behind the switch may still have run. |
| Set to **each page** | **Switch** *name* **sent each page down one path.** Under it is a list of every path, **Everything else** included, with how many pages went there and which, for example **Medical: 12 pages (2 to 6, 9 to 15)**. A path that received pages and has nothing connected to it adds **No steps are on this path.** |
| Could not test its rules | **Switch** *name* **took no path:** followed by the reason. |

For a job that ran before the switch block existed, the line gives the path taken and the reason only. The paths are **If** and **Everything else**.

An output behind a path that did not run still has its tab. It reads **This output was not written.** followed
by the reason. The reason names the switch, and the path it took or the path that no pages went to.

For a run that failed before a switch could decide, the screen says that the switch failed, followed by the
reason, which names the step that failed and gives its error. An output behind that switch reads **This output
was not written.** with the same reason.

> **Not yet confirmed:** switches have been tested against the fake gateway only.

A run started with **Test this step** has a single output, named after the tested step followed by **output**.
See [Test a single step](test-runs.md#test-a-single-step).

## Text outputs

A text output shows what the step feeding it wrote, laid out for reading: headings, bulleted and numbered
lists, tables, paragraphs, horizontal rules, and bold, italic and code text. A short line that stands alone as
a title is shown as a heading too, and a line that starts with a label in capitals, such as `DIAGNOSIS: …`,
has its label set in bold. Page references inside a table or a list are buttons like any other.

### One item or several

What you see depends on the step that feeds the output.

- A step that makes one call, such as a [Reduce](instructions.md) that merges everything into a summary,
  gives one item. It is shown as one continuous text.
- A step that makes many calls, such as a [Map](instructions.md) over [windows](../glossary.md#window) of
  pages, gives one item per call. The items are shown one after another, in the order of the pages. Each
  starts with a line saying which pages it covers, such as **Pages 1 to 4**, or **Pages 3, 7** for pages that
  do not follow on.

When a flow has [several sources](several-files.md), that line also names the input the pages belong to, such
as **Invoice · pages 2**.

### Items without text

If a step returns a schema and its output is set to the text form, each item is shown as the data the step
returned, in JSON, exactly as stored.

## Table outputs

A table output gathers the data of every item into one table. It is the natural form for a step that returns
a schema, such as the sample **Lab results table**.

> **Screenshot to add:** `images/results-screen-table.png`. The "Lab results table" output of "Medical record summary" in table form, with the page column of reference buttons at the left and the CSV button above.

### Columns

| Column | Content |
|---|---|
| **page** | Always first. The page or pages the row came from, as a [page reference](#page-references) you can select. |
| The columns of a table field | When the step's schema has a field of type table, each of its columns becomes a column here. |
| The other fields | Each remaining field of the schema becomes a column, in the order of the schema. A field of type list is shown in one cell, its entries separated by commas. |

Underscores in field names are shown as spaces: a field named `unit_price` is headed **unit price**.

### Rows

- When the step returns a table field, every row of that table is a row here. The step's other fields are
  repeated on each of those rows. In **Lab results table**, for example, each test result is a row, and the
  collection date of its page is repeated beside it.
- When the step returns no table field, each item is one row.

Rows are in the order of the pages. An empty cell means the step returned nothing for that field.

If a table output has no rows to show because the step returned text, not data, the items are shown in the
text form instead.

A long table scrolls inside its own box. The row of column names stays in view at the top of the box while you
scroll down the rows.

## Page references

A page reference is a small button in the result, such as **p. 12**, that points at the page a statement came
from. Select it to open that page in the [page viewer](#the-page-viewer). The reference you last selected
stays highlighted. Hovering over a reference shows what it will open, including the file's name.

As the line under each output says: **Select a page reference to view the page.**

### Where references come from

- In text, the model writes them. A step that tracks pages is told to cite its pages, and Document Engine
  turns each citation it recognizes into a button. It recognizes square brackets holding a page or a range:
  `[p. 12]`, `[pp. 12-14]`, `[page 3]`, `[pages 3 to 5]`, several pages such as `[pp. 3, 7]`, and several
  references in one bracket such as `[p. 8; p. 22]`, each of which becomes a button of its own.
- In a table, the **page** column is filled in by Document Engine from the pages each call was given. It does
  not depend on what the model wrote.

A reference to a range, such as **p. 12–14**, opens the first page of the range. Use **Next** in the viewer to
read on.

### Input names, when a flow has several sources

When a flow reads several files, a page number alone does not say which file is meant. References then carry
the name of the input, which is the name on the source block: **Invoice p. 2**, **Purchase order p. 1**.
Selecting one opens that page of the file that was given to that input.

- In text, the model writes the name inside the brackets, as in `[Invoice p. 2]`. Document Engine matches it
  to an input by the input's name or by the file's name, without regard to capitals.
- A reference that names no input is taken to mean the input that the item itself was working through, and is
  shown with that input's name. When it follows a named reference in the same bracket, as in
  `[Invoice p. 2; p. 5]`, it belongs to the same file as that one.
- A reference with a name that matches none of the job's inputs is not turned into a button: the page is not
  credited to a file the text did not name. It stays in the text as the model wrote it.
- In a table, the **page** cell shows the input's name before the page.

In a flow with one source, references show the page only.

> **Not yet confirmed:** references written in text depend on the model writing them in a recognized form,
> with the right input name. How reliably a real model does so, in particular with several sources, has not
> been checked on the real gateway. A citation in another form stays in the text as the model wrote it and
> cannot be selected.

A page reference shows where the model says a statement came from. It is an aid to checking, not a proof: open
the page and read it. **Checks** on the [Run screen](run-screen.md#checks-on-a-finished-run) lists the
references that name a page the call that wrote them was never given, and the pages no output refers to. It
also lists the lines that carry no page reference, in two lists with a count each: the lines that state
something, and the lines that only say nothing was found.

## The page viewer

Selecting a page reference opens the viewer at the right of the results, so the page and the statement can be
read side by side.

| Part | Meaning |
|---|---|
| The heading | The file's name and the page number. With several sources, the input's name comes first: **Invoice · Invoice.pdf · page 2**. When the text cites a page beyond the end of the file, the viewer shows the last page and says so: **(the last page; the text cites page 31)**. |
| **Previous** | Shows the page before. Greyed out on page 1. |
| **Next** | Shows the page after. Greyed out on the file's last page. |
| The close button | Closes the viewer. |

**Previous** and **Next** stay within the file being shown. To look at another file of the same job, select a
reference to that file.

What the viewer shows depends on the [type of the file](file-types.md):

| File | What is shown |
|---|---|
| PDF | That page of the PDF, fitted to the width of the viewer. |
| Image | The image. An image has one page. |
| Text | That page of the text, in a fixed-width typeface with its line breaks kept. It reads **Loading…** while the page is fetched. |

For a text file, a page is the unit the file was divided into when it was uploaded, so page numbers here match
the page numbers the steps worked with.

The viewer shows the page as it is stored. A step with
[Mark each page with its number](steps.md#mark-each-page-with-its-number) switched on sent the page with a
strip above it; the strip is not shown here.

If the file was [removed](files-screen.md#remove-a-file) after the run, the results remain but the viewer can
no longer show its pages. For a text file it reads **This page could not be loaded.**

## Truncated output

Every step has a maximum output, set in the builder. A reply that reaches it is cut off there. Document Engine
keeps what was written and marks the item, in a text output, with this notice above it:

**This output was cut off at the step's max output. Raise it and run again for the full text.**

Treat a marked item as incomplete: the end of the text is missing, and with it possibly findings and page
references. To get the whole text, open the step in the [builder](builder.md), raise its maximum output (see
[Steps](steps.md)), and run the flow again. The same event is reported on the Run screen while the job runs,
as a **cut off at max output** line in the [Live events](run-screen.md#live-events) feed.

A table output has its own notice, above the table, when a reply behind it was cut off:

**At least one reply behind this table was cut off at the step's max output tokens, so rows may be missing. Raise it and run again.**

The rows themselves carry no mark.

## Download an output

Two buttons at the right of the output's heading save the output you are looking at to your computer. Which
ones appear depends on what the output holds.

| Button | Shown when | What you get |
|---|---|---|
| **CSV** | The output is shown in table form. | A file named after the output, ending in `.csv`. The first line holds the column names as the step's schema spells them, **page** first. Every value is in double quotes. A cell that starts with `=`, `+`, `-`, `@` or a tab and is not a plain number gets a leading apostrophe, so that a spreadsheet reads it as text and not as a formula. With several sources, the page value includes the input's name. |
| **Text** | At least one item of the output has text. | A file named after the output, ending in `.md`. It holds the text of every item, one after another with a blank line between, exactly as the model wrote it, so page references appear in their bracketed form. |

Each button saves one output. For a flow with several outputs, open each tab and download it in turn.

There is no button that copies an output to the clipboard. To copy part of a result, select the text on the
page and copy it in the usual way.

## Cost by kind of token

Under the output is a line that reads **Cost by kind of token**. Select it to open a table of what the run
used and what each kind of token cost.

| Row | What it counts |
|---|---|
| **Input** | Tokens sent to the model at the full input price. |
| **Output** | Tokens the model wrote. Thinking is counted here. |
| **Cache read** | Tokens of a prompt read from the [prompt cache](../how-it-works/prompt-caching.md), at the lower cache read price. |
| **Cache write** | Tokens written to the prompt cache, at the cache write price. |
| **All kinds** | The four rows together. |

Every call of the run is counted, warm-up calls included, so the total is the cost of the run.

The cost of each row is worked out at the prices in the settings now. The cost shown elsewhere for the run was
recorded call by call when each reply came back. When a price in the settings has changed since the run, the
two differ, and a note under the table gives the recorded cost. Two more notes can appear:

- **Some calls had a prompt over the model's long-prompt size.** Those calls are priced at the model's
  long-prompt prices, input and output both.
- **Calls of a model have no price in the settings.** The model was removed from the settings after the run.
  Its tokens are counted and its cost is not.

The line is absent for a run that used no tokens.

## Cache use

Under the Cost line is a line that reads **Cache use**. Select it to open a table that shows how each step of
the job used the [prompt cache](../how-it-works/prompt-caching.md). Use it to measure how well a flow uses
caching, and to see that the warm-up call did its work.

Every number is counted from the job's record of calls. Nothing is estimated.

The table has one row per step that sent a call, in the order the steps ran. The figures on a step's row are
its ordinary calls only.

| Column | Meaning |
|---|---|
| **Step** | The step's name. |
| **Calls** | How many ordinary calls the step sent. A call that was sent twice counts twice. |
| **Input tokens** | The input tokens of those calls that were paid for at the full input price. Tokens read from the cache or written to it are not in this figure. |
| **Cache read tokens** | The tokens those calls read from the cache. |
| **Cache write tokens** | The tokens those calls wrote to the cache. |
| **Calls that read the cache** | The share of the step's ordinary calls that read the cache, with the counts, for example **100% (8 of 8)**. Only calls that came back with token counts are counted: a rejected call says nothing about the cache. A dash means no call came back. |
| **Warm-up** | Whether a [warm-up call](../how-it-works/prompt-caching.md#the-warm-up-call) was sent for the step, and how it went. |

When a warm-up was sent, a second line under the step, **Warm-up call**, holds the warm-up's own calls and
tokens. The warm-up is never counted in the step's row. With several steps, a last row adds up the ordinary
calls of all steps, without the warm-ups.

The **Warm-up** column reads one of these:

| Text | Meaning |
|---|---|
| **Sent. Wrote 1,735 tokens to the cache.** | The warm-up was sent and wrote the step's prompt to the cache. This is the usual case. |
| **Sent. Wrote nothing: it read an entry that was there already.** | Another job had written the same prompt a moment before. |
| **Sent. Wrote nothing to the cache.** | The warm-up came back and the model cached nothing. The prompt is most likely under the model's own minimum size. |
| **Sent. It failed.** | The warm-up failed. The step's calls were sent without it. |
| **Sent. Not finished.** or **Planned. Not sent yet.** | The job is still running. |
| **Not sent. The job ended first.** or **Sent. The job ended before it finished.** | The job failed or was cancelled while the warm-up was waiting. The step's calls were stopped with it and were not sent. The warm-up did not fail. |
| **Planned. It failed before a call was recorded.** | The warm-up was lost before it was sent. The step's calls were sent without it. |
| **Not sent. The cache was warm already.** | Another job had warmed the same prompt a short time before, so no warm-up was needed. For a job that ran before the engine kept a note of this, the table works it out: the prompt can be cached, the step has enough calls, warm-ups are on, and the step neither sent a warm-up nor waited for one. |
| **Not sent. The step waited for another job's warm-up.** | Another job's warm-up for the same prompt was on its way. This step's calls waited for that one. |
| **Not sent. The prompt is too short to cache.** | The step's **System** and **Task** texts are under the model's minimum size. |
| **Not sent. The step has too few calls.** | The step has fewer calls than `worker.warmup_min_tasks`. |
| **Not sent. Warm-ups are switched off.** | `worker.cache_warmup` is off. |
| **Not sent.** | The reason is not known. |

**Sent** followed by a number, as in **Sent 3 times**, means the warm-up was rejected or failed and was sent
again.

Under the table, short notes point out what is worth a look. Each starts with the name of the step it is
about.

| Note | What it tells you |
|---|---|
| **This job read the cache and wrote nothing to it. It reused an entry that another job had already warmed. That is correct, and it is the cheapest outcome.** | Nothing is wrong. The job paid the low read price and no write price at all. |
| **The prompt of this step is too short to be cached on** *model*. | The step gets no warm-up and every call pays the full input price for its prompt. See [The minimum cacheable size](../how-it-works/prompt-caching.md#the-minimum-cacheable-size). |
| **This step has 1 call. A warm-up is sent only for a step with at least 3 calls. Its first call writes the cache instead.** | Expected for a step with few calls, such as a Reduce. Its one call shows cache write tokens and no cache read. |
| **This step has 1 call. A warm-up is sent only for a step with at least 3 calls. Its call read an entry that was in the cache already.** | The same step, when another job had written the same prompt a short time before. The call shows cache read tokens and no cache write. The last sentence is left out when no call wrote or read the cache. |
| **19 calls wrote the cache after the warm-up. They were sent before the entry could be read.** | The warm-up had completed, and some calls still did not read the cache. Each of them paid the write price. See [Optional first-wave settings](../how-it-works/prompt-caching.md#optional-first-wave-settings). |
| **2 calls wrote the cache although it was taken to be warm.** | The step sent no warm-up because the entry was taken to be warm, and it was not readable, or it had expired. |
| **The warm-up failed. The step's calls were sent without it.** | The step ran without the saving. The job is not affected otherwise. |
| **The prompt of this step was marked for caching, and no call read or wrote the cache.** | The engine estimates the size of a prompt and leans towards marking it. The model found this one too short. |

Why a step had no warm-up is not in the record of calls. The table reads it from a note the engine keeps when
it plans the step. A job that ran before these notes were kept is judged by the flow it ran and by today's
settings, so a setting changed since then can give the wrong reason. The numbers are not affected.

> **Not yet confirmed:** the cache table has been tested with unit tests and against the fake gateway only. It
> has not been looked at on a run on the real gateway.

## See also

- [The Run screen](run-screen.md): where the results are opened from, and the run's record.
- [Prompt caching](../how-it-works/prompt-caching.md): the warm-up call, when it is sent, and what caching saves.
- [Several files in one flow](several-files.md): inputs, references, and why page references carry names.
- [Value inputs](value-inputs.md): the values shown under **Ran with**.
- [Steps](steps.md): the output type, page tracking and maximum output of a step.
- [The Files screen](files-screen.md): what removing a file does to the page viewer.
