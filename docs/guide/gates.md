[Documentation](../README.md) › [User guide](README.md) › Gates

# Gates

A gate is a block that sends a flow one of two ways, depending on what an earlier step found. This page explains what a gate does, how to add and set one, the three ways to use it, what a run and its results look like, and what a caller receives. It is for people who build flows.

**On this page**

- [What a gate does](#what-a-gate-does)
- [Add a gate](#add-a-gate)
- [The rule](#the-rule)
- [Any result or every result](#any-result-or-every-result)
- [Three ways to use a gate](#three-ways-to-use-a-gate)
- [What the step on an exit receives](#what-the-step-on-an-exit-receives)
- [When neither exit runs](#when-neither-exit-runs)
- [When a step fails before the gate](#when-a-step-fails-before-the-gate)
- [What a run looks like](#what-a-run-looks-like)
- [What a caller receives](#what-a-caller-receives)
- [The estimate](#the-estimate)
- [Problems the builder reports](#problems-the-builder-reports)
- [A flow to study](#a-flow-to-study)
- [What a gate is not](#what-a-gate-is-not)

> **Not yet confirmed:** gates have been tested against the fake gateway only, not on a real model.

> **Note:** The gate replaces the **Run only if** connection of an earlier version. A flow that still holds such a connection is reported as a problem: delete the connection, then add a gate after the step whose result decides.

## What a gate does

A gate has one line in and two exits, named **If** and **Otherwise**.

- The line in comes from a step. The gate tests one rule on that step's result.
- When the rule is met, the gate takes the **If** exit. When it is not met, the gate takes the **Otherwise** exit. **Otherwise** is always the exact opposite of **If**, so exactly one exit runs.
- The steps behind the exit that was not taken do not run. They make no calls and cost nothing. Each is reported as **not run**, with the reason in words.

A gate makes no model call and adds no cost. It changes nothing in the data: it hands on what the step before it produced. The run always finishes. A step that did not run is not a failure.

**Example.** A fax is checked page by page by a step named Check each page, which gives each page an `urgency`. A gate named Any page urgent? has the rule `urgency` **equals** `URGENT`. A step named Urgent note is on its **If** exit and a step named Routine summary is on its **Otherwise** exit. A fax with an urgent page gets the note. Every other fax gets the summary.

> **Screenshot to add:** `images/builder-gate.png`. The canvas of the flow "Fax triage with a gate": the step Check each page, the gate block with its If and Otherwise dots, a step on each exit, and the step Routing slip with a dotted reference line from each of them.

## Add a gate

1. Give the step that decides a **Schema** output, with the field the rule will look at. See [Steps](steps.md).
2. Add the gate. In the [library](builder.md#the-library), under **Branching**, drag **Gate: If / Otherwise** onto the canvas, or click it. The quick add dialog (`/`) has it too.
3. Connect the step to the gate: drag from the step's right dot to the gate's left dot. A gate takes exactly one line in.
4. Select the gate. In the right-hand panel, under **Take the If exit when**, choose the field, the comparison and the value.
5. Connect the exits. The gate has two dots on its right, labelled **IF** and **OTHERWISE**. Drag from a dot to the step that should run on that exit.

The line from an exit to a step is an ordinary line. Its label starts with the exit, for example **If · Reduce**. Select it to set its instruction and what each call receives, as for any other line into a step. To move a line to the other exit, select the step and use **Leaves** *gate* **by** on its **Input** tab, or right-click the line and choose **Move to the Otherwise exit** (or **If**).

## The rule

A gate holds one rule. It has the same parts as the rule of a [Filter](instructions.md#filter), and the builder checks it in the same way.

| Part | What it is |
|---|---|
| Field | A field of the schema of the step before the gate. Not a table. |
| Comparison | equals, not equals, in, contains, is true, is false, greater than, less than |
| Value | What to compare with. It can be a [value input](value-inputs.md), written `{{Name}}`, so a caller sets it for each run. |

## Any result or every result

The step before the gate may have made several calls, for example one per page. It then has several results. The setting **When** *step* **gave several results** says how they are read.

| Setting | The If exit is taken when |
|---|---|
| **Any result** (the default) | At least one result matches the rule. |
| **Every result** | Every result matches the rule. |

In both cases **Otherwise** is taken when **If** is not. With one result the two settings are the same.

The gate hands on every result of the step before it, not only the ones that matched. To pass on only the matching items, set the line that leaves the exit to [Filter](instructions.md#filter).

## Three ways to use a gate

| Use | How to draw it | What happens |
|---|---|---|
| Stop or allow | A step on the **If** exit only. | When the rule is met, the step runs. When it is not, nothing runs on that side. |
| Redirect | A step on each exit. | One of the two steps runs, never both. |
| Join again | A step on each exit, and a later step that takes both as [references](several-files.md#references). | The later step runs whichever exit was taken. |

An exit may have several lines leaving it: every step on the exit that is taken runs. An exit with no line is allowed.

**Joining again.** A step that only *references* a step that did not run still runs. Its reference is empty: the model is sent the reference with the text `(this step produced no output)`. So a step that references both branches receives the output of the branch that ran and an empty reference for the other. Say in that step's prompt what to do with the empty one. The joining step needs its own input to work through, for example the step before the gate.

## What the step on an exit receives

A step on an exit receives the data of the step before the gate, exactly as if the line had been drawn from that step directly. The gate adds nothing and removes nothing.

Each line that leaves an exit has its own settings, on the **Input** tab of the step it goes into:

- its own **Instruction**: **Map**, **Reduce** or **Filter**;
- its own **What each call receives**: **Earlier outputs**, **Their pages** or **Both**.

So the step on **If** can read the earlier outputs in one call, while the step on **Otherwise** reads the pages themselves a few at a time.

## When neither exit runs

A gate can only test its rule when the step before it produced a result. In these cases the rule cannot be tested, and **neither** exit runs:

| Case | What is reported |
|---|---|
| The step before the gate did not run, because the [Filter](instructions.md#when-a-filter-keeps-nothing) into it kept nothing. | The gate **took neither exit**, because that step did not run. The reason gives the Filter's rule and the count. |
| The step before the gate did not run, because it is behind the exit another gate did not take. | The gate **took neither exit**, because that step did not run. |
| The step before the gate finished without a single result. | The gate **took neither exit**, because that step produced no result to test. |

Every step behind both exits is then marked as not run, with that reason. The gate does not take **Otherwise** in these cases: that would say the rule was tested and not met. The run still finishes as complete.

### When a step fails before the gate

A step fails when a call of it fails for good, after the retries are used up: the gateway could not be reached every time, the reply was cut off at the step's token limit, the reply was not valid JSON every time, or the model declined the request. That fails the job, as it does in any flow.

A gate that had not decided by then is not shown as **Neither exit**, and the steps behind it are not shown as **Not run**. They did not run because the job failed, so they are marked **failed**, like every other block after a failed step:

| Block | What is reported |
|---|---|
| The step that failed | **Failed**, with its error. |
| The gate | **Failed**, with a reason that names the step that failed and gives its error, for example `Did not run, because Classify page failed: Invalid reply: the reply did not match the output schema`. |
| Every step and output behind either exit | **Failed**, with the same reason. |

The reason always names the step that really failed. When the job fails at another step while the step before the gate is still at work, the gate's reason names that other step.

The job has failed, so it returns no results. A job that is cancelled is different: its gate and the steps behind it are marked **cancelled** with the rest.

## What a run looks like

| | |
|---|---|
| The gate | On the [Run screen](run-screen.md) the gate reads **Took If** or **Took Otherwise**, with the reason under it, for example `Check each page: urgency is URGENT was so for 2 of 30 results, and the rule needs at least one`. The exit not taken is struck through. A gate that could not test its rule reads **Neither exit**. A gate of a run that failed before it could decide reads **Failed**, with the step that failed under it. |
| The event feed | One line when the gate decides: *gate* **· took If:** and the reason. |
| Steps on the exit not taken | Make no calls. They are marked **Not run**; hover over one for the reason, which names the gate and the exit it took. Their lines read `exit not taken`. |
| Steps that work through one of those | Do not run either, and say why, naming the gate that started it. |
| Outputs fed by any of those | Are reported as not written, with the same reason. On the [Results screen](results-screen.md) the output's tab says so. |
| A step that only takes one of those as a reference | Still runs, with an empty reference. |
| The run | Finishes as complete. The end card counts outputs that are ready and outputs that were not written. |
| The Results screen | Above the outputs, one line per gate: **Gate** *name* **took If** (or **Otherwise**, or **neither exit**), and the reason. |
| The cost | The cost of a finished run is the cost of the calls that were made. Nothing is added for the gate or for the branch not taken. |

> **Screenshot to add:** `images/run-screen-gate.png`. The Run screen of a finished run of "Fax triage with a gate": the gate reading "Took If" with its reason, the step on the Otherwise exit dashed and marked "Not run", and the end card counting one output not written.

## What a caller receives

A caller of the [API](../api/README.md) always receives every output of the flow.

- In the job's **status**, `progress.gates` lists each gate with its `status`, the `exit` it took (`"if"`, `"otherwise"`, or `null`) and the `reason`. A step that did not run has the status `skipped` and a `reason`.
- When the job **failed** before a gate could decide, that gate has the status `failed`, the exit `null`, and a `reason` that names the step that failed. The steps behind its exits have the status `failed` and the same `reason`. A failed job returns no results.
- In the job's **results**, an output on the branch not taken has `"skipped": true`, a `"reason"` and no items. `gates` repeats the list from the status.

See [API reference](../api/reference.md).

## The estimate

Which exit a gate takes is not known before a run. The estimate shown before a run counts everything before the gate plus the **dearer** of its two branches, not both. It is the most a run should cost, so the builder shows it as `at most about $0.30` and adds `1 gate, dearer branch counted`.

With no block selected, the right-hand panel lists each gate with the cost of each exit and the one that is counted. In **Estimate by step**, a step on the branch that is not counted is shown faded, marked **(not counted)**. With the gate selected, its panel shows the same two figures.

A step that takes a branch as a reference is estimated as if that branch ran. See [Estimates](../how-it-works/estimates.md#gates).

## Problems the builder reports

| Message | What to do |
|---|---|
| *Gate* **has no line in. Connect the step whose result it tests.** | Connect a step to the gate's left dot. |
| *Gate* **has 2 lines in. A gate takes one, from the step whose result it tests.** | Remove the extra lines. |
| *Gate* **tests a field, so the step before it needs a schema output.** *Step* **has a text output.** | Give that step a **Schema** output, or move the gate to a step that has one. |
| *Gate* **must come after a step with a schema output, because its rule tests a field of that step's result.** | The line in comes from a file or from another gate. Connect a step. |
| *Gate* **needs a rule.** | Choose the field. |
| *Gate* **uses a field** *step* **does not output.** | The field was renamed or removed. Choose a field of the step's schema. |
| *Gate* **uses the field** *name***, which is a table.** | A rule looks at a single value. Choose another field. |
| *Gate* **needs a value to compare with.** | Give the value, or choose **is true** or **is false**. |
| *Output* **is fed by a gate.** | An exit leads to a step. Put a step on the exit and connect that step to the output. |
| *Step* **cannot use a gate as a reference.** | A gate has no output of its own. Reference the step before it, or a step on one of its exits. |
| *Gate* **goes nowhere.** (a warning) | Connect a step to one of its exits. |

## A flow to study

The repository holds a flow that uses a gate with a step on each exit and a later step that references both: `samples/gate/fax-triage.flow.json`. It is not installed as a sample flow. To try it, choose [**Import**](flows-screen.md#import-a-flow) on the Flows screen and select that file. It runs on the sample file **Prior authorization record (fictional).pdf**.

| Block | What it does |
|---|---|
| **Check each page** | One call per page. Schema output with `urgency`, one of `URGENT` or `ROUTINE`. |
| **Any page urgent?** | The gate. Rule: `urgency` equals `URGENT`, with **Any result**. |
| **Urgent note** | On **If**. One call over the page checks (**Reduce**, **Earlier outputs**). |
| **Routine summary** | On **Otherwise**. One call over the pages themselves (**Reduce**, **Their pages**). |
| **Routing slip** | Works through **Check each page** and references both branches. Its prompt says that one of the two references is empty. |

It has three outputs. One of **Urgent note** and **Routine summary** is not written in every run.

One installed sample flow uses a gate as well:
[**Medical record summary, screened**](flows-screen.md#medical-record-summary-screened). Its gate has nothing
on the **If** exit, so a run stops there, and a Filter on the line that leaves the **Otherwise** exit. The gate
and the Filter test the same field. An output in front of the gate is written however the run ends.

## What a gate is not

- It decides for whole steps. It cannot stop a step part of the way through its pages.
- It holds one rule. Two rules joined by "and" or "or" are not available. Until they are, let the step before the gate work the answer out and give it as one field.
- It has two exits, not more.
- Its rule tests a field of a step's result. It cannot test a [value input](value-inputs.md) by itself, though a value input can be the value the field is compared with.
- It takes one line in, and that line cannot be a reference.
- It is not a [Filter](instructions.md#filter). A Filter decides item by item which pages go on to the next step. A gate decides once, for everything behind an exit.

## See also

- [Instructions](instructions.md): Map, Reduce and Filter, which a line leaving an exit carries like any other line
- [Several files in one flow](several-files.md#references): references, which is how two branches join again
- [Flow builder](builder.md): the gate in the library, on the canvas and in the right-hand panel
- [Run screen](run-screen.md): what a run with a gate shows
- [API reference](../api/reference.md): `progress.gates` and skipped outputs
