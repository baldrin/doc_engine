[Documentation](../README.md) › [User guide](README.md) › The Flows screen

# The Flows screen

The Flows screen is the first screen of Document Engine. It lists every [flow](../glossary.md#flow), shows at a
glance how each one has been used, and is where you create, import, copy, group and delete flows. This page is for anyone who
builds or runs flows. It also describes the top bar, which is the same on every screen.

**On this page**

- [The top bar](#the-top-bar)
- [Light and dark](#light-and-dark)
- [The list of flows](#the-list-of-flows)
- [What a flow card shows](#what-a-flow-card-shows)
- [Create a flow](#create-a-flow)
- [Import a flow](#import-a-flow)
- [Duplicate a flow](#duplicate-a-flow)
- [Delete a flow](#delete-a-flow)
- [Folders](#folders)
- [The sample flows](#the-sample-flows)

> **Screenshot to add:** `images/flows-screen-overview.png`. The Flows screen with the seven sample flows and one flow of your own, in the light theme, top bar visible with the Import and New flow buttons.

## The top bar

Every screen has the same bar across the top.

| Part | What it does |
|---|---|
| The logo button, at the left | Returns to the Flows screen from anywhere. |
| The title beside the logo | Names the screen you are on, or the flow, file or run you are looking at. |
| **Flows** | Opens this screen. It stays highlighted while you are in the [builder](builder.md), because the builder edits one flow. |
| **Files** | Opens the [Files screen](files-screen.md): every file the engine holds. |
| **Activity** | Opens the [Activity screen](activity-screen.md): every job and the quota for every model. It stays highlighted while you look at a [run](run-screen.md) or its [results](results-screen.md). |
| The sun or moon button | Switches the whole site between light and dark. See below. |
| Buttons at the right | The actions of the current screen. On this screen there are three: **Import**, **New folder** and **New flow**. |

## Light and dark

The button after **Activity** switches every screen between a light and a dark theme. In the light theme it
shows a moon and its tooltip reads **Switch to dark mode**; in the dark theme it shows a sun and reads
**Switch to light mode**.

Your choice is remembered in the browser you made it in, so it applies the next time you open Document Engine
in that browser. It is not tied to a person or an account: another browser or another computer starts fresh.
Until you make a choice, the site follows your system's light or dark setting. If the browser does not allow
sites to store anything, the choice lasts only until the page is reloaded.

## The list of flows

Below the heading are the [folders](#folders), if there are any, and then one card per flow that is not in a folder. The sample flows come first, then your own flows, the most recently
edited first.

- While the list loads, the screen says **Loading flows…**.
- If there are no flows and no folders, it says **No flows yet.** Inside a folder that holds nothing it says **This folder is empty.**

Select a card anywhere outside its buttons to open that flow in the [builder](builder.md). With the keyboard,
move to the card with Tab and press Enter.

## What a flow card shows

> **Screenshot to add:** `images/flows-screen-card.png`. One flow card close up, a published sample flow that has been run at least once, so every line of the card has a value.

| On the card | Meaning |
|---|---|
| The name | The flow's name, as set in the builder. |
| **Sample** | A tag on the flows that come with Document Engine. A sample flow cannot be deleted. |
| The description | The flow's description, written in the **Description** box of the [builder's flow panel](builder.md#the-flows-description-export-and-discard-changes), or **No description.** when it has none. |
| **v3**, or **Draft** | The number of the flow's latest saved version. **Draft** means no version has been saved yet. A new flow, an imported flow and a duplicate all start as drafts. Versions are explained in [Publishing](publishing.md). |
| **· Published**, or **· v2 is published** | Shown after the version when the flow is published, which means it can be run by name from outside Document Engine. **Published** means the version shown is the published one. **v2 is published** means a newer version has been saved since, and callers still get version 2. See [Publishing](publishing.md). |
| **5 blocks** | The size of the flow: the number of blocks on its canvas, counting every source, step and output. |
| **12 runs** | How many jobs have been started from this flow, from any screen. Tests of a single step count too. |
| **Last run 3 h ago** | When the most recent of those jobs was submitted, or **Last run never**. |
| **Edited 2 d ago** | When the flow was last saved. Saving a version, publishing and unpublishing also count as edits. |
| **Move** | Puts the flow in a [folder](#folders), or back at the top level. |
| **Duplicate** | Makes a copy. See below. |
| **Delete** | Deletes the flow. Not shown on sample flows. See below. |

Times are written as **just now** (under a minute), **5 min ago**, **3 h ago** or **2 d ago**.

## Create a flow

1. Select **New flow** in the top bar.
2. Document Engine creates a flow named **Untitled flow**, with an empty canvas, and opens it in the builder.

The flow exists from that moment. If you go back without adding anything, it stays in the list as an empty
draft until you delete it. [Build a flow](build-a-flow.md) walks through what to do next.

## Import a flow

**Import** creates a flow from a file that **Export** in the builder made. Use the pair to move a flow to
another installation, or to keep a copy of a flow outside Document Engine.

1. In the builder, with nothing selected, choose **Export** in the
   [flow panel](builder.md#the-flows-description-export-and-discard-changes). The browser saves a file named
   after the flow, ending in `.flow.json`.
2. On this screen, select **Import** in the top bar and choose that file. The file chooser offers `.json` files.
3. A message confirms it: the flow's name and **imported as a draft**. The new flow opens in the builder.

Things to know:

- The file holds the flow's name, its description and its graph: every block, connection, prompt, schema and
  value input. The imported flow takes all three. When the file gives no name, the flow is named after the
  file.
- The imported flow is a new flow of your own. It is a draft with no versions, it is not published, it is not
  a sample, and it starts with no runs. Importing the same file twice makes two flows.
- Files are not part of the export. On another installation, choose a file for each source again.
- The flow is not checked for problems when it is imported. The builder lists them once it opens, as for any
  flow.
- A file that is not JSON is refused with **This file is not valid JSON.**, and a JSON file without a graph
  with **This file does not hold a flow.** A graph in the wrong shape, or with more than 500 blocks or 2,000
  connections, is refused with a message that says what is wrong. Nothing is created in those cases.

## Duplicate a flow

**Duplicate** on a card makes a copy of that flow and opens the copy in the builder.

- The copy is named after the original with **(copy)** added, and keeps its description, blocks, connections
  and value inputs.
- The copy is your own flow: it is a draft, it is not published, and it is not a sample, so it can be changed
  and deleted freely.
- The copy starts with no runs. The original is not changed.

Duplicating is the way to change a sample flow without losing the original.

## Delete a flow

1. Select **Delete** on the flow's card.
2. The browser asks: **Delete "name"? Its past runs stay in Activity.** Confirm to delete.
3. A message at the bottom of the screen confirms it: the flow's name and **deleted**. If the flow could not be deleted, the message gives the error instead.

The flow and its saved versions are removed and this cannot be undone. Jobs that ran the flow are kept: they
remain in the [Activity screen](activity-screen.md) and their [results](results-screen.md) can still be opened,
because every job keeps its own copy of the flow it ran.

Sample flows have no **Delete** button.

## Folders

Folders group flows on this screen, so that a long list stays easy to read. A folder can hold flows and other
folders, up to 8 folders deep.

Folders change this screen and nothing else. A flow runs the same way whatever folder holds it, and a caller
still reaches a published flow by its name or its id. Moving a flow is not an edit: its draft, its versions
and its **Edited** time stay as they were.

| To do this | Do this |
|---|---|
| Make a folder | Choose **New folder** in the top bar and give it a name. It is made in the place you are looking at. |
| Open a folder | Select its card. The line under the heading shows where you are, for example **Flows › Common flows**. Select a name on that line to go back up. |
| Put a flow in a folder | Choose **Move** on the flow's card and pick the folder. Pick **Flows (top level)** to take it out of every folder. |
| Make a flow inside a folder | Open the folder, then choose **New flow** or **Import**. A duplicate lands in the same folder as the flow it was copied from. |
| Rename a folder | Choose **Rename** on its card. |
| Move a folder | Choose **Move** on its card. A folder cannot be moved into itself or into a folder inside it. |
| Delete a folder | Choose **Delete** on its card. |

A folder card shows what it holds, for example **3 flows, 1 folder**, or **Empty**.

**A folder must be empty before it can be deleted.** Deleting a folder never deletes a flow. If the folder holds
a flow or another folder, the screen says **"Name" is not empty. Move or delete what is inside it first.** and
nothing is deleted.

Two folders in the same place cannot have the same name. Capital letters do not make a name different, so
**Extraction** and **extraction** count as the same. A name can be up to 80 characters. The sample flows can be
moved into folders like any other flow.

## The sample flows

Seven flows are installed with Document Engine, together with [sample files](files-screen.md#the-sample-files)
to run them on. Each sample flow already has its sample files chosen, so it can be run as it is. All seven are
installed as version 1 and published.

| Flow | What it does | Sources |
|---|---|---|
| **Medical record summary** | Summarizes a long record with page references, and pulls lab results into a table. | One: **Patient record** |
| **Contract file review** | Briefs a contract file with page references, and pulls invoice lines into a table. | One: **Contract file** |
| **Compare two medication lists** | Reads two files in one call and reports what changed between the admission list and the discharge list. | Two: **Admission list**, **Discharge list** |
| **Check an invoice against its order** | Reads the order and the delivery note, then checks each invoice page against both. | Three: **Purchase order**, **Delivery note**, **Invoice** |
| **Medical record summary for prior authorization** | Extracts four kinds of record from every group of pages, then writes one section of a summary per step, each returned as its own output with page references. | One: **Medical record** |
| **Fax urgency** | Checks every page of a faxed prior authorization request for a request for urgent handling and for the drugs asked for, then gives one routing decision. | One: **Fax** |
| **Medical record summary, screened** | Classifies every page first. One claim appeal or claim denial page stops the run. Otherwise only the medical pages are summarized, with page references. | One: **Patient record** |

An administrator can bring the installed samples up to date with the `samples --force` command. A sample flow
that has changed arrives as a new version; nothing is overwritten, and a sample whose draft has unsaved edits
is left as it is. See [Commands](../operations/commands.md#samples).

### Medical record summary

Two branches read the same file.

- **Summarize window** works through the record four pages at a time, each [window](../glossary.md#window)
  overlapping the next by one page ([Map](instructions.md)). **Final summary** then merges all the notes into
  one summary ([Reduce](instructions.md)). The output is **Summary with citations**, shown as text.
- **Classify page** labels every page with its type. **Extract lab values** runs only on the pages classified
  as a lab report ([Filter](instructions.md)). The output is **Lab results table**, shown as a table.

### Contract file review

The same shape as the medical flow, for a contract file.

- **Note the terms** works through the file three pages at a time with one page of overlap, and
  **Contract brief** merges the notes. The output is **Brief with citations**.
- **Classify page** labels every page, and **Extract invoice lines** runs only on the pages classified as an
  invoice. The output is **Invoice lines table**.

### Compare two medication lists

One step, **Compare the lists**, makes a single call. It works through the **Admission list** and receives
the **Discharge list** whole as a [reference](several-files.md). The output, **Differences with citations**,
has three sections: changes, unchanged medicines, and changes the discharge list does not explain.

The two sample lists differ on purpose, so there is something to find: one dose changed, one frequency
changed, one medicine stopped, and medicines started.

### Check an invoice against its order

- **Read the order** records what the purchase order lists, and **Read the delivery** records what the
  delivery note says arrived.
- **Check the invoice** works through the invoice one page at a time. On every call it receives the outputs of
  the two reading steps as references.
- **Verdict** merges the page checks into a short verdict that starts with *Pay in full*, *Pay in part* or
  *Do not pay yet*. The output is **Invoice verdict**.

This flow declares two [value inputs](value-inputs.md), which the **Check the invoice** step uses:

| Value input | Type | Default | Meaning |
|---|---|---|---|
| **Price tolerance** | Number | 0.5 | Largest unit price difference that still counts as agreeing with the order |
| **Accept delivery charges** | Yes / no | no | Let a delivery charge pass when the order did not list one |

The sample invoice differs from the order and the delivery note on purpose: one quantity is billed above what
was delivered, one unit price is higher than ordered, and one charge was never ordered.

### Medical record summary for prior authorization

A larger flow, built for the fictional 30-page prior authorization record. Every step uses Claude Sonnet.

- Four extracting steps, **Patient and request**, **Clinical picture**, **Medications** and **Results**, each
  work through the record four pages at a time with one page of overlap ([Map](instructions.md)). Each returns
  a schema, and each has **Mark each page with its number** switched on (see
  [Steps](steps.md#mark-each-page-with-its-number)), because the pages of the record print page numbers of
  their own.
- **Case facts** merges the patient records into one set of settled facts ([Reduce](instructions.md)), with
  the other three extracting steps as [references](several-files.md#references).
- Six writing steps each merge the records of one extracting step into one part of the summary, with
  **Case facts**, and for some of them other extracting steps, as references: **Section 1: Demographics**,
  **Section 2: Clinical picture**, **Results tables**, **Section 3: Medication history**,
  **Section 4: Plan of care** and **Documentation flags**.

The flow has nine outputs. Six are text, one per part of the summary: **1. Patient demographics**,
**2. Clinical picture**, **2b. Labs, imaging and diagnostics**, **3. Medication history**,
**4. Plan of care** and **5. Documentation flags**. Three are tables: **Case facts**,
**Medications as extracted** and **Results as extracted**.

### Fax urgency

- **Check each page** reads the fax one page at a time ([Map](instructions.md) with a window of 1). For every
  page it returns a schema: the page's urgency, how confident it is, its reasoning, the member ID, the patient
  name, and a table of the drugs requested.
- **Decide** merges the page results into one routing decision ([Reduce](instructions.md)), also as a schema.

The flow has two outputs, both shown as tables: **Decision**, from **Decide**, and **Pages**, which shows the
page-by-page results of **Check each page**.

This flow declares one [value input](value-inputs.md), which the **Check each page** step uses:

| Value input | Type | Default | Meaning |
|---|---|---|---|
| **Target drug list** | JSON | `["STELARA", "HUMIRA", "ENBREL", "OZEMPIC"]` | Drug names that send a fax to the drug queue, as a JSON list |

### Medical record summary, screened

The summary branch of **Medical record summary**, with a cheap check of every page in front of it. It is there
to save money on files that hold pages nobody needs summarized, and on files that should not be summarized at
all. It uses a [switch](switches.md) and a [Filter](instructions.md#filter) on one of the switch's paths.

| Block | What it does |
|---|---|
| **Patient record** | The file. Its **Pages** setting is **Run chooses**, with nothing written: a run sends every page unless it names the pages to send. See [Page selection](page-selection.md). |
| **Classify page** | One call per page, on Claude Haiku ([Map](instructions.md) with a window of 1). Schema output: `category`, one of `medical`, `claim_appeal`, `claim_denial` or `other`; and `reason`, one short sentence. |
| **Appeal or denial?** | The switch. It decides for the **whole document**. It has one path, **Appeal or denial found**: `category` **in** `claim_appeal, claim_denial`, which reads "is one of", met when **any** result matches. Nothing is connected to that path. |
| **Summarize page** | On **Everything else**, behind a Filter that keeps the results whose `category` is `medical`. **What each call receives** is **Their pages**, so each kept page is sent by itself. Claude Sonnet. |
| **Final summary** | Merges the page notes into one summary ([Reduce](instructions.md)). Claude Opus, with the settings of the same step in **Medical record summary**. |
| **Summary with citations** | The first output, shown as text. |
| **Page categories** | The second output, shown as a table. It is fed by **Classify page** and has one row per page: the page number, its `category` and the `reason`. It shows which pages were left out and why. |

The switch and the Filter read the same field, `category`. One answer for each page decides both, so the two
cannot disagree about a page.

**Page categories** is in front of the switch. It is written however the run ends, also when the switch stops
the run.

A run ends in one of three ways.

| What the pages are | What happens | What the run shows |
|---|---|---|
| At least one page is a claim appeal or a claim denial. | The switch takes the path **Appeal or denial found**. Nothing is connected there, so the run stops. The only calls made are the classify calls. | The switch shows that it took **Appeal or denial found**, and why. **Summarize page** and **Final summary** are marked **Not run**. **Summary with citations** is reported as not written, with the reason. **Page categories** is written. The run finishes as complete. |
| No page is an appeal or a denial, and some pages are medical. | The switch takes **Everything else**. The Filter keeps the medical pages. Each is summarized by itself, and the summary is written. | The switch shows that it took **Everything else**. **Summarize page** shows how many pages were kept. The summary cites the pages by the numbers they have in the file. |
| No page is an appeal or a denial, and no page is medical. | The switch takes **Everything else**. The Filter keeps nothing, so neither summary step makes a call. | The switch shows that it took **Everything else**. **Summarize page** and **Final summary** are marked **Not run**. **Summary with citations** is reported as not written, with the reason. **Page categories** is written. The run finishes as complete. |

**When no medical pages were found.** The third case reads as follows for a file of 16 pages. The reason
names the Filter's rule and the count, in the words the engine uses for any
[Filter that keeps nothing](instructions.md#when-a-filter-keeps-nothing).

| Where | What it says |
|---|---|
| **Summarize page** | `No results matched category is medical (0 of 16), so Summarize page did not run` |
| **Final summary** | `Summarize page did not run, because no results matched category is medical (0 of 16)` |
| **Summary with citations** | `This output was not written. Final summary did not run, because no results matched category is medical (0 of 16).` |

It means that no medical pages were found: none of the 16 pages was classified as `medical`. Open
**Page categories** to see what each page was classified as.

Four things to know before relying on it:

- **What it saves.** A page that is not medical costs one small Haiku call and nothing more. A file with an
  appeal or a denial in it costs the classify calls only: no Sonnet call and no Opus call is made.
- **One page stops the whole file.** The switch decides for the whole document, and its path is met when any
  result matches. A single page classified as a claim
  appeal or a claim denial stops the run, however many medical pages the file also holds. Nothing is summarized.
- **Pages are summarized one at a time.** **Medical record summary** reads four pages together, with one page of
  overlap. This flow sends each page by itself. A page that continues from the page before it is read without
  that page. The prompt tells the model to say when a page starts or ends part of the way through a note.
- **A wrongly dropped page is lost without a message.** The classifier is told to choose `medical` when it is
  unsure. Even so, a medical page it calls `other` is left out of the summary, and the summary does not say so.
  To see what was dropped, open the output **Page categories** and read the `category` and `reason` of each
  page.

It runs on three sample files, one for each way a run can end:

| File | Pages | Expected result |
|---|---|---|
| `Patient record with other pages.pdf` (chosen by default) | 16 | Twelve medical pages are summarized. Pages 1, 7, 8 and 16 are a fax cover sheet, a billing statement, a separator sheet and a fax transmission report, and are dropped. |
| `Claim appeal letter.pdf` | 2 | The run stops at the switch. |
| `Claim denial notice.pdf` | 2 | The run stops at the switch. |

To compare, run **Medical record summary** on the same file and read the two summaries side by side.

**To see each way a run can end, on the fake gateway.** The [fake gateway](../operations/fake-gateway.md)
answers schema fields at random, with one exception made for this flow: it knows these three sample files by
name and gives each page the category in the table above. So, with the application running against the fake
gateway:

| To see | Do this |
|---|---|
| The summary of the medical pages only | Run the flow on `Patient record with other pages.pdf`. |
| A run stopped by an appeal | Run it on `Claim appeal letter.pdf`. |
| A run stopped by a denial | Run it on `Claim denial notice.pdf`. |
| No medical pages found | Run it on `Patient record with other pages.pdf`, and type `1,7,8,16` in the **Pages** box of the run dialog. Only the four pages that are not medical are sent. |

This shows that the flow and the screens work. It says nothing about what a real model answers.

> **Not yet confirmed:** this flow has been tested against the fake gateway only, not on a real model. How
> often Claude Haiku wrongly drops a medical page, or wrongly stops a file, has not been measured. Compare
> its summary with the summary of **Medical record summary** on your own files before relying on it. The
> expected results in the table above are what the flow is built to do, not what a model was seen to do.

### Runs on the real gateway

Every sample flow except **Medical record summary, screened** has been run on the real gateway.
**Medical record summary** on the 150-page sample record finished in 0:55 on production limits with 0
rejections (measured on the real gateway, November 2026).

## See also

- [Build a flow](build-a-flow.md): what to do after **New flow**.
- [The builder](builder.md): the screen a flow card opens.
- [The Files screen](files-screen.md): the sample files these flows run on.
- [Start a test run](test-runs.md): run a flow once and watch it.
- [Publishing](publishing.md): versions, and what **Published** allows.
