[Documentation](../README.md) › [Setup and operations](README.md) › The first session on a new gateway

# The first session on a new gateway

The procedure for the first time Document Engine calls a gateway or a workspace it has not been run on
before: a new workspace, a new endpoint, or new limits. The results of the sessions already held on the real
gateway are given as what to expect. It is written for the person who holds the gateway credential and runs
the commands.

> **Note:** steps 3 and 4 saturate a model on purpose and slow every other application that shares the
> endpoint while they run. Run them only when the owner of the endpoint has agreed to it. Use fictional files
> only; the samples that ship with the application are fictional.

**On this page**

- [Before you begin](#before-you-begin)
- [The steps](#the-steps)
- [What to expect](#what-to-expect)
- [Between saturating runs](#between-saturating-runs)
- [What to record](#what-to-record)

## Before you begin

- [Local setup](local-setup.md) is complete and `gateway.base_url` points at the endpoint to be checked. For a
  hosted app, [Deploying to Databricks Apps](databricks.md#what-to-check-in-a-new-deployment) comes first.
- The token is in the environment, not in a file.
- Each model's `itpm` and `otpm` in the settings are the limits of this endpoint. The values in
  `config.example.yaml` are those of the staging endpoint; see
  [the shipped values](settings.md#the-shipped-values).
- [`preflight`](commands.md#preflight), [`probe bucket`](commands.md#probe-bucket) and
  [`load`](commands.md#load) are commands, so they need a shell that has the settings and the credential. On
  a hosted app only the screens are at hand: steps 2 and 4 can be done there.

## The steps

1. **Preflight.** Run `python -m doc_engine preflight` and fix anything it reports. If a model refuses its
   "thinking off" form, preflight prints the line to set. It also sends each model one small image; if a
   model refuses it, set `worker.send_images_as: pdf`.

2. **One job, then the small sample flows.** From the screens:

   1. Open **Medical record summary**, choose **Test run**, and pick the 24-page sample file. Expect no
      rejections.
   2. Run the same flow on the 150-page sample file, `Patient record.pdf`.
   3. Run **Compare two medication lists** and **Check an invoice against its order** once each: 7 calls in
      total. Check that the differences found are the planted ones, which are listed in
      `doc_engine/samples.py`, and that the page references open the right page of the right file.
   4. Run the invoice flow once more with **Price tolerance** set to 10 and **Accept delivery charges** set to
      Yes. The monitor arm price (68.50 against 62.50) and the delivery charge should no longer be reported;
      the desk frame quantity still should.

3. **The bucket of each model.** For each model in the settings, first see what the probe will send and cost,
   then run it:

   ```bash
   python -m doc_engine probe bucket --model haiku --dry-run
   python -m doc_engine probe bucket --model haiku --confirm-saturation
   ```

   Repeat for `sonnet` and `opus`. The probe saturates that model on purpose. With the prices in
   `config.example.yaml` it costs at most about $0.34 for Haiku, $6.80 for Sonnet and $13.61 for Opus, and
   less if it stops early; `--dry-run` prints the figure for your settings. Keep the files it writes under
   `results/`. Set `models.<name>.bucket_measured` to the value the probe prints, and keep
   `bucket_capacity_output` until the result has been reviewed. See
   [Re-sizing a model](settings.md#re-sizing-a-model).

4. **Ten jobs at once.** On **Activity**, submit 10 interactive jobs of **Medical record summary** on the
   150-page sample file and confirm the saturating run, or run:

   ```bash
   python -m doc_engine load --flow flow_sample_medical --document doc_sample_medical_150 --jobs 10 --dry-run
   python -m doc_engine load --flow flow_sample_medical --document doc_sample_medical_150 --jobs 10 --confirm-saturation
   ```

5. **Keep the evidence.** Keep the printed summaries. `python -m doc_engine export --job ID --out DIR` writes
   the raw rows of one job.

## What to expect

These are the results of the sessions already held (measured on the real gateway, November 2026). A new
gateway with the same models and limits should come close to them; different limits change the times.

| Step | Result |
|---|---|
| 1. Preflight | Passes for Haiku 5.5, Sonnet 5.5 and Opus 5.5, with the `thinking_off` forms in `config.example.yaml`: `disabled`, `between_tools` and `effort_low`. |
| 2. One 150-page file through **Medical record summary** | No rejections. 0:55 on production limits; 1:07 hosted on Databricks Apps with Lakebase against staging limits. Cache reads were observed, so prompt caching and the warm-up call work. |
| 3. Bucket probes | An output bucket of about 22,000 tokens for Haiku, about 67,000 for Sonnet and about 55,000 for Opus. The working caps (`bucket_capacity_output`) are 20,000, 45,000 and 45,000. |
| 4. Ten 150-page jobs at once, staging limits | The last job done at 15:00, no rejections. |
| 4. Ten 150-page jobs at once, production limits | 3:17, no rejections, and a peak of 128 calls in flight, the worker's own `worker.concurrency`. |

The limits behind those times, per minute: on staging, Haiku 200,000 input and 20,000 output, Sonnet and Opus
1,000,000 and 100,000; on production, Haiku and Sonnet 5,000,000 and 500,000, Opus 1,000,000 and 100,000.

One call hung during the ten-job run, on Haiku. It was ended by the 600 second request timeout and succeeded
on the retry. A line `retrying in N s (...)` in **Live events** is what that looks like; it does not fail a
job.

In early runs on the real gateway, on Sonnet 5.5, the first 19 to 29 calls after the warm-up did not read the
cache in 2 of 4 single-job runs. The cause is not known. If you see the same, the cache write and cache read
figures in the `load` summary show it.

> **Not yet confirmed:** the small sample flows of step 2 on the real gateway: no result is recorded for the
> planted differences, the page references, or the effect of the two value inputs. The sample flows
> **Medical record summary for prior authorization** and **Fax urgency** have run against the fake gateway
> only, apart from early versions of the first. Image files as input have not been run through a flow, and
> Opus has not been used in a run with many jobs at once.

## Between saturating runs

A bucket probe measures the room the bucket had when the run started, so run one only when nothing has used
that model for a while. How long the gateway takes to recover from a saturating run is not known: a second
Haiku probe 20 minutes after the first found far less room. Allow 30 minutes or more before a probe.

Leave at least a minute between other saturating runs: the ledger starts each process believing the quota is
as it last recorded it, and other applications' use is invisible to it.

## What to record

- The printed summary of every `load` and `probe` run, and the files the probe writes under `results/`.
- For each sample run: whether the differences found are the planted ones, and whether the page references
  open the right page of the right file.
- Anything [preflight](commands.md#preflight) reported, especially about image input and the "thinking off"
  form of each model.
- For a hosted app, the reply of [`/api/diag`](monitoring.md#apidiag) after a run.

Where a result differs from [what was measured](limits.md#measured-on-the-real-gateway), the settings of the
models are the first place to look: the limits, then the bucket.

## See also

- [Commands](commands.md): every option of `preflight`, `probe` and `load`.
- [Settings](settings.md): where the measured limits of each model go.
- [Limits and what is not confirmed](limits.md): everything measured so far, and what is still open.
- [Troubleshooting](troubleshooting.md): what to do when a step here fails.
- [The quota ledger](../how-it-works/quota-ledger.md): what the bucket probe measures and why.
