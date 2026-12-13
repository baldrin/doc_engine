# Run a step only if

A step can be set to run only when an earlier step's result says so. This page explains what that does, how to
set it up in the builder, what a run looks like when the step does not run, and what a caller receives. It is for
people who build flows.

**On this page**

- [What it does](#what-it-does)
- [Set it up](#set-it-up)
- [The rule](#the-rule)
- [What happens when the step does not run](#what-happens-when-the-step-does-not-run)
- [What it is not](#what-it-is-not)

> **Not yet confirmed:** this has been tested against the fake gateway only, not on a real model.

## What it does

A step normally runs as soon as what it works through is ready. With a **Run only if** connection, it also waits
for one other step, the step that decides, and looks at that step's result first.

- If the rule holds, the step runs as usual.
- If the rule does not hold, the step makes no calls and costs nothing. It is reported as **not run**, with the
  reason in words.

The run always finishes. A step that did not run is not a failure.

**Example.** A fax is checked page by page, and a step named Decide gives a route. A step named Look up the drugs
is slow and only needed for faxes that are not urgent. Connect Decide to Look up the drugs with **Run only if**
and the rule `route` **not equals** `URGENT`. Urgent faxes skip the lookup; the others get it.

## Set it up

1. Give the step that decides a **Schema** output, with the field the rule will look at.
2. Connect the step that decides to the step it decides for: drag from its right dot to the other step's left dot.
   The step must already have the connection it works through, so the new connection becomes a reference.
3. Right-click the new connection and choose **Run only if…**. The connection is redrawn in gold with long and
   short dashes, labelled **Run only if**.
4. The step's **Input** tab opens. Under **Run only if**, choose the field, the comparison and the value.

A step takes one **Run only if** connection. To remove it, click the cross on its row, or right-click the
connection and choose **Delete connection**. **Make reference** turns it back into a reference: the step then
always runs and is handed the other step's output.

## The rule

The rule has the same parts as the rule of a [Filter](instructions.md):

| Part | What it is |
|---|---|
| Field | A field of the deciding step's schema. Not a table. |
| Comparison | equals, not equals, in, contains, is true, is false, greater than, less than |
| Value | What to compare with. It can be a [value input](value-inputs.md), written `{{Name}}`, so a caller sets it for each run. |

When the step that decides made several calls, because it reads the file a few pages at a time, there are
several results. **Any result** runs the step when at least one of them matches. **Every result** runs it only
when all of them match. With one result the two are the same.

If the step that decides produced no result at all, the rule does not hold and the step does not run.

## What happens when the step does not run

| | |
|---|---|
| The step itself | Makes no calls. It is marked **Not run** on the [Run screen](run-screen.md); hover over it for the reason. |
| Steps that work through it | Do not run either, and say why, naming the rule that started it. |
| Outputs fed by any of those | Are reported as not written, with the same reason. On the [Results screen](results-screen.md) the output's tab says so. |
| A step that only takes it as a reference | Still runs. Its reference is empty, so say in that step's prompt what to do when the reference is empty. |
| The run | Finishes as complete. The end card counts outputs that are ready and outputs that were not written. |

A caller of the [API](../api/README.md) always receives every output of the flow. One whose step did not run has
`"skipped": true`, a `"reason"` and no items. In the job's status, such a step has the status `skipped`.

The estimate in the builder counts a step with a **Run only if** connection as if it runs. It is the most a run
can cost, not what every run will cost.

## What it is not

- It decides for a whole step. It cannot stop a step part of the way through its pages. To save work on a long
  file, let a quick step decide first, and put **Run only if** on the slow one.
- It takes one rule. Two rules joined by "and" or "or" are not available.
- There is no "otherwise". Two steps with opposite rules do that: one with `route` equals `URGENT`, the other
  with `route` not equals `URGENT`.
- It is not a [Filter](instructions.md). A Filter decides item by item which pages go on to the next step. This
  decides once, for the step as a whole.
