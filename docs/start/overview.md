[Documentation](../README.md) › Start here › Overview

# Overview

What Document Engine is, what problem it solves, and how its parts fit together. Read this first if the
application is new to you; it takes five minutes and needs no technical background.

**On this page**

- [The problem](#the-problem)
- [What Document Engine does](#what-document-engine-does)
- [An example](#an-example)
- [Who uses it, and how](#who-uses-it-and-how)
- [What it runs on](#what-it-runs-on)
- [Where it stands today](#where-it-stands-today)

## The problem

A language model reads well, but three things get in the way of using one on real paperwork.

1. **Length.** A patient record or a contract file can run to hundreds of pages. Asking one question of the
   whole file at once gives shallow answers and loses track of where each fact came from.
2. **Repetition.** The useful work is the same few steps applied again and again: read a few pages and take
   notes, pick out the pages of one kind, combine the notes into an answer. Every team ends up writing the same
   plumbing around those steps.
3. **A shared quota.** The model endpoint allows a fixed number of tokens per minute, shared by everyone. One
   long file means hundreds of calls. Send them all at once and the endpoint rejects them; send several files
   and the jobs fight each other, and a person waiting for a two-page answer sits behind someone else's
   five-hundred-page batch.

## What Document Engine does

It answers each of the three.

- **A flow breaks the reading into steps.** A [flow](concepts.md#flow) is drawn on a canvas: files come in,
  [steps](concepts.md#step) read them a few pages at a time, later steps combine or filter what earlier steps
  found, and outputs collect the answers. Every finding keeps the page numbers it came from.
- **Flows are built, not programmed.** A person arranges blocks, writes each step's prompt in plain language,
  tests on a real file and sees an estimate of calls and cost before running anything. A finished flow is
  [published](../guide/publishing.md) and can then be run by other programs through an
  [endpoint](../api/README.md).
- **One scheduler shares the quota.** Every model call from every job goes through one
  [queue](../how-it-works/queue-and-priority.md) and one [ledger](../how-it-works/quota-ledger.md) of what the
  endpoint can take right now. Calls are sent only when there is room, so they are not rejected. Interactive
  jobs go ahead of bulk work.

## An example

The sample flow **Medical record summary** reads a 150-page record.

```mermaid
flowchart LR
    F[Patient record<br/>150 pages] -->|Map, 4 pages at a time| S[Summarize window]
    S -->|Reduce| B[Final summary]
    B --> O1([Summary with citations])
    F -->|Map, 1 page at a time| C[Classify page]
    C -->|Filter: keep lab reports| L[Extract lab values]
    L --> O2([Lab results table])
```

- One step reads the record four pages at a time and takes notes. That is about fifty calls.
- A second step receives all the notes at once and writes one summary, with a page reference after each
  statement.
- In parallel, another step labels every page by type. A filter keeps only the lab reports, and a last step
  pulls the values from those pages into a table.

The whole job is roughly two hundred model calls. The person who starts it sees each step fill in live, and at
the end reads a summary in which every statement opens the page it came from.

Seven sample flows are installed with the application, each with sample files to run it on:

| Sample flow | What it shows |
|---|---|
| **Medical record summary** | A long file summarized with page references, and lab results pulled into a table |
| **Contract file review** | The same shape on a contract file: a brief with page references, and invoice lines in a table |
| **Compare two medication lists** | Two files in one call: one as the step's input, the other as a [reference](concepts.md#reference) |
| **Check an invoice against its order** | Three files and two [value inputs](concepts.md#value-input). The [quick start](quick-start.md) runs this one. |
| **Medical record summary for prior authorization** | Four extracting steps, then one step per section of the summary, each section returned as its own output |
| **Fax urgency** | Every page of a fax checked on its own, then one routing decision, both returned as tables |
| **Medical record summary, screened** | Every page classified first by a cheap model. A [switch](../guide/switches.md) stops the run when a page is a claim appeal or a claim denial. Otherwise only the medical pages are summarized. Not yet run on the real gateway. |

## Who uses it, and how

| Person | What they do | Where |
|---|---|---|
| **Flow author** | Builds a flow, tests it on files, publishes it | The [flow builder](../guide/builder.md) |
| **Caller** | A program that sends files to a published flow and collects results | The [API](../api/README.md) |
| **Operator** | Installs the application, sets the model limits, watches the load | [Setup and operations](../operations/README.md) |

The repository holds three callers ready to use, in its `client/` folder: a command-line client in one file,
**Record Review**, a small web application that uploads a medical record and shows the finished summary with
each page reference opening its page, and an MCP server that lets an agent run flows. All three use only the API. See [Examples](../api/examples.md#ready-made-clients).

## What it runs on

The application is one program with one start command. It needs two things beside itself:

- a **Postgres database**, which holds everything: flows, files, jobs, the queue, the ledger and the record of
  every call;
- a **model endpoint**, the Databricks AI Gateway, which serves the Claude models the steps call.

Because everything is in the database, several copies of the program can run at once and still share one
quota. [Architecture](../how-it-works/README.md) explains this in a page.

> **Not yet confirmed:** several hosted copies of the program sharing one database under load.

## Where it stands today

The application has run on the real Databricks AI Gateway with Haiku 5.5, Sonnet 5.5 and Opus 5.5, and is
hosted on Databricks Apps with Lakebase as its database, in a staging workspace. Measured on the real gateway,
November 2026:

- One 150-page record through **Medical record summary** finished with no
  [rejections](../glossary.md#rejection): in 0:55 on production limits, and in 1:07 hosted on Databricks Apps
  with Lakebase against staging limits.
- Ten 150-page jobs started together finished with no rejections. The last job was done at 15:00 on staging
  limits and at 3:17 on production limits.
- [Prompt caching](../how-it-works/prompt-caching.md) and the [warm-up](../glossary.md#warm-up) call work:
  cache reads were observed on real runs.

The tests in the repository run against a stand-in, the [fake gateway](../operations/fake-gateway.md). Nothing
it shows is presented as a fact about the real gateway.

> **Not yet confirmed:** Opus under heavy load; recovery after a
> worker process is killed; Lakebase waking after it has scaled to zero.
> [Limits and what is not confirmed](../operations/limits.md) lists each point and what is not yet built.

## See also

- [Concepts](concepts.md): the words used throughout, each in a sentence or two
- [Quick start](quick-start.md): run a sample flow and read its results
- [Build a flow](../guide/build-a-flow.md): make your own from an empty canvas
- [Under heavy load](../how-it-works/heavy-load.md): what the scheduler does when many jobs arrive together
