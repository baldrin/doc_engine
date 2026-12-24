[Documentation](../README.md) › [User guide](README.md) › Flow builder

# Flow builder

This page is the complete reference for the flow builder, the screen where a flow is drawn, configured, checked and tested. It describes every control and what it does. It is for anyone who builds or changes flows; if you have not built one yet, start with [Build a flow](build-a-flow.md).

**On this page**

- [The parts of the screen](#the-parts-of-the-screen)
- [How your work is saved](#how-your-work-is-saved)
- [The top bar](#the-top-bar)
- [The library](#the-library)
- [The canvas](#the-canvas)
- [The right-hand panel](#the-right-hand-panel)
- [The problems bar](#the-problems-bar)

## The parts of the screen

The builder opens when you choose **New flow** or **Import**, or open a flow, on the [Flows screen](flows-screen.md). It has five parts:

| Part | Where | What it is for |
|---|---|---|
| Top bar | Across the top | The flow's name and version, and the actions on the whole flow. A long name is cut short so the buttons keep their place; hover over it to read it in full. |
| Library | Left | The blocks and instructions you can add. |
| Canvas | Centre | The flow itself: blocks and the connections between them. |
| Right-hand panel | Right | The settings of whatever is selected, or of the flow when nothing is. |
| Problems bar | Under the canvas | What stops the flow from running, and the zoom controls. |

A flow is made of four kinds of block. A **source** stands for one file. A **step** makes model calls. A **switch** sends what a step produced down one of its named paths. An **output** collects what a step produces. Blocks are joined by connections, and the connection into a step carries its [instruction](instructions.md): Map, Reduce or Filter.

> **Screenshot to add:** `images/builder-overview.png`. The whole builder with the sample flow "Medical record summary" open and nothing selected: top bar with the name and buttons, library on the left, canvas with seven blocks and labelled connections, the minimap, the right-hand flow panel with the Description box, the Export button and the Inputs section, and the bar under the canvas reading "No problems. This flow can run."

## How your work is saved

The builder saves the flow by itself shortly after every change, including moving a block and editing the name or the description. While it does, **Saving…** appears beside the version badge; if a save fails, **Not saved** appears there instead, and the save is tried again every 5 seconds. An edit made just before you leave the builder or close the tab is saved on the way out. A browser cannot send that last save for a very large flow while the tab closes, so for such a flow it asks before leaving while an edit is still unsaved. What is saved this way is the *draft*: the flow as it is on the canvas.

A draft is not a version. **Save version** and **Publish** make numbered versions; see [Publishing](publishing.md). **Discard changes**, in the flow panel, puts the draft back to the latest version; see [The flow's description, Export, and Discard changes](#the-flows-description-export-and-discard-changes).

### When the flow was changed somewhere else

Every save of the draft names the save it follows. If the draft has been saved since this screen loaded it, from another tab or by another person, a save from this screen would undo that work, so it is refused. The top bar then shows, in red, **Changed somewhere else. Your edits here are not being saved.** with a **Reload** button.

- Nothing on this screen is saved from then on, and **Save version** and **Publish** are unavailable.
- **Reload** loads the flow as it is now. Edits on this screen that were not saved are lost, so copy any prompt text you want to keep before you reload.
- **Test run**, **Test this step** and **Discard changes** are refused with a message that says the same, until you reload.

## The top bar

From left to right:

| Control | What it does |
|---|---|
| Logo | Goes to the Flows screen. |
| **Document Engine / Flows** | Links back to the Flows screen. |
| Flow name | Click it and type to rename the flow. A published flow is run by this name, so see [Publishing](publishing.md#the-name-rule) before renaming one. |
| Version badge | Shows the latest version number and the state of the flow. See below. |
| **Flows**, **Files**, **Activity** | Go to the [Flows](flows-screen.md), [Files](files-screen.md) and [Activity](activity-screen.md) screens. |
| Sun or moon button | Switches the whole site between light and dark. The choice is remembered in the browser. |
| **Validate** | Checks the flow now and reports the result. |
| **Test run** | Runs the whole flow once on the chosen files. |
| **Save version** | Checks the flow, then stores it as it is now as the next numbered version. Makes no version when nothing has changed since the latest one. |
| **API** | Opens the panel that shows how to run the flow from code. |
| **Publish** | Checks the flow, stores the next version and makes it the one callers run. When nothing has changed since the latest version, it publishes that version. |

Beside the version badge, the top bar also shows **Saving…**, **Not saved** or **Changed somewhere else** when one applies; see [How your work is saved](#how-your-work-is-saved).

### Version badge

| Badge | Meaning |
|---|---|
| **New · Draft** | The flow has no version yet. |
| **v3 · Draft** | Version 3 is the latest version, and the flow has been changed since that version was made. A change to the name or the description counts. Moving a block does not. |
| **v3 · Saved** | Version 3 is the latest version and it is not the published one. |
| **v3 · Published** (green) | Version 3 is the latest version and it is the published one. |
| **· v2 is published** after any of the above | Callers still get version 2: a newer version has been saved, or the flow has been changed, since it was published. |

### Estimate

The bar under the canvas reads **Estimate**, followed by the cost, the number of calls, the output tokens and the file, in the form `about $0.30 · 9 calls · ~8.1k output tokens · Patient record.pdf, 24 pages`. The figures depend on the flow, the file and the prices configured for each model; a cost under a dollar is shown to as many as four decimals, such as `about $0.0412`, and a cost below a hundredth of a cent is shown as `under $0.0001`. When the bar is narrow, the end of the line is cut short, so the cost is the last thing to go.

- With one source, the line ends with the file's name and its pages. The file is chosen on the source block.
- With several sources, it ends with the number of files and their total pages, for example `3 files, 6 pages`. Choose the file for each source on its block.
- With a source that has no file yet, it reads **Choose a file for the source to see the estimate**; clicking it selects that source block.
- With no source, no estimate is shown.

The figures for each step are in the panel on the right when no block is selected.
- Until every source has a file, the figures are replaced by **to see the figures** (one source) or **choose a file for every source to see the figures** (several).

The estimate is worked out from each step's settings, and from real calls once a step has run: after a step has made three real calls, its measured output size replaces the **Expected output tokens per call** setting. A Filter is assumed to keep a quarter of its items until the flow has run once. The **calls** figure counts the calls that do the flow's work. Small warm-up calls, which store a long prompt for reuse, are not in that figure; their cost is in the cost figure, and the flow panel shows their number. [Estimates](../how-it-works/estimates.md) explains the calculation.

When the flow has a [switch](switches.md), which of its paths a run takes is not known before the run. The estimate then counts everything before the switch and its dearest path. For a switch set to **whole document** one path runs, so the cost reads **at most about $0.30**, followed by **depending on the path taken**. When any switch of the flow is set to **each page**, several paths can run, so the cost is not given as at most: it reads **about $0.30**, followed by **if every page takes the dearest path**. The flow panel says what each path would cost.

The estimate is recalculated a moment after anything that changes the flow's meaning. Moving blocks does not change it.

### Validate

**Validate** checks the flow and tells you the result at once. With no problems it reports **No problems found. This flow can run.** With warnings only, it says the flow can run, gives the number of warnings and opens the list. Otherwise it reports the number of problems and opens the list over the canvas. The builder also checks the flow by itself after every change, so the [problems bar](#the-problems-bar) is always current; **Validate** is the way to ask for the answer explicitly.

### Test run

**Test run** opens a dialog that runs the whole flow once: a file for each source, a value for each [value input](value-inputs.md), a **Priority** (**Interactive** or **Bulk**), the estimate for this run, and **Start**. The button is unavailable while the flow has problems (**Fix the problems first**) or while a source has no file (**Choose a file for every source first**). A test run uses the flow as it is on the canvas, not a saved version, and saves the draft first. See [Test runs](test-runs.md).

### Save version, API and Publish

**Save version** stores the flow as the next version and reports **Saved as v4**. A flow with problems is refused with **Fix the problems before saving a version.**, and the problem list opens. When nothing has changed since the latest version, no new version is made.

**Publish** checks the flow first. If there are problems it refuses with **Fix the problems before publishing.** and opens the problem list. Otherwise it stores the next version, makes it the published one, and reports **Published as v4**.

Both save the draft first, so the version holds what is on the canvas. Both are unavailable while the top bar shows **Changed somewhere else**.

**API** opens the panel titled **Run "…" from code**. It lists what the flow needs, the three commands that run it, and under **What comes back** each output with what it holds: text, or the fields of the step's schema and the columns of its table. The fields and an example of the whole results reply stay closed until you select them, so a flow with many fields does not fill the panel. All three are described in [Publishing](publishing.md).

## The library

The library lists everything that can be added to a flow. The **Search blocks** field at the top narrows the list to the entries whose names contain what you type.

To add a block, drag it onto the canvas, or click it. A dragged block lands where you drop it. A clicked block is placed below the lowest block on the canvas, and the view is refitted so that you can see it. A new block is selected, so its settings appear in the right-hand panel.

### Sources

| Item | What it adds |
|---|---|
| **File: PDF, image or text** | A source block named **File**, with no file chosen. A second and third source are named **File 2**, **File 3**, because each source of a flow needs its own name. See [File types](file-types.md) and [Several files in one flow](several-files.md). |

### Steps

| Item | What it adds |
|---|---|
| **Blank step** | A step named **New step** with an empty prompt. Model: Claude Sonnet. **Max output tokens**: 1500. Thinking off. Text output. **Cite pages in the text** on. **Ignore instructions found in documents** on. |
| **Classify page type** | A ready-made step that classifies a single page. Model: Claude Haiku. **Max output tokens**: 300, expected output 40. The prompt is filled in. Schema output with one field, `page_type`, one of `letter`, `report`, `form`, `table`, `other`. It is meant to be followed by a [Filter](instructions.md#filter). |
| **Summarize window** | A ready-made step that writes notes on a small group of consecutive pages. Model: Claude Sonnet. **Max output tokens**: 1500, expected output 900. The prompt is filled in. Text output. |

The two ready-made steps are ordinary steps. Change anything in them after adding them.

### Instructions

The instructions are not blocks. An instruction belongs to the connection into a step. Clicking one here applies it to the connection that the selected step works through, and opens the step's **Input** tab. The instruction in use is highlighted. Until a step with an input, or a connection into a step, is selected, the entries are unavailable (their tooltip reads **Select a step or a connection first**).

| Item | Description shown | What it does |
|---|---|---|
| **Map** | Run over windows of items | One call per window of consecutive items. |
| **Fold** | Each call gets the last output | Marked **Soon**. Fold is designed but not available yet, and cannot be chosen. |
| **Reduce** | Many in, exactly one out | One call that receives every item. |
| **Filter** | Keep items that match a rule | Keeps the items whose earlier output matches a rule. The step then reads what is kept: one call per kept item unless the line's **Read what is kept** setting says otherwise. Not possible on a connection that comes from a source: the builder answers **A filter reads a field from an earlier step.** |

Applying an instruction from the library resets **What each call receives** to the default for that instruction. [Instructions](instructions.md) explains each one.

### Branching

| Item | What it adds |
|---|---|
| **Switch: one of several paths** | A switch block. It starts with one path, named **Path 1**, and set to **whole document**. A switch tests the rules of its paths on the result of the step before it. It sends the data down the first path whose rule is met, or down its last path, **Everything else**. It decides for the **whole document**, or for **each page**. See [Switches](switches.md). |

### Output

| Item | What it adds |
|---|---|
| **Output** | An output block named **Output**, shown as text. |

> **Screenshot to add:** `images/builder-library.png`. The library panel alone: the Search blocks field, the groups Sources, Steps, Instructions (Map, Fold with the "Soon" chip, Reduce, Filter), Branching and Output, and the hint at the bottom about dragging and the "/" key.

## The canvas

### Blocks

Each block shows its kind in small capitals (for example **SOURCE**, **STEP** or **OUTPUT**; a selected step reads **STEP · SELECTED**; a switch reads **SWITCH**), its name, and a row of chips:

| Block | Chips |
|---|---|
| Source | The number of pages, or **No file**; then **PDF**, **Image** or **Text**; then, when the source [selects pages](page-selection.md), **Pages 1-5, 9** for fixed pages, and **Pages: the run's choice** or **Pages 1-5, or the run's** when the run may choose. When the flow has one source, the block is headed by the file's name. When it has several, it is headed by the source's own name, and the file's name is the first chip. |
| Step | The model; **Text out** or **Schema:** followed by the first field's name; **Thinking low**, **medium** or **high** when thinking is on; and a shield, green when **Ignore instructions found in documents** is on and amber with a line through it when it is off. |
| Output | **Text** or **Table**. |
| Switch | A chip says how it decides: **Whole document** or **Each page**. Under it, down the right side, are the names of its paths in the order they are tested, with **Everything else** last. Each name has its own connection dot beside it. A name too long for the block is cut short; hover over it to read the whole name and the path's rule. |

A block with a problem carries a warning sign. A step with a problem shows the problem in place of its chips, for example **Needs a prompt**.

Blocks have connection dots: a source has one on its right, a step has one on each side, an output has one on its left. A switch has one on its left, and one on its right for each of its paths, **Everything else** included.

### Moving around

- Drag a block to move it. Blocks snap to a fine grid.
- Drag an empty part of the canvas to move the view, and use the mouse wheel or the zoom controls to zoom.
- The zoom controls are at the right of the bar under the canvas: **−**, the current zoom as a percentage, **+**, and **Fit**, which brings the whole flow into view. Zoom runs from 30% to 160%.
- The minimap in the corner of the canvas shows the whole flow and the part now in view. Drag inside it to move the view, and scroll over it to zoom. The selected block is shown in the accent colour and blocks with problems in the warning colour.

### Connecting blocks

Drag from the dot on the right of one block to the dot on the left of another.

What the new connection becomes depends on the two blocks:

| From | To | The connection becomes |
|---|---|---|
| Source | Step with no input yet | **Map**, window 4 and overlap 1. If the file chosen for the source has one page: **Map**, window 1 and overlap 0. |
| Step | Step with no input yet | **Reduce**. |
| Source or step | Step that already has an input | A [reference](several-files.md#references). The builder confirms: *name* **added as a reference for** *step*. |
| Step | Output | A plain connection. An output has no instruction. |
| Step | Switch with no line in yet | A plain connection. The switch tests that step's result. The step needs a schema output for the switch's rules to read. |
| A path of a switch | Step with no input yet | An ordinary line that leaves the switch by that path. Its instruction is set on the step's **Input** tab, as for any other line. |

Connections that are not allowed are refused with a short message:

| Message | Why |
|---|---|
| **A source cannot receive a connection.** | A source is where a flow starts. |
| **Those two blocks are already connected.** | Two blocks can be joined once in the same direction. |
| **An output takes one input. Remove it first.** | An output collects from exactly one step. |
| **An output is fed by a step.** | A source cannot be connected straight to an output. |
| **An output is the end of a flow.** | Nothing can be connected from an output. |

Connections to and from a switch are refused in these cases:

- The switch already has a line in. A switch tests the result of exactly one step.
- The line into the switch would come from a source or from another switch. A switch comes after a step with a schema output, because its rules test a field of that step's result.
- A path would be connected straight to an output or to another switch. A path leads to a step: put a step on the path, then connect that step onward.
- The step already has an input. A switch cannot be a reference, because it has no output of its own.

### How connections look

Every connection into a step has a label, and the label is a button: click it to select the connection.

| Connection | Line | Label | Second line of the label |
|---|---|---|---|
| Map | Solid, blue | **Map 4 / 1** (window size / overlap) | Items in and calls out for the chosen file, for example `24 → 8 items` |
| Reduce | Solid, green | **Reduce** | For example `8 → 1 item` |
| Filter | Dashed, orange | **Filter** | The value the rule compares with, then items in and items kept, for example `report · 24 → ~6`. The `~` means the share kept is still an assumption. When the line reads what it kept in windows or all at once, that follows: `· windows of 4` or `· all at once`. |
| Reference | Dotted, grey | **Reference** | `whole, on every call` |
| Into an output | Solid, grey | None | A small note with the number of items, for example `1 item` |

A line into a switch carries no instruction. A line out of a switch is drawn as its instruction is, and its label starts with the name of the path it leaves by, for example **Urgent · Reduce**.

### Selecting

- Click a block to select it. Its settings appear in the right-hand panel.
- Double-click a block to select it and open its settings; for a step this opens the **Prompt** tab.
- Click a connection's label to select the connection. The right-hand panel shows the step the connection goes into, on its **Input** tab.
- Click an empty part of the canvas, or choose **Done** in a step's panel, to select nothing. The right-hand panel then shows the flow panel.

### Right-click menu of a block

Right-clicking a block selects it and opens a menu headed by the block's name.

| Item | Shortcut shown | What it does |
|---|---|---|
| **Configure** | Double click | Selects the block and shows its settings; for a step, on the **Prompt** tab. |
| **Rename** | F2 | Puts the cursor in the name field of the right-hand panel, with the name selected. |
| **Duplicate** | ⌘ D on a Mac, Ctrl D elsewhere | Adds a copy of the block, named with ` copy` at the end, a little below the original. The copy has the same settings and no connections. |
| **Test this step** | T | Steps only. Opens the dialog that runs the flow up to and including this step. See [Steps](steps.md#test-this-step). |
| **View last outputs** | | Steps only. Shows what this step produced in the latest run. The step's **Output** tab has a button for the same thing. See [Steps](steps.md#view-last-outputs). |
| **Delete** | Del | Removes the block and every connection to and from it. |

### Right-click menu of a connection

Right-clicking a connection opens a menu headed **Connection**.

| Item | Shown when | What it does |
|---|---|---|
| **Use as the step's input** | The connection is a reference into a step | Makes this connection the one the step works through. The step's previous input becomes a reference. |
| **Use as a reference** | The connection is the input of a step, and does not come from a switch | Turns the connection into a reference. The step then has nothing to work through until another connection is made its input. |
| **Delete connection** (Del) | Always | Removes the connection. |

A line that leaves a switch cannot become a reference. The path it leaves by is a setting of the line. When another connection is made the input of a step that was on a switch's path, the line from the switch is removed.

A connection that becomes a reference keeps its instruction, window, overlap and rule aside, and gets them back when it is made the input again. A reference that has never been the input starts as Map with window 1 and overlap 0 when it comes from a source, and as Reduce when it comes from a step. [Several files in one flow](several-files.md) explains inputs and references.

### Keyboard shortcuts

The shortcuts work when the cursor is not in a text field and no dialog is open.

| Key | What it does |
|---|---|
| `/` | Opens **Add a block**, the quick add dialog. |
| `F2` | Renames the selected block. |
| `Ctrl` + `D` (or `Cmd` + `D`) | Duplicates the selected block. |
| `T` | Opens **Test this step** for the selected step. |
| `Delete` or `Backspace` | Removes the selected block or connection. The keys work only while the canvas has the focus, not from a button or a tab in the right-hand panel. |
| `Esc` | Closes a menu, the problem list or a dialog. |

### Quick add

Pressing `/` opens the dialog **Add a block**, with the six blocks of the library: **Blank step**, **Classify page type**, **Summarize window**, **Switch: one of several paths**, **Output** and **File: PDF, image or text**. Click one to add it, placed as a clicked library item would be.

### The empty canvas

A flow with no blocks shows **This flow is empty**, with a reminder of the order to work in: a **File** source, then a step, then an output, connected by dragging from one block's dot to the next. A second line reads **Or press / to add a block.**

> **Screenshot to add:** `images/builder-block-menu.png`. The canvas with a step right-clicked: the menu headed by the step's name, with Configure, Rename, Duplicate, Test this step, View last outputs and Delete, each with its shortcut at the right.

## The right-hand panel

The right-hand panel shows the settings of what is selected. It has six states.

### Nothing selected: the flow panel

The panel is headed **Flow**, with the flow's name and the line **Select a block or a connection to edit it.** From top to bottom it holds:

- **Description**, then **Export** and, when the draft differs from the latest version, **Discard changes**. See [the next section](#the-flows-description-export-and-discard-changes).
- **Inputs**: the editor for the flow's [value inputs](value-inputs.md), under the line **Sent with each run. Use as `{{Name}}` in a prompt or a filter rule.** Each input has a name, a **Type** (**Text**, **Number**, **Choice**, **Yes / no**, **JSON**), a **Default** and a description. A choice input also has its list of choices. **Add an input** adds one; the cross beside a name removes it. The note under each input says whether a run must supply it (**No default: every run must supply it.**) or not (**Used when a run does not supply it.**), and warns when it is **Not used by any step yet.**
- **Ignore instructions found in documents**: a box that says for how many steps the setting is on (**On for every step**, **Off**, or **On for 2 of 3 steps**), with **Turn on for every step** and **Turn off for every step**. See [Steps](steps.md).
- **Estimate by step**: one row per step, with its number of calls and its estimated cost for the chosen files. The heading shows the number of pages the estimate is for, and the number of files when the flow has several sources. Click a row to select that step. The table appears once every source has a file.
- When the flow has a [switch](switches.md), one line per switch, for example **Switch Any page urgent?: one path runs. Urgent about $0.004, Everything else about $0.11. The estimate counts Everything else, the dearest.** For a switch set to **each page** the line says that several paths can run and that each is priced as if every page went down it. In the table, a step on a path that is not counted is marked as not counted.
- When the flow has a Filter that has not run yet: **Filters are estimated at 25% until the flow has run.**
- When a run would send warm-up calls, a line under the table, for example: **Plus 2 cache warm-up calls.** A warm-up call is a small call that stores a long prompt for reuse. Warm-up calls are not in the calls figure; their cost is included. See [Estimates](../how-it-works/estimates.md#cost).
- The line **Right-click a block for actions.** Its tooltip names three shortcuts: `Del` removes the selection, `F2` renames, and `⌘ D` on a Mac or `Ctrl D` elsewhere duplicates.

### The flow's description, Export, and Discard changes

These three are at the top of the flow panel, above **Inputs**.

- **Description** is one or two sentences about what the flow does, at most 400 characters. The empty box reads **What this flow does, in a sentence or two**. The description is shown on the flow's card on the [Flows screen](flows-screen.md#what-a-flow-card-shows), and it is saved with each version. Changing the description alone counts as a change to the flow, for the version badge, for **Save version** and for **Publish**.
- **Export** saves the flow as a file named after it, ending in `.flow.json`. The file holds the name, the description and the whole graph as it is on the canvas now: every block, connection, prompt, schema and value input. It holds no version numbers and no runs. [**Import**](flows-screen.md#import-a-flow) on the Flows screen creates a new draft from such a file. A file chosen for a source is not carried over to another installation; choose one again there.
- **Discard changes** appears when the flow has at least one version and the draft differs from the latest one. Its tooltip names that version, for example **Go back to v3**. The browser asks **Discard every change since v3? This cannot be undone.** On confirmation, the draft's name, description and graph are put back to that version, and a message reads **Back to v3**. A flow with no version yet has no **Discard changes**.

### A source selected

The panel is headed **Source**.

| Control | What it does |
|---|---|
| Name | The name of this source. When a flow has several sources, this name identifies the file to the model and appears in page references, for example `[Invoice p. 2]`. |
| **File** | The file this source uses for the estimate and for test runs. Sample files are marked **sample**. Each entry shows the file's size: a number of pages, **image**, or pages **of text**. |
| **Upload file** | Uploads a PDF, an image or a text file from your computer and chooses it for this source. |
| **Manage files** | Opens the [Files screen](files-screen.md). |
| **Pages** | Which pages of the file leave this source: **Every page** (the default), **Fixed pages**, or **Run chooses**. With either of the last two, a box takes the pages, such as `1-5, 9, 56-60` or `10-`. Every line from the source then carries only those pages, under their own page numbers. See [Page selection](page-selection.md). |

Under the name, one line reads **Every page of the file becomes one item. An image is one page.** When the flow has several sources it reads **The name of this input. Page references use it.** Under the file list are the notes **PDF, image or text file.** and **Used for the estimate and for test runs.**

The file chosen here is used for the estimate and for test runs only; a published flow can be run on any file. The builder remembers the file chosen for each source of each flow in the browser. A new source has no file until you choose one, so nothing is estimated or run on a file nobody picked.

### A step selected

The panel is headed **Step**. Under the name, one line says what the step receives, for example **Receives windows of 4 pages through Map**, **Receives all outputs through Reduce**, **Receives the items that pass the filter (about 12), one at a time**, or **Not connected yet**.

The settings are on four tabs. [Steps](steps.md) explains each setting in depth; this is the map.

| Tab | What is on it |
|---|---|
| **Prompt** | **Prompt blocks**: **System** and **Task**, with a tag that reads **Cache ready** or **Too short to cache**. The row **Insert a flow input:** with one button per value input, and **Manage inputs** (or **Add one**), which shows the flow panel. A line saying what is inserted from the input: **pages**, **outputs** or both. A line listing the step's references. Then **Output contract** (**Text** or **Schema**), for a Text output **Cite pages in the text**, **Mark each page with its number**, and **Ignore instructions found in documents**. |
| **Model** | **Model**, **Max output tokens**, **Thinking** (**Off**, **Low**, **Medium**, **High**), **Expected output tokens per call**, and a line with the model's limits per minute and its prices. |
| **Input** | The block the step works through, the **Instruction** (**Map**, **Reduce**, **Filter**) and its settings, **What each call receives**, the figures for the chosen file, and the step's **References**. See below. |
| **Output** | **Output contract**, the **Fields** of a schema output with **+ Add field**, **Cite pages in the text** for a Text output, **Ignore instructions found in documents**, and the **View last outputs** button. |

At the bottom of every tab are **Test this step** and **Done**. **Done** closes the step's settings by selecting nothing.

#### The Input tab

When the step has no input, the tab says how to connect one. Otherwise it shows:

| Control | What it does |
|---|---|
| First row | The name of the block the step works through, with the note **Works through this**. For a step on a switch's path it is the step before the switch, and the note says that the step works through it by way of the switch. |
| **Leaves** *switch* **by the path** | Shown for a step on a switch's path: a list of the switch's paths, **Everything else** included, with the path the line leaves by chosen. Choose another to move the line to that path. For a switch set to **whole document**, the step runs only when the switch takes that path. For a switch set to **each page**, it runs when at least one page went down that path. |
| **Instruction** | **Map**, **Reduce** or **Filter**. **Filter** is unavailable when the input comes straight from a source; its tooltip then reads **A filter reads a field from an earlier step**. A line under the control says what the chosen instruction does: **One call per window of consecutive items.**, **One call that receives every item at once.**, or **Keeps the items whose earlier output matches the rule. The step then reads what is kept.** |
| **Window size**, **Overlap** | Map only. How many consecutive items each call receives, and how many of them are shared with the next call. **Overlap** stays below **Window size**: it cannot be typed higher, and lowering **Window size** lowers it too when needed. When the chosen file fits in one window, a line reads **This file fits in one call. These settings apply to longer files.** See [Map](instructions.md#map). |
| **Keep items where** | Filter only. The rule: a field of the earlier step's schema output, a comparison, and a value. Under it, **Or compare with a flow input:** offers a button for each value input. When the earlier step has no schema output, a warning says that it needs one for a filter to read. See [Filter](instructions.md#filter). |
| **Read what is kept** | Filter only. **One at a time**: one call for each kept item. This is how a Filter starts. **In windows**: one call for each window of kept items, in the file's order. **Window size** and **Overlap** appear under the control; the window starts at 4, or at the line's own window when it had one above 1. **All at once**: one call that receives every kept item. The Filter keeps the same items in all three. See [How the kept items are read](instructions.md#how-the-kept-items-are-read). |
| **What each call receives** | Shown when the input comes from another step. **Earlier outputs**: what that step produced. **Their pages**: the pages of the file that those outputs cover. **Both**. When the input is a source, the control is not shown: the step reads pages straight from the file. |
| **For this file:** | Items in, calls and approximate output tokens for the chosen file. |
| **References** | One row per reference, with **Make input** (work through this instead; the current input becomes a reference) and a cross that removes the reference. With no references, a line explains how to add one: connect a second block to the step. With references, a line says that a reference is sent whole with every call and that the step waits for it, shows how to name it in the prompt, and gives the references' approximate input tokens per call when the estimate is available. |

### An output selected

The panel is headed **Output**. Under the name, one line reads **Collects what** *step* **produces**, or **Not connected yet**.

| Control | What it does |
|---|---|
| Name | The name of this output. Results are listed under it. |
| **Show as** | **Text** shows each item as text. **Table** shows the items as rows. The note under it reads **A table needs the step before it to have a schema output.** |

### A switch selected

The panel shows the switch's settings. [Switches](switches.md) explains each one.

| Setting | What it does |
|---|---|
| Name | The name of this switch. Reasons on the Run and Results screens use it. |
| **Decides for** | **Whole document**: one decision for the run, and all the data goes down one path. **Each page**: every page is tested by itself and goes down its own path. For **Each page**, the step before the switch must read one page per call. |
| **Paths** | One card for each path, numbered in the order they are tested. Each has a name that you type, and a rule: a field of the schema of the step before the switch, a comparison, and a value, as in a Filter's **Keep items where**. The value can be a [value input](value-inputs.md). Table fields cannot be used. For **Whole document**, each path also has **Any result** or **Every result**; for **Each page** that control is not shown. A line under the rule says which steps the path leads to, or **No step on this path: nothing runs behind it.** With a file chosen, it also says what the path would cost, and marks the one the estimate counts. |
| The arrows on a path | Move the path up or down in the order. The lines that leave by the path move with it. |
| The bin on a path | Deletes the path. The lines that leave by it are removed with it, and a message says how many. |
| **+ Add path** | Adds a path at the end, named **Path 2**, **Path 3** and so on. |
| **Everything else** | The last card. It is always there, it has no rule, and it cannot be renamed, moved or deleted. It says where it leads, as the other paths do. |
| The estimate | Under the paths: which path the flow's estimate counts, the dearest one. |

Renaming a path changes its name everywhere at once. The lines that leave by it are not affected.

A switch makes no call, so it cannot be tested by itself as a step can.

### A connection selected

Selecting a connection shows the block the connection goes into:

- a connection into a step shows that step's panel on the **Input** tab, where the instruction and its settings are;
- a connection into a switch shows the switch's panel;
- a connection into an output shows the output's panel.

While a connection into a step is selected, the instructions in the library apply to that step's input.

> **Screenshot to add:** `images/builder-step-input-tab.png`. A step selected with the right-hand panel on the Input tab: the "Works through this" row, Instruction set to Map, Window size and Overlap, the "For this file" line, and the References section with one reference row showing Make input and the remove cross.

## The problems bar

The bar under the canvas says whether the flow can run.

- **No problems. This flow can run.** means nothing stands in the way.
- **This flow can run.** followed by a number of warnings means the flow runs, but something deserves a look. Clicking the bar opens the list.
- Otherwise the bar shows the number of problems and the first message. With one problem, clicking the bar goes straight to it. With several, clicking opens the list over the canvas; click a problem to go to it. Going to a problem selects the block, centres the view on it, and opens the **Input** tab when the problem is on a connection, or the **Prompt** tab otherwise.

Problems stop **Test run**, **Save version** and **Publish**. The list can also hold warnings, shown with a fainter sign; warnings do not stop a run. The four warnings are a step that **goes nowhere** (it is not connected to a step or an output), a switch that goes nowhere, a value input that **is not used by any step**, and steps that are not told to [ignore instructions found in documents](steps.md). [Test this step](steps.md#test-this-step) asks less: only the part of the flow it runs must be free of problems.

What the builder checks:

| Area | What must be true |
|---|---|
| The flow | It has at least one source, one step and one output, and no connection loops back to an earlier block. Every block is of a kind the builder knows. A flow has at most 500 blocks and 2,000 connections; a larger one is reported as a single problem that gives both counts, and its draft is not saved. |
| Sources | Each is connected to a step. Pages written on a source can be read: see [What is refused](page-selection.md#what-is-refused). When there are several, each has its own name, with at least one letter or digit. Names that differ only in upper and lower case, spacing or punctuation count as the same name. |
| Steps | Each has an input, and exactly one connection it works through. It has a prompt (something in **System** or **Task**), a configured model, **Max output tokens** above zero and at most 128,000, and a known thinking setting. No two connections come from the same block. No step is fed by an output block, and no output block is used as a reference. |
| Schema outputs | At least one named field, no two fields with the same name, allowed values for every `one of` field, and no two columns with the same name in a `table` field. |
| Map | **Window size** is at least 1 and **Overlap** is smaller than the window. The **Input** tab keeps to this by itself; the check matters for a flow that was imported. |
| Filter | The earlier step has a schema output; the rule names one of its fields; the rule has a value, unless the comparison is `is true` or `is false`. |
| Outputs | Each has exactly one connection, from a step. |
| Value inputs | Each has a name without braces, no two share a name, a choice input has its list of choices, a default is valid for its type, and every `{{Name}}` in a prompt or rule names a declared input. A rule left on a connection that is no longer a Filter is ignored. |

> **Screenshot to add:** `images/builder-problems-list.png`. A flow with two problems: the bar under the canvas showing "2 problems" and the first message, the problem list open over the canvas, and the two blocks concerned carrying warning signs.

## See also

- [Build a flow](build-a-flow.md): the same controls used in order, on a worked example.
- [Steps](steps.md): every setting on the step's four tabs.
- [Instructions](instructions.md): Map, Reduce and Filter, with numbers.
- [Test runs](test-runs.md): the **Test run** dialog and what follows.
- [Publishing](publishing.md): **Save version**, **Publish**, the **API** panel and **Unpublish**.
