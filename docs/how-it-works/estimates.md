[Documentation](../README.md) › [How it works](README.md) › Estimates

# Estimates

The flow builder shows, in the bar under its canvas, how many model calls a run of the flow will make, how many tokens it will use and what it will cost. This page explains how those figures are computed, what they are based on before and after a step has really run, and how far to trust them. It is for flow authors who plan a run and for anyone who has to judge a cost figure.

**On this page**

- [What the estimate is](#what-the-estimate-is)
- [Calls](#calls)
- [Output tokens](#output-tokens)
- [Input tokens](#input-tokens)
- [Tokens per page, by file type](#tokens-per-page-by-file-type)
- [Cost](#cost)
- [Before and after a step has real runs](#before-and-after-a-step-has-real-runs)
- [Switches](#switches)
- [What the estimate leaves out](#what-the-estimate-leaves-out)
- [How far to trust it](#how-far-to-trust-it)

## What the estimate is

The estimate is a calculation, not a trial. Nothing is sent to a model. The builder asks for it again whenever the flow changes in a way that matters: a step, a connection, a window, a model, or the file chosen for a source.

It walks through the flow in order, from the sources to the outputs. For each step it works out the number of calls, the input and output tokens of one call, and the cost. The number of items a step produces becomes the input of the next step. The bar under the canvas shows the totals; each step's own figures appear in the builder beside the step.

The estimate is for one job on the files chosen for the sources. See [Flow builder](../guide/builder.md).

A source that [selects pages](../guide/page-selection.md) counts only the pages it selects, because only those
are sent. The pages are taken from the source's own entry and counted against the chosen file: a range that
runs past the end of the file is trimmed, as a run trims it. For a source set to **Run chooses**, the entry is
what a run gets when it sends no pages; in the test run dialog the estimate follows the pages typed there. A
file that is not a PDF is counted whole, because pages are selected from PDF files only. The estimate never
refuses: pages that cannot be read, or that name no page of the file, are counted as every page, and the
builder reports the problem separately.

> **Not yet confirmed:** page selection has been tested against the fake gateway only.

## Calls

| Instruction | Calls |
|---|---|
| Map | The number of [windows](jobs-and-tasks.md#windows) over the items arriving, from the window size and overlap |
| Reduce | One |
| Filter | The items arriving, times the share the filter is expected to keep, and at least one. That is the number of kept items, and each is one call. A Filter set to read what it kept in windows makes one call per window of the kept items. One set to read it all at once makes one call. See [How the kept items are read](../guide/instructions.md#how-the-kept-items-are-read). |

For Map and Reduce the count is exact once the file is known, because it follows from the number of pages.

For Filter it cannot be exact: how many items the rule keeps depends on what the earlier step answers. The estimate uses the share kept in the most recent run of this flow that reached the filter. If there is none, it assumes 25%, and the builder marks the kept count as approximate. Everything after a filter inherits this uncertainty.

A step that is sent pages counts the pages of every item it reads. An item of a file is one page; an item of a step is the pages its call covered. So a step that reads another step's results in windows counts several pages for each result, and a Reduce behind a Filter counts only the pages that were kept.

## Output tokens

Output per call is the step's **Expected output tokens per call**. If that is not set, 60% of the step's **Max output tokens** is used.

Once the step has at least three successful calls on record for this flow, with the same model and thinking level, the estimate uses the learned mean of those calls instead. The builder then shows the learned figure beside the setting.

Output tokens for the step are output per call times the number of calls.

## Input tokens

The input of one call is the sum of:

| Part | How it is estimated |
|---|---|
| The static prompt | The characters of the static prompt as it is sent, divided by 3.6, plus an allowance of 150 tokens. That is the step's **System** and **Task** texts, and the output contract (for a Schema output) or the rule for citing pages (for a Text output with **Cite pages in the text** on). With **Ignore instructions found in documents** on, the paragraph that says so comes last. |
| Pages | The pages in one call, times the tokens per page of the file. A Map call holds one window of pages, a Filter call the pages of one item of the step before it (or of every kept item in the call, when the Filter reads in windows or all at once), and a Reduce step that reads pages directly holds all of them. |
| Earlier outputs | The items in one call, times the output per call of the step they come from |
| References | A source used as a reference: all its pages, times its tokens per page. A step used as a reference: all its outputs, times its output per call. |

References are added to every call of the step. The builder shows the reference tokens per call, because a large reference on a step with many calls is the commonest cause of an unexpectedly high figure. See [Prompt caching](prompt-caching.md#what-is-cached-and-what-is-not).

Token counts for text are approximate everywhere: one token per 3.6 characters.

The scheduler makes its own input estimate for each call when a step is planned during a run. By then the earlier outputs exist, so it sizes them by their real text instead of by the expected output per call. See [The quota ledger](quota-ledger.md#the-input-bucket).

## Tokens per page, by file type

| File | Tokens per page | Where the figure comes from |
|---|---|---|
| PDF | `models.<name>.input_tokens_per_page` for the step's model. The configured default is 1,728. | Measured on the real gateway with Sonnet 5.5: 1,832 tokens for a one-page window and 1,623 per page in four-page windows. The configured value lies between them. |
| Image | The image's width times its height in pixels, divided by 750, after it has been scaled down to at most `documents.image_max_px` (configured default 1,568) on its long edge. An image is one page. | A formula in the code |
| Text | The average number of characters per page of the file, divided by 3.6, plus 12. Pages hold about `documents.text_page_chars` characters (configured default 3,000), which is about 845 tokens. | A formula in the code |

For images and text the figure is worked out once, when the file is uploaded, and stored with the file. The estimate and the scheduler's input estimate for each call both use it. For a PDF both use the model's figure. See [File types](../guide/file-types.md).

> **Not yet confirmed:** the token formula for text files has not been compared with what the gateway counts.

## Cost

The cost of a step is its tokens times the prices configured for its model under `models.<name>.pricing`, in US dollars per million tokens. There are four prices: input, output, cache read and cache write.

- **Output**: output tokens times the output price.
- **Input without caching**: every call pays the input price for the static prompt and for everything else.
- **Input with caching**: the static prompt is paid once at the cache-write price and on every further call at the cache-read price. Pages, earlier outputs and references are paid at the input price on every call.

The estimate assumes caching by the planner's own rule: the static prompt is marked for caching when its estimated size reaches three quarters of the model's `cache_min_tokens` (see [Prompt caching](prompt-caching.md#the-minimum-cacheable-size)), and the step has at least two calls.

**Warm-up calls.** A cached step with at least `worker.warmup_min_tasks` calls (configured default 3) gets a [warm-up call](prompt-caching.md#the-warm-up-call), unless `worker.cache_warmup` is off. The warm-up writes the static prompt to the cache, so every call of the step then reads it. The step's cost includes that: one cache write, and a cache read on every call. Without a warm-up, the first call writes the prompt and the others read it. Warm-ups are not added to the calls figure. The builder shows them apart, in a line under the per-step table: "Plus N cache warm-up call(s)." A run sends fewer when another run has just warmed the same prompt.

The prices are configuration, not something the engine reads from the gateway. If the prices of the endpoint change, change them in the [settings](../operations/settings.md). A model can have dearer prices for a call with a long prompt (`pricing.long_prompt`). Haiku has them for a prompt over 100,000 tokens, and the estimate uses them for a step whose calls are that large.

## Before and after a step has real runs

| | Before the flow has run | After real runs |
|---|---|---|
| Output per call | The step's setting | The learned mean of real calls, once the step has three successful calls |
| Share a filter keeps | 25%, marked approximate | The share kept in the most recent run that reached the filter |
| Calls of a Map or Reduce step | From the file's pages | The same |
| Input per call | The calculation above | The same. Learned input is recorded but the estimate does not use it. |

What is learned is kept per flow, step, model and thinking level together. This has three consequences.

- A new flow, or a new step, starts from its settings, even if a similar step has run elsewhere.
- Changing a step's model or thinking level starts again from the settings.
- The learned mean follows recent calls. It is a plain average over the first ten calls and then a moving average, so the figure can shift between runs on different files.

The same learned mean is what the [quota ledger](quota-ledger.md#learned-expected-output-and-duration) counts for a call in flight. A step whose estimate has become accurate is also a step the scheduler handles well.

## Switches

A [switch](../guide/switches.md) sends data down its paths, and which path gets what is not known before the run. So the estimate does not add the paths together.

- A switch makes no call. It adds no calls, no tokens and no cost.
- A step on a path is sized exactly as if it were connected to the step before the switch, with the line's own instruction and its own **What each call receives**. Each path is sized as if every item went down it. This is done the same way for a switch that decides for the whole document and for one that sorts each page.
- The cost of a path is the cost of everything that works through it: the steps on it, the steps that work through those, and so on. The totals count everything outside the switch plus its **dearest** path. The calls and the tokens in the totals are those of that same path.
- When two paths cost the same, the first of them in order is counted.
- A switch behind a path is handled the same way first, so a path counts the dearest path of any switch within it.
- A switch with no line in yet, or one whose step is not connected, adds nothing. The steps on its paths cannot be sized until it is connected, so they are left out, and the rest of the flow is estimated as usual.
- A path with no line costs nothing.

For a switch that decides for the whole document, one path runs, so the estimate is the most a run should cost. A run that takes a cheaper path costs less. The builder gives the cost as "at most", names the switch, and gives the cost of each path.

A switch that sorts each page is counted in the same way: as if every page went down the dearest path. In a run, several of its paths can run, each on its own share of the pages. The estimate does not guess those shares.

The estimate returns a list named `switches`, one entry per switch in the order they run:

```json
{ "node_id": "sw", "title": "Sort pages", "mode": "item", "counted": "medical",
  "exits": [ { "id": "medical", "name": "Medical", "cost": 0.16, "counted": true },
             { "id": "else", "name": "Everything else", "cost": 0.01, "counted": false } ] }
```

`counted` is the id of the path whose figures are in the totals. `else` is the id of **Everything else**. The costs here only show the form.

`python -m doc_engine load --dry-run` prints one line per switch with the same figures. See [Commands](../operations/commands.md#load).

One thing is counted high. A step that takes the steps of several paths as references is estimated as if all of them had run, although some of those references may be empty.

The cost of a finished run is not an estimate. It is the cost of the calls that were made.

> **Not yet confirmed:** switches have been tested against the fake gateway only.

## What the estimate leaves out

- **A shared warm-up.** The estimate counts a warm-up for every step that would send one. A run that finds the prompt already warm, or shares another job's warm-up, sends none. See [Cost](#cost).
- **Retries and rejected calls.** A reply that fails the output schema and is retried is paid for twice.
- **First-wave cache misses.** See [Prompt caching](prompt-caching.md#optional-first-wave-settings).
- **Thinking**, until it is learned. Thinking tokens are output tokens. A step with thinking on produces more than its visible reply, and the setting has to allow for that.
- **Time.** The estimate gives tokens and cost, not duration. For the time a batch takes, see [Under heavy load](heavy-load.md#what-scales-and-what-is-the-ceiling).

The command `python -m doc_engine load --dry-run` prints the same calculation for one job and for the number of jobs asked for, and sends nothing. Like the builder, it uses the share each filter kept in the most recent run, and each file's own tokens per page.

## How far to trust it

| Figure | How good it is |
|---|---|
| Calls, without a filter | Exact for the chosen file |
| Calls, after a filter | A guess until the flow has run once on similar material |
| Input tokens | Within the spread of the tokens-per-page figure for PDFs. Rougher for long prompts and large references, which are counted by characters. |
| Output tokens | The least certain. As good as the step's setting before real runs, and as good as the step is consistent after them. |
| Cost | Follows from the others and from the configured prices |

The output of a step with a single call, such as a Reduce step, stays uncertain even when it has been learned: one reply can be much longer or shorter than the mean. With thinking on, a step produces more output than its visible reply, and a configured expectation that leaves thinking out is too low.

Use the estimate to see the order of magnitude and to compare two designs of a flow, for example a window of 4 against a window of 8. Do not use it as a quote. After a run, the real figures are on record for every call, each with its cost at the prices configured when it was made, and the job shows its actual cost.

> **Not yet confirmed:** the estimate has not been compared, figure by figure, with a run on the real gateway. The runs on the fake gateway say nothing here, because its token counts are invented.

> **Tip:** run the flow once on a small file with **Test run** before estimating a large one. After that run, the steps with at least three calls use learned output, and the filter's share is real.

## See also

- [Flow builder](../guide/builder.md): where the estimate is shown.
- [Steps](../guide/steps.md): the expected output and max output settings the estimate starts from.
- [Prompt caching](prompt-caching.md): what the cached part of the cost means.
- [The quota ledger](quota-ledger.md): the other user of the learned figures.
- [Settings](../operations/settings.md): prices and tokens per page for each model.
