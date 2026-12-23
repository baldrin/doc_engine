[Documentation](../README.md) › [How it works](README.md) › The quota ledger

# The quota ledger

The quota ledger is the part of Document Engine that decides whether a model call may be sent now. It keeps, in the database, a model of what the gateway's rate limiter is doing, and admits a call only when the model says it fits. This page describes what the gateway was measured to do, how the ledger mirrors it, and walks through an example with round numbers. It is for readers who want to know why the engine does not overrun its quota.

**On this page**

- [What the gateway does](#what-the-gateway-does)
- [The ledger's model of it](#the-ledgers-model-of-it)
- [Admission: one database call](#admission-one-database-call)
- [Completion: one database call, the same clock](#completion-one-database-call-the-same-clock)
- [Learned expected output and duration](#learned-expected-output-and-duration)
- [The two capacity modes](#the-two-capacity-modes)
- [What max output tokens is and is not](#what-max-output-tokens-is-and-is-not)
- [A worked example](#a-worked-example)
- [What the ledger cannot see](#what-the-ledger-cannot-see)

## What the gateway does

The first four rows of this table were measured on the real gateway, November 2026. The staging limits per minute are 200,000 input tokens and 20,000 output tokens for Haiku 5.5, and 1,000,000 and 100,000 for Sonnet 5.5 and for Opus 5.5. The production limits are 5,000,000 and 500,000 for Haiku and for Sonnet, and 1,000,000 and 100,000 for Opus.

| Topic | What the gateway does |
|---|---|
| Start of a call | Nothing is reserved. The gateway does not set aside the call's max output tokens. |
| End of a call | The actual output is charged when the call completes. |
| Shape of the limiter | A token bucket that refills continuously at the output limit divided by 60 per second: 1,667 tokens per second at 100,000 per minute. It is not a count that starts again every minute. |
| Cache reads | Do not count against the input limit. Cache writes do. |
| A burst | Follows from the first two rows: the gateway accepts a burst of calls blindly, because none of them has been charged yet, and rejects once they complete and are charged. |
| A rejection (HTTP 429) | The body holds only an error code and a message. There is no retry time and no retry header. The limit that was hit can be read only from the message text. |
| Quota headers | None. The use of the quota by other applications is invisible. |

The consequence of the first two rows is that the gateway cannot protect a caller from itself. A client that sends everything at once is accepted, then punished a call duration later. The protection has to be on the client's side, and it has to look ahead: it must count calls that are in flight but not yet charged.

The bucket probe (`python -m doc_engine probe bucket --model NAME`) measured each model's output bucket, one run per model at a slow call rate. Measured on the real gateway, November 2026: about 22,000 tokens for Haiku 5.5 (limit 20,000 a minute), about 67,000 for Sonnet 5.5 and about 55,000 for Opus 5.5 (limit 100,000 a minute each). The capacity is not read from the gateway; it is inferred from where rejections begin. The working settings sit below the measurements: `models.<name>.bucket_capacity_output` is 20,000 for Haiku and 45,000 for Sonnet and for Opus.

> **Not yet confirmed:** two earlier runs on the day of the probe, at ten calls a second, met rejections much sooner (Opus at about 16,000, Haiku at about 7,000 twenty minutes after a first saturating run). Either the gateway also weighs calls in flight, or it recovers from a large overshoot more slowly than its per-minute rate. Neither has been established.

## The ledger's model of it

The `quota` table has one row per model. That row is the single authority on what may be sent for the model, for every worker process and every app instance.

### The output bucket

The ledger keeps three things for output:

| Quantity | What it is |
|---|---|
| **Level** | Output already charged: the actual output of completed calls. It drains continuously at the model's output limit divided by 60 per second, and never goes below zero. |
| **In flight** | Every call that has been admitted and has not completed, each counted at its *expected* output. |
| **Cap** | The most that level and in flight together may reach. The safety margin is already taken off. |

A call fits when:

```text
level (drained to now) + in flight + this call's expected output  <=  cap
```

The level mirrors what the gateway has charged. The in-flight sum is the look-ahead the gateway does not provide: output that will be charged soon. When a call completes, its expected output leaves the in-flight sum and its actual output joins the level.

### The safety margin

`ledger.safety_margin_fraction` is the share of each cap that is left unused. The configured default is 0.05, so the ledger works with 95% of each cap. The margin is the defence against what the ledger cannot know exactly: replies that run longer than expected, and other applications that use the same quota.

### The input bucket

Input is modelled the same way, with one difference: a call's estimated input is added to the input level when the call is admitted, and corrected when it completes.

- The cap is the model's input limit per minute, less the safety margin. With the configured defaults that is 950,000 for Sonnet and Opus and 190,000 for Haiku.
- The level drains at the input limit divided by 60 per second.
- At completion, the estimate is replaced by the counted input: input tokens plus cache writes. Cache reads are not counted, because the gateway does not count them (measured on the real gateway, November 2026). A call that failed or was rejected has its estimate removed.
- The estimate has been draining with the rest of the level since the call was admitted. So when the call ends, only the part of the estimate that has not yet drained is taken out of the level, and the counted input goes in less the same drain. Taking the whole estimate out would remove input that later calls added.

The input estimate of a task is made when the task is planned. It is the sum of:

- the pages of its window, at the file's tokens per page;
- the outputs of earlier steps it receives. Each is sized by the text that is passed on, at one token per 3.6 characters, and never at more than the output tokens the earlier call was charged. The charged figure includes thinking, which is not passed on, so sizing by it would hold back or refuse calls whose real input fits;
- its references: a source at its pages times its tokens per page, a step by the text of its outputs as above;
- its static prompt, when that is not cached;
- an allowance of 150 tokens.

### Queries per hour

When a model has a queries-per-hour limit (`models.<name>.qph`), a call is admitted only if the calls admitted in the last hour, plus this one, stay within it. The configured default is 360,000.

The ledger does not count an hour of calls at each admission. It keeps a counter of admitted calls per model and minute, in the table `quota_minutes`, and adds up the counters of the last hour. The counters are whole minutes, so the sum may cover up to one minute more than the hour. The check therefore errs on the safe side.

The three tests are made in that order: output, input, queries. Which one binds depends on the flow. With the configured limits, input is ten times output, so output binds unless calls carry more than ten times as much counted input as they produce output.

## Admission: one database call

A worker's dispatcher asks for work by calling one database function, `de_admit`. Everything below happens inside that one call, in one round trip.

1. Lock every model's quota row, always in the same order, so two admissions cannot deadlock.
2. For each model that has ready tasks, take the head of its queue. The models are looked at in the order of their heads: interactive before bulk, then job submission time. See [The queue and priority](queue-and-priority.md). A task that another transaction is changing at that moment, for example because its job is being cancelled, is passed over, and so is a task that is waiting to be retried after a gateway error.
3. If the model is paused after a 429, pass on to the next model. If nothing can be sent in the end, the answer is "held" with the time left.
4. Drain the output and input levels to the present moment.
5. Add up the calls in flight for the model.
6. Work out what this call counts: its learned expected output if the step has one, otherwise the step's configured expected output. Never more than its max output tokens.
7. Test output, input and queries. If one fails, the model is blocked, and the head of the next model is tried. If no model's head can be sent, answer "blocked" with the reason and how long until a head could fit.
8. If all pass: open a reservation for the call, mark the task running with a lease for this worker, update the levels, mark the job and step as started if they were not, write the event, and return the task.

Because the quota rows are locked while this happens, two processes cannot both admit a call into the same room. Because it is one round trip, the lock is held only for the time of the function. The time each admission takes is recorded per process and shown on the **Activity** screen and in the summary of `python -m doc_engine load`. Measured hosted on Databricks Apps with Lakebase, November 2026: a round trip to the database takes 2 to 5 ms, and an admission about 8 ms at the median.

One exception to the test: a call that is larger than the whole output cap, or whose input estimate is larger than the whole input cap, is still admitted when nothing else is in flight on the model and the level is zero. Otherwise it could never run.

## Completion: one database call, the same clock

When a call finishes, the worker records the result and, last in the same transaction, calls `de_release`. It:

1. Locks the reservation and the model's quota row.
2. Drains the levels to the present moment.
3. Adds the actual output to the output level, and corrects the input level.
4. Closes the reservation, so the call is no longer counted in flight.
5. If the call was rejected with a 429, sets the pause for the model.
6. Sends the notification that wakes every dispatcher.

Two details matter.

**The same clock.** Admission and completion both read the time from the database, and both use the same drain arithmetic. Worker processes on different machines, with clocks that disagree, still agree about the level.

**Drain first, then add.** The level is brought up to date before the new output is added. If the output were added to a level last updated some time ago, and the drain applied afterwards, the drain of an idle period would be taken from the new output as well, and the ledger would under-count.

What is added at completion depends on how the call ended:

| How the call ended | Added to the output level |
|---|---|
| Success, including a reply cut off at max output tokens | The actual output tokens |
| Invalid, empty or refused reply | The actual output tokens the gateway reported |
| Rejected with a 429, transient error, permanent error | Nothing. The call produced no output. There are two exceptions. A reply that arrived and could then not be recorded because of an error in the worker is stored as a failed call, and the tokens the gateway reported are added. A streamed reply that broke off is a transient error, and the usage the gateway had reported by then is added. A call that got no answer at all (a timeout, a connection that broke) keeps its expected figures in the level, as a call whose worker was lost does: the gateway may still finish it and charge it. |
| Lost: the worker stopped or died while the call was in flight | The call's expected output. The call may still complete at the gateway and be charged there. |

## Learned expected output and duration

The ledger is only as good as its idea of what a call will produce. That idea starts as a setting and becomes a measurement.

- **Before a step has run**, a call counts at the step's configured expected output. If the step has none, 60% of its max output tokens is used.
- **Every successful call** updates the step's profile: the mean output tokens, the mean counted input and the mean duration. The profile belongs to one flow, step, model and thinking level together. Changing the model or the thinking level of a step starts a new profile.
- **Once a step has three samples**, its calls count at the learned mean output. This is `ledger.learn_estimates`, on by default.
- The mean is a plain average over the first ten samples and after that a moving average in which each new call weighs one tenth, so a step whose behaviour changes is followed.

The learned duration is used by the `duration` capacity mode, below, and only while `ledger.learn_estimates` is on. The learned output is also what the builder's [estimate](estimates.md) uses.

The ledger counts the mean, not the worst case. A step whose replies vary a great deal will sometimes produce more than was counted; the safety margin absorbs that up to a point. Thinking tokens are output tokens, so a step with thinking on produces more than its visible reply, and a configured expectation that leaves thinking out is too low until the learned value replaces it.

Admission used the learned average output of each step on the real runs (measured on the real gateway, November 2026), and those runs had no rejections.

## The two capacity modes

`ledger.capacity_mode` chooses how the output cap is set.

| Mode | The cap | Status |
|---|---|---|
| `fixed` (configured default) | `models.<name>.bucket_capacity_output`, less the safety margin. With the configured defaults: 45,000 x 0.95 = 42,750 for Sonnet and Opus, and 20,000 x 0.95 = 19,000 for Haiku. | The working settings. Measured on the real gateway, November 2026: the single-job and ten-job runs had no rejections. See [Under heavy load](heavy-load.md#what-the-real-runs-measured). |
| `duration` | (`models.<name>.bucket_measured` + refill during half a call), less the safety margin. Half a call is half the step's learned call duration, or half of `ledger.default_call_s` (configured default 9 seconds) until the step has three samples. The learned duration is used only when `ledger.learn_estimates` is `true`; otherwise it is always `ledger.default_call_s`. | Not run on the real gateway. |

`models.<name>.bucket_measured` holds the result of the bucket probe. The configured values are 21,700 for Haiku, 66,000 for Sonnet and 55,000 for Opus. The `fixed` mode does not use it: its values, 20,000 and 45,000, are settings of their own, below the measured buckets.

**Why the `duration` cap is larger than the gateway's bucket.** Calls in flight are not charged now. They are charged when they complete, on average half a call duration from now, and the bucket refills in the meantime. So the ledger can allow the bucket plus about half a call of refill.

**Why there are two modes.** The fixed value is one number for a model, whatever its calls are like. Longer calls, such as calls with thinking, allow more refill before they complete, and shorter calls allow less. The `duration` mode computes the allowance from the step's learned call duration. With the configured defaults for Sonnet and a 9-second call it gives (66,000 + 1,667 x 4.5) x 0.95 = 69,825, well above the `fixed` cap of 42,750. In this mode the cap is worked out at each admission from the step of the task at the head of the queue. The quota panels on the **Activity** screen and `/api/quota` show the cap that admission last used. Before any admission they show the cap for a call of the default length. See [Monitoring](../operations/monitoring.md).

> **Not yet confirmed:** the `duration` mode has not run on the real gateway, so it is not known whether its larger caps hold without rejections. Opus has not been run under heavy load: its bucket was measured, and no heavy run used it.

When the endpoint's limits change, change `models.<name>.itpm` and `models.<name>.otpm` and run the bucket probe again. Do not scale the bucket by hand. See [Settings](../operations/settings.md).

## What max output tokens is and is not

Each step has a max output tokens setting. It is sent with every call of the step as the hard limit on the reply.

| It is | It is not |
|---|---|
| A guard against a runaway reply. A reply that reaches it is cut off and marked truncated. | A reservation. The gateway sets nothing aside for it (measured on the real gateway, November 2026). |
| The upper bound on what the ledger counts for a call | What the ledger counts for a call. That is the expected output. |
| A limit that includes thinking: with thinking on, thinking tokens use it up too | A cost. A high value costs nothing unless the reply really is long. |

In practice: set max output tokens comfortably above what the step should produce, and set the expected output to what it usually produces. A generous max output tokens does not slow the queue. An expected output that is far too high does, because every call in flight then counts for more than it will produce. An expected output that is far too low admits too much at once, until the step has three samples and the learned value takes over.

## A worked example

The numbers here are round and chosen for the arithmetic. They are not the configured defaults and not measurements.

Suppose a model with an output limit of 60,000 tokens per minute, so the level drains at 1,000 tokens per second. The cap, after the safety margin, is 40,000. Every call of a step is expected to produce 1,000 tokens and takes 10 seconds. To keep it simple, every call produces exactly what was expected, and calls admitted together complete together.

| Time | What happens | Level | In flight | Level + in flight |
|---|---|---|---|---|
| 0 s | 100 tasks are ready. The level is 0 and nothing is in flight. The ledger admits the head again and again: 40 calls. | 0 | 40,000 | 40,000 |
| 0 s | The 41st would make 41,000. It does not fit. The queue is blocked. | 0 | 40,000 | 40,000 |
| 0 to 10 s | Nothing changes. The level is already 0, so there is nothing to drain, and the calls in flight keep their place. | 0 | 40,000 | 40,000 |
| 10 s | The 40 calls complete. Each moves 1,000 from in flight to the level. | 40,000 | 0 | 40,000 |
| 10 s | The head would make 41,000. Still blocked: it needs 1,000 of room, which takes 1 second to drain. | 40,000 | 0 | 40,000 |
| 11 s | 1,000 has drained. The head fits and is admitted. | 39,000 | 1,000 | 40,000 |
| 12 s, 13 s, ... | Each second another 1,000 drains and one more call is admitted. | falling | rising | 40,000 |
| 21 s onwards | The call admitted at 11 s completes: 1,000 moves from in flight to the level. One call completes and one is admitted every second. | about 30,000 | about 10,000 | 40,000 |

Three things to take from it.

**The first burst is the size of the cap.** With an empty bucket, the engine sends 40 calls at once and then stops by its own decision. The gateway has charged nothing yet and would have accepted more; those extra calls are the ones it would later reject.

**The steady rate is the refill rate.** After the burst, one 1,000-token call is admitted per second: 60,000 tokens per minute, which is the model's limit. The engine runs at the quota, not above it, and about 10 calls are in flight at any moment (one per second, 10 seconds each).

**A large call waits for its room and nothing passes it.** Suppose a final summary expected to produce 5,000 tokens reaches the head at 30 s, when level and in flight together are 40,000. It needs them to fall to 35,000. Completions do not change the sum; only the drain does, at 1,000 per second. With nothing else admitted, that takes 5 seconds. Then the summary is sent and the one-per-second rhythm continues. If smaller calls were allowed past it, the sum would never fall and the summary would never go.

When calls produce less than expected, each completion lowers the sum and room appears sooner. When they produce more, the sum goes above the cap for a while and admission pauses until the drain has brought it back. That is the case the safety margin exists for.

## What the ledger cannot see

- **Other applications on the same quota.** The gateway sends no quota headers, so their use is invisible. The only defences are the safety margin and the pause after a 429. How large the margin should be depends on who else uses the workspace.
- **Calls it has lost.** A call whose worker died may still complete at the gateway. The ledger keeps its expected output in the level to cover this.
- **The gateway's real bucket.** The ledger's level is a model. It starts from what was last recorded and drains by the clock. After a run that saturated the model, leave at least a minute before the next one.

When the ledger is wrong, the gateway answers with a 429. The engine then pauses the model for every worker, for `ledger.hold_on_429_s` at first and longer while rejections continue, and puts the task back without using an attempt. See [Under heavy load](heavy-load.md#what-a-429-does).

## See also

- [The queue and priority](queue-and-priority.md): which task the ledger is asked about.
- [Under heavy load](heavy-load.md): the ledger at work with ten jobs.
- [Failures and recovery](failures-and-recovery.md): how each kind of failed call is settled in the ledger.
- [Settings](../operations/settings.md): the `models` and `ledger` settings named on this page.
- [Fake gateway](../operations/fake-gateway.md): why the fake gateway's numbers say nothing about the real one.
