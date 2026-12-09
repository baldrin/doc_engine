[Documentation](../README.md) › [How it works](README.md) › Under heavy load

# Under heavy load

This page answers one question: what happens when many jobs are waiting and each makes many model calls? It walks through ten large jobs submitted at once, gives what the runs on the real gateway measured, then covers what limits throughput, why the gateway does not reject calls in normal running, what happens when it does, how an interactive job overtakes bulk work, and what adding processes does and does not change. It is for engineers and technical managers who need to judge whether the engine will cope with their workload.

**On this page**

- [The short answer](#the-short-answer)
- [Ten large jobs, step by step](#ten-large-jobs-step-by-step)
- [What the real runs measured](#what-the-real-runs-measured)
- [What limits throughput](#what-limits-throughput)
- [Why there are no rejections in normal running](#why-there-are-no-rejections-in-normal-running)
- [What a 429 does](#what-a-429-does)
- [How an interactive job overtakes bulk work](#how-an-interactive-job-overtakes-bulk-work)
- [Several worker processes or app instances](#several-worker-processes-or-app-instances)
- [What scales and what is the ceiling](#what-scales-and-what-is-the-ceiling)
- [The saturation confirmation](#the-saturation-confirmation)
- [Measured facts and expectations](#measured-facts-and-expectations)

## The short answer

Waiting work costs almost nothing. A waiting call is a row in a table. The engine sends calls at the rate the model's quota refills, no faster, however many are waiting. A batch takes about as long as its total output tokens divided by the model's output limit per minute. Its jobs finish roughly in the order they were submitted, and a person who starts an interactive job in the middle is served first. The ceiling is the model quota, not the application.

## Ten large jobs, step by step

### The example

Ten bulk jobs are submitted together. Each runs the same flow on a 150-page PDF:

- a **Map** step with a window of 4 pages and an overlap of 1, which is 50 calls, each expected to produce 900 output tokens;
- a **Reduce** step, one call over the 50 outputs, expected to produce 4,000 output tokens.

Both steps use the same model, with the configured defaults for Sonnet: an output limit of 100,000 tokens per minute, which refills 1,667 tokens per second, and an output cap of 42,750 (45,000 less the 5% safety margin, in `fixed` mode). The Map step's static prompt is long enough to be cached. Calls are assumed to take about 9 seconds and to produce what was expected.

In total: 500 map calls, 10 reduce calls, 490,000 output tokens.

> **Note:** this example is simpler than a real flow, so that the arithmetic can be followed: one model, two steps, and calls that all produce what was expected. Its times and counts are arithmetic from the configured defaults and from the rules in the code. They are not measurements. The runs on the real gateway are in [What the real runs measured](#what-the-real-runs-measured).

### 1. Submission

Ten jobs at once is at or above `server.saturating_jobs`, so the engine asks for [confirmation](#the-saturation-confirmation) first.

Each job is then stored in its own transaction, with its own copy of the flow. For each job the Map step is planned. Job 1 gets one warm-up task in state `ready` and 50 calls in state `waiting`. Jobs 2 to 10 have the same static prompt on the same model and find job 1's warm-up ahead of them in the queue, so each gets 50 calls in state `waiting` and no warm-up of its own. The Reduce steps are not planned yet. See [Jobs and tasks](jobs-and-tasks.md#why-tasks-are-planned-one-step-at-a-time).

Right after submission the queue holds 1 task. Another 500 exist and are waiting for that warm-up.

### 2. The warm-up

A warm-up counts for one output token, so it is admitted at once. The ten jobs share it: one warm-up is sent per model and static prompt. See [Prompt caching](prompt-caching.md#sharing-a-warm-up-across-jobs).

When the warm-up completes, the 50 calls of every job become `ready`. The queue then holds 500 tasks, ordered job by job: all of job 1's calls, then job 2's, and so on, because within one priority the earlier job goes first.

### 3. The first burst

The level is near zero and nothing is in flight. The ledger admits the head again and again until the next call would not fit: 47 calls (47 x 900 = 42,300; a 48th would make 43,200, above 42,750). These are mostly job 1's calls.

Then the queue is blocked. 453 calls wait. The process has 47 calls in flight and one dispatcher sleeping; nothing is polling.

### 4. The steady rhythm

For about 9 seconds little changes: the calls in flight are still counted and the level is already near zero. Then the first calls complete. Each completion moves about 900 tokens from "in flight" to the level, and the level drains at 1,667 tokens per second. From here on, room for one more 900-token call appears a little under twice per second.

The engine now sends about 1.85 calls per second, about 111 per minute, which is 100,000 output tokens per minute: the model's limit. About 17 calls are in flight at any moment (1.85 per second, 9 seconds each), far below the first burst of 47 and far below `worker.concurrency`.

### 5. Job 1 reaches its Reduce step

When job 1's 50th map call completes, the same transaction marks the Map step done and plans the Reduce step: one task. It carries job 1's submission time, so it sorts ahead of every task of jobs 2 to 10 and becomes the head.

It is expected to produce 4,000 tokens, more than four times a map call. The ledger does not let the smaller calls behind it pass. The queue stands still while 4,000 tokens of room drain free, which takes up to about two and a half seconds at 1,667 tokens per second. Then the Reduce call is sent, and the rhythm continues with job 2's map calls. See [The strict head](queue-and-priority.md#the-strict-head).

When the Reduce call completes, job 1 is done. Its results are complete while nine jobs are still running.

### 6. Jobs 2 to 10

The same happens for each job in turn. A later job's calls are sent when the jobs before it have nothing ready, and each job's Reduce call goes to the head as soon as its Map step finishes. The jobs complete one after another, in the order they were submitted.

### 7. The end

490,000 output tokens at 100,000 per minute is a little under five minutes of refill. The first burst used room that was already there, which saves most of half a minute. The ten jobs should therefore take about four and a half minutes, plus the length of the last Reduce call.

A single job of this kind, alone, would fit almost entirely in the first burst and be limited by the length of its calls, not by the quota. The scheduler does not make a batch finish sooner than the quota allows. Its value is that the batch runs at the quota with no rejections, and that other work can still get in.

## What the real runs measured

Measured on the real gateway, November 2026. Each job ran on a file of 150 pages.

| Run | Limits | Time | Rejections |
|---|---|---|---|
| One job, the sample flow **Medical record summary** | Production | 0:55 | 0 |
| One job, the same flow, hosted on Databricks Apps with Lakebase | Staging | 1:07 | 0 |
| Ten jobs submitted at once | Staging | The last job was done at 15:00 | 0 |
| Ten jobs submitted at once | Production | 3:17 | 0 |

The limits per minute of the two environments:

| Model | Staging: input / output | Production: input / output |
|---|---|---|
| Haiku 5.5 | 200,000 / 20,000 | 5,000,000 / 500,000 |
| Sonnet 5.5 | 1,000,000 / 100,000 | 5,000,000 / 500,000 |
| Opus 5.5 | 1,000,000 / 100,000 | 1,000,000 / 100,000 |

What these runs show:

- **No call was rejected**, with one job or with ten, on either set of limits.
- **The quota sets the time.** Ten jobs took 15:00 on the staging limits and 3:17 on the production limits.
- **At the production limits the process limit was reached.** The most calls in flight at one moment was 128, which is `worker.concurrency`. See [What limits throughput](#what-limits-throughput).
- **Admission counted learned output.** The learned average output of each step was what admission counted for calls in flight. See [The quota ledger](quota-ledger.md#learned-expected-output-and-duration).
- **The prompt cache was read.** The warm-up call worked, and cache reads were observed. See [Prompt caching](prompt-caching.md).
- **One call hung and was recovered.** During the ten-job run a call on Haiku hung. The request timeout of 600 seconds ended it, and a retry recovered the call. This was seen once. See [Timeouts and server errors](failures-and-recovery.md#timeouts-and-server-errors).

The output buckets these runs worked with were measured the same month: about 22,000 tokens for Haiku, about 67,000 for Sonnet and about 55,000 for Opus. The working settings of `models.<name>.bucket_capacity_output` are 20,000, 45,000 and 45,000.

> **Not yet confirmed:** Opus has not been run under heavy load. Its bucket was measured, and no heavy run used it.

## What limits throughput

In the order they usually bind:

| Limit | Where it comes from | When it binds |
|---|---|---|
| The model's output tokens per minute | `models.<name>.otpm`, the gateway's limit | Almost always. In steady running the engine sends output at this rate. |
| The model's input tokens per minute | `models.<name>.itpm` | When calls carry much more input than output: with the configured limits, more than ten times as much counted input as output. Large references on steps with many calls are the usual cause. Cached prompt tokens that are read do not count. |
| Queries per hour | `models.<name>.qph` | Only with very many very small calls |
| Calls in flight per process | `worker.concurrency`, configured default 128 | When many calls fit in the bucket at once: calls with a small expected output, very long calls, or high limits. A step whose calls produce 40 tokens could have over a thousand in flight by the quota alone, so the process limit binds first. Measured on the real gateway, November 2026: the ten-job run on the production limits reached 128 calls in flight. |
| Gateway connections | `gateway.max_connections`, configured default 512 | Never before `worker.concurrency`: the engine refuses to start unless it is larger. |
| Database connections per process | `postgres.pool_size`, configured default 16 | Admission and the recording of results each need a connection for a moment. Not measured under load. |
| Recording of finished calls | `worker.record_lanes`, configured default 4 | Finished calls are recorded by this many lanes, one call at a time each, and all the calls of one job use the same lane. It binds when many calls finish together and the database is slow. Each process reports how long finished calls wait to be recorded. |
| One admission per database round trip | The dispatcher admits one call per call to the database | When the round trip is slow. Each process reports its admission times. Measured hosted on Databricks Apps with Lakebase, November 2026: a round trip takes 2 to 5 ms, and an admission about 8 ms at the median. |

> **Not yet confirmed:** several hosted instances sharing one database have not been run under load. Lakebase is set to scale to zero after 30 minutes idle, and the time it takes to wake has not been measured.

## Why there are no rejections in normal running

A gateway rejects a call when its bucket is overdrawn. The gateway reserves nothing when a call starts and charges the actual output when the call completes (measured on the real gateway, November 2026). So it accepts whatever is sent and discovers the overdraft only when the calls complete. A client that sends everything at once is accepted first and rejected afterwards.

The engine does not send everything at once. Before each call it asks the [quota ledger](quota-ledger.md) whether the output already charged, plus the expected output of every call in flight, plus this call, stays under the cap. The calls that would have been rejected are simply not sent yet. They wait as rows in the queue, which costs nothing, instead of going out and coming back as 429s, which costs a round trip each and provokes a period of rejections.

Measured on the real gateway, November 2026: a single 150-page job, and ten such jobs submitted at once, received no rejections, on the staging limits and on the production limits. See [What the real runs measured](#what-the-real-runs-measured).

"Normal running" has conditions. Rejections can still happen when:

- another application uses the same model quota, which the engine cannot see;
- calls produce much more than their expected output, beyond what the safety margin covers;
- the configured bucket does not match the model. Each model's bucket was measured in one run, and Opus has not been run under heavy load;
- calls are much longer or much shorter than usual. The `fixed` cap is one number for a model and takes no account of how long its calls run.

## What a 429 does

When the gateway rejects a call with HTTP 429, the engine treats it as information about the quota, not as a failure of the task.

1. **The call is recorded** with outcome `429` and the limit the message names: output, input or queries.
2. **The task returns to the queue**, at its old place. Its rejection count goes up. **No attempt is used.** Only a call rejected `worker.max_rejections_per_call` times in a row (configured default 50) fails, so that a call the gateway will never accept cannot block the model for ever.
3. **Nothing is added to the ledger's output level**, because a rejected call produced no output. Its input estimate is removed.
4. **The model is paused for every worker.** The pause is written on the model's quota row. The first pause lasts `ledger.hold_on_429_s` (configured default 1 second). If a call sent after that pause is rejected too, the next pause is twice as long, and so on up to `ledger.hold_on_429_max_s` (configured default 15 seconds): 1, 2, 4, 8, 15. The first call accepted after a pause puts it back to the start. Every dispatcher in every process gets the answer "held" for that model until the pause ends. Other models are not affected, and calls already in flight continue.
5. **After the pause**, admission resumes with the head of the queue, under the usual test.

On the **Run** screen the event feed shows the rejection, the limit and the pause, and the rejection count of the run goes up. A job is not marked failed.

The pause is the engine's answer to being wrong about the quota. One rejection means the bucket is overdrawn, so every further call sent in the next moment would be rejected too. Stopping all workers at once, through the shared quota row, avoids that.

> **Not yet confirmed:** the pause has not been seen at work on the real gateway. The measured runs had no rejections, so there was nothing to pause for. How the growing pause and the gateway's own recovery after an overrun interact, in particular when another application shares the quota, is not known.

## How an interactive job overtakes bulk work

Suppose that two minutes into the ten bulk jobs, someone starts a **Test run** as **Interactive**.

1. **Its tasks go to the front.** Interactive sorts before bulk, so its first task is the head of the queue as soon as it is ready. If its static prompt is already warm from another job, its calls are ready at once; otherwise its calls wait for a warm-up of the same prompt that has already been sent, or its own warm-up goes first.
2. **Bulk calls in flight are left alone.** Nothing is cancelled. They complete and are charged as usual.
3. **Bulk tasks stop being admitted** on that model while the interactive job has ready tasks, because the head is always an interactive task.
4. **The interactive job receives the whole refill.** It does not get an empty bucket: when it arrives, the bucket is full of bulk work. Its calls are admitted at the refill rate as room drains free.
5. **Bulk work continues** in the gaps, when the interactive job has nothing ready, and fully once it is done.

So the interactive job waits only for room to drain, not for the bulk jobs to finish, and the delay it suffers is the difference between starting on a full bucket and starting on an empty one.

Bulk jobs on a different model are not involved at all: each model has its own queue and its own quota.

> **Not yet confirmed:** how long an interactive job takes while bulk jobs are running has not been measured on the real gateway. The steps above are what the code does.

## Several worker processes or app instances

Several processes can work the same queue: more than one app instance, or extra processes started with `python -m doc_engine worker`.

- **One ledger.** Admission locks the model's quota row in the database. Two processes cannot admit into the same room, so the quota is respected however many processes there are.
- **One queue.** Every dispatcher is offered the same head. Whichever asks first sends it.
- **More calls in flight.** Each process may have `worker.concurrency` calls in flight. The total is the sum.
- **Prompt wake-ups.** A completion in one process wakes the dispatchers of the others through a database notification.
- **One pause.** A 429 received by one process pauses the model for all.
- **Mutual recovery.** Every process looks for calls whose worker has stopped and returns them to the queue. See [Failures and recovery](failures-and-recovery.md#a-worker-that-dies).

What more processes do not do is raise throughput beyond the quota. In the ten-job example about 17 calls are in flight in steady running; one process with a limit of 128 has room to spare, and a second process would send the same calls at the same rate.

More processes help when one process is at its limit on calls in flight, when the work of building requests and recording results needs more than one process can give, and when the service must survive the loss of a process.

> **Not yet confirmed:** several hosted instances sharing one database have not been run under load. The recovery of a killed worker has been tested against the fake gateway only.

## What scales and what is the ceiling

| Grows without much effect | Why |
|---|---|
| Jobs waiting | A waiting job is rows in the database. Nothing in a process grows with it. |
| Tasks waiting | The ledger looks only at the head of each model's queue, found through an index. |
| Calls per job | Tasks are planned step by step, and sent as the quota allows. |
| Processes | They share the ledger through the database. |

| The ceiling | What raises it |
|---|---|
| The model's output and input limits at the gateway | A higher limit on the endpoint. Then change `models.<name>.itpm` and `models.<name>.otpm` and run the bucket probe again. |
| | Using more than one model. Each model has its own quota and its own queue, so steps on different models do not compete. |

The time a batch takes is therefore close to its total output tokens divided by the model's output limit per minute. The [estimate](estimates.md) in the builder gives the output tokens of one job; `python -m doc_engine load --dry-run` gives the total for a number of jobs without sending anything.

What does not shorten a batch: more processes, a higher `worker.concurrency`, or submitting it as interactive.

## The saturation confirmation

A large submission can use a model's whole quota for minutes. Every other application in the workspace that uses the same model is slowed for that time, and the engine cannot see them. So the engine asks before it starts.

- Submitting `server.saturating_jobs` jobs or more at once (configured default 4) is refused until it is confirmed.
- On the **Activity** screen a dialog, **Start a saturating run?**, names the number of jobs and the endpoint. Confirming submits them.
- The public endpoint starts one job per request and asks for no confirmation. A program that sends many requests is trusted to have that agreement already; send large sets as `bulk`. See [Examples](../api/examples.md#running-a-flow-on-many-files).
- On the command line, `python -m doc_engine load` and `python -m doc_engine probe bucket` need `--confirm-saturation`.
- A single **Test run** from the builder is never asked, whatever `server.saturating_jobs` is.
- At most 50 jobs can be submitted in one request from the screen, or in one `load` command.

The confirmation counts the jobs of one submission. It does not look at what is already queued or running, and jobs submitted one at a time are not counted together.

## Measured facts and expectations

| Statement | Status |
|---|---|
| The gateway reserves nothing at the start of a call and charges actual output at completion | Measured on the real gateway, November 2026 |
| The output limit is a token bucket that refills at the limit per minute divided by 60 per second, not a count that starts again every minute | Measured on the real gateway, November 2026 |
| The output buckets hold about 22,000 tokens for Haiku, about 67,000 for Sonnet and about 55,000 for Opus | Measured on the real gateway, November 2026. The capacity is inferred from where rejections begin. |
| Cache reads do not count against the input limit; cache writes do | Measured on the real gateway, November 2026 |
| One 150-page job runs without rejections | Measured on the real gateway, November 2026: 0:55 on the production limits, 1:07 hosted on the staging limits |
| Ten 150-page jobs submitted at once run without rejections | Measured on the real gateway, November 2026: 15:00 on the staging limits, 3:17 on the production limits |
| Admission counts the learned average output of each step | Measured on the real gateway, November 2026 |
| The warm-up call and prompt caching | Measured on the real gateway, November 2026: cache reads were observed on real runs |
| A hung call is ended by the request timeout and retried | Measured on the real gateway, November 2026: seen once, on Haiku |
| Running on Databricks Apps with Lakebase | Measured on staging, November 2026: a round trip to Lakebase of 2 to 5 ms, an admission of about 8 ms at the median |
| The times and counts of the ten-job walk-through | Arithmetic from the configured defaults. Not measured. |
| The pause after a 429 | What the code does. Not seen at work on the real gateway. |
| An interactive job's run time under bulk load | Not measured on the real gateway |
| The `duration` capacity mode | What the code does. Not run on the real gateway. |
| Opus under heavy load | Its bucket was measured. No heavy run used it. |
| Recovery after a worker process is killed | Tested against the fake gateway only |
| Several hosted instances sharing one database under load | Not run |
| Lakebase waking from scale-to-zero | The wake time has not been measured |
| Another application sharing the quota, overload lasting many minutes | Not tested anywhere |

## See also

- [The quota ledger](quota-ledger.md): the admission test used throughout this page.
- [The queue and priority](queue-and-priority.md): the ordering rule and the strict head.
- [Failures and recovery](failures-and-recovery.md): everything else that can go wrong with a call.
- [Monitoring](../operations/monitoring.md): the figures to watch during a heavy run.
- [Limits](../operations/limits.md): the hard limits in one place.
