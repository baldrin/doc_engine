[Documentation](../README.md) › [User guide](README.md) › Page selection

# Page selection

A source can send only some pages of its file. This page explains the three settings a source has, how pages are written, what happens when the pages do not fit the file, how a run supplies its own pages, and what a run and its results look like. It is for people who build flows and for people who start runs.

**On this page**

- [What page selection does](#what-page-selection-does)
- [The three settings](#the-three-settings)
- [How to write pages](#how-to-write-pages)
- [What is refused](#what-is-refused)
- [When the pages do not fit the file](#when-the-pages-do-not-fit-the-file)
- [PDF files only](#pdf-files-only)
- [How a run supplies its pages](#how-a-run-supplies-its-pages)
- [Page numbers stay the file's own](#page-numbers-stay-the-files-own)
- [Windows with a gap](#windows-with-a-gap)
- [What a run looks like](#what-a-run-looks-like)
- [The estimate and the cost](#the-estimate-and-the-cost)
- [What page selection is not](#what-page-selection-is-not)

> **Not yet confirmed:** page selection has been tested against the fake gateway only, not on a real model.

## What page selection does

By default every page of a file leaves its [source](../glossary.md#source). With page selection, only the pages you name leave it.

- Every line that leaves the source carries only the selected pages. This includes a line that uses the source as a [reference](several-files.md).
- The pages that are not selected are not sent. They make no calls, they cost nothing, and they do not count against the quota.
- The setting is on the source block. A flow with several sources has the setting on each source. [Value inputs](value-inputs.md) do not have it.

**Example.** A 60-page record has its history on pages 1 to 5 and its discharge letter on pages 56 to 60. The source has **Fixed pages** `1-5, 56-60`. A step that works through the source one page at a time makes 10 calls, not 60.

> **Screenshot to add:** `images/builder-source-pages.png`. The builder with a source block selected: the Pages control in the right-hand panel set to Fixed pages, the box holding "1-5, 56-60", and the source block on the canvas showing the chip "Pages 1-5, 56-60".

## The three settings

Select the source block in the [builder](builder.md). The right-hand panel has a **Pages** control with three choices.

| Choice | What is sent | Can a run change it |
|---|---|---|
| **Every page** | Every page of the file. This is the default, and it is how every flow behaved before page selection existed. | No |
| **Fixed pages** | The pages you write in the box. | No. A run that sends pages for this source is refused. |
| **Run chooses** | The pages the run sends. When the run sends none, the pages in the box are sent. An empty box means every page. | Yes |

The source block on the canvas shows the setting: **Pages 1-5, 56-60** for fixed pages. When the run may choose it shows **Pages: the run's choice**, or **Pages 1-5, or the run's** when the box holds pages of its own.

With **Fixed pages** and an empty box, every page is sent until you write the pages.

## How to write pages

Write pages and ranges with commas between them. Spaces are allowed.

| You write | What it means |
|---|---|
| `1-3` | Pages 1, 2 and 3 |
| `1,5,7` | Pages 1, 5 and 7 |
| `1-5, 9, 56-60` | Pages 1 to 5, page 9, and pages 56 to 60 |
| `10-` | Page 10 to the end of the file |
| *(nothing)* | Every page |

Page numbers start at 1. There is no word for "all": leave the box empty. To ask for every page where the box holds other pages, write `1-`.

The pages are always sent in the file's own order, once each. `7, 3, 3, 1-2` sends pages 1, 2, 3 and 7.

## What is refused

These are mistakes, so they are refused with a message that says what is wrong.

| What was written | The message |
|---|---|
| A range written backwards, such as `60-56` | `"60-56" runs backwards. Write it as 56-60.` |
| Page 0, such as `0` or `0-4` | `"0" names page 0. Page numbers start at 1.` |
| A negative number, such as `-3` | `"-3" is not a page: page numbers start at 1, and a range needs its first page.` |
| Anything else that is not a page or a range, such as `all`, `1.5` or `3 5` | `"all" is not a page or a range of pages.` |
| A comma with nothing beside it, such as `1,,3` | `There is a comma with no page beside it.` |

When they are checked depends on who wrote them:

- **The flow's own pages** are checked in the builder, with every other [problem](builder.md#the-problems-bar). A flow with pages that cannot be read cannot be saved as a version, published or run. The problem is shown at the source: `Record: its pages cannot be used. "60-56" runs backwards. Write it as 56-60.`
- **A run's pages** are checked when the run is submitted. A refused run creates no job.

## When the pages do not fit the file

How long the file is becomes known only when a run starts. Four things can then happen.

| The pages | What happens |
|---|---|
| A range runs past the end of the file. `56-60` on a file of 58 pages. | The range is trimmed to the file. Pages 56 to 58 are sent, and the run says so: `Pages 56-60 were trimmed to 56-58: record.pdf has 58 pages.` |
| A single page the file does not have. `45` on a file of 40 pages. | The run is refused: `Page 45 was asked for, and record.pdf has 40 pages.` |
| A range with both ends that lies wholly past the end of the file. `45-50` on a file of 40 pages. | The run is refused, as for a single page: `Pages 45-50 were asked for, and record.pdf has 40 pages.` |
| An open range that starts past the end. `50-` on a file of 40 pages. | That part selects nothing, and the run says so: `Pages 50- selected nothing: record.pdf has 40 pages.` The other parts are sent. |

When nothing at all is left, the run is refused: `The pages asked for (50-) select no page: record.pdf has 40 pages.`

A trimmed range is a note, not a failure. The run goes ahead. The note is shown on the [Run screen](run-screen.md), on the [Results screen](results-screen.md), and in the job's status for a [caller](../api/reference.md#get-apiv1jobsjob_id).

## PDF files only

Pages are selected from PDF files only. When a run gives an image or a text file to a source that has pages set, the setting is ignored for that file. All of the file is sent, and the run says so:

`scan.png is an image, so the pages set for it (2-3) were not applied and all of it was sent. Pages are selected from PDF files only.`

This is a note, as a trimmed range is. The run goes ahead.

## How a run supplies its pages

A run can send pages only for a source set to **Run chooses**. Pages sent for any other source are refused: `The file input "Record" does not take pages from a run: the flow fixes them (1-5, 9).`

| Where the run starts | How the pages are given |
|---|---|
| A [test run](test-runs.md) in the builder | The dialog shows a **Pages** box for each source that lets the run choose. For a source with fixed pages it shows the pages, and they cannot be changed. |
| The [Activity screen](activity-screen.md) | The **Submit jobs** panel shows the same **Pages** box. |
| The [public endpoint](../api/reference.md#post-apiv1flowsflowjobs) | The field `pages`: an object of file input name to pages, or the pages alone when the flow takes one file. |
| The [command line client](../api/examples.md) | `--pages "1-5, 9"`, or `--pages "Input=1-5, 9"` once for each file input. |
| [`load`](../operations/commands.md#load) | `--pages "1-5, 9"`, or `--pages "Source name=1-5, 9"` once for each source. |

A box left empty, or a run that sends no pages, uses the pages the flow's author wrote. When the author wrote none, every page is sent.

## Page numbers stay the file's own

A selected page keeps its number in the file. Page 56 of the file is page 56 everywhere:

- in what the model is told. Each call says which pages it holds, and for a PDF it says which page of the attached PDF is which page of the file: `PDF page 1 = document page 56`. With [Mark each page with its number](steps.md) switched on, the strip on the page reads `[ORIGINAL DOCUMENT PAGE 56]`.
- in page references in results, such as `[p. 56]`, and in the **Page** column of a table.
- on the screens: the pages of each call on the Run screen, and the page that opens when you click a reference on the Results screen.

## Windows with a gap

A [Map](instructions.md#map) in windows of more than one page builds its windows, and their overlap, over the selected pages in order. A window can then hold pages that are not neighbours in the file.

**Example.** The pages are `1-4, 9-10, 20` and the window is 3 pages with an overlap of 1. The calls hold pages 1-3, then 3, 4 and 9, then 9, 10 and 20.

When a window has a gap, the call tells the model so, and names the pages that lie between:

`These pages are not consecutive: pages 5-8 of the file are not in this request. Do not read a page as the continuation of the page before it unless its content shows that it is.`

A window whose pages are neighbours gets no such sentence. A flow with no pages set gets it only where a [Filter](instructions.md#filter) or a [switch](switches.md) that sorts each page has left a call with pages that are not neighbours.

## What a run looks like

- **The Run screen.** The source block shows how many pages are sent and which: `7 of 24 pages · 1-4, 9-10, 20`. A note about a trimmed range, or about a file that is not a PDF, is shown in a strip under the top bar and as a line in **Live events**.
- **Checks.** [Pages nothing refers to](run-screen.md#checks-on-a-finished-run) looks at the pages that were sent only. A page that was not selected is not listed as missed.
- **The Results screen.** A line **Pages sent** names the pages of each source that selected some. The same notes are shown.
- **A caller.** The reply to a new job holds `notes` when there are any. The job's status holds, for each file, `pages` (the length of the file), `pages_sent`, `selected_pages` and `notes`. See the [API reference](../api/reference.md#get-apiv1jobsjob_id).

## The estimate and the cost

Only the selected pages cost anything. The [estimate](../how-it-works/estimates.md) in the builder counts only the selected pages when it can know them:

- **Fixed pages**: the pages in the box, counted against the file chosen for the source.
- **Run chooses**: the pages in the box, which are what a run gets when it sends none. In the test run dialog, the estimate follows the pages you type.
- A file that is not a PDF is counted whole.

The figure under the canvas then reads **selected pages**, for example `record.pdf, 10 selected pages`.

The estimate never refuses. When the pages name a page or a range the chosen file does not have, or select no page of it, a run on that file would be [refused](#when-the-pages-do-not-fit-the-file). The estimate still shows figures, and a line in the source's panel, under **Estimate by step** and in the test run dialog says so, for example `Page 45 was asked for, and the file has 40 pages. A run on this file would be refused.` The figures then count the parts of the selection that the file has, or every page when it has none of them.

## What page selection is not

- It does not look at what a page holds. It selects by page number. To keep pages by what they hold, use a [Filter](instructions.md#filter).
- It does not reorder pages or repeat a page.
- It does not work on images or text files.
- It is not a [value input](value-inputs.md): the pages are not written into a prompt, and a prompt cannot refer to them.

## See also

- [The builder](builder.md): the source block and its panel
- [Instructions](instructions.md): windows and overlap, which are built over the selected pages
- [Test runs](test-runs.md): the **Pages** box in the test run dialog
- [API reference](../api/reference.md): the `pages` field, and what the status says about pages
- [Limits and what is not confirmed](../operations/limits.md): what page selection has and has not been run on
