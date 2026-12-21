[Documentation](../README.md) › [User guide](README.md) › Switches

# Switches

A switch is a block that sends data down one of several paths, depending on what an earlier step found. It can decide once for the whole file, or sort each page by itself. This page explains what a switch does, how to add and set one, the ways to use it, what a run and its results show, and what a caller receives. It is for people who build flows.

**On this page**

- [What a switch does](#what-a-switch-does)
- [Add a switch](#add-a-switch)
- [Paths and their rules](#paths-and-their-rules)
- [Whole document or each page](#whole-document-or-each-page)
- [Ways to use a switch](#ways-to-use-a-switch)
- [What the steps on a path receive](#what-the-steps-on-a-path-receive)
- [When no path is taken](#when-no-path-is-taken)
- [What a run shows](#what-a-run-shows)
- [What a caller receives](#what-a-caller-receives)
- [The estimate](#the-estimate)
- [Problems the builder reports](#problems-the-builder-reports)
- [Flows drawn with the earlier gate block](#flows-drawn-with-the-earlier-gate-block)
- [A flow to study](#a-flow-to-study)
- [What a switch is not](#what-a-switch-is-not)

> **Not yet confirmed:** switches have been tested against the fake gateway only, not on a real model.

> **Note:** The Switch replaces the **Run only if** connection of an earlier version. A flow that still holds such a connection is reported as a problem: delete the connection, then add a Switch after the step whose result decides.

## What a switch does

A switch has one line in and one or more **paths** out.

- The line in comes from a step. The switch tests that step's results.
- Each path has a name that the author types, and one rule.
- Every switch also has a last path named **Everything else**. It is always there and it has no rule.
- The paths are tested from top to bottom. The first path whose rule is met wins. When no rule is met, the data goes down **Everything else**.
- The steps behind a path that received nothing do not run. They make no calls and cost nothing. Each is reported as **not run**, with the reason in words.

A switch makes no model call and adds no cost. It changes nothing in the data: it hands on what the step before it produced. A step that did not run is not a failure, and the run still finishes.

A switch works in one of two ways. Set to **whole document**, it decides once for the run and all the data goes down one path. Set to **each page**, it tests every page by itself, so different pages can go down different paths. See [Whole document or each page](#whole-document-or-each-page).

**Example.** A fax is checked page by page by a step named Check each page, which gives each page an `urgency`. A switch named Any page urgent? decides for the whole document. It has one path, named Urgent, with the rule `urgency` **equals** `URGENT`. A step named Urgent note is on the path Urgent, and a step named Routine summary is on **Everything else**. A fax with an urgent page gets the note. Every other fax gets the summary.

> **Screenshot to add:** `images/builder-switch.png`. The canvas of the flow "Fax triage with a switch": the step Check each page, the switch block "Any page urgent?" with its paths Urgent and Everything else, a step on each path, and the step Routing slip with a dotted reference line from each of them.

## Add a switch

1. Give the step that decides a **Schema** output, with the field the rules will look at. See [Steps](steps.md).
2. Add the **Switch: one of several paths** block from the [library](builder.md#the-library). It starts with one path, named **Path 1**.
3. Connect the step to the switch. A switch takes exactly one line in.
4. Select the switch. Under **Decides for**, choose **Whole document** or **Each page**. The block shows the choice on its face.
5. Under **Paths**, give the first path a name and a rule. Choose **+ Add path** for each further case. Put the paths in the order they should be tested, with the arrows on each path.
6. Each path has its own dot on the right side of the block, beside its name. Drag from a path's dot to the step that should run for it. **Everything else** can be connected in the same way.

A line from a path to a step is an ordinary line. It names the path it leaves by, and it has its own instruction and its own settings, as any other line into a step has.

A path does not need a line. A path with no line leads to nothing, and **Everything else** may be left that way too. A run that ends on such a path has finished, not failed.

## Paths and their rules

Each path holds one rule. It has the same parts as the rule of a [Filter](instructions.md#filter), and it is checked in the same way.

| Part | What it is |
|---|---|
| Field | A field of the schema of the step before the switch. Not a table. |
| Comparison | equals, not equals, in, contains, is true, is false, greater than, less than |
| Value | What to compare with. It can be a [value input](value-inputs.md), written `{{Name}}`, so a caller sets it for each run. |

Rules for the paths themselves:

- A switch needs at least one path besides **Everything else**.
- Every path needs a name. Two paths of one switch cannot have the same name, and no path can be named Everything else.
- The order matters. When two rules would both be met, the path that comes first wins.
- **Everything else** is always last and cannot be given a rule. It cannot be renamed, moved or deleted.
- Deleting a path removes the lines that leave by it. The builder says how many it removed.

## Whole document or each page

| | Whole document | Each page |
|---|---|---|
| How often it decides | Once for the run. | Once for every result of the step before it. |
| What goes where | All the data goes down the path taken. | Each page goes down the first path whose rule its own result meets, or down **Everything else**. No page goes down two paths. |
| Steps behind the other paths | Do not run. | Run when at least one page went to their path. |
| In a flow file | `"mode": "document"`, the default | `"mode": "item"` |

### Whole document

The step before the switch may have made several calls, for example one per page. It then has several results. Each path has its own setting that says how they are read.

| Setting | The path's rule is met when |
|---|---|
| **Any result** (the default; `any` in a flow file) | At least one result matches the rule. |
| **Every result** (`all` in a flow file) | Every result matches the rule. |

With one result the two settings are the same.

The switch hands on every result of the step before it, not only the ones that matched. To pass on only the matching items, set the line that leaves the path to [Filter](instructions.md#filter).

Each step behind a path that was not taken is reported with a reason that names the switch and the path it took, for example:

```text
Any page urgent? took the path Everything else (Check each page: urgency is URGENT was so for 0 of 30 results, and the rule needs at least one)
```

### Each page

Every result is tested by itself. **Any result** and **Every result** are not used, and the builder does not show them.

- Each path's lines receive only the pages that went to that path, in their original order.
- A path that received no page is not run. The steps behind it are reported with a reason such as `No pages went to Appeals at Sort pages`. Blocks further along say, for example, `Notes did not run, because no pages went to Appeals at Sort pages`.
- The step before the switch must read one page per call: its line is a **Map** with a window of 1 from a file. Only then is each result the answer for one page. The flow is refused otherwise; see [Problems the builder reports](#problems-the-builder-reports).

The pages that reach a path are often not neighbours in the file, for example pages 2 to 6 and 9 to 15. When one call holds several such pages, the model is told which pages are missing. This holds for the step on the path and for every later step that reads those pages:

```text
These pages are not consecutive: pages 7-8 of the file are not in this request. Do not read a page as the continuation of the page before it unless its content shows that it is.
```

## Ways to use a switch

| Use | How to draw it | What happens |
|---|---|---|
| Stop | A path with nothing connected to it, in **whole document**. | When that path is taken, nothing more runs behind the switch. The run finishes. |
| Redirect | A step on each path, in **whole document**. | The steps of one path run, never those of two. |
| Sort pages | A step on each path, in **each page**. | Each page goes to one path. Every path that received pages runs, on its own pages only. |
| Join again | A step on each path, and a later step that takes those steps as [references](several-files.md#references). | The later step runs whichever paths ran. |

A path may have several lines leaving it: every step on a path that runs is run.

**Joining again.** A step cannot take lines from two paths, because a step works through one input. Paths join again by reference. A step that only *references* a step that did not run still runs. Its reference is empty: the model is sent the reference with the text `(this step produced no output)`. So a step that references the steps of several paths receives the output of those that ran and an empty reference for each of the others. Say in that step's prompt what to do with an empty one. The joining step needs its own input to work through, for example the step before the switch.

## What the steps on a path receive

A step on a path receives the data of the step before the switch, as if the line had been drawn from that step directly. In **whole document** that is all of it. In **each page** it is the pages that went to the step's path. The switch adds nothing and changes nothing.

Each line that leaves a path has its own settings, on the **Input** tab of the step it goes into:

- its own **Instruction**: **Map**, **Reduce** or **Filter**;
- its own **What each call receives**: **Earlier outputs**, **Their pages** or **Both**.

So the step on one path can read the earlier outputs in one call, while the step on another path reads the pages themselves a few at a time.

In **each page** the instruction is applied to the path's pages only. A **Map** in windows makes its windows from just those pages. A **Reduce** is one call over just those pages.

## When no path is taken

A switch can only test its rules when the step before it produced a result. In these cases the rules cannot be tested, and **no** path is taken:

| Case | What is reported |
|---|---|
| The step before the switch did not run, because the [Filter](instructions.md#when-a-filter-keeps-nothing) into it kept nothing. | The switch **took no path**, because that step did not run. The reason gives the Filter's rule and the count. |
| The step before the switch did not run, because it is behind a path of another switch that was not taken or received no pages. | The switch **took no path**, because that step did not run. |
| The step before the switch finished without a single result. | The switch **took no path**, because that step produced no result to test. |

Every step behind every path is then marked as not run, with a reason that starts with the switch, for example `Any page urgent? took no path, because Check each page produced no result to test`. The data is not sent down **Everything else** in these cases: that would say the rules were tested and none was met. The run still finishes as complete.

### When a step fails before the switch

A step fails when a call of it fails for good, after the retries are used up: the gateway could not be reached every time, the reply was cut off at the step's token limit, the reply was not valid JSON every time, or the model declined the request. That fails the job, as it does in any flow.

A switch that had not decided by then is not shown as having taken no path, and the steps behind it are not shown as **Not run**. They did not run because the job failed, so they are marked **failed**, like every other block after a failed step:

| Block | What is reported |
|---|---|
| The step that failed | **Failed**, with its error. |
| The switch | **Failed**, with a reason that names the step that failed and gives its error, for example `Did not run, because Classify page failed: Invalid reply: the reply did not match the output schema`. |
| Every step and output behind any of its paths | **Failed**, with the same reason. |

The reason always names the step that really failed. When the job fails at another step while the step before the switch is still at work, the switch's reason names that other step.

The job has failed, so it returns no results. A job that is cancelled is different: its switch and the steps behind it are marked **cancelled** with the rest.

## What a run shows

The [Run screen](run-screen.md) and the [Results screen](results-screen.md) show the following. The exact words on screen are given on those two pages.

| | |
|---|---|
| A switch set to **whole document** | Reads **Took the path** *name*, with the reason, for example `Check each page: urgency is URGENT was so for 2 of 30 results, and the rule needs at least one`. When no path's rule was met, the reason lists each path and how its rule fared. |
| A switch set to **each page** | Shows every path, **Everything else** included, with how many pages went there, and which pages. |
| A run that ends on a path with nothing connected | The Results screen reads **this document went to** *path***. No steps are on that path, so nothing ran after it.** The run is complete. |
| A switch that could not test its rules | Reads **No path taken**, and why. |
| A switch of a run that failed before it could decide | Shows that it failed, with the step that failed. |
| Steps behind a path not taken, or a path with no pages | Make no calls. They are marked **Not run**, with the reason. |
| Steps that work through one of those | Do not run either, and say why, naming the switch that started it. |
| Outputs fed by any of those | Are reported as not written, with the same reason. |
| A step that only takes one of those as a reference | Still runs, with an empty reference. |
| The run | Finishes as complete. Outputs that were not written are counted apart from those that are ready. |
| The cost | The cost of a finished run is the cost of the calls that were made. Nothing is added for the switch or for a path that did not run. |

> **Screenshot to add:** `images/run-screen-switch.png`. The Run screen of a finished run of "Fax triage with a switch": the switch showing that it took the path Urgent, with its reason, the step on Everything else marked "Not run", and the end card counting one output not written.

## What a caller receives

A caller of the [API](../api/README.md) always receives every output of the flow.

- In the job's **status**, `progress.switches` lists each switch with its `status`, its `mode`, the `exit` and `path` it took, the `reason`, and `paths`: every path with how many items went there and their page numbers. A step that did not run has the status `skipped` and a `reason`.
- For a switch set to **each page**, `exit`, `path` and `reason` are `null`. What happened is in `paths`.
- When the job **failed** before a switch could decide, that switch has the status `failed`, the exit `null`, and a `reason` that names the step that failed. The steps behind its paths have the status `failed` and the same `reason`. A failed job returns no results.
- In the job's **results**, an output behind a path that did not run has `"skipped": true`, a `"reason"` and no items. `switches` repeats the list from the status.

See [API reference](../api/reference.md).

## The estimate

Which path a switch takes is not known before a run. The estimate shown before a run counts everything before the switch plus its **dearest** path, not all of them. For a switch set to **whole document**, one path runs, so this is the most a run should cost, and the cost reads **at most about $0.30**, followed by **depending on the path taken**. When any switch of the flow is set to **each page**, the cost reads **about $0.30**, followed by **if every page takes the dearest path**, because several paths can run.

- Each path is sized as if every item went down it. This is so in both modes. For a switch set to **each page**, several paths can run in one run, each on its own share of the pages. The estimate does not guess those shares: it counts the dearest path as if every page went down it.
- When two paths cost the same, the first of them in order is the one counted.
- A step that takes a path's step as a reference is estimated as if that path ran.

The estimate lists each switch with the cost of each path and the one that is counted. See [Estimates](../how-it-works/estimates.md#switches).

## Problems the builder reports

| Message | What to do |
|---|---|
| *Switch* **needs at least one path. Add a path with a name and a rule.** | Add a path. |
| *Switch*: **path 1 has no name. Give each path a name.** | Name the path. |
| *Switch*: **two paths are both named** *name*. **Give each its own name.** | Rename one of them. |
| *Switch*: **a path cannot be named Everything else. That is the name of the last path, which every switch has.** | Choose another name. |
| *Switch* **has no line in. Connect the step whose result it tests.** | Connect a step to the switch. |
| *Switch* **has 2 lines in. A switch takes one, from the step whose result it tests. Remove the others.** | Remove the extra lines. |
| **The line into** *switch* **is a reference. A switch takes one ordinary line, from the step whose result it tests.** | Make the line an ordinary one. |
| *Switch* **tests a field, so the step before it needs a schema output.** *Step* **has a text output. Give it a schema output, or move the switch.** | Give that step a **Schema** output, or move the switch to a step that has one. |
| *Switch* **must come after a step with a schema output, because its rules test a field of that step's result.** *Block* **is a file.** (or **another switch**) | Connect a step. |
| **The path** *name* **of** *switch* **needs a rule.** | Choose the field. |
| **The path** *name* **of** *switch* **uses a field** *step* **does not output (***field***).** | The field was renamed or removed. Choose a field of the step's schema. |
| **The path** *name* **of** *switch* **uses the field** *field***, which is a table. A rule looks at a single value.** | Choose another field. |
| **The path** *name* **of** *switch* **needs a value to compare with.** | Give the value, or choose **is true** or **is false**. |
| *Switch* **sorts each page, so** *step***, the step that decides, must read one page per call. Set the line into** *step* **to Map with a window of 1 from a file, or set** *switch* **to decide for the whole document.** | Do one of the two things the message names. |
| **The line from** *switch* **to** *step* **does not say which path it leaves by. It must be one of:** *the path names***.** | Seen in a flow file written by hand. Give the line the id of a path, or `else`. |
| *Output* **is fed by a switch. A switch's path leads to a step: put a step on the path and connect that step to** *output***.** | Put a step between the switch and the output. |
| *Step* **cannot use a switch as a reference. A switch has no output of its own: reference the step before it, or a step on one of its paths.** | Reference a step. |
| *Step* **has 2 inputs to work through. A step works through one. Set the others to Reference.** | A step cannot take lines from two paths. Join by reference. |
| *Switch* **goes nowhere. Connect a step to one of its paths.** (a warning) | Connect a step to a path. |

A flow file written by hand can also be refused for a `mode` that is not `document` or `item`, for an `over` that is not `any` or `all`, for an entry of `paths` that is not an object, and for a path with no id, a repeated id, or the id `else`, which is kept for **Everything else**.

## Flows drawn with the earlier gate block

An earlier version had a block named gate, with two exits named If and Otherwise. A flow drawn with it still works. It is not refused, and nothing has to be done to it.

- The gate is read as a switch set to **whole document**.
- It has one path, named **If**, with the gate's rule and its any or all setting.
- Its Otherwise exit is **Everything else**.
- Nothing stored is rewritten. A finished job from before is still shown, and its decision now reads **Everything else** where it said Otherwise. The reasons its steps and outputs kept are shown as they were written, for example "took its Otherwise exit".
- A gate that still had the name **Gate** is named **Switch**. A name you typed is kept.

## A flow to study

The repository holds a flow that uses a switch with a step on each path and a later step that references both: `samples/switch/fax-triage.flow.json`. Its name is **Fax triage with a switch**. It is not installed as a sample flow. To try it, choose [**Import**](flows-screen.md#import-a-flow) on the Flows screen and select that file. It runs on the sample file **Prior authorization record (fictional).pdf**.

| Block | What it does |
|---|---|
| **Check each page** | One call per page. Schema output with `urgency`, one of `URGENT` or `ROUTINE`. |
| **Any page urgent?** | The switch. It decides for the **whole document**. One path, **Urgent**: `urgency` equals `URGENT`, with **any**. |
| **Urgent note** | On **Urgent**. One call over the page checks (**Reduce**, **Earlier outputs**). |
| **Routine summary** | On **Everything else**. One call over the pages themselves (**Reduce**, **Their pages**). |
| **Routing slip** | Works through **Check each page** and references both of those steps. Its prompt says that one of the two references is empty. |

It has three outputs. One of **Urgent note** and **Routine summary** is not written in every run.

One installed sample flow uses a switch as well:
[**Medical record summary, screened**](flows-screen.md#medical-record-summary-screened). Its switch decides for the whole document. It has one path, **Appeal or denial found**, with nothing connected, so a run stops there. A Filter is on the line that leaves **Everything else**. The switch and the Filter test the same field. An output in front of the switch is written however the run ends.

## What a switch is not

- It has as many paths as are needed, and it can sort each page. But each path holds one rule. Two rules joined by "and" or "or" are not available. Until they are, let the step before the switch work the answer out and give it as one field.
- A step cannot take lines from two paths. Paths join again by [reference](several-files.md#references).
- Sorting each page needs a deciding step that reads one page per call. A step that reads several pages per call gives one answer for all of them, so its pages cannot be sorted one by one.
- Set to **whole document**, it decides for whole steps. It cannot stop a step part of the way through its pages.
- Its rules test a field of a step's result. A rule cannot test a [value input](value-inputs.md) by itself, though a value input can be the value the field is compared with.
- It takes one line in, and that line cannot be a reference.
- It is not a [Filter](instructions.md#filter). A Filter keeps some items for one step and drops the rest. A switch set to **each page** drops nothing: it sorts the pages several ways, and every page goes down one path.

## See also

- [Instructions](instructions.md): Map, Reduce and Filter, which a line leaving a path carries like any other line
- [Several files in one flow](several-files.md#references): references, which is how paths join again
- [Flow builder](builder.md): the Switch on the canvas and in the right-hand panel
- [Run screen](run-screen.md): what a run with a switch shows
- [API reference](../api/reference.md): `progress.switches` and skipped outputs
