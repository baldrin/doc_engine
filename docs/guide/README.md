[Documentation](../README.md) › User guide

# User guide

This guide is for people who build flows in Document Engine and run them on files. It explains every screen, every building block and every option, in the words the screens use. You do not need to know how the engine works inside to follow it; where that background helps, the pages link to [How it works](../how-it-works/README.md).

If you are new, read [Concepts](../start/concepts.md) first, then follow [Build a flow](build-a-flow.md) from start to finish. The other pages are reference: open them when you need a detail.

**On this page**

- [Learn by doing](#learn-by-doing)
- [The screens](#the-screens)
- [Building blocks](#building-blocks)
- [Running and results](#running-and-results)

## Learn by doing

| Page | What it gives you |
|---|---|
| [Build a flow](build-a-flow.md) | A tutorial that goes from **New flow** and an empty canvas to a working, tested flow, using the sample files. |

## The screens

| Page | What it covers |
|---|---|
| [Flows screen](flows-screen.md) | The list of flows: creating, importing, opening, duplicating and deleting them, and the seven sample flows. |
| [Flow builder](builder.md) | The complete reference for the builder: top bar, library, canvas, right-hand panel and problems bar; how a flow is saved, exported and put back to its latest version. |
| [Files screen](files-screen.md) | Every stored file: uploading, and removing files you no longer need. |
| [Run screen](run-screen.md) | One job, live: progress by step, quota, calls in flight and the event feed; every call of a step with its reply and the request it was sent. |
| [Activity screen](activity-screen.md) | Every job and the quota of every model; submitting several jobs at once. |
| [Results screen](results-screen.md) | The outputs of a job, with page references that open the page beside the text. |

## Building blocks

| Page | What it covers |
|---|---|
| [Instructions](instructions.md) | Map, Reduce and Filter: how a step is applied to what arrives on its connection, with worked examples. Fold, which is shown but not built. |
| [Steps](steps.md) | Everything about a step: prompt blocks, model, output limits, thinking, the output contract, page tracking and page-number strips. |
| [Several files in one flow](several-files.md) | Several named sources, the one input a step works through, and references that are sent whole with every call. |
| [Page selection](page-selection.md) | Sending only some pages of a file: the three settings of a source, how pages are written, what is trimmed and what is refused, and how a run supplies its own pages. |
| [Switches](switches.md) | The Switch block: one line in, and paths that each have a name and a rule, with **Everything else** last; deciding for the whole document or sorting each page; stopping, redirecting and joining a flow again; what a run and its results show for a path that did not run. |
| [Value inputs](value-inputs.md) | Small values sent with each run, such as a number or a choice, and how to use them in prompts and filter rules. |
| [File types](file-types.md) | PDFs, images and text files: how each is recognised, split into pages and sent, and what is refused. |

## Running and results

| Page | What it covers |
|---|---|
| [Test runs](test-runs.md) | Running a whole flow, or one step, from the builder. |
| [Publishing](publishing.md) | **Save version** against **Publish**, what publishing makes available, the **API** panel and **Unpublish**. |
| [Run screen](run-screen.md) | Watching a job while it runs, checking what each call was sent, and replaying it afterwards. |
| [Results screen](results-screen.md) | Reading the outputs and following page references. |

## See also

- [Overview](../start/overview.md): what Document Engine is for.
- [Quick start](../start/quick-start.md): the shortest path to a first run.
- [Glossary](../glossary.md): the meaning of unit, item, window, step, instruction, flow, job and task.
- [API](../api/README.md): running a published flow from code.
