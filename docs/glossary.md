[Documentation](README.md) › Glossary

# Glossary

Every term with a special meaning in Document Engine, in alphabetical order. Each entry is short and links to
the page that explains the idea in full. For the same ideas in a learning order, read
[Concepts](start/concepts.md).

[A](#admission) · [B](#bucket) · [C](#call) · [D](#description) · [E](#estimate) · [F](#file) · [G](#gateway) ·
[I](#input) · [J](#job) · [L](#lease) · [M](#map) · [O](#output) · [P](#page) · [Q](#queue) · [R](#record-review) ·
[S](#safety-margin) · [T](#task) · [U](#unit) · [V](#value-input) · [W](#warm-up)

## Admission

The decision to send one waiting call to the model now. It is made in the database, for one call at a time,
and only if the ledger shows room. See [The quota ledger](how-it-works/quota-ledger.md).

## Bucket

The gateway's way of limiting output: an allowance that each finished call draws down by the output tokens it
actually produced, and that refills steadily, at the model's output tokens per minute divided by 60 each
second (measured on the real gateway, November 2026). The engine keeps its own picture of each model's bucket.
See [The quota ledger](how-it-works/quota-ledger.md).

## Bulk

One of the two priorities of a job. Bulk jobs give way to interactive jobs. See [Priority](#priority).

## Call

One request to a model and its reply. A step applied by Map makes one call per window.

## Citation

See [Page reference](#page-reference).

## Connection

A line between two blocks on the canvas. The connection into a step carries its
[instruction](#instruction), or makes the block at its other end a [reference](#reference).
See [Flow builder](guide/builder.md).

## Description

A sentence or two about what a flow does, written in the builder's flow panel. It is shown on the flow's card
on the Flows screen and returned to callers of the API. See [Flow builder](guide/builder.md).

## Discard changes

A button in the builder's flow panel that puts the draft back to the latest saved version of the flow. It
appears when the flow has a saved version and the draft has changed since.
See [Flow builder](guide/builder.md).

## Draft

The flow as it stands on the canvas, saved by the builder as you work. A draft becomes a
[version](#version) with **Save version** or **Publish**. See [Publishing a flow](guide/publishing.md).

## Estimate

The builder's forecast of a run: number of calls, output tokens and cost. It comes from each step's settings,
and from real calls once a step has run. See [Estimates](how-it-works/estimates.md).

## Event

A record of one thing that happened in a job: a call admitted, a call finished, a step completed. The Run
screen is drawn from events. See [Run screen](guide/run-screen.md).

## Expected output

How many tokens the engine expects a call of a given step to produce. It starts from the step's setting and is
then learned from real calls. The ledger counts calls in flight at this figure.
See [The quota ledger](how-it-works/quota-ledger.md).

## Export and Import

**Export**, in the builder's flow panel, saves a flow as a `.flow.json` file holding its name, its description
and everything on its canvas. **Import**, on the Flows screen, makes a new draft from such a file.
See [Flows screen](guide/flows-screen.md) and [Flow builder](guide/builder.md).

## Fake gateway

A stand-in for the model gateway, used for development and tests. It imitates timing and limits and returns
filler text. Nothing it shows is evidence about the real gateway.
See [The fake gateway](operations/fake-gateway.md).

## File

Anything uploaded for a flow to read: a PDF, an image or a text file. A file's name is a label; its file id
identifies it. See [File types](guide/file-types.md) and [Files screen](guide/files-screen.md).

## Filter

An [instruction](#instruction). It keeps the items whose earlier answer matches a rule, and runs the step once
for each kept item. It makes no model call of its own to decide. See [Instructions](guide/instructions.md).

## Flow

The recipe: sources, steps, outputs and the connections between them, drawn on a canvas. Built once, run many
times. See [Build a flow](guide/build-a-flow.md).

## Fold

An instruction shown in the library as coming later. It is not built.

## Gateway

The model endpoint the engine calls: the Databricks AI Gateway, which serves the Claude models and enforces
the quota.

## Input

Used in two senses. A step's **input** is the one connection it works through by its instruction, as opposed
to its [references](#reference). A flow's **inputs** are what a run must supply: its files, one per
[source](#source), and its [value inputs](#value-input).

## Instruction

How a step is applied to the items arriving on its input: [Map](#map), [Reduce](#reduce) or
[Filter](#filter). See [Instructions](guide/instructions.md).

## Interactive

One of the two priorities of a job, and the default. Interactive jobs go ahead of bulk jobs.
See [Priority](#priority).

## Item

One element of the list that moves along a connection. From a source, an item is a page. From a step, an item
is one answer. Every item records the pages it covers. See [Concepts](start/concepts.md#items).

## Job

One run of a flow on a particular set of files and values. See
[Jobs and tasks](how-it-works/jobs-and-tasks.md).

## Lease

The engine's claim on a call that is in flight. If the worker handling it stops, the lease runs out and the
call returns to the queue. See [Failures and recovery](how-it-works/failures-and-recovery.md).

## Ledger

The engine's running account of each model's quota: what has been used, what is in flight, what has drained
back. One row per model in the database. See [The quota ledger](how-it-works/quota-ledger.md).

## Map

An [instruction](#instruction). It runs the step once for each [window](#window) of consecutive items.
See [Instructions](guide/instructions.md).

## Output

A block that collects the answers of one step as a result of the flow, as text or as a table.
See [Results screen](guide/results-screen.md).

## Outside client

A program that runs published flows through the API and uses nothing else of the application. The repository
holds three in its `client/` folder: a command-line client, [Record Review](#record-review), and an MCP server that lets an agent run flows.
See [Examples](api/examples.md#ready-made-clients).

## Overlap

In a Map, how many items each window shares with the one before it, so that nothing is lost at the boundary
between windows. See [Instructions](guide/instructions.md).

## Page

The unit a file is made of. A PDF page, a whole image, or one page-sized piece of a text file.
See [File types](guide/file-types.md).

## Page selection

A setting of a [source](#source) that names the pages of its file to send, such as `1-5, 9, 56-60` or `10-`.
Only those pages leave the source, under their own page numbers. The flow's author fixes the pages, or lets
each run choose them. Nothing set means every page. PDF files only. See
[Page selection](guide/page-selection.md).

## Page reference

A marker in an answer that says where a statement came from: `[p. 12]`, `[pp. 12-14]`, or `[Invoice p. 2]` in
a flow with several sources. On the Results screen it opens that page.
See [Results screen](guide/results-screen.md).

## Page strip

A strip added above every PDF page a step is sent, reading `[ORIGINAL DOCUMENT PAGE N]`, so that the model
cites pages by that number and not by a number printed on the page. It is switched on for a step with
**Mark each page with its number**. See [Steps](guide/steps.md).

## Preflight

A command that checks a setup cheaply before any real work: configuration, database, and a few tiny calls to
each model. See [Commands](operations/commands.md).

## Priority

Whether a job is interactive or bulk. The queue sends interactive tasks first.
See [Queue and priority](how-it-works/queue-and-priority.md).

## Profile

What the engine has learned about one step from real calls: typical output, typical duration. Used by the
ledger and by the estimate. See [Estimates](how-it-works/estimates.md).

## Publish

To make the current flow the version that outside programs run. See [Publishing a flow](guide/publishing.md).

## Queue

The waiting tasks of every job, in the order they will be sent: interactive before bulk, then by when the job
was submitted, then by position within the job. There is one queue per model.
See [Queue and priority](how-it-works/queue-and-priority.md).

## Quota

The tokens per minute the gateway allows for a model, shared by everything that uses that model.
See [The quota ledger](how-it-works/quota-ledger.md).

## Record Review

A small web application in the repository's `client/web/` folder, built on the API alone. A person uploads a
medical record, and the page follows the job and shows the finished summary with each page reference opening
its page. See [Examples](api/examples.md#ready-made-clients).

## Reduce

An [instruction](#instruction). It runs the step once, on all the items together.
See [Instructions](guide/instructions.md).

## Reference

Material a step is given whole on every call, beside the input it works through: another step's finished
answer, or an entire file. Drawn as a dotted connection.
See [Several files in one flow](guide/several-files.md).

## Rejection

A call the gateway refused because the quota was exceeded (HTTP status 429). The engine is built to avoid
them, and pauses briefly when one occurs. See [Under heavy load](how-it-works/heavy-load.md).

## Reply

On the Run screen, the view of one call that shows what the model answered. Its counterpart is the
[Sent view](#sent-view). See [Run screen](guide/run-screen.md).

## Safety margin

A share of each model's allowance that the engine leaves unused, to absorb error in its estimates.
See [Settings](operations/settings.md).

## Sample flow

One of the seven flows installed with the application, each marked **Sample** on the Flows screen: Medical record
summary, Contract file review, Compare two medication lists, Check an invoice against its order, Medical record
summary for prior authorization, Fax urgency, and Medical record summary, screened. Its card offers **Duplicate** and no **Delete**.
See [Flows screen](guide/flows-screen.md).

## Save counter

A number kept with each draft that goes up by one at every save. A screen sends the number it started from
with each save; if the draft has been saved since, from another tab or by another person, the save is refused
and the builder shows **Changed somewhere else** with a **Reload** button, so that one screen cannot undo the
work of another. See [Flow builder](guide/builder.md).

## Schema

A step's output described as named fields. The engine checks the model's reply against it.
See [Steps](guide/steps.md).

## Sent view

On the Run screen, the view of one call that shows the request it was sent: the system text, the messages and
the files attached. The request is rebuilt from what the job keeps, and its size is compared with the size
recorded when the call was sent; the view says whether the two match. Its counterpart is [Reply](#reply).
See [Run screen](guide/run-screen.md).

## Source

A block where one file enters a flow. A flow may have several, each with a name.
See [Several files in one flow](guide/several-files.md).

## Step

A block that calls a model: a prompt in two boxes, [System](#system) and [Task](#task), a model, and the shape
of the answer. See [Steps](guide/steps.md).

## Switch

A block that sends data down one of several paths. Each path has a name and one rule. The last path,
**Everything else**, has no rule and takes what no rule matched. A switch tests the rules on the results of
the [step](#step) before it, once for the whole file or for each [page](#page) by itself. It makes no
[call](#call) and hands on that step's data unchanged. The steps behind a path that received nothing do not
run. A flow drawn with the earlier gate block is read as a switch. See [Switches](guide/switches.md).

## System

The first of the two prompt boxes of a step: who the model is and how it should work. It is the same for
every call of the step. See [Steps](guide/steps.md).

## Task

Used in two senses. In the scheduler, a **task** is one unit of work inside a job, almost always one model
call: see [Jobs and tasks](how-it-works/jobs-and-tasks.md). In the builder, **Task** is the second of the two
prompt boxes of a step, which says what to do with each input: see [Steps](guide/steps.md). It is not an
[instruction](#instruction), which is Map, Reduce or Filter.

## Thinking

A model setting that lets the model reason before it answers. A step sets it to off, low, medium or high.
See [Steps](guide/steps.md).

## Unit

The smallest piece of a file that a flow handles. In practice, a [page](#page).

## Value input

A small value a run supplies beside its files, written into prompts as `{{Name}}`.
See [Value inputs](guide/value-inputs.md).

## Version

A numbered, saved copy of a flow, made by **Save version** or **Publish**. A job records the version it ran.
See [Publishing a flow](guide/publishing.md).

## Warm-up

One small call made before a step's many calls, so that the step's long prompt is cached and the calls that
follow pay less for it. Cache reads after a warm-up were observed on real runs (measured on the real gateway,
November 2026). See [Prompt caching](how-it-works/prompt-caching.md).

## Window

A group of consecutive items handed to a step in one call under Map. Set by window size and overlap.
See [Instructions](guide/instructions.md).

## Worker

The part of the application that sends calls to the model. One runs inside the application; more can be
started. See [Architecture](how-it-works/README.md).
