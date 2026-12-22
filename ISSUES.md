# Known issues, by priority

Written 2026-11-18 and updated the same night after a second round of fixes. These were found by reading the code while writing the documentation. Nothing here has
been seen on the real gateway: the code has only run against the fake gateway. Fixed issues are listed at
the end; the numbers of the others are unchanged.

- **Checked** means the code was read a second time for this list and the issue is confirmed there.
- Items without that mark were reported once, from reading the code, and not re-checked.
- Priority 1: could spoil a session or the demo, lose work, or charge twice.
- Priority 2: wrong or misleading behaviour that a user or operator will meet.
- Priority 3: small, cosmetic, or unlikely.

## Priority 1

None open. Issues 1 to 7 were fixed on 2026-11-18; see [Fixed](#fixed) at the end.

## Priority 2

Two remain, both waiting on the choice of sign-in for the Databricks deployment (Databricks, Entra ID, OAuth2).

| # | Issue | What happens | Where | Suggested fix |
|---|---|---|---|---|
| 15 | **The saturation confirmation looks at one request only.** | It ignores what is already queued. The public endpoint has no such check and no limit on requests. | `POST /api/jobs`; `public_api.py` | A decision, tied to authentication and job owners. |
| 26 | **No sign-in anywhere.** | Anyone who can reach the application can run flows, read results and remove files. On Databricks Apps the platform decides who can reach it. | whole application | A decision for the Databricks sessions. |

## Priority 3

- **API panel examples always end in `.pdf`**, and the panel names `docs/api` as plain text, not a link.
- **`not_equals` keeps items whose field is missing.** Documented, but may surprise.
- **Scheduler lines in the Run feed** are made in the browser. They vanish on reload and in replay, and count waiting calls of all jobs.
- **The interactive lane tile on Run** counts interactive calls across all models, so a bulk run can show "Going first" for a model it does not use.
- **Queue positions on Activity** are worked out in the browser from the latest 80 jobs, across models, so they are approximate.
- **`/api/estimate` and some comments still say "documents".** No effect on screen.
- **Output contract and "Cite pages in the text" are on both the Prompt and Output tabs of a step.** Left in place: only the Model row was asked to go (issue 46). The same reasoning may apply.
- **A job that fails while its calls are being admitted can meet a database deadlock**, which Postgres resolves by cancelling one side; the recording is then tried again. Admission now skips locked calls, which removes the case that was found. Listed so a reviewer looks for others.

## Review of 2026-11-20

An independent review by reading the code: seven reviewers (Claude Opus 5.5), one area each, and a second
reviewer per area who tried to refute every finding. Nobody ran code. The branch reviewed was `fix-open-issues`.
The missing sign-in (issues 15 and 26) was excluded on purpose.

- **Confirmed** means the second reviewer traced the scenario in the code and it holds.
- **Plausible** means the reasoning holds but depends on something that reading cannot settle, such as timing or the behaviour of the real gateway.
- The severity is the second reviewer's. Findings reported twice are listed once.
- 43 of the 62 were fixed on 2026-11-20 and are listed under [Fixed](#fixed) with the same R numbers. What follows is what remains open.
- The table counts all 62 as reported.

| Severity | Confirmed | Plausible |
|---|---:|---:|
| High | 1 | 0 |
| Medium | 18 | 5 |
| Low | 26 | 11 |

### High

None open.

### Medium

- **R21** (plausible, functional; fake gateway and tests) `doc_engine/worker.py:445`  
  A reply where thinking used up max_tokens and left no text fails the job at once with no retry. The fake makes this impossible: its thinking is at most ~900 tokens, and zero for between_tools or disabled.  
  *How it shows:* A user sets a step to thinking 'high' and keeps the default max_tokens of 1500 (flows.step_data). On a dense 4-page window, real adaptive thinking at high effort uses about 1,500 tokens. The reply ends with stop_reason max_tokens and holds only a thinking block. gateway._finish sets the outcome to 'empty', which falls through to the else branch here and calls fail_job; nothing warns that the limit is too low for thinking. Opus 'off' is sent as adaptive with low effort, so a 300-token classify step on Opus can fail the same way. The fake's make_reply (server.py:173-178) gives at most uniform(250,900) thinking tokens, and every sample flow uses thinking 'off', so the e2e never sends a thinking-on request.  
  *Suggested fix:* Treat an empty reply with stop_reason max_tokens like a truncated reply and fail it with advice to raise Max output tokens. Warn at validation when thinking is on and max_tokens is small. Let the fake's thinking length reach or exceed max_tokens, and add a thinking-on sample step to the e2e.
- **R22** (plausible, functional; fake gateway and tests) `doc_engine/planner.py:101`  
  There is no limit on PDF pages or on context tokens for a single request, only a 100-page limit for each reference and the per-minute ITPM. The fake accepts requests of any size, so a call the real API must refuse passes every check.  
  *How it shows:* A two-source flow attaches a 100-page reference PDF (allowed: pages > 100 is the only check) to a step that reads 4-page windows. Each call sends 104 PDF pages, about 180K tokens plus the window. The real Messages API caps PDF pages per request (100 on 200K-context models) and the total tokens at the context window, so the first call gets a 400. That outcome is 'permanent', and the job fails after its earlier steps have already been paid for. Two 60-page references go over 200K tokens in the same way. The fake's measure() (server.py:91-126) counts pages only to size the reply and never refuses anything, so the e2e and the planner tests pass.  
  *Suggested fix:* Before submitting, check that the PDF pages summed over references plus the window, and the estimated input tokens plus max_tokens, fit the model's per-request limits (add both to the per-model config). Have the fake return 400 above those limits.

### Low

- **R25** (plausible, functional; scheduler in the database) `doc_engine/worker.py:382`  
  A call that ends 'transient' (client timeout, connection reset in mid-stream, 5xx) is released with actual output 0 and counted input 0, although the gateway may have processed it and charged it. This contradicts de_reap and _return_to_queue, which keep the expected output because a lost call 'may still complete and be charged'.  
  *How it shows:* The gateway is slow. Twenty non-streaming calls, each with expected_output 4,000, reach gateway.request_timeout_s, and the gateway finishes them and charges about 80,000 output tokens. de_release adds 0 to out_level and drops their 80,000 from open_output, so after the 2 s retry delay the ledger readmits the 20 retries plus other work into a bucket the gateway has already emptied, and a run of 429s follows. A streaming call cut off after 6,000 generated tokens (APIConnectionError) is also charged 0 output.  
  *Suggested fix:* For transient outcomes, release with the reservation's counted_output and counted_input (as de_reap does), or with res.output_tokens when the stream reported usage.
- **R28** (confirmed, functional; scheduler in the database) `sql/001_schema.sql:124`  
  apply_schema runs the whole file as one implicit transaction on every `serve` start. ALTER TABLE ... ADD COLUMN IF NOT EXISTS takes an ACCESS EXCLUSIVE lock even when the column exists, so the script holds documents/jobs/job_steps exclusively while waiting for tasks/quota, the opposite order to de_admit (quota, then tasks, then jobs).  
  *How it shows:* Separate `python -m doc_engine worker` processes (a supported setup) keep admitting while `serve` restarts. apply_schema holds ACCESS EXCLUSIVE on jobs (line 66) and waits for tasks (line 124). A worker's de_admit already holds the quota rows and a tasks row lock and reaches `UPDATE jobs` (line 426), which waits on apply_schema. Postgres detects the deadlock. If it aborts apply_schema, the lifespan raises and `serve` fails to start. Either way, every worker query on jobs, job_steps or documents is blocked while the script runs. Two `serve` instances starting together can also fail with 'tuple concurrently updated' on CREATE OR REPLACE FUNCTION.  
  *Suggested fix:* Take a pg_advisory_xact_lock at the top of the script, and skip the ALTERs when information_schema shows the columns already exist (a DO block), or run the migration once at deploy time rather than on every start.
- **R30** (confirmed, functional; scheduler in the database) `sql/001_schema.sql:426`  
  SKIP LOCKED covers only the order where a cancel locks the task first. If de_admit locks a queued job's first task and then runs UPDATE jobs ... WHERE started_at IS NULL while cancel_job holds the job row and waits on that task, they still deadlock.  
  *How it shows:* A user presses Cancel on a queued job just as its first call is being admitted. de_admit holds all quota rows plus task T (FOR UPDATE SKIP LOCKED succeeded). cancel_job holds jobs(J) FOR UPDATE, and fail_job's UPDATE tasks waits on T. de_admit's UPDATE jobs sees started_at NULL in its snapshot and waits on J. Deadlock, with all quota rows held (every admission and release stalled) until Postgres aborts one side. The case listed in issue 35 as 'removed' is still there in this order.  
  *Suggested fix:* In cancel_job/fail_job, lock the job's ready tasks with SKIP LOCKED-compatible ordering before the job row is updated, or move de_admit's jobs update behind a NOWAIT/SKIP LOCKED check.
- **R31** (plausible, functional; scheduler in the database) `doc_engine/db.py:97`  
  Db.run retries `SELECT de_admit(...)` after an OperationalError, even though de_admit is not idempotent. If the connection drops after the server committed the admission, the task is left 'running' under a live worker that never sends it.  
  *How it shows:* The connection resets just after de_admit commits task T, before the reply reaches the worker. Db.run retries and admits task U. T's owner is this worker, which keeps heartbeating, so de_reap does not touch T until lease_s (900 s) runs out. For 15 minutes T's job is held up, T's expected output stays in open_output, and open_calls > 0 blocks the oversized-call exemption for that model. Afterwards T's recoveries is incremented as if a worker had died.  
  *Suggested fix:* Do not retry de_admit on connection loss (call it with retries=1), or have the dispatcher, after a lost connection, return any tasks it owns that are not in _inflight.
- **R32** (plausible, functional; internal api, settings and commands) `doc_engine/api.py:106`  
  The live event stream permanently loses events that commit out of id order. The hub only looks back 300 ids, and a new Run-screen stream replays strictly `event_id > after`, so an event whose id was taken early in a long transaction is never delivered to a live viewer.  
  *How it shows:* A Run screen is open for job J. The last call of J's step 1 finishes. The worker transaction emits task_done (id N) and step_done (id N+1) and then calls after_task_done -> plan_from, which builds and inserts a few thousand step-2 tasks. That takes several seconds. Meanwhile other jobs' de_admit and record transactions commit more than 300 events, so hub.last_id goes past N+301. When J's transaction commits, the hub query `event_id > last_id-300` never returns N or N+1. The Run screen keeps showing step 1 as running with one call in flight while step 2 is already working. The same loss happens without the 300-id gap if GET /api/jobs/{id} returns lastId from a later committed event of J (for example a task_admitted), the earlier id commits and the hub marks it seen before the EventSource subscribes, and the replay `event_id > after` then skips it.  
  *Suggested fix:* Replay with a lookback (`event_id > after - K`; the client and the `sent` set already dedupe). In the hub, track gaps or read by commit order (for example a time-based lookback, or holding last_id back while lower ids are still missing) instead of a fixed 300-id window.
- **R35** (confirmed, functional; internal api, settings and commands) `doc_engine/cli.py:91`  
  `python -m doc_engine samples` (run by scripts/dev_up.sh on every container recreation) re-inserts any deleted sample flow as published version 1 without the publish name-uniqueness check. Deleted samples come back, and a user's published flow with the same name becomes ambiguous on the public endpoint.  
  *How it shows:* The user deletes the sample 'Contract file review', builds their own flow, and publishes it under the name 'Contract file review'. publish allows this because no other published flow has that name. Later they run `bash scripts/dev_up.sh` (line 45 calls `samples`). install_samples finds no row for flow_sample_contract and inserts it with version 1 and published_version 1. From then on every caller of POST /api/v1/flows/contract-file-review/... gets 409 flow_name_ambiguous, and the deleted sample is back in the list. This contradicts the fixed item 'Sample flows no longer come back after being deleted'.  
  *Suggested fix:* Install sample flows only on an empty database (as the lifespan does), or skip any sample whose published name collides with an existing published flow and insert it unpublished. Do not run `samples` unconditionally from dev_up.sh.
- **R38** (confirmed, functional; internal api, settings and commands) `doc_engine/api.py:535`  
  Job events are truncated at 30,000 rows in GET /api/jobs/{id}, and the stream replay is capped at another 30,000. For a large job the Run screen never receives the tail of its history, including job_done.  
  *How it shows:* A 3,000-page file runs through two map steps with several hundred 429 rejections and streamed reduce progress, giving more than 60,000 events for the job. Opening its Run screen after it finished: get_job returns the first 30,000 events, and the stream with after=lastId replays only the next 30,000. step_done for the last steps and job_done never arrive, so the screen shows the job as still running, the end-of-run card and final cost never appear, and replay stops early. The same truncation applies when an EventSource reconnects with its original `after` once more than 30,000 events have accumulated.  
  *Suggested fix:* Page the replay in a loop until exhausted, or send a summarised state for finished jobs instead of the full event log.
- **R41** (plausible, functional; public endpoint and files) `doc_engine/public_api.py:259`  
  When a request is refused, the cleanup deletes every document this request inserted. But store_document de-duplicates by (sha256, name), so in the same moment a concurrent request (API or builder) can have been handed that same row as 'reused' and built a job on it. The cleanup then deletes a file that the other job uses.  
  *How it shows:* A caller sends the same new 150-page contract.pdf at the same time to flow A, which uses the file as a reference with max_reference_pages=100, and to flow B. Request A inserts doc_X and then fails in submit_job ('... the limit is 100 pages'). Before A's DELETE runs, request B's store_document finds doc_X by sha and name, returns it as reused (so B does not record it as its own), and B's job is created on doc_X. A's except branch then runs DELETE FROM documents WHERE document_id = doc_X. B's job reaches its first call, DocumentCache raises KeyError ('document doc_X not found'), and B's job fails although B's request was accepted with 202.  
  *Suggested fix:* Delete only if no job references the document (e.g. DELETE ... WHERE document_id = %s AND NOT EXISTS (SELECT 1 FROM jobs j, jsonb_each(j.documents) e WHERE e.value->>'document_id' = %s)), or do the insert and the job creation in one transaction.
- **R48** (confirmed, functional; flows, values and estimates) `doc_engine/flows.py:755`  
  For an edge that consumes pages ('pages' or 'both') from an earlier step, the estimate counts one page per upstream item. The planner sends the union of each item's pages, so the estimate is too low for step-fed windows and too high for a reduce after a filter.  
  *How it shows:* The sample 'Summarize window' (map, window 4, overlap 1) feeds a new step through Map window 1 with consume 'both'. The planner attaches 4 pages to each of its 50 calls (planner.py:307/313). The estimate counts min(window, n_in) = 1 page per call, about 3 x 1728 x 50 = 260k input tokens too few, so the cost shown is too low. In the other direction, a Reduce with consume 'pages' after a filter-fed step is charged doc_pages (all 150 pages), although the planner sends only the kept pages.  
  *Suggested fix:* Track pages per item through the estimate (for example per_node[...]['pages_per_item'] = pages_per_call for map, all of doc_pages for reduce, the upstream value for filter), and use n_items x pages_per_item, capped at doc_pages, for page-consuming edges.
- **R49** (confirmed, functional; flows, values and estimates) `doc_engine/flows.py:657`  
  prune_to keeps only the sources a step depends on, so testing one step of a multi-source flow runs it as a single-source flow, with a different system prompt and different citations than the real run.  
  *How it shows:* In 'Check an invoice against its order', the user tests 'Read the order'. prune_to keeps only src_po, so multi_source(pruned) is False. The worker uses CITE_RULE ([p. 1]) and no input name, where the full flow uses CITE_RULE_MULTI ([Purchase order p. 1]). The test output's citations differ from what the real run gives, and its cache prefix and hash differ too, so the test does not show how the step behaves in the flow. Learned profiles under the same node id mix both forms.  
  *Suggested fix:* Keep the original multi-source status in the pruned graph (for example a 'multi_source': true flag that flows.multi_source honours), or keep every source node in the pruned graph.
- **R52** (plausible, functional; screens) `frontend/src/Run.tsx:314`  
  The Run screen joins the history and the live stream at the highest event id it received (after=s.lastId) and never looks back. Event ids are taken before commit, so an event with a lower id that commits after the snapshot is lost for that page view.  
  *How it shows:* worker._record inserts task_done (id 500), then waits for the quota row lock in de_release while de_admit, which holds that lock, inserts task_admitted (id 501) and commits. The person opens the Run page at that moment, and GET /api/jobs/{id} returns events up to 501 without 500. Event 500 commits a few ms later, and the hub, which is polling because an Activity tab is open, marks it seen. The Run page's EventSource then connects with after=501: the DB catch-up skips 500 and the hub does not push it again. For the rest of the run, 'Calls done' is one short, the step shows '199 / 200' and then '199 done', and the done card reports one call fewer.  
  *Suggested fix:* Open the stream with after=lastId-300 (the hub's own look-back) and rely on the existing event_id de-duplication, or compute after from the lowest id not yet seen.
- **R53** (plausible, functional; screens) `frontend/src/Run.tsx:314`  
  The stream sends no 'id:' lines and the EventSource URL is fixed at the after value from page load. Every automatic reconnect therefore replays all events since the page opened. Because the catch-up is capped at 30000 rows, after a long session a reconnect returns only already-seen events, and the events between the drop and the reconnect are lost.  
  *How it shows:* A person watches a large bulk job from its start. Once more than 30000 events have been written since the page opened, the hub drops the subscriber (queue full) or the proxy resets the connection. The browser reconnects to /api/stream?after=<id at page load>. The server sends the 30000 oldest rows, all duplicates that the client skips with an O(n) .some() each (about 9e8 comparisons), and then only new live events. Everything written during the drop is never delivered. If job_done falls in that gap, the screen stays 'Running' with a Cancel button and no Results button.  
  *Suggested fix:* Emit 'id: <event_id>' in each frame and honour the Last-Event-ID header on the server, or recreate the EventSource with the current lastId on error. Keep a Set of seen ids instead of a .some() scan.
- **R54** (plausible, functional; screens) `frontend/src/Run.tsx:98`  
  apply() copies the whole rates array on every task_done, and replay rebuilds the state from all events on every 50 ms tick. Replaying a large job is therefore quadratic per tick and freezes the tab.  
  *How it shows:* A person opens a finished 3000-page map job (about 3000 task_done events) and presses Replay. Every 50 ms the useMemo at line 345 re-runs apply over all events up to the replay clock, and each task_done does [...s.rates, x]. That is about 4.5M element copies per tick near the end, so a tick takes longer than 50 ms. The main thread saturates, the replay stutters and the page stops responding to Pause or Exit replay.  
  *Suggested fix:* Keep rates in a mutable array (or only the last 60 s window) instead of copying, and replay incrementally from the previous clock instead of from scratch.
- **R55** (plausible, functional; screens) `frontend/src/Builder.tsx:652`  
  Estimate and validate requests are never cancelled or sequenced, so a slower earlier response can overwrite a newer one. The header then shows the cost of a file or graph that is no longer selected, and the problem list (which enables or disables Test run) can be stale.  
  *How it shows:* The person picks a 2000-page PDF in the 'Estimate for' select. The /api/estimate request is slow because it loads page_tokens and profiles. More than 350 ms later they switch to a 3-page sample, whose request returns first. Then the 2000-page response arrives and setEstimate shows '2,000 calls · about $40' beside the 3-page file. The same race on /api/validate can leave Test run enabled with an error that the newest graph has.  
  *Suggested fix:* Track a request sequence number or an AbortController in the effect and ignore responses that are not from the latest run of the effect.
- **R56** (plausible, functional; screens) `frontend/src/lib.ts:238`  
  api() treats any 2xx response whose body is not JSON as success and returns null. Requests that never reached the application can then appear to have succeeded.  
  *How it shows:* In front of the app (Databricks Apps / Entra ID, the planned set-up), an expired session makes the proxy answer PUT /api/flows/{id} with a redirect that fetch follows to a same-origin 200 HTML sign-in page. res.ok is true and res.json() throws, so body is null and api resolves. The builder's autosave sets 'saved', so the 'Saving…' and 'Not saved' hints disappear, although nothing was stored. The person leaves, and their edits are gone. Other callers crash on null instead (RunDialog's r.job_ids[0] shows 'Cannot read properties of null').  
  *Suggested fix:* When res.ok but the content type is not application/json (and the status is not 204), throw an ApiError saying the response was not from the application.
- **R57** (plausible, functional; fake gateway and tests) `doc_engine/planner.py:311`  
  A system prompt that is only marked for caching is counted as free input in the admission estimate. The fake gateway caches any prefix of 1,024 tokens or more for every model, so it hides the case where Haiku or Opus (minimum 4,096) never cache it.  
  *How it shows:* Take a Haiku step whose system text is about 3,500 estimated tokens. is_cacheable marks it, because its threshold is 0.75 x 4096 = 3072. The planner then leaves the system prompt out of input_estimate (`0.0 if cacheable`) and schedules a warm-up. The real API ignores a cache marker below 4,096 tokens, so each call counts the full ~3,500 system tokens against ITPM and reports no cache read. On a 150-page classify step against Haiku's 200K ITPM (config.example.yaml), the ledger thinks each call costs ~1.9K input when it really costs ~5.4K. It admits close to 3x the input the endpoint allows, which brings input-limit 429s and pauses, and the warm-up is resent for every job because cache_warm is never refreshed by reads. The e2e starts the fake without --cache-min-tokens, so it uses 1,024 for every model (server.py:257, 383), reports cache hits, and the estimate looks right.  
  *Suggested fix:* Count the system tokens in input_estimate unless they are above the model's real minimum, not 0.75 of it. Let the fake take a minimum per model, matching the config (haiku/opus 4096), and have e2e pass it.

### Refuted

- **R62** `frontend/src/ApiPanel.tsx:58` The API panel builds the submit URL from an ASCII-only slug of the flow name and ignores the submit_url (by flow id) that the contract returns. For names without ASCII letters, or names that clash after stripping punctuation, the command to copy does not work. *Why not:* Publish (api.py:313-321) refuses a flow whose public_api.flow_key(name) is empty ('Give the flow a name before publishing') and one whose flow_key equals another published flow's. flow_key (public_api.py:37-39) and flowSlug (ApiPanel.tsx:14-16) both keep only [0-9a-z] after lowercasing. So '請求書チェック' cannot be published, because its key is empty. 'Invoice-check' and 'Invoice check' cannot both be published, because their keys are equal. The panel shows a URL only for a published flow whose contract loaded. For such a flow the slug is never empty and is never ambiguous with another published flow, and published() resolves it by flow_key (public_api.py:87). Not using submit_url is a style choice, not a defect in the stated scenarios.

## Review of 2026-12-02

A second independent review by reading the code, at commit `fb16a41`: seventeen reviewers (Claude Opus 5.5), one area each
(fourteen parts of the code and three sweeps across it: exposure of secrets and file content, several instances on one database,
and exhaustion by one caller or file), then a second reviewer for every finding who tried to refute it. Reviewers changed nothing;
some ran small local scripts to confirm library behaviour. They were told not to repeat anything already in this file, and the
missing sign-in (issues 15 and 26) was excluded on purpose.

- 99 findings were reported, 87 after removing near-duplicates. The second reviewers refuted 17. Of the 70 that survived,
  7 more were the same defect seen from another area, which leaves the 63 below.
- **Confirmed**, **plausible** and the severity mean what they mean in the review of 2026-11-20. No finding was rated high.
- 54 were fixed on 2026-12-02 and are listed under [Fixed](#fixed) with the same R numbers, each with how it was checked. What follows is what remains open: the lost-commit retries (R88, R91, R101) and the clean stop (R84), which need one design each; the two that concern several instances (R71, R124); R99, which matters once sign-in exists; R125, a limit on concurrent uploads; and R79, left for the owner's decision.
- The table counts all 63 as reported.

| Severity | Confirmed | Plausible |
|---|---:|---:|
| High | 0 | 0 |
| Medium | 21 | 2 |
| Low | 32 | 8 |

### Medium

- **R71** (confirmed, data-exposure; internal-api) `doc_engine/api.py:481` (also reported at `doc_engine/documents.py:343`, `doc_engine/documents.py:291`)  
  A deleted file is still served from other instances' page caches (and from this instance after a concurrent load).  
  *How it shows:* delete_document deletes the row and calls docs.forget, which clears only this process's DocumentCache. With several instances behind the load balancer, instance B that served a page of file X (from the Results screen, or the public /api/v1/files/X/pages/N address that the Record Review app links to) keeps X's full content in _docs (max 4) and its one-page windows (max 200). Suppose the user deletes X, a medical record, through instance A. Every page request that reaches B still returns X's pages with 200 until B evicts it or restarts, which on a quiet instance can be indefinitely. On one instance there is also a race. A page_view whose `SELECT ... content` started before the DELETE committed returns after forget() has run, and _load (documents.py:306-322) then stores the deleted file in the cache.  
  *Second reviewer:* I traced this at commit fb16a41 and it holds. 1. delete_document (doc_engine/api.py:467-482) deletes the row (line 480) and then calls docs.forget(document_id) (line 481). Its docstring promises that page views of the file "stop working". 2. forget (doc_engine/documents.py:324-328) only drops entries from this process's in-memory OrderedDicts. Nothing tells other processes: no pg_notify, no row in the events table, no version check. 3. page_view (documents.py:375-386) serves straight from the cache. It goes through _doc (289-294, which returns a cached entry with no database access) or window (342-346, which returns cached one-page bytes with no database access). The database is only read in _load, on a cache miss. 4. Two routes use it. The UI route /api/documents/{id}/pages/{page} (api.py:484-494) and the public route /api/v1/files/{file_id}/pages/{page} (public_api.py:142-153) both call docs.page_view; the public one gets it through register(..., docs.page_view) at api.py:826. 5. The web process's cache is DocumentCache(db, max_docs=4, max_windows=200) (api.py:195). Once the full document has been pushed out of _docs, the one-page PDFs in _windows can still be served. On a quiet instance they stay until LRU eviction or a restart. 6. Several instances on one database are a documented, supported setup: docs/operations/databricks.md "Running several instances", docs/how-it-works/README.md:104, and the api.py:4 docstring "every instance behind the load balancer". The databricks doc does say multi-instance has not yet been confirmed on Lakebase, and the current staging deployment may be single-instance. So the cross-instance case applies once the app is scaled out. That is why I rate this medium rather than high. 7. The single-instance race is real but narrow. Under MVCC, the SELECT in _load (documents.py:307) can see the row if its snapshot was taken before the DELETE committed. If forget() then runs at api.py:481, _load still stores d at line 319 afterwards, and window() caches the page at line 361. The deleted file then stays in this process's cache and keeps being served. Not in ISSUES.md: I grepped for cache, forget, DocumentCache, instance and page view. The only near match is issue ~101-103, a cleanup DELETE racing store_document, which is a different defect. Not by design: the docstring states the opposite. The consequence is that a file the user deleted, possibly a medical record, keeps coming back with 200 to anyone holding its page URL (Results screen or Record Review links). There is no sign-in, so that means anyone with the link. It also stays wrong after sign-in exists. The browser-side Cache-Control max-age=3600 is a separate, client-local effect.  
  *Suggested fix:* In DocumentCache.page_view (doc_engine/documents.py:375), after the bytes are built and before they are returned, run a cheap existence check: `SELECT 1 FROM documents WHERE document_id = %s`. If there is no row, call self.forget(document_id) and raise KeyError. Both routes already turn KeyError into a 404. One indexed primary-key lookup per page view fixes the stale cache on other instances. It also fixes the single-instance race, because the check runs after any _load/forget interleaving. The worker's material() path does not need it, because delete_document already refuses files that queued or running jobs use.

- **R79** (plausible, reliability; medical-flow) `doc_engine/medical_summary_flow.py:373`  
  Case facts and Documentation flags get every extractor's output in one call: about 265K input tokens on a 150-page record.  
  *How it shows:* A 150-page record gives 50 windows (window 4, overlap 1) for each of the four extractors. facts (edges f1-f4, lines 363-364) and s_flags (edges g1-g5) each send all four as material or reference in one request. At the flow's own expected_output figures (1100+2200+900+1100 per window) that is about 50 x 5,300 = 265K tokens of records, plus the system prompt. Extractor max_tokens is 6,000, so the input can reach about 1.2M. s_clinical gets x_clinical plus x_results, about 165K. On a model with a 200K context window the call gets a 400 'permanent' and the job fails after its ~200 extractor calls were paid for. Nothing stops it: Sonnet's itpm is 1,000,000, so CallTooLarge never fires, and R22 notes there is no context check. On a long-context model the call is billed at the long-context rate, which config.example.yaml marks as not modelled ('short-context rate'). facts also has thinking 'low' with max_tokens 3,000 (line 337). A truncated schema reply is not retried, so a long identity_findings table on a big record ends the job at the same point.  
  *Second reviewer:* The finding's mechanism is real; the code confirms each step of it. - medical_summary_flow.py:357-364 maps the source to four extractors with window 4, overlap 1. flows.windows (flows.py:186) gives 50 windows for 150 items. - facts reduces x_patient (f1) and takes x_clinical, x_meds and x_results as references (f2-f4). s_flags does the same through g1-g5. s_clinical reduces x_clinical with facts and x_results as references (c1-c3). - In planner.plan_target a reduce is a single group of every item (planner.py:220-221). References are 'sent whole with every call' (planner.py:295-310): ref_tokens is the sum of output_tokens over all upstream tasks. - worker.py:383-392 fetches every referenced task's output (WHERE task_id = ANY(...)) into the request. So facts and s_flags each get every extractor output in one call. - At the flow's own expected_output figures (1100+2200+900+1100 = 5,300 per window) that is about 265K input on 150 pages, and about 200K at around 110 pages. The only planner guard is CallTooLarge against itpm (planner.py:332-338), which is 1,000,000 for sonnet (config.example.yaml:34), so it never fires here. - There is no page limit on uploads (grep of documents.py, api.py, public_api.py and config finds none). gateway.py has no context-window or beta handling. - If the request is over the model's context, the job fails at facts after the roughly 200 extractor calls have been paid for. What I could not establish by reading is the context window of 'system.ai.claude-sonnet-5-5' on the Databricks gateway. If it is 200K, the failure is real for records of roughly 110 pages or more. If it is 1M, the calls succeed (only cost and quality suffer). So this is PLAUSIBLE, not CONFIRMED. Two parts of the report are wrong or weak: - The 'short-context rate' comment in config.example.yaml is on haiku only (line 30), not on sonnet. - The facts max_tokens / truncation point is secondary and speculative. Relation to ISSUES.md: R22 (ISSUES.md:65-68) already records that there is no per-request context-token check, and the finding cites it. But R22 is about reference PDFs. It does not cover this flow's design, which funnels every extractor output into single calls. R22's suggested fix (a check at planning) would also not prevent the loss: facts is planned only after all extractors have finished and been paid for. So the flow-shape problem is not already listed, though the missing guard is. The sample record is 30 pages (sample_pa_record.py:600), about 10 windows and 53K tokens, so tests and demos never reach the limit.  
  *Suggested fix:* First, find out the context window of the gateway's sonnet model and add it to the per-model config as context_tokens. Then, in planner.plan_target, add a check next to the itpm check (planner.py:331-338): if biggest + max_tokens > context_tokens, raise CallTooLarge. Also run the same estimate at submission time: for each reduce or reference step, add up the upstream expected_output values multiplied by the number of windows. That way an oversized record is refused before any extractor runs. In the flow, stop sending whole extractor outputs to facts and s_flags. Either add narrow per-window projections (identities, dates, allergies, other_facts, form_gaps), or put a condensing reduce in front of those steps, so facts and s_flags read a bounded input.

- **R84** (confirmed, reliability; cross-multi-instance) `doc_engine/worker.py:312` (also reported at `doc_engine/worker.py:312`)  
  A clean stop throws away replies that have already arrived and sends those calls again.  
  *How it shows:* An instance is redeployed or scaled in, which runs lifespan shutdown and then Worker.stop(). stop() cancels every _run task in _inflight (line 93-96). That includes the _run tasks whose reply has already been put on a record lane and is waiting at `await asyncio.shield(done)` (line 145). Cancelling one raises CancelledError in _run, and the except branch at line 311-312 calls _return_to_queue right away. That sets the task back to 'ready' (state='running' AND lease_owner = me) and releases its reservation. The lane is still running and later reaches the same reply. _record now finds state 'ready', or 'running' under another instance's new reservation, and takes the late-reply path (line 480-485). The paid reply is discarded, and the call is admitted and paid for again, by another instance or after restart. stop() then waits up to 10 s 'so replies that already arrived are recorded' (line 97-99). By then every queued reply has already been returned to the queue, so that wait achieves nothing. The more the lanes have backed up (a slow Lakebase, or a lane in _record_patiently's 60 s wait), the more finished calls each deploy throws away. Long reduce replies cost the most.  
  *Second reviewer:* I traced the path and it holds. It is not in ISSUES.md: neither open, nor fixed, nor in the 2026-11-20 review. R25 and fixed item 8 are about other paths. 1. Worker.stop() (doc_engine/worker.py:93-96) cancels every task in _inflight and gathers them before it waits for the lanes. The only caller that cancels these tasks is stop() (grep for _inflight). It runs from the FastAPI lifespan shutdown (api.py:217-218) and from the cli worker (cli.py:289, 319). 2. A _run task whose reply is already queued is parked at `await asyncio.shield(done)` (worker.py:145). Cancelling the outer task raises CancelledError in _run at that await, while the inner `done` future is left alone. That is standard shield behaviour. 3. The except branch at worker.py:311-312 then calls `_return_to_queue(task, reservation_id, "cancelled")` straight away. It does not check whether the reply was already handed to a lane. _return_to_queue (worker.py:579-590) sets the task to 'ready' (or 'cancelled' if its job ended) WHERE state='running' AND lease_owner=me, clears reservation_id, and releases the reservation with its counted figures. 4. The lane is still running, since recorders are cancelled only after the join wait (worker.py:98-105). It later reaches the queued item. _record_patiently calls _record, and _record's ownership check at worker.py:476-485 finds state != 'running' or a different reservation_id. So the reply takes the task_late_reply path: the call row is kept and the output is discarded. de_release is a no-op, because the reservation was already released (released_at check in de_release). 5. The task is now 'ready'. Another instance admits it at once, or this one does after restart, and the call is made and paid for again. Two things confirm this is not the intended behaviour. The code's own comments say so: line 145 ("if this call's task is cancelled now, its reply is still recorded") and line 97 ("Replies that already arrived are paid for: give the lanes a moment to record them"). And the 10 s lane wait at line 99 cannot save any reply whose _run task was cancelled. The only race is the item a lane is recording at that moment: whichever transaction takes the task row lock first wins. Practical impact is bounded by the lane backlog at the moment of stop. That is near zero on a fast database. It is real on a slow Lakebase, or while a lane sits in _record_patiently's pauses of up to 60 s, which is exactly why record lanes and that wait exist. The cost is duplicate paid calls and delayed jobs on every redeploy or scale-in. A long reduce reply is the worst case. There is no data corruption, so I rate it medium rather than high.  
  *Suggested fix:* In _run, set a local flag `handed = False` just before calling `_record_in_lane`, either inside it or by splitting the put from the await, so it is True once `put_nowait` has run. In the `except asyncio.CancelledError` branch, call `_return_to_queue` only when `not handed`, then re-raise. The lane then either records the reply during stop()'s 10 s join, or it returns the task itself: `_record_patiently` already calls `_return_to_queue` after its last failed retry. If the recorder is cancelled after the timeout with items still queued, those tasks stay 'running' under this worker. stop() already deletes the workers row and runs `de_reap(dead, 0)` (worker.py:107-109), which returns this worker's leftover calls to the queue, so nothing is stranded. An alternative with the same effect: in stop(), first cancel only the _inflight tasks that have not handed off a reply, then join the lanes, then cancel the rest.

### Low

- **R88** (confirmed, correctness; worker) `doc_engine/worker.py:463`  
  Retrying _record after a lost commit acknowledgement inserts a second calls row, so the call's cost is counted twice.  
  *How it shows:* The connection drops after the server has committed _record's transaction but before the commit acknowledgement or pipeline sync reaches the worker. psycopg raises OperationalError, and Db.run (db.py:97) runs the whole transaction again, as does _record_patiently. The retry inserts the calls row again with the same tokens and cost (line 463), then finds the task 'done' and takes the late-reply branch. calls now holds two rows for one paid call. Job cost, the per-call cost used for reporting (calls.cost), and the counts in finish_job_if_done include it twice, and a spurious task_late_reply event is emitted.  
  *Second reviewer:* I traced the path and it happens as described. worker._record (worker.py:449-573) runs one transaction through Db.tx (db.py:160-168). Db.tx wraps the work in pipeline() + transaction() and hands it to Db.run (db.py:143-154). Db.run catches OperationalError/InterfaceError and runs the whole function again, up to 3 times. Separately, _record_patiently (worker.py:333-350) catches DatabaseUnavailable/OperationalError and calls _record again, up to 7 times. Suppose the server commits but the connection drops before the worker sees the commit result. psycopg raises OperationalError, Db.conn discards the connection (db.py:119-121), and the retry runs go() again on a fresh connection. In that retry: - The INSERT INTO calls at worker.py:462-471 has nothing that stops a duplicate. The calls table (sql/001_schema.sql:191-217) has only a bigserial call_id key and no unique constraint on task_id or reservation, and there is no ON CONFLICT clause. - The task is now 'done', or ready/failed with reservation_id NULL. So the ownership check at worker.py:480 sends it down the late-reply branch: it emits a spurious task_late_reply event and calls de_release on a reservation that was already released, which does nothing. The duplicate calls row commits. The duplicate row is read in several places: - Job cost: api.py:597 sums calls.cost. - Per-job call counts and output_tokens: api.py:560, cli.py:110-147 and 279. - The job_done event's call count: planner.py:431. - Recent throughput: api.py:180. The ledger (quota/reservations) does not read calls, so admission is not affected. The effect is limited to reporting: one call's cost, tokens and count appear twice, plus one stray event. It is also rare, because it needs a connection loss in the gap between the server commit and the worker reading the result. ISSUES.md does not list it. R31 (ISSUES.md:84-87) is the same kind of problem (a Db.run retry of a write that is not idempotent) but covers only de_admit, not _record. Fixed item 2 (ISSUES.md:237) is about a genuine late reply from a re-sent call, not a retry of the same transaction.  
  *Suggested fix:* Make the calls insert idempotent per reservation. Add `reservation_id bigint` to calls with `CREATE UNIQUE INDEX ... ON calls (reservation_id) WHERE reservation_id IS NOT NULL`. In _record, insert reservation_id and use `ON CONFLICT DO NOTHING RETURNING call_id`. If no row comes back, this is a retry of a transaction that already committed: return at once, with no late-reply event and no state changes.

- **R91** (confirmed, correctness; db-config) `doc_engine/db.py:154`  
  Db.run re-runs a whole Db.tx transaction after a connection loss at COMMIT, so a committed transaction is applied twice (R31's class, beyond de_admit).  
  *How it shows:* Db.tx (line 161) is retried by run() on any OperationalError, including one raised while the COMMIT reply is in transit after the server has already committed. R31 names only de_admit, which _dispatch now calls without run(). The same thing happens to every tx: (a) submit_job: the retry re-INSERTs the same job_id, and the UniqueViolation (not retried) propagates. The UI's POST answers 500 although the job is queued and will run; the person submits again and both jobs run and are charged. On the public endpoint, the except branch (public_api.py:285-287) deletes the documents that request uploaded, so the committed job fails at its first call with 'document not found', and the caller sees an error. (b) worker._record: the retry finds the task already 'done', takes the late-reply branch and INSERTs a second `calls` row for the same reply, so that call's tokens and cost (calls.cost, the stored price) are counted twice in every total.  
  *Second reviewer:* I traced the code and the finding holds. The only open question is how often it happens: the connection has to drop in the moment after the server commits and before the reply arrives. That is the same timing R31 depends on. How the retry happens: - db.py:147-158: `Db.run` re-runs `fn` on a new connection after any `psycopg.OperationalError` or `InterfaceError`, up to 3 tries. - db.py:161-169: `Db.tx` wraps `fn` in `async with conn.pipeline(), conn.transaction()` and sends it through `run`. COMMIT is sent when `transaction()` exits, inside that same try block. If the connection is lost while the COMMIT reply is on its way back, libpq/psycopg raises OperationalError ("server closed the connection unexpectedly"), even though the server has already committed. `run` then replays the whole transaction. - Nothing tells a commit-time failure apart from an earlier one. `conn()` (db.py:122-124) just discards the connection and re-raises. R31 in ISSUES.md (lines 84-87) covers only `de_admit`. worker.py:259-262 now calls `de_admit` directly on `db.conn()`, not through `run`, so R31's fix covered that one call only. ISSUES.md lists nothing for the general `tx` case. (a) submit_job: - planner.py:112 makes `job_id = flows.new_id("job")` outside `go`, so the replay re-INSERTs the same primary key (jobs.job_id is a PRIMARY KEY, sql/001_schema.sql:47). - UniqueViolation is an IntegrityError, which `run` does not retry, so it reaches the caller although the job is committed. - public_api.py:286-288: the except branch deletes the documents this request uploaded. Nothing in the schema references documents (no REFERENCES to it), so the delete succeeds and the committed job is left without its files. - The UI path answers 500 for a job that is queued and will run. (b) worker._record (worker.py:449ff, committed with `self.db.tx(go)`): - `go` first INSERTs into calls with no uniqueness key on (task_id, reservation_id); calls has only call_id bigserial (schema:191-192). - It then reads the task. After the first commit the task is no longer 'running', so the replay takes the late-reply branch (worker.py:483-488). The second calls row is kept, and `de_release(..., 'late')` is meant to do nothing for a reservation already released. - So one reply is stored twice, and its cost and tokens count twice in the totals (api.py:597-601 sums calls.cost; planner.py:431 and cli.py:110 count calls). - `_record_patiently` (worker.py:333-352) adds an outer retry loop around the same transaction, which widens the exposure. Why low: the timing window is very narrow. The results are one call's cost counted twice, or one job that answers 500 (or loses its uploaded files on the public endpoint). No quota is corrupted, and nothing leaks.  
  *Suggested fix:* In Db.tx, keep run()'s retries for failures before COMMIT, but stop retrying once COMMIT has been sent. One way: run the body inside the transaction, set a flag just before the transaction block exits, and when an OperationalError or InterfaceError arrives with the flag set, raise a distinct CommitOutcomeUnknown instead of retrying. Then make the two callers that matter safe to replay: - submit_job: on UniqueViolation for its own pre-generated job_id, return the job_id, since the job exists. - _record: add a unique index on calls(task_id, reservation_id) (with reservation_id stored in calls) and use INSERT ... ON CONFLICT DO NOTHING, so a replay does not add a second row.

- **R99** (plausible, security; internal-api) `doc_engine/api.py:500`  
  State-changing JSON routes accept text/plain bodies, so cross-site form posts can start, cancel or unpublish once sign-in exists.  
  *How it shows:* Every JSON route parses request.json() without checking Content-Type, and upload (line 458) takes any raw body. A page on another site can submit `<form method=POST enctype=text/plain action=https://app/api/jobs>` with a field whose name and value join into valid JSON, for example {"flow_id":"flow_x","count":50,"confirm_saturation":true,"pad":"="}. That is a 'simple' request with no CORS preflight. POST /api/jobs/{id}/cancel, /api/flows/{id}/unpublish and /api/documents need no body at all. Today, with no sign-in, this changes nothing. Once Databricks/Entra sign-in uses a session cookie that the browser sends on cross-site top-level POSTs (SameSite=None, or the Lax+POST grace window), a person who is signed in and visits a hostile page starts 50 jobs on the shared quota, cancels running jobs or unpublishes flows. It stays wrong after sign-in, and it is cheap to close now.  
  *Second reviewer:* The code does what the reporter says. - `POST /api/jobs` (doc_engine/api.py:498-545) calls `await request.json()` at line 500. In the installed Starlette (.venv/lib/python3.12/site-packages/starlette/requests.py:264-268), that is just `json.loads(await self.body())` and never looks at Content-Type. - A cross-site `<form enctype=text/plain>` body built as `name=value` (for example the name `{"flow_id":"x","count":50,"confirm_saturation":true,"pad":"` and the value `"}`) is valid JSON. It passes the count check (line 529) and the confirm_saturation gate (line 531), so up to MAX_JOBS_PER_SUBMIT jobs start on the shared quota. - `POST /api/jobs/{id}/cancel` (api.py:612) and `POST /api/flows/{id}/unpublish` (api.py:384) take no body, so any cross-site form POST reaches them. - Nothing prevents this. The only middleware, body_limit (api.py:224-232), checks size only. There is no CORS, Origin, Sec-Fetch-Site, X-Requested-With or CSRF check anywhere in doc_engine/*.py. - ISSUES.md does not list it. Issues 15 and 26 (lines 23-24) cover the missing sign-in and the saturation check, not cross-site request forgery. Two of the reporter's details are wrong. DELETE routes (`/api/documents/{id}`, `/api/flows/{id}`) and PUT cannot be sent from a plain form, so file deletion is not reachable this way. A forged `POST /api/documents` only stores a junk text file. Why PLAUSIBLE and not CONFIRMED: the attack only matters if the browser sends the sign-in cookie on a cross-site top-level form POST. That cookie belongs to the Databricks Apps / Entra proxy, and its attributes cannot be read from this repository. Issue 26 says "On Databricks Apps the platform decides who can reach it", so a platform session cookie may already exist today. The attack works if that cookie is SameSite=None, if Chrome's Lax+POST grace window applies (cookie with no SameSite set), or if the apps' parent domain is not on the Public Suffix List, so that another tenant's app counts as same-site. If the cookie is SameSite=Lax or Strict on a public-suffix domain, the browser does not send it and the attack fails.  
  *Suggested fix:* In the existing body_limit middleware (doc_engine/api.py:225), refuse POST/PUT/DELETE/PATCH requests to /api/* paths outside /api/v1 with 403 unless one of these holds: - the Sec-Fetch-Site header is absent, "same-origin" or "none"; - the Origin header, when present, matches the request's own host. That covers body-less routes like cancel and unpublish too, which a Content-Type check alone would miss. Optionally also require application/json on the JSON routes.

- **R101** (confirmed, correctness; public-api) `doc_engine/public_api.py:283`  
  A lost connection at commit makes submit_job retry: the caller gets 500 while a job already exists, and on uploads that job's file is then deleted.  
  *How it shows:* planner.submit_job runs its insert through db.tx, which goes through Db.run, and Db.run retries on OperationalError (db.py:144-158). The connection to Lakebase drops after the server has committed the job insert but before psycopg reads the COMMIT reply. Db.run runs `go` again with the same job_id, and INSERT INTO jobs fails with UniqueViolation, which is not retried. The public handler's except branch (public_api.py:287-292) then deletes every file this request stored, re-raises, and the caller gets a bare 500. The committed job is queued on a document that no longer exists and fails at its first call with 'document ... not found'. On the JSON path (file ids, nothing deleted), the committed job runs, but the caller never learned its id and normally submits again, so the flow runs and is paid for twice. This is the same non-idempotent-retry pattern as R31, which is listed only for de_admit.  
  *Second reviewer:* I followed the path and it holds as described. The only thing that keeps it low is that the connection has to drop in the short gap after the server commits and before the COMMIT reply arrives. - **The retry reuses the same id.** planner.submit_job (doc_engine/planner.py:112) creates job_id = flows.new_id("job") once, outside the inner `go`. It then calls db.tx(go) (planner.py:152) with the default retries=3. - **A lost connection is retried, the duplicate-key error is not.** db.tx wraps `go` in conn.pipeline() + conn.transaction() and hands it to Db.run (db.py:144-158). Db.run retries on OperationalError and InterfaceError, which is what psycopg raises when the connection is lost, including while it reads the COMMIT result. Db.conn() throws away the broken connection, and the next attempt runs `go` again on a fresh connection with the same job_id. jobs.job_id is the primary key (sql/001_schema.sql:47), so `INSERT INTO jobs` raises UniqueViolation. That is an IntegrityError, which Db.run does not catch, so it reaches public_api.py. - **The handler then deletes the files and returns 500.** In the except branch (public_api.py:287-292) it is not a ValueError, so every document in `stored` (the ones uploaded by this request and not reused) is deleted, and the error is re-raised as a 500. - **Nothing blocks the delete.** No foreign key links jobs to documents (only job_steps and tasks reference jobs), so the delete succeeds. The committed job, with its job_steps and job_submitted event, stays queued on a document_id that no longer exists, and it fails at its first call. - **JSON path (file ids, nothing deleted).** The committed job runs, but the caller got a 500 and never saw its id. A normal client resubmits, so the flow runs and is paid for twice. Not in ISSUES.md. R31 covers the same non-idempotent-retry pattern only for de_admit (db.py:97). R41 covers the cleanup deleting a document that a concurrent request reused, which is a different trigger. Neither covers submit_job being retried after its commit. I could not establish how often Lakebase drops a connection at commit. In practice this is a rare edge case, hence low severity.  
  *Suggested fix:* In planner.submit_job, call `await db.tx(go, retries=1)` so a lost connection at commit is not replayed. Better, keep the retries but make the insert idempotent: catch psycopg.errors.UniqueViolation on the retry, or use INSERT ... ON CONFLICT (job_id) DO NOTHING and stop when no row was inserted. Either way, treat an existing jobs row with this job_id as success and return job_id. In public_api.py's except branch, skip the document DELETE if SELECT 1 FROM jobs WHERE job_id = ... finds the job.

- **R124** (plausible, correctness; cross-multi-instance) `doc_engine/db.py:238`  
  One instance's start-up prunes a model's quota row that another running instance still submits work for.  
  *How it shows:* A model (say 'haiku') is removed from the settings and the app is redeployed while an old instance (or a separate serve process) is still running with the old settings. The new instance's lifespan runs sync_models(prune=True). That deletes the 'haiku' quota row because nothing of it is waiting or running at that moment. The old instance still validates 'haiku' as configured and accepts a job, from the builder or /api/v1, that plans 'haiku' tasks. de_admit only iterates over quota rows (001_schema.sql:323-331), so those tasks are never admitted, never failed and never reported. The job stays 'queued' or 'running' forever, and the public caller polls indefinitely.  
  *Second reviewer:* I traced the code, and the mechanism is real. Whether it can happen depends on how the app is deployed, which I could not establish from the code. What the code does: - api.py:202-204: the lifespan runs apply_schema and then sync_models(db, cfg), with prune=True by default. - db.py:235-242: prune deletes every quota row whose model is not in this instance's cfg.models. The only rows kept are models with a task in waiting, ready or running state, or with an open reservation. - Nothing serialises the prune with submissions from other processes. No lock is taken, and the check looks only at tasks that already exist. - Submission validates models against the submitting instance's own settings. See planner.py:85 (flows.validate(graph, list(cfg.models))), api.py:336/350/406, and plan_target at planner.py:~237, where model_cfg(cfg, model) is checked against config.py:213. An instance that still has 'haiku' in its settings therefore accepts and plans 'haiku' tasks after another instance deleted the row. - de_admit (001_schema.sql:322-331) loops only over quota rows, joined to their ready tasks. A ready task whose model has no quota row is never selected. - I found no stuck-task watchdog and no "no quota row" check in worker.py, planner.py or the SQL. I grepped for stuck, queue timeout and quota row. - So the job stays queued or running with no error until someone cancels it. Cancelling still works. - The old instance never re-creates the row, because sync_models runs only at its own start-up. Not in ISSUES.md: R34 and the priority-3 item "A model removed from the settings leaves the quota panels" describe the change that introduced this prune. Neither mentions the hazard. Issue 78's multi-instance item is about apply_schema deadlocks, which is a different problem. Why PLAUSIBLE and not CONFIRMED: it needs two processes that use the same database at the same time and have different model lists, with one of them (re)starting. Examples are an old and a new app instance overlapping during a redeploy, or a separate serve process with older settings. I cannot tell from the code whether Databricks Apps ever runs the old and new instance side by side during a redeploy. The task does say the app may run as several instances sharing one database. A related single-instance case does not need the prune at all. Suppose a job is in progress and its later step uses 'haiku', and the app is restarted with 'haiku' removed. plan_target's model_cfg then raises KeyError when it plans that step, whether or not the row was pruned. So in that case the prune changes how it fails, not whether it fails. Practical impact: only an operator removing a model during an overlapping deployment triggers it, and the job can still be cancelled. Hence low.  
  *Suggested fix:* Smallest fix: stop de_admit from passing over these tasks silently. In de_admit, or in a periodic check in the worker, fail with a clear error any ready task whose model has no quota row (for example: "model X is not configured on this deployment"). A cheaper fix on the submit side: in planner.submit_job and plan_target, run the quota INSERT ... ON CONFLICT DO NOTHING for each model the graph uses, so a submitting instance that has the model re-creates its row. Alternatively, drop the DELETE in sync_models and filter the quota panels by cfg.models instead.
- **R125** (plausible, resource; cross-dos) `doc_engine/documents.py:236`  
  Large files are held in memory several times over, with no limit on concurrent uploads or loads.  
  *How it shows:* read_body keeps up to 200 MB of chunks and then joins them into a second 200 MB copy. store_document then runs pypdf, sha256, or a PIL decode of up to 60 MP plus a LANCZOS resize, all synchronously on the event loop. DocumentCache._load copies the fetched bytea again with bytes(row['content']) (line 311). The API cache (4 files) and the worker cache (8 files) each keep a full copy of the same file in one process. Scenario: 10 concurrent 200 MB uploads to /api/v1/files, which needs no sign-in, reach about 4 GB at peak. Or page requests that cycle over 5 large stored files: with max_docs=4 the API cache evicts on every request, so each request pulls 200 MB from Lakebase and parses it again. Either way the instance runs out of memory or keeps its loop busy for seconds at a time.  
  *Second reviewer:* Traced in doc_engine at fb16a41. Most of the finding holds. Whether it actually causes an out-of-memory crash depends on two things the code does not show: how much memory the Databricks Apps instance has, and whether the Apps proxy limits request bodies. What holds: - documents.py:230-237: read_body appends every chunk to a list and then calls b"".join. While that join runs, a 200 MB upload is held twice (about 400 MB). public_api.py:137 (the /api/v1/files body path) and api.py:461 (/api/documents) both use it. - The multipart path does the same. public_api.py:135 and :225 call read_part, which loads the whole part into memory with part.read(limit+1) (documents.py:245). - Nothing limits how many uploads or loads run at once in a process. The only Semaphore is the database pool (db.py:85). - store_document (documents.py:257-259) calls prepare(), which runs pypdf page_count or the PIL decode and resize, and then sha256 over the whole file. All of this runs synchronously on the event loop. - In the default setup that event loop also runs the worker (api.py:212-215 starts Worker in the lifespan), so a parse lasting several seconds also stalls the worker's streaming and heartbeats. - The API cache (api.py:195, max_docs=4) and the worker cache (worker.py:45, default max_docs=8) are separate DocumentCache instances in the same process. A file used by both is held twice. Each cache is bounded by number of files, not bytes, so 4+8 entries of up to 200 MB each can reach about 2.4 GB. - The bundled client submits with --parallel 8 by default (client/docengine_client.py:438, :322). Running it over a folder of large scans puts eight full files in memory at once with no attacker involved. What is wrong in the finding: - documents.py:311 makes no extra copy. psycopg 3.3.9's text-format bytea loader already returns bytes, and bytes(x) on an exact bytes object returns the same object (checked: bytes(b) is b == True). - The real extra copy on that path is elsewhere: the text-format result holds the bytea as hex (about 2x the file size) inside libpq until it is unescaped. That is still a transient memory multiplier when loading a file. - Cycling page views over 5 large files with max_docs=4 does refetch 200 MB from Lakebase each time, but that is a slowdown, not a crash. Why PLAUSIBLE and not CONFIRMED: - The out-of-memory outcome depends on the instance's memory size and on any request-size limit at the Databricks Apps proxy. Neither is in the repo. - The Apps proxy also requires a workspace login, so 'no sign-in' here means any workspace user, not the internet. Not already listed: ISSUES.md #25 only capped each upload at 200 MB, R7 only stopped duplicate loads of the same file, and R9/R10/R11 cover declared lengths, JSON bodies and pixel counts. None of them limits total memory or concurrency across uploads.  
  *Suggested fix:* 1. Collect the body in a bytearray in read_body (documents.py:230-237) and return it with bytes(buf), or spool it to a temp file, so the join no longer holds two copies. 2. Add a module-level asyncio.Semaphore of about 2-3 for uploads and store_document, and hold it in both upload handlers (public_api.py:135/137/225, api.py:461) and around DocumentCache._load. 3. In store_document, run prepare() and hashlib.sha256 through asyncio.to_thread so the event loop it shares with the worker is not stalled. 4. Bound DocumentCache by total bytes as well as by number of files. 5. Optionally give the API one cache with the worker (pass state['worker'].docs to the page views when a worker exists) so a file is not held twice. Leave line 311 alone: it makes no copy.

### Refuted

- `doc_engine/worker.py:252` The lease is never renewed: it counts from admission and also covers file loading, the lane wait and the database retries, so a live worker's call can be reaped and sent twice
- `doc_engine/worker.py:330` _inflight is keyed by task_id, and a finishing old run pops the entry of a newer run of the same task
- `doc_engine/api.py:751` Unauthenticated GET /api/diag opens two unpooled Postgres connections per request and blocks the event loop with three synchronous SDK token lookups
- `doc_engine/gateway.py:217` A 401 from the gateway fails the job outright, and the cached OAuth token is not discarded
- `doc_engine/prompts.py:109` File text and earlier outputs are placed inside <page>/<item>/<reference> tags without escaping, so content can forge page boundaries
- `doc_engine/documents.py:116` A multi-page TIFF (a typical fax) is stored as one page; the other pages are dropped without a word
- `doc_engine/api.py:766` /api/diag freezes the shared event loop with synchronous SDK token lookups, opens two new Postgres connections per call, and resets worker measurements on a plain GET
- `doc_engine/documents.py:260` File ids are shared between callers through content de-duplication, and the page route serves any stored file, so owner scoping cannot be added later without changing both
- `client/web/server.py:68` urllib follows redirects and sends the bearer token to the redirect target; a POST upload becomes a GET
- `client/web/index.html:174` Printing with the source page open squeezes the summary and cuts off table columns
- `frontend/src/Results.tsx:30` The citation pattern backtracks quadratically on a long run of whitespace after 'p.', freezing the Results tab
- `doc_engine/medical_summary_flow.py:154` The shared rule 'write NOT DOCUMENTED' conflicts with section rules that drop empty parts and their headings
- `doc_engine/cli.py:192` `load` and `worker` rewrite the shared per-model limits from whatever local config they run with, even for a load that is then refused
- `client/docengine_client.py:61` The client's bearer token is forwarded to whatever host a redirect points to, including plain http
- `doc_engine/worker.py:441` Content derived from a record cannot be erased, and copies of it reach error columns
- `doc_engine/documents.py:197` No limit on pages per file or calls per job: a 10 MB PDF of 99,000 blank pages becomes 99,000 paid calls per step
- `doc_engine/api.py:448` Nothing is ever deleted from events, calls, tasks, reservations or caller-sent files, and the Files list scans every job each time

## Review of 2026-12-04

A review of everything changed since the review of 2026-12-02 (commits `fb16a41` to `d8f0ca3`: the 54 fixes of that review
and a few small features). Twelve reviewers (Claude Opus 5.5), one per area of the change, two of them cutting across
it (Python 3.11 compatibility, and a walk through one job end to end), then a second reviewer per finding. Nobody changed
code. 17 findings were reported, 9 after removing repeats; all 9 were confirmed, none was rated high, and all 9 had been
introduced by the changes under review. All 9 were fixed the same day. Two were the same defect seen from the server and from the screen, so they are listed under [Fixed](#fixed) as eight rows, R126 to R133.
Areas with no findings: the worker, the database and gateway code, the public endpoint, the Run and Results screens,
Python 3.11 compatibility.

## Review of 2026-12-08

A review of everything changed since the review of 2026-12-04 (commits `d8f0ca3` to `698a77f`: the fixes of that review,
the Sent view, the Fax urgency sample flow, and the builder basics). Nine reviewers (Claude Opus 5.5), one per area of the
change, then a second reviewer per finding. Nobody changed code. 18 findings were reported, 12 after removing repeats; 10
were confirmed and 2 judged plausible, none refuted, none rated high. Two were one defect seen from two sides, which leaves
11. The five whose fix the second reviewer graded trivial were fixed the same day (R134 to R138, under [Fixed](#fixed)).
Six were graded small or needing care and left for the owner to decide; on 2026-12-09 the owner asked for two of them, R139 and R144, and then for the other four. All eleven findings of this review are now under [Fixed](#fixed).
Areas with no findings beyond these: the Sent view's rebuild against the worker (every branch matches), the Run screen
during a live run.


## Review of 2026-12-13

The whole project was reviewed again by 20 reviewers, one area each, read in full; every finding was then checked
by two further reviewers working apart, one tracing the failure and one trying to refute it. Three more rounds
looked across the project through one lens each (every number shown, every error path, every SQL statement, the
changes since the last review, and so on) until a round added little. 338 agents in all. 161 distinct findings
were raised: 135 were confirmed by both checkers, 6 by one, and 20 were refuted. They are numbered R145 to R285.

- **125 are fixed**: 79 on the first pass and 46 on a second pass the same day, listed below. Checked with 66 unit tests and the 64 end-to-end checks, all passing.
- **4 wait for the owner**, each with the reason.
- **12 are open**, each with the reason it was left.

Three were rated high. All three are fixed: two patterns whose time grew with the cube of a run of spaces (in a
prompt's `{{Name}}` and in the checks on a run), each able to stop the whole process for minutes from one small
request, and the documented hosted start command, which ran `samples --force` before the schema was up to date.

### Waiting for the owner

- **R148** (confirmed, medium) `sql/001_schema.sql:532`  
  de_release's drain-adjusted input correction is almost always zero, so the input level never takes in a call's actual input and an underestimated step is admitted at several times ITPM  
  *Why it waits:* The scheduler's input accounting. The proposed change models input the way output is modelled. It alters admission arithmetic, so it waits for the owner and a run on the real gateway. Output, not input, has been the limit in every measured run.  
  *Suggested fix:* Model input the way output is modelled. In de_admit, extend the in-flight query at line 370 to `SELECT coalesce(sum(counted_output),0), coalesce(sum(counted_input),0), count(*) INTO open_output, open_input, open_calls ... WHERE released_at IS NULL`. Test `v_in + open_input + est_in > q.in_capacity` at line 402, and use the same expression for excess at line 404. At line 437, store `in_level = v_in` so nothing is added at admission. In de_release, replace lines 527/531-532 with `in_level = greatest(0, q.in_level - dt * greatest(q.itpm,1)/60.0) + v_in` and drop `drained`. Closing the reservation removes the estimate from the look-ahead exactly, and no input added by other calls is ever subtrac
- **R159** (confirmed, medium) `doc_engine/documents.py:54`  
  Stamping a rotated page turns its content but not its kept annotations, so typed form values fall off the page or land in the wrong place  
  *Why it waits:* Needs the annotation boxes and their drawn appearance turned with the page, checked by eye on real forms. Rare: a form filled in on a computer and stored with a rotation.  
  *Suggested fix:* In stamp_page, rebuild the same transformation that transfer_rotation_to_content uses: translate by minus the MediaBox centre, rotate by -rotation, then translate by minus the minimum corner. Compute it before /Rotate is cleared, and after the transfer apply it to every entry in page["/Annots"]:
- map both corners of /Rect and take min/max, as pypdf does for the boxes;
- map /QuadPoints, /Vertices, /L and /InkList when present;
- pre-multiply the rotation into each appearance stream's /Matrix (for /AP /N, /D, /R, including every state stream), so the drawn value turns with the page.

A simpler, safer fix is to skip transfer_rotation_to_content entirely. Keep /Rotate, and put the strip on the
- **R180** (confirmed, medium) `config.fake.yaml:84`  
  config.fake.yaml uses the same database and schema as the real config, so a fake-gateway run and a real run take each other's calls and overwrite each other's quota rows  
  *Why it waits:* Only matters when the simulated gateway and a real gateway are run against one database. The fix (a schema of its own for the simulated setup) also hides every earlier simulated run, so it is left for a quiet moment.  
  *Suggested fix:* 1. Add `schema: docengine_fake` under `postgres:` in config.fake.yaml. apply_schema (db.py:233-234) already creates the schema, and the serve start and db init both call it.
2. In fake-gateway.md:130, change the `postgres.schema` row to that value.
3. Correct the claim at fake-gateway.md:138-139: separate tokens alone do not keep the two setups apart; the separate schema does.
- **R184** (confirmed, medium) `frontend/src/Run.tsx:505`  
  The per-minute quota gauges put the 'ceiling the scheduler stays under' at 95% of OTPM/ITPM, but the ledger drains at the full limit, so under sustained load the bar sits at or above 100%, past the mark  
  *Why it waits:* How the quota gauges are explained is part of what the owner presents; the wording and the mark are theirs to decide.  
  *Suggested fix:* Drop the `mark` prop from the two per-minute Gauges in ModelGauges (Run.tsx:505, 507) and from the finished/replay per-minute gauge (around Run.tsx:741). Otherwise draw it at 100% and call it the endpoint's limit. Reword Activity.tsx:115 and Run.tsx:736, and update run-screen.md:243-245, activity-screen.md:57-58 and monitoring.md:49. They should say the per-minute figure is expected to reach the limit under sustained load and can briefly go past it during the opening burst. The margin applies to the burst budget (out_capacity), which the Burst budget gauge already shows. If the intent is really to stay at 95% of the rate, drain at otpm*(1-margin) and itpm*(1-margin) in de_admit, de_release a

### Open

- **R177** (confirmed, medium) `doc_engine/checks.py:117`  
  Checks treats a bare page number in a table's Pages column, or a page in round brackets, as a reference when it counts lines without one, but counts it nowhere else. Those pages show as never cited, and a page number the file does not have is never flagged.  
  *Suggested fix:* In checks.py, add a helper that yields the references uncited_lines already accepts and citations() misses:
- the cell under a header named Pages (or the final bare-number cell of a table row), parsed with page_numbers() after removing a leading "p."/"pp.";
- round-bracket or running-text "p. N" forms.

Return them in the same shape as citations() ({"at", "text", "refs": [{"name": "", "pages": [...]}]}), skipping cells that already hold a bracket  
  *Why it is open:* Whether a page written without square brackets counts as a reference is a choice about what the checks measure, to settle with the owner.
- **R189** (confirmed, low) `sql/001_schema.sql:357`  
  A 'held' answer makes the dispatcher sleep up to hold_on_429_max_s and ignores retries that fall due sooner on other models  
  *Suggested fix:* This goes in de_admit, before the final RETURN at sql/001_schema.sql:468. When last_reason = 'held', fold in the earliest due retry and cap the wait at 1 s: `SELECT extract(epoch FROM min(not_before) - clock_timestamp()) INTO w FROM tasks WHERE state='ready' AND not_before > clock_timestamp(); IF w IS NOT NULL THEN best_wait := least(best_wait, greatest(w, 0.05)); END IF;`. Then also apply `best_wait := least(best_wait, 1.0)`, so the cancel/gate-  
  *Why it is open:* A change inside de_admit, the scheduler's admission function. Left until after the demo of 18 December and a run on the real gateway.
- **R218** (confirmed, low) `frontend/src/Builder.tsx:918`  
  saveNow and its retry bypass the one-at-a-time save chain, so a concurrent autosave goes out without a revision and can be overwritten by the older save  
  *Suggested fix:* Send saveNow's PUT and its retry through the same chain. In saveNow: `const p = sending.current.then(() => putDraft(n, g)); sending.current = p.catch(() => {}); await p;`. In the non-keepalive retry: `const p = sending.current.then(() => putDraft(n, g, false)); sending.current = p.catch(() => {});` and attach the existing then/catch to p. A keepalive retry still goes out directly. Optionally, guard the conflict branches at lines 921 and 929 so a  
  *Why it is open:* Routing Save version through the autosave chain touches the save logic that two earlier reviews found faults in; it wants its own careful change and a browser test.
- **R234** (confirmed, low) `doc_engine/api.py:223`  
  Call times are stamped with each instance's own clock and compared with the database clock, so one instance with a wrong clock distorts the per-minute gauges  
  *Suggested fix:* Stamp the stored times with the database clock. In the INSERT at worker.py:482-486, store done_at as clock_timestamp(). Derive sent_at and first_token_at from it, e.g. `clock_timestamp() - make_interval(secs => %s)`, passing the local durations (res.done_at - res.sent_at and res.done_at - res.first_token_at) as parameters. That keeps the durations and fixes the window comparison in api.py:223 and the cross-instance span and peak in cli.py:140-152  
  *Why it is open:* Matters only when several instances run with different clocks. With the other several-instance findings (R71, R124).
- **R236** (confirmed, low) `tests/e2e.py:281`  
  The e2e check on /checks compares unsound_count with the formula the code uses to compute it, so it cannot fail on any wrong count  
  *Suggested fix:* For the sample flows whose shown outputs are text, assert refs["in_text"] > 0 and refs["in_text_sound"] == refs["in_text"] on the fake gateway, after confirming once that the fake's [1] fallback (fake_gateway/server.py:187) does not produce uncounted pages for any sample flow. Leave the data references unchecked. Remove or keep the identity check, which proves nothing.  
  *Why it is open:* A test that could be stronger; nothing in the product is wrong.
- **R237** (confirmed, low) `tests/e2e.py:474`  
  "the application stops cleanly" passes whatever the exit status, including a process killed by SIGTERM without running its shutdown  
  *Suggested fix:* After stop(app_proc), replace the returncode test with checks on what the shutdown actually did:
- Accept returncode -SIGTERM or 0 (a hang still fails).
- Read tmp/app.log and require that "Application shutdown failed", "worker cleanup failed" and "Traceback" do not appear.
- Optionally run `a.sql("SELECT count(*) FROM workers")` and require 0. That shows Worker.stop deleted its row and ran de_reap. This is the direct check that the graceful path  
  *Why it is open:* A test that could be stronger; nothing in the product is wrong.
- **R244** (confirmed, low) `doc_engine/worker.py:602`  
  Returning a call to the queue decides whether its job has ended without locking the job row, so a concurrent cancel can leave a cancelled job's call ready, and de_admit sends it  
  *Suggested fix:* Add the check in de_admit, which covers both `_return_to_queue` and de_reap. In sql/001_schema.sql, after the `SELECT * INTO t ... FOR UPDATE SKIP LOCKED; IF NOT FOUND THEN CONTINUE; END IF;` block and before `saw_ready := true`, add:
`IF t.kind <> 'warmup' AND NOT EXISTS (SELECT 1 FROM jobs WHERE job_id = t.job_id AND state IN ('queued','running')) THEN UPDATE tasks SET state = 'cancelled', finished_at = clock_timestamp(), reservation_id = NULL  
  *Why it is open:* A change inside de_admit. Left until after the demo of 18 December and a run on the real gateway.
- **R251** (confirmed, low) `frontend/src/Activity.tsx:143`  
  Activity's Progress and the Run screen's Calls done count the same job differently: one leaves out warm-up calls, the other counts them  
  *Suggested fix:* Leave warm-ups out on the Run screen: in Run.tsx:76 drop `+ (d.warmup ? 1 : 0)`, in the task_done case (Run.tsx:97) increment out.calls only when d.kind !== "warmup", and remove the "Calls that warm the prompt cache are included" sentence from docs/guide/run-screen.md:64 (or say they are not counted). Activity and the public API (public_api.py:335, which also sums job_steps) then agree with it.  
  *Why it is open:* Whether warm-up calls are counted is a choice; the two screens should agree, and the owner decides which way.
- **R254** (confirmed, low) `frontend/src/Builder.tsx:117`  
  The builder marks every Filter's kept count as approximate ('~') when any one filter in the flow has no measured share  
  *Suggested fix:* In flows.estimate, inside the filter branch, record a per-node flag, for example `ratio_assumed = keep_ratios.get(nid) is None`, and add `"ratio_assumed": ratio_assumed` to per_node[nid] (False for non-filters). In Builder.tsx:117, use `per.ratio_assumed ? "~" : ""` instead of `per.learned || !estimate?.assumed_filter_ratio`. Keep the global assumed_filter_ratio for the flow-panel notice.  
  *Why it is open:* Cosmetic: a '~' beside a Filter's count that is in fact measured.
- **R264** (confirmed, low) `doc_engine/flows.py:237`  
  Table cells are typed string-or-number, so an all-digit reference or ID that the model writes as a JSON number is shown with different digits in Results and Record Review  
  *Suggested fix:* In doc_engine/flows.py:237, change the column schema to `{"type": ["string", "null"]}` so table cells always arrive as strings, as printed. Nothing downstream depends on table cells being numbers: rule_matches and the renderers convert values with str()/String() anyway.  
  *Why it is open:* The fix changes the schema text sent with every table step, so the Sent view of every earlier run would report a difference. Left until that is acceptable.
- **R266** (confirmed, low) `frontend/src/Run.tsx:113`  
  Rejections are counted three different ways: the Run screen misses the final rejection and late 429s, and Checks leaves out warm-up rejections  
  *Suggested fix:* In worker.py's else branch, when res.outcome == '429', add `"rejected": True` to the task_failed data. In Run.tsx, count task_failed events with d.rejected (or d.outcome === "429") toward out.rejections, and on job_done set out.rejections = d.rejections ?? out.rejections, so the tile and card end on the calls-table count. In checks.py, either sum 429 rows from the `calls` query per node (that query is also kind='call'; widen it or add the warm-up  
  *Why it is open:* Three counts of rejections differ at the edges; needs one definition, agreed, then applied in the worker, the Run screen and the checks.
- **R269** (confirmed, low) `frontend/src/Run.tsx:565`  
  When a run is watched live, a failed final cost refresh is never retried, so the end card keeps showing the cost from when the page loaded (usually $0.00) as the final cost  
  *Suggested fix:* In Run.tsx, retry any failed read until the deadline, whatever the end state. Keep the in-flight retry for failed and cancelled runs only. Replace `.catch(again)` with `.catch(() => { if (!stopped && Date.now() < until) t = window.setTimeout(load, 4000); })`, and add `setSettling(true)` in that catch (or before the first load) so the card says "so far" until a read succeeds.  
  *Why it is open:* The end-of-run cost on a run watched live can stay at its first value when one refresh fails; reloading shows the right figure.

### Fixed on 2026-12-13

| | Rated | Finding |
|---|---|---|
| R145 | high | The {{Name}} placeholder regex takes cubic time, so a 20 KB prompt freezes the whole process for about 20 minutes (`doc_engine/flows.py:301`) |
| R146 | high | The Checks window runs two regular expressions that slow down cubically on model output, and they freeze the engine process, worker included. (`doc_engine/checks.py:117`) |
| R147 | high | The documented hosted command for installing new samples runs `samples --force` against the old schema, so after a pull that added a column the hosted app does not start (`docs/operations/databricks.md:162`) |
| R149 | medium | A reply that stopped at the model's context window is treated as cut off by the worker and the event feed, but the Results screen, the public API, the Checks window and the step's call list all report it as complete (`doc_engine/api.py:747`) |
| R150 | medium | "Calls sent again" counts calls that failed on their only attempt, because the worker adds one to attempts when it fails a call for good (`doc_engine/checks.py:280`) |
| R151 | medium | POST /api/jobs runs prune_to on an unchecked graph before any size check, so the R66 freeze is still reachable (`doc_engine/api.py:615`) |
| R152 | medium | Checking a table field for duplicate column names is quadratic and runs on every validate, save version, publish and submit (`doc_engine/flows.py:645`) |
| R153 | medium | Save version and Publish write the version row and the flow's version number in two separate statements, with no lock (`doc_engine/api.py:433`) |
| R154 | medium | Checks call every cross-file citation that comes through a step reference unsound ('no file of this run has that name') and count those pages as never cited (`doc_engine/checks.py:228`) |
| R155 | medium | The client turns a dropped connection or read timeout into an uncaught exception, so `batch` stops with a traceback, cancels the files not yet submitted and never prints the ids of the jobs it started (`client/docengine_client.py:74`) |
| R156 | medium | `batch` treats every file name as a glob pattern again, so a record whose name contains [ ] is silently replaced by, or merged with, another file (`client/docengine_client.py:311`) |
| R157 | medium | `--out` writes outputs with the same (or same-after-cleaning) name to one file, so one output's .md/.csv overwrites another's (`client/docengine_client.py:221`) |
| R158 | medium | The page-number strip is clipped away on any page whose crop box (or media box) does not start at (0,0) (`doc_engine/documents.py:72`) |
| R160 | medium | A page whose /Annots is null or a dangling reference makes every window and page view of it fail (regression from the R126 fix) (`doc_engine/documents.py:392`) |
| R161 | medium | Switching off "Cite pages in the text" still leaves the request telling the model to cite pages in brackets (`doc_engine/prompts.py:139`) |
| R162 | medium | The results step's R144 rule depends on the date of birth printed on each report, but the result records carry no date of birth (`doc_engine/medical_summary_flow.py:197`) |
| R163 | medium | A report that the results step drops as another person's still reaches Section 2, and the flags step must guess whether it was dropped (`doc_engine/medical_summary_flow.py:242`) |
| R164 | medium | After an input is removed (or changes are discarded), the Choices box keeps showing the old input's choices and writes them into another input on blur (`frontend/src/Values.tsx:38`) |
| R165 | medium | Delete or Backspace removes the selected block while a dialog is open (`frontend/src/Builder.tsx:1048`) |
| R166 | medium | The live run screen stops updating for good if its event stream is ever refused, and it shows no message when this happens (`frontend/src/Run.tsx:544`) |
| R167 | medium | Uploading several files hides upload errors: the next file's success message replaces the error message straight away (`frontend/src/Files.tsx:27`) |
| R168 | medium | A bracket that holds more than one page reference shows only the last page; the earlier ones disappear from the summary (`client/web/index.html:412`) |
| R169 | medium | The engine checks neither the Host header nor Origin, so a website the user visits can read every file and result from a server bound to 127.0.0.1 (DNS rebinding); the settings page says only this machine can connect. (`doc_engine/api.py:960`) Partly: a server that accepts this machine only now refuses requests asked for under any other name. A hosted or container server (reached from outside by design) is unchanged; that case belongs with R99 and sign-in. |
| R170 | medium | Record Review's citation pattern is cubic on whitespace after "p.", so a summary can freeze the page, and every reload freezes it again. (`client/web/index.html:412`) |
| R171 | medium | After a database outage longer than dead_worker_after_s (30 s), the reapers treat every live worker as dead and re-send all calls still in flight at the gateway (`doc_engine/worker.py:178`) |
| R172 | medium | The builder guide still puts the estimate in the top bar, labelled 'Estimate for' with a file list. The screen now shows it in the bar under the canvas. (`docs/guide/builder.md:80`) |
| R173 | medium | A call the worker puts back in the queue itself writes no event, so the Run screen's In flight count stays too high, even after the run is complete (`doc_engine/worker.py:597`) |
| R174 | medium | `batch` ignores every failed status poll and keeps polling for ever, printing nothing, when the failures never stop (`client/docengine_client.py:364`) |
| R175 | medium | `run` gives up on the first failed status poll: it says 'refused', exits 1 and saves nothing, while the job carries on (`client/docengine_client.py:286`) |
| R176 | medium | A step's call list counts done calls among the first 200 only, so a step with more calls shows a wrong 'N of 200 calls done' (`frontend/src/Run.tsx:462`) |
| R178 | medium | When the builder cannot load the flow, it still lets the user build on an empty canvas, never saves the work and never says so (`frontend/src/Builder.tsx:611`) |
| R179 | medium | A save made on leaving the builder that is refused or fails is dropped without any message, including the 409 'changed elsewhere' (`frontend/src/Builder.tsx:733`) |
| R181 | medium | dev_up.sh fails on a fresh Debian container without python3-venv and leaves a broken .venv that makes every later run fail (`scripts/dev_up.sh:32`) |
| R182 | medium | A schema reply holding NaN, Infinity, an overflowing number such as 1e400, or an unpaired \uD800 escape passes validation, then fails to record and ends the whole job with no retry (`doc_engine/worker.py:449`) |
| R183 | medium | Compare treats two unsaved-draft runs of a flow as the same version, because a NULL flow_version equals a NULL flow_version in Python (`doc_engine/checks.py:397`) |
| R185 | medium | Closing the Test run dialog while it says "Starting…" does not stop the run: the job is still submitted and the builder is replaced by its Run screen, and reopening the dialog lets a second run be started (`frontend/src/Builder.tsx:1302`) |
| R186 | medium | Every start runs CREATE SCHEMA IF NOT EXISTS, which needs CREATE on the whole database even when the schema already exists, so a role that was granted only a pre-made schema can never start the app (`doc_engine/db.py:234`) |
| R187 | medium | `load --document "Source name=ID"` silently ignores a name that matches no source, so with a bare id also given, that source runs on the wrong file (`doc_engine/planner.py:46`) |
| R188 | medium | A table's page column holds whatever the model wrote, not the call's pages, although the Results guide says the model cannot change it; a null or worded page leaves the row with no usable reference (`doc_engine/api.py:102`) |
| R190 | low | StepOutputs shows the wrong attempt count, because tasks.attempts counts failed sends, not all sends (`frontend/src/Run.tsx:468`) |
| R192 | low | estimates.md still says the estimate is in the builder's header, but it was moved to the bar under the canvas (`docs/how-it-works/estimates.md:5`) |
| R193 | low | Output tables repeat columns: the shipped medical flow shows 'page' four times and 'medication' three times in Results and Record Review (`doc_engine/api.py:83`) |
| R194 | low | A JSON value input containing NaN or Infinity passes coerce_value and then fails the job insert with a 500; a default with NaN passes validation and breaks every run (`doc_engine/flows.py:404`) |
| R197 | low | POST /api/jobs/{id}/cancel answers ok for a job that does not exist or has already ended, so the screen says 'Job cancelled' for a finished job (`doc_engine/api.py:710`) |
| R198 | low | The event hub's first query sits outside its error handling, so one database error at start-up ends live updates on that instance until restart (`doc_engine/api.py:162`) |
| R202 | low | The client's --value turns text that looks like JSON into another value, so a text input receives "True" for true and "1.1" for 1.10 (`client/docengine_client.py:200`) |
| R204 | low | Big-endian 16-bit greyscale TIFFs are refused with 'image has wrong mode' (`doc_engine/documents.py:142`) |
| R205 | low | Annotations written inline in /Annots (direct objects) are silently dropped from every window and page view (`doc_engine/documents.py:399`) |
| R207 | low | Preflight tells the operator to change a model's thinking_off form after a 429 or a gateway error that has nothing to do with the form (`doc_engine/preflight.py:85`) |
| R208 | low | local-setup.md says dev_up.sh always creates and fills .venv, but the script now installs into whatever environment is active (`docs/operations/local-setup.md:42`) |
| R209 | low | The page-strip rule is left out when the stamped PDF is a reference rather than the window (`doc_engine/prompts.py:156`) |
| R211 | low | A page range longer than 500 pages counts as two exact page references, not as one broad reference (`doc_engine/checks.py:59`) |
| R212 | low | Lines the medical summary flow tells the model to write word for word are counted as lines without a reference (`doc_engine/checks.py:123`) |
| R213 | low | samples --force saves and publishes an unsaved description edit, although the docs say a sample with unsaved edits is left alone (`doc_engine/samples.py:782`) |
| R214 | low | Two instances running the documented 'samples --force && serve' start at once collide on the new version number, and one instance does not start (`doc_engine/samples.py:785`) |
| R215 | low | Section 3 is told to put a form's response in the Current Medications row, but that table has no column for it (`doc_engine/medical_summary_flow.py:217`) |
| R217 | low | An estimate that fails on the server blanks the whole app: the error reply's `pages` is an object, rendered as a React child (`frontend/src/Builder.tsx:1158`) |
| R219 | low | Pinned header: at widths from 1040 px to about 1150 px the name and badge row overflows the brand box and draws over the nav links (`frontend/src/styles.css:174`) |
| R220 | low | When a warm-up call fails, a completed run still reads "Calls done N−1 / N" (`frontend/src/Run.tsx:76`) |
| R221 | low | In the comparison table, the row labelled "Started" shows when each run was submitted (`frontend/src/Run.tsx:324`) |
| R222 | low | In a run with several files, [ORIGINAL DOCUMENT PAGE n] references are plain text on Results, though Checks counts them as sound references (`frontend/src/Results.tsx:47`) |
| R223 | low | loadConfig caches a failed /api/config request for the rest of the session, which leaves the builder with no models to choose from (`frontend/src/lib.ts:250`) |
| R224 | low | Pressing Enter on a flow card's Duplicate or Delete button opens the flow instead (`frontend/src/Flows.tsx:66`) |
| R225 | low | The copyable curl command in the API panel breaks when an example value contains a semicolon, because curl -F cuts the value there (`frontend/src/ApiPanel.tsx:63`) |
| R226 | low | The summary numbers in the new Checks window are pale green and orange in the light theme and hard to read (`frontend/src/styles.css:525`) |
| R227 | low | Import on the Flows screen cannot be reached with the keyboard (`frontend/src/Flows.tsx:48`) |
| R229 | low | If the flow list fails to load, choosing a file hides the error and 'Summarise this record' then silently does nothing (`client/web/index.html:310`) |
| R232 | low | The run line says 'from N model steps', but N is the number of model calls (`client/web/index.html:552`) |
| R239 | low | The Checks section of the Run guide leaves out the comparison with another run, the rule that a broad range counts as one reference, and one of the reasons a reference is not sound. (`docs/guide/run-screen.md:202`) |
| R241 | low | The README's test count is out of date: it says 58 unit tests, and pytest collects 60. (`README.md:142`) |
| R243 | low | An unsound broad page range is always explained as 'reaches beyond the pages this call was shown', even when the real reason is an unknown file name or a page the file does not have (`doc_engine/checks.py:219`) |
| R250 | low | The Calls column in Checks counts calls that were never sent: every cancelled task of a failed or cancelled run (`doc_engine/checks.py:277`) |
| R255 | low | Record Review shows a requested service or procedure under the label 'Requested medication', because the case facts prompt now puts it in requested_medication. (`client/web/index.html:514`) |
| R259 | low | A JSON value's 20,000-character limit is measured on a re-serialised copy with added spaces, so compact JSON well under the limit is refused as 'longer than 20,000 characters' (`doc_engine/flows.py:409`) |
| R273 | low | When the kind of case is 'other or unclear', Record Review and the flow still state as fact that the record is not a request for a medication (`client/web/index.html:542`) |
| R274 | low | The medical flow's module docstring still says the flow handles nothing about denial or appeal letters, but the flow now extracts and lists them (`doc_engine/medical_summary_flow.py:6`) |
| R275 | low | The tutorial, quick start and several-files guide still send the user to an estimate and file chooser in the top bar, which the move under the canvas removed (`docs/guide/build-a-flow.md:55`) |
| R277 | low | extract_json rejects a correct JSON object when the reply adds a note containing '}' after it (or a '{' before it), then retries and fails the job with a misleading 'did not match the output schema' (`doc_engine/prompts.py:265`) |
| R278 | low | Checks marks a citation of a whole-attached reference file by its file name as 'no file of this run has that name', while Results links it to that file (`doc_engine/checks.py:193`) |
| R191 | low | jobs-and-tasks.md says an overlap that is too large is reduced, but the run is refused (`docs/how-it-works/jobs-and-tasks.md:79`) |
| R195 | low | validate accepts imported flows whose field and connection settings have the wrong type or an unknown value; they then fail at run time or crash the builder (`doc_engine/flows.py:640`) |
| R196 | low | Odd but well-formed JSON bodies answer 500 instead of 400 on the flow, estimate and validate routes (`doc_engine/api.py:509`) |
| R199 | low | A flow whose name contains "/" cannot be addressed by name even when URL-encoded, despite the reference saying such names must be URL-encoded (`doc_engine/public_api.py:147`) |
| R200 | low | A wrong method on an existing /api/v1 address answers 404 not_found, never the documented 405 method_not_allowed (`doc_engine/public_api.py:400`) |
| R201 | low | In a JSON body, a json-type value sent as a JSON string is parsed as JSON again: "hello" is refused and "123" becomes the number 123 (`docs/api/reference.md:127`) |
| R203 | low | A NUL character in a file name, file id, job id or text value answers a bare 500 instead of an {error, code} refusal (`doc_engine/public_api.py:207`) |
| R206 | low | A non-streamed 200 reply whose body is not a complete message fails the job without a retry, while the same thing in a streamed reply is retried (`doc_engine/gateway.py:202`) |
| R210 | low | Page fields in structured replies: a range counts only its two ends, and digits in an input's name are counted as pages (`doc_engine/checks.py:141`) |
| R216 | low | Fax urgency's member ID rule rejects the member ID of its own default sample record (`doc_engine/fax_urgency_flow.py:33`) |
| R228 | low | Cancel does nothing while the record is being sent, and the job then starts and runs anyway (`client/web/index.html:408`) |
| R230 | low | Structured-data tables silently show only the first 200 rows while the heading states the full count (`client/web/index.html:570`) |
| R231 | low | The Age chip keeps only the text before the first '(' ';' or '.', dropping the second age the flow gives when dates of birth disagree (`client/web/index.html:509`) |
| R233 | low | The page is served under any Host name, but every API call made from it is refused with a misleading 'did not come from the Record Review page' (`client/web/server.py:130`) |
| R235 | low | Deleting a file races with a job submission: the busy check and the DELETE are separate statements and the submit takes no lock on the file, so a job is accepted on a file that is then removed (`doc_engine/api.py:568`) |
| R238 | low | The compare test says it covers two runs of different files but never builds one; the stand-in database gives every run the same document (`tests/test_units.py:748`) |
| R240 | low | The Sent view table in the Run guide leaves out 'Not sent: larger than the gateway accepts' (the R140 fix). (`docs/guide/run-screen.md:155`) |
| R242 | low | The Step outputs list says how long a call took, but the figure runs from its first admission, so queue waits, 429 pauses and retry delays are included (`doc_engine/api.py:762`) |
| R245 | low | Run, Results and Builder stay on 'Loading…' (or a blank canvas) for good when their first request fails; the only sign is a toast that goes after 6 s (`frontend/src/Run.tsx:552`) |
| R246 | low | Failed requests are shown as definite empty states: 'This step has made no calls in this run', 'This step has not run yet', 'No other finished run has read this file', 'This flow is not published' (`frontend/src/Run.tsx:454`) |
| R247 | low | `load` on a flow that cannot run crashes with a traceback after starting its worker, and the worker is never stopped (`doc_engine/cli.py:267`) |
| R248 | low | A published flow that has become unrunnable (for example its model was removed from the settings) refuses every caller with 400 invalid_request, blaming the request (`doc_engine/public_api.py:321`) |
| R249 | low | Record Review swallows a failed Cancel; the comment says the next poll shows it, but nothing ever does (`client/web/index.html:408`) |
| R252 | low | The end-of-run card shows a small cost as '$0.00', while Activity shows '<$0.01' and the builder 'under $0.01' for the same amount (`frontend/src/Run.tsx:715`) |
| R253 | low | On the Run screen, a Reduce connection whose upstream step has not been planned reads '0 → 1', not 'many → 1' (`frontend/src/Run.tsx:234`) |
| R256 | low | Record Review writes the job into the address but never reads it back, so Back and Forward change the address without changing the summary on screen (`client/web/index.html:370`) |
| R257 | low | Save version and Publish mark the builder clean when their reply arrives, wiping out the 'Draft' state of edits made while they were waiting (`frontend/src/Builder.tsx:945`) |
| R258 | low | A double click on New flow or Duplicate creates two flows, because the buttons are never disabled while the request runs (`frontend/src/Flows.tsx:11`) |
| R260 | low | Validation checks a value input's default against a hard-coded 20,000 characters, not worker.max_value_chars, so the default and the run disagree (`doc_engine/flows.py:502`) |
| R261 | low | A negative ?limit= on the jobs list and the step-calls route answers a bare 500 (`doc_engine/api.py:661`) |
| R262 | low | The docs say serve binds every interface 'inside a container', but the code detects only Docker's /.dockerenv; under Podman or Kubernetes it binds 127.0.0.1 and cannot be reached (`docs/operations/local-setup.md:152`) |
| R263 | low | Filter rules compare a number field as text, so a model reply of 3.0 does not equal a rule value of 3 (equals, in and not equals give the wrong result) (`doc_engine/flows.py:258`) |
| R265 | low | Publish checks name uniqueness and then writes in separate statements with no lock, so two flows can be published under one name at the same time (`doc_engine/api.py:446`) |
| R267 | low | The Run and Activity guides say a rejection never fails a run, but the 50th rejection of a call fails the job, and the counter is not 'in a row' (`docs/guide/run-screen.md:277`) |
| R268 | low | settings.md says every setting with a fixed set of values ignores case, but models.<name>.thinking_off is compared case-sensitively and a capitalised value stops every command (`docs/operations/settings.md:234`) |
| R270 | low | The builder swallows failures of /api/validate and /api/estimate, so stale problems and an old estimate stay on screen for a flow or file that has changed, and the Validate button does nothing on an error (`frontend/src/Builder.tsx:676`) |
| R271 | low | A failed Discard changes leaves 'Saving…' on screen for good and cancels the save of the last edit (`frontend/src/Builder.tsx:968`) |
| R272 | low | The Sent view reports a database outage as 'This request can no longer be rebuilt', with 409, because DatabaseUnavailable is a RuntimeError (`doc_engine/api.py:805`) |
| R276 | low | The step's 'Last outputs' dialog quietly stops at 60 calls but says 'Showing 60 outputs from the latest run', so longer steps look complete when they are not (`frontend/src/Builder.tsx:1316`) |
| R279 | low | `export` writes model outputs to tasks.csv without the formula guard the engine's other CSV downloads apply, so a spreadsheet runs or garbles them (`doc_engine/cli.py:349`) |
| R280 | medium | tests/e2e.py passes the whole shell environment to the application it starts, so the DOC_ENGINE_* overrides defeat its own isolation from the development or staging database and gateway (`tests/e2e.py:190`) |
| R281 | medium | Record Review's identity alert shows at most 6 pages for each identity difference and gives no sign that more exist (`client/web/index.html:537`) |
| R282 | medium | Checks treats 11 or more pages listed one by one, or several short ranges that touch, as one broad range, so pages the output names explicitly are shown as never cited (`doc_engine/checks.py:41`) |
| R283 | low | A streamed reply that ends before stop_reason is recorded with 0 tokens and $0, although its usage arrived, so job cost and the input ledger leave out what the gateway charged (`doc_engine/gateway.py:194`) |
| R284 | low | dev_up.sh calls sudo unconditionally, so in a plain Debian container running as root (no sudo installed) it stops at its first step (`scripts/dev_up.sh:10`) |
| R285 | low | A call failed for being lost too often is reported as 'returned to the queue 4 times', but it was returned 3 times; the 4th loss is the one that stopped it (`doc_engine/worker.py:211`) |

## Review of 2026-12-16

A review of the gate block, page selection and the cache table on the `gate` branch. It made 13 findings.
Ten were fixed in `c526539`, and one more in `90e099c` (a closed range that lies wholly past the end of a file
is now refused). Two are open. Everything here has run against the fake gateway only.

### Open

- **G1** (minor) The estimate is a little high for a step that references both branches of a gate.  
  Only one branch runs, so one of the two references is empty, but the step is sized as if both had content.
  *Why it is open:* It errs on the high side and is not a small change. `docs/guide/switches.md` says so.
- **G2** (minor) A stored flow that uses the removed "Run only if" connection is refused, not converted.  
  *Why it is open:* The owner accepted this on 2026-12-16: nothing published is known to use it, and a
  conversion would not be equivalent in general. Nobody has looked in the staging database for such flows.

### Not covered by a test

- No screen change for these three features has an automated test, and the repository has no frontend tests.
  The gate was checked by eye in Chrome. The owner looked at the screened flow, the gate block and the cache
  table on 2026-12-20 and found them right.
- Nothing checks that the page-selection check in `frontend/src/Pages.tsx` agrees with the Python parser.

## Review of 2026-12-21

The whole project on the `switch` branch was reviewed by 12 reviewers, one area each (folders, what a flow
returns, the MCP server and the clients, the document rule, security, the scheduler and worker, rules and
Switches, the public endpoint and commands, the screens, the documents, the tests, and the automatic checks).
Three further agents then checked every finding. 15 agents in all. The owner asked for Opus 5.5 agents; the
agents ran on `claude-opus-5-6`, because the model was named as "opus" and not by its exact id.

126 findings were raised, numbered V1 to V126: 115 confirmed, 2 plausible, 1 refuted, and 8 that list automatic
checks the repository does not have. Two were rated high and both are fixed. Severities below are the checkers'.

- **39 are fixed** and 4 partly, listed below. Checked with 183 unit tests (1 more skipped, it needs the `mcp`
  package) and 205 end-to-end checks, all passing, on the fake gateway only. None of the screen fixes was looked
  at in a browser.
- **The rest are open.** None was left because it was judged wrong. 29 of them the checkers marked as small
  fixes: V3 to V8, V10 to V12, V15, V19, V22, V27, V42, V44, V46, V47, V54, V60, V71, V74, V75, V89, V90, V92
  to V95 and V102. They were not done in this pass and can be done in the next. The others are not small, or
  change behaviour the owner should decide.

Two fixes change behaviour and are the owner's to keep or back out:

- **V48.** A "contains" rule on a text field now looks for the value as typed, anywhere in the text. Before,
  the values yes, no, true and false never matched inside longer text. Now "contains no" also matches inside
  words such as "diagnosis" and "unknown", as every other value always has. A Filter or Switch in an existing
  flow that uses such a rule can take a different path than it did.
- **V34.** An estimate refuses a page count above 100,000. This is a new hard limit, listed in
  `docs/operations/limits.md`.

### Fixed on 2026-12-21

| | Severity | Finding |
|---|---|---|
| V34 | high | POST /api/estimate accepts any page count and builds a set of that many integers, so one small request can exhaust the process's memory (`doc_engine/api.py:671`) |
| V48 | high | A "contains" rule with the value yes, no, true or false never matches inside longer text (`doc_engine/flows.py:652`) |
| V36 | medium | JSON replies that hold patient data carry no Cache-Control header, so a browser may keep them on disk (`doc_engine/api.py:49`) |
| V20 | medium | A token with a trailing newline or carriage return makes every tool fail and writes the token to the server's log (`client/docengine_mcp.py:281`) |
| V28 | medium | A token with a trailing CR or newline is printed in full in the traceback and in the MCP server's log (`client/docengine_client.py:68`) |
| V68 | medium | Changing the flow on Activity carries the previous flow's file into the new flow when both use the same source id (`frontend/src/Activity.tsx:65`) |
| V69 | medium | The Run screen goes blank for a flow whose blocks have no position (R143 was fixed in the builder only) (`frontend/src/Run.tsx:777`) |
| V70 | medium | Numbered lists restart at 1 after a blank line or any line between items, so Results shows different numbers from the model's text (`frontend/src/Results.tsx:189`) |
| V21 | low | The job id is put into the address unquoted, so a malformed id is reported as a lost connection and retried for the whole wait (`client/docengine_client.py:145`) |
| V32 | low | job_id goes into the request path unescaped, so the agent can point the token-bearing request at other addresses (`client/docengine_client.py:145`) |
| V24 | low | README says --value is read as JSON, but the client sends it as typed (`client/README.md:74`) |
| V33 | low | README says --value is parsed as JSON, but the client sends it as typed (`client/README.md:74`) |
| V45 | low | The rejection limit counts all rejections of a call, but the error and the docs say 'in a row' (`doc_engine/worker.py:587`) |
| V50 | low | A {{Name}} left in the hidden value of an "is true" / "is false" rule blocks the flow (`doc_engine/flows.py:754`) |
| V51 | low | The public endpoint validates with the built-in 20,000 character limit, not worker.max_value_chars (`doc_engine/public_api.py:285`) |
| V56 | low | The public job start validates the flow against the default 20,000-character limit, not worker.max_value_chars, so a published flow can always answer 503 (`doc_engine/public_api.py:285`) |
| V53 | low | An "in" rule whose value is the JSON number 0 never matches (`doc_engine/flows.py:647`) |
| V62 | low | JSON null for label or priority is turned into the text "None" (`doc_engine/public_api.py:380`) |
| V66 | low | export writes events.csv with no ORDER BY, although the documentation says the events are in order (`doc_engine/cli.py:395`) |
| V72 | low | The builder's Upload file button does nothing when the same file is chosen a second time (`frontend/src/Builder.tsx:772`) |
| V73 | low | A Filter line's label shows only the rule's value, so "is not letter" reads as "letter" and "is true" reads as an old value (`frontend/src/Builder.tsx:176`) |
| V13 | low | The reference says a table is present whenever the step has a schema, but a skipped output has none (`docs/api/reference.md:397`) |
| V14 | low | The 503 flow_not_runnable refusal is missing from the reference (`docs/api/reference.md:540`) |
| V64 | low | The error reference leaves out 503 flow_not_runnable (`docs/api/reference.md:538`) |
| V25 | low | The docs still say fourteen sample files are installed; it is now fifteen (`docs/guide/files-screen.md:137`) |
| V82 | low | Fifteen sample files are installed, documents say fourteen (`docs/guide/files-screen.md:137`) |
| V65 | low | commands.md says fourteen tables and fourteen sample files; there are fifteen of each (`docs/operations/commands.md:99`) |
| V84 | low | db check looks for fifteen tables, not fourteen (`docs/operations/commands.md:99`) |
| V83 | low | The sample file table leaves out 'Fax with a planted instruction.pdf' (`docs/operations/local-setup.md:207`) |
| V26 | low | Two reference pages define the static prompt without the new document rule paragraph (`docs/how-it-works/prompt-caching.md:25`) |
| V85 | low | Unit test count is out of date (`README.md:147`) |
| V86 | low | 'those two flows run on' now points at the wrong flow (`README.md:142`) |
| V87 | low | The quoted error for a call lost too often is not the text the code writes (`docs/operations/troubleshooting.md:257`) |
| V88 | low | The builder has four kinds of warning, the page says two (`docs/guide/builder.md:409`) |
| V91 | low | 'A flow is made of three kinds of block' leaves out the switch (`docs/guide/builder.md:29`) |
| V96 | low | 'Below them are four lists' is followed by five (`docs/guide/run-screen.md:226`) |
| V97 | low | A missing line break joins two bullets (`docs/operations/limits.md:258`) |
| V101 | low | The results-table assertion has an 'or' that hides a wrong expectation (`tests/test_units.py:935`) |
| V107 | low | The early-results check passes by accident if the job finishes between two requests (`tests/e2e.py:529`) |

### Partly fixed

- **V57** (low) `doc_engine/api.py:777`  
  POST /api/jobs answers 500 for a body that is not an object, and for odd field types  
  *What is left:* A body that is not an object and counts that are not whole numbers are now refused. A label that is not text is still passed on as it is.
- **V76** (low) `frontend/src/Builder.tsx:1686`  
  The Test run dialog shows an estimate that failed as "0 calls · ~0 output tokens · under $0.01"  
  *What is left:* The Test run window now says the estimate could not be worked out. The 'Estimate by step' table in the flow panel is still drawn empty in that case.
- **V80** (low) `docs/operations/limits.md:46`  
  The limits page claims to list every hard limit but omits several and says switch paths are unlimited  
  *What is left:* The switch row now says at most 300 paths, and the estimate's page limit has a row. The other limits named in the fix are still not on the page.
- **V81** (low) `docs/api/reference.md:540`  
  503 flow_not_runnable and 403 forbidden are missing from the error table, and the 5xx row gives the wrong advice  
  *What is left:* `503 flow_not_runnable` is now in the reference. `403 forbidden` is still not.

### Open, medium

- **V1** (concurrency) `doc_engine/api.py:492`  
  Two folder moves at the same moment can put folders in a cycle, which hides them and their flows and cannot be undone from the app  
  *What happens:* Folders A and B are both at the top level. One person moves A into B while another moves B into A. Each PUT /api/folders/{id} runs folder_place, which reads all folders in one statement (line 454), and then a separate autocommit UPDATE (line 493). Nothing locks the tree between the two. Both checks see the old tree and pass, so A's parent is B and B's parent is A. Neither folder can be reached from the top level any more. The Flows screen shows only flows whose folder_id is the current folder, so every flow inside them disappears from the screen and from the Move window. The state cannot be repaired through the API. DELETE answers 'not empty'. A later PUT on either folder, even {"parent_id": null} or a rename, calls below() (line 463), which recurses around the cycle without end and raises RecursionError, a 500. I confirmed the RecursionError with a copy of below() on a two-folder cycle. The race itself was traced in the code, not run. A related effect of the same read-then-write: the UPDATE always writes both name and parent_id from the earlier read, so a rename that overlaps a move silently puts the folder back in its old place.  
  *Suggested fix:* Do the reads, folder_place and the write inside one db.tx that first takes a lock shared by all folder changes, for example pg_advisory_xact_lock. Also give below() a visited set, so that a cycle can still be repaired by moving a folder to the top level.
- **V6** (correctness) `doc_engine/api.py:105`  
  An empty table field adds an undocumented extra column named after the field, so real columns differ from the described ones  
  *What happens:* A step's schema has a table field medications (columns drug, dose) and a string field facility. Page 1 has no medications, so the model correctly returns {"medications": [], "facility": "X"}. _table only treats a non-empty list as a table, so the empty list becomes the scalar "" and its key is added as a column. I ran _table on this: the columns were page, drug, dose, facility, medications, while the contract says page, drug, dose, facility. This happens whenever a call finds nothing for a table field, including when one of two table fields is empty. reference.md line 75 and the table_columns docstring say extra columns come only from keys the schema does not name, which is not true here. The stray column also shows on the Results screen and in the CSV.  
  *Suggested fix:* In _table, leave out keys that the schema declares as type table and whose value is an empty list, both when building scalars and in the no-table branch. The row for that page can stay, with its page and scalar fields.
- **V16** (correctness) `client/docengine_mcp.py:170`  
  job_status can block far past wait_seconds and the 50-second limit, because each status request has a 600-second timeout  
  *What happens:* main() (line 281) builds Engine with its default timeout of 600 s. The wait loop checks its deadline only between requests. If the engine or a proxy accepts the connection but does not answer (database stalled, app restarting), job_status(job_id, wait_seconds=10), or even wait_seconds=0, blocks for up to 10 minutes in that one request. The README and the tool description promise at most 50 seconds, and the agent program's own tool timeout may fire first. Established by reading the code and confirming the default timeout of 600; not reproduced against a hung server.  
  *Suggested fix:* Give status requests a short timeout of their own, for example min(30, remaining wait + a few seconds), by letting Engine.status/_send take a timeout. Keep the long timeout for uploads.
- **V17** (data-loss) `client/docengine_mcp.py:218`  
  save_to writes straight into the named folder, so a second job's results mix with and overwrite the first job's  
  *What happens:* Reproduced through the MCP package. job_results(A, save_to="o") for a job with outputs Note and Extra, then job_results(B, save_to="o") for a job with output Note only. Folder o then holds results.json and Note.md from B beside Extra.md and all-sections.md from A. A's results.json and Note.md are lost without a word. With medical records, one patient's sections sit beside another's, which is the fault R82 fixed for `batch --out`. The command-line `run` and `results --out` also use a folder per job id (folder_in); the MCP tool does not.  
  *Suggested fix:* Save under <save_to>/<safe_name(job_id)>/ as the client does, and say so in the tool description and README. Do not call folder_in directly: it calls sys.exit on refusal. test_mcp_tools.py line 130 needs its expected folder changed.
- **V29** (path-escape) `client/docengine_mcp.py:218`  
  save_to follows links on the files it writes, so results can be written outside DOC_ENGINE_MCP_ROOT  
  The same fault as V18, found by a second reviewer.  
  *What happens:* _inside() resolves and checks only the folder. save_results then opens folder/'results.json', folder/'<output>.md', folder/'<output>.csv' and folder/'all-sections.md' with ordinary writes that follow links. State: inbox/out/results.json is a symlink to a file outside the root. Call: job_results(job_id='job_1', save_to='out'). The outside file is overwritten with the results, and the reply lists it as saved inside the root. Confirmed with a fake engine: an outside file was replaced, and a dangling link inbox/out/Note.md created a new outside file holding the output's text. The same escape works if 'out' itself is swapped for a link after the check at line 186, because the results are fetched over the network (timeout up to 600 s) between the check and the write. Precondition: something else must be able to place a link in the root (an unpacked archive, a shared inbox, or an agent with another file tool). README line 45 says a link inside the root that points outside is refused.  
  *Suggested fix:* Check the folder again after the results are fetched, and write each file without following links: write a temporary file in the folder and os.replace it over the name, or open with O_NOFOLLOW.
- **V30** (data-loss) `client/docengine_mcp.py:218`  
  save_to silently overwrites existing files in the folder, including another job's results  
  The same fault as V17, found by a second reviewer.  
  *What happens:* Call job_results('job_A', save_to='out') and then job_results('job_B', save_to='out'). results.json, all-sections.md and every same-named .md/.csv of job A are replaced without a word. Files only job A had stay, so one patient's sections sit beside another patient's results. The command-line client avoids this with one folder per job (the R82 fix), but the MCP path passes the agent's folder straight to save_results. Likewise save_to='.' overwrites any file in the root that shares a name with an output. Confirmed: a flow output named 'CLAUDE' replaced an existing CLAUDE.md in the root with model text drawn from the document, a file some agent programs read as instructions. That case needs a flow with such an output name. Names always end in .json, .md or .csv, so a shell profile or a .git hook cannot be hit by name.  
  *Suggested fix:* Save under save_to/<job id>/ using folder_in-style cleaning, as the command-line client does, or refuse when a target file already exists.
- **V35** (denial-of-service) `doc_engine/checks.py:74`  
  Opening Checks expands every cited page range into a list of up to 100,001 numbers, so a short model output can use gigabytes and freeze the engine  
  *What happens:* page_numbers() expands any forward range of up to 100,000 pages, and citations() (line 96) keeps the list for every reference in the text until the whole text has been processed. check_job then does not use those lists: it re-reads the reference with split_broad(r["spec"]). Measured on the functions: one 184-character bracket "[pp. 1-100000, 1-100000, ... (18 times)]" took 0.4 s and 72 MB, and five of them took 2.0 s and 360 MB. By linear extrapolation, about 100 brackets (roughly 18 KB of output) would need about 7 GB. State needed: a step with text output whose reply holds such brackets, either because a flow's prompt asks for them or because an uploaded document steers the model into writing them. The request GET /api/jobs/{job_id}/checks then blocks the event loop shared with the worker, or gets the process killed. It happens again each time Checks is opened for that run.  
  *Suggested fix:* Do not expand long ranges in citations(). For example, have page_numbers return only the two ends of a range longer than BROAD, after confirming that no other user of refs["pages"] needs the full list. tests/test_units.py:683-689 checks refs["pages"] for short ranges.
- **V41** (correctness) `doc_engine/gateway.py:269`  
  Haiku calls above 100,000 prompt tokens are costed at the short-prompt price, about a fifth of the real figure  
  *What happens:* call_cost applies one flat price per model. The bundled Claude API price reference (cached 2026-12-10) gives Haiku 5.5 as $0.10 / $0.50 per million up to 100K prompt tokens and $0.50 / $2.50 beyond. A Reduce step on Haiku over many earlier outputs, or a call with a large attached reference, that sends 150,000 input tokens is stored in calls.cost as about $0.015 when the list price is about $0.075. Such a call is admissible: Haiku's itpm is 200,000 on staging, and the docs give 5,000,000 on production. The wrong figure is stored permanently and is summed into the job cost on Activity, the Run screen and `load`. The docs say only that Haiku is 'priced at its short-context rate' (docs/operations/settings.md, docs/how-it-works/estimates.md); they do not say that costs for longer prompts are too low. Not verified: whether the Databricks gateway bills the same two tiers.  
  *Suggested fix:* Allow an optional long-prompt price tier in models.<name>.pricing (threshold plus four prices). Choose it in call_cost from input_tokens + cache_read + cache_write, and use the same rule in the estimate. At the least, state in the docs that calls above the threshold are under-costed.
- **V49** (correctness) `doc_engine/checks.py:448`  
  Checks judges page fields in structured replies only against the step's own source, ignoring references and the input name  
  *What happens:* Flow with sources Invoice (1 page) and Purchase order (5 pages). A step maps over Invoice, has Purchase order as a reference, and has a schema output with a table holding a page column. It correctly answers {"page": "Purchase order p. 2"}. _data_pages keeps only the number 2 and drops the name. The test `page in seen` uses only the pages of own_src (Invoice), so the reference is listed as unsound with "this call was not shown that page", and it is never credited to Purchase order's coverage. In the other direction, "Purchase order p. 1" is counted sound and credited to Invoice page 1. Text replies resolve the name through judge(); structured replies do not. docs/guide/run-screen.md says any page of a file attached whole counts. Found by reading; only _data_pages dropping the name was run.  
  *Suggested fix:* Have _data_pages also return the name written before "p." (as citations() does) and pass name and page through judge(), using the source it returns for the coverage and per-step pages. A bare number in a step with several files needs a decision on which file it means.
- **V54** (correctness) `doc_engine/cli.py:228`  
  load: a --document source name that differs only in case or punctuation passes the check, then is ignored, so the source runs on the bare id's file  
  *What happens:* Remainder of R187, which was marked fixed. The guard at cli.py:228-229 accepts a name when flows.name_key matches (case and punctuation ignored), but planner.resolve_documents (planner.py:51) looks it up only by exact title or node id. On the sample three-source flow, `load --flow flow_sample_three_way --document doc_A --document "invoice=doc_B"` passes the guard, by_source.get("Invoice") finds nothing, and the Invoice source silently takes doc_A. The jobs are paid for and give results for the wrong file. Without a bare id, the refusal is the misleading 'choose a file for Invoice'. Confirmed by calling resolve_documents with {'invoice': 'RIGHT'} and default 'DEFAULT': all three sources got DEFAULT.  
  *Suggested fix:* In cmd_load, after the unknown-name check, rewrite by_source to node ids by matching name_key(node_title(n)). Alternatively make resolve_documents match by name_key, as resolve_pages already does.
- **V67** (saves differently from what is shown) `frontend/src/Builder.tsx:334`  
  A rule whose value is no longer an allowed value shows "Choose a value" but keeps and saves the old value, and nothing reports it  
  *What happens:* Step 'Classify page type' has the enum field page_type with values letter, report. A Filter or a Switch path has the rule page_type equals letter. Select the step, open the Output tab, and change the allowed values from 'letter, report' to 'correspondence, report'. (Or, in the rule itself, change the field from one 'one of' field to another.) The rule still stores value='letter'. The Value select has no such option, so the browser shows its first entry, 'Choose a value'. The bar under the canvas says 'No problems. This flow can run.', because flows.rule_problems (doc_engine/flows.py:991-1019) only checks that some value is present. I ran flows.validate on such a switch and it returned []. The flow can be published. The schema now forbids the reply 'letter', so the path is never taken (everything goes to Everything else) or the Filter keeps nothing.  
  *Suggested fix:* In rule_problems, for an enum field with equals, not_equals or in, report a value that has no {{placeholder}} and is not among the field's values. In RuleEditor, add the stored value as an extra option marked 'no longer an allowed value', and clear the value when the field changes to one that does not hold it.

### Open, low

- **V2** (concurrency) `doc_engine/api.py:478`  
  Requests at the same moment get past the unique-name, 500-folder and 8-deep rules; a double click on Create is enough to send two.  
  *Suggested fix:* Use the same lock and transaction as for the cycle finding. In Flows.tsx, ignore a second call of change() while one is in progress.
- **V3** (error-handling) `doc_engine/api.py:518`  
  A folder deleted between the check and the write surfaces as a 500.  
  *Suggested fix:* Catch ForeignKeyViolation around these writes and answer the same 404 text as folder_ref. In change_folder, answer 404 when the UPDATE changes 0 rows.
- **V4** (stale-state) `frontend/src/Flows.tsx:63`  
  The lists are read once and not again when a folder is opened, so a folder deleted in another tab still looks usable.  
  *Suggested fix:* Give the effect the dependency [folderId], and call load() when create or importFlow fails.
- **V5** (ui-state) `frontend/src/Flows.tsx:130`  
  Import stays enabled in a folder that no longer exists.  
  *Suggested fix:* Set disabled={gone} on the file input and show the label as disabled, as the two buttons beside it do.
- **V7** (correctness) `doc_engine/public_api.py:107`  
  Defaults in the description and the example reply have the wrong type, or are null for required values.  
  *Suggested fix:* Pass each default through flows.coerce_value in contract(), falling back to the raw value on ValueError. In results_example, use a placeholder of the input's type when default is None.
- **V8** (correctness) `doc_engine/api.py:938`  
  Outputs drawn at the same height can come back in a different order from the flow description.  
  *Suggested fix:* Sort with one shared key in both places: y, then x, then the node's index in the graph.
- **V9** (correctness) `doc_engine/public_api.py:107`  
  The example reply of a flow with a Switch shows an empty switches list.  
  *Suggested fix:* Give results_example the flow's switches, with title, mode and path names from flows.switch_exits, and emit one placeholder entry for each.
- **V10** (correctness) `doc_engine/public_api.py:94`  
  In a flow with several files, the example names the first file input on every output, even when the output's pages come from another.  
  *Suggested fix:* Work out each output's input with flows.lineage_source in contract(), or pass it to results_example, and use that name in the example item.
- **V11** (correctness) `doc_engine/planner.py:224`  
  An output title with a leading or trailing space has one name in the description and another in the results.  
  *Suggested fix:* Store flows.node_title(n) in the job_steps insert.
- **V12** (correctness) `doc_engine/flows.py:578`  
  A schema field name with surrounding spaces gives wrong columns in the description and in the table.  
  *Suggested fix:* In table_columns, strip field names and skip blank ones, as json_schema does.
- **V15** (documentation) `docs/guide/publishing.md:156`  
  The sample command shown for the API panel is not the one the panel gives, and uses a form that breaks on semicolons.  
  *Suggested fix:* Change -F to --form-string on the values line of the example.
- **V18** (security) `client/docengine_client.py:248`  
  Saving results follows a link already in the folder and overwrites a file outside DOC_ENGINE_MCP_ROOT.  
  *Suggested fix:* Before each write, refuse a target that is a link, or resolve it and check it is still inside the folder.
- **V19** (error-handling) `client/docengine_mcp.py:75`  
  Failures other than Refused reach the agent as a bare "Error executing tool ..." with no reason.  
  *Suggested fix:* In _call also catch OSError and turn it into a Problem naming the file. In _inside catch RuntimeError, ValueError and OSError around expanduser/resolve, or do not expand "~" at all. In _send check isinstance(d, dict) before d.get.
- **V22** (correctness) `client/docengine_mcp.py:96`  
  The agent is not told that a caller-chosen file input has a default page range, so it can take a partial run for a whole one.  
  *Suggested fix:* When page_selection is "caller" and selected_pages is not empty, add "without a choice, pages 1-5 are sent" to the text, and otherwise that every page is sent.
- **V23** (documentation) `client/docengine_mcp.py:131`  
  describe_flow gives an example of results in a shape job_results does not return.  
  *Suggested fix:* Trim the example to the keys job_results returns, or return the items' pages from job_results.
- **V27** (docs) `docs/guide/builder.md:338`  
  The builder guide's map of the step tabs omits the new switch.  
  *Suggested fix:* Add 'Ignore instructions found in documents' to the Prompt and Output rows. Consider also mentioning the flow panel box in the 'Nothing selected: the flow panel' section.
- **V31** (resource-use) `client/docengine_mcp.py:205`  
  Table cells are not cut, so a results reply can be enormous whatever max_chars says.  
  *Suggested fix:* Limit each cell, or the table's total characters, by max_chars as well, and say so in table_cut.
- **V39** (phi-exposure) `frontend/src/Values.tsx:153`  
  The values typed for a run are kept in the browser's localStorage with no expiry.  
  *Suggested fix:* The owner decides: use sessionStorage, remember only choice, yes/no and number inputs, or add a "do not remember" setting to an input. Update the two guide pages to match.
- **V40** (dependencies) `requirements.txt:4`  
  No Python dependency is pinned and there is no lock file, so each deployment installs whatever is newest and the minimum versions allow old file parsers.  
  *Suggested fix:* Commit a lock file with exact versions (ideally with hashes) and install from it when hosted. Raise the pypdf and pillow minimums to the versions tested (7.1.0 and 13.0.0), and list httpx2.
- **V42** (correctness) `doc_engine/planner.py:661`  
  With first_wave_size set, a shared warm-up can hold interactive calls behind a bulk job's call.  
  *Suggested fix:* ORDER BY priority_rank, job_submitted_at, seq, task_id in the SELECT at line 661, so that wave[0] is the call at the front of the queue.
- **V43** (correctness) `doc_engine/planner.py:665`  
  First-wave release can set a cancelled job's call back to ready.  
  *Suggested fix:* Lock the rows in the SELECT with FOR UPDATE, so that the ids chosen are still waiting when they are updated and wave[0] is a live call. Adding only AND state = 'waiting' to the two UPDATEs would stop the re-send, but could leave the rest gated on a call that is already cancelled until the next reaper round.
- **V44** (documentation) `docs/how-it-works/failures-and-recovery.md:219`  
  Recovery by a restarted single process takes 45 to 50 seconds, not about 30.  
  *Suggested fix:* Say that a worker which has just started, or has just regained the database, waits a further 15 seconds before it judges other workers by their heartbeat, so recovery after a restart takes about dead_worker_after_s + 15 s + reaper_interval_s.
- **V46** (documentation) `docs/how-it-works/jobs-and-tasks.md:55`  
  The page says a Filter always makes one call per kept item and sends its pages.  
  *Suggested fix:* State the three read settings in the Filter row, and say that the call receives pages, earlier outputs or both, as set on the line.
- **V47** (documentation) `docs/how-it-works/quota-ledger.md:130`  
  The docs say a transient failure adds nothing to the ledger, but a broken-off stream with usage is charged.  
  *Suggested fix:* Name the second exception on both pages: a streamed reply that breaks off is charged with the usage the gateway had reported. Correct the comment in worker.py.
- **V52** (correctness) `doc_engine/flows.py:634`  
  "equals", "in" and "not equals" treat different identifiers as the same when both look like numbers.  
  *Suggested fix:* Compare as numbers only when the field's value is a JSON number, or when the schema field type is number, and compare text with text otherwise. At the least, use Decimal so that long digit strings do not collide. How "3" and "3.0" written as text should compare is a choice.
- **V55** (correctness) `doc_engine/public_api.py:351`  
  A value input named "label" (or "priority", "values") sent as a form field is taken as the job option, and the flow silently runs with the default.  
  *Suggested fix:* Choose one: refuse or warn about these reserved names for value inputs in validation, or let the declared input take the field as `pages` does. At the least, document that such inputs must be sent through `values`.
- **V58** (input-validation) `doc_engine/api.py:647`  
  /api/validate and /api/estimate still answer 500 for well-formed JSON of the wrong shape.  
  *Suggested fix:* Run checked_graph on the graph in both routes, and check that pages and documents have the expected shape before using them.
- **V59** (input-validation) `doc_engine/public_api.py:402`  
  A NUL character inside a request body still answers a bare 500. The same fault as V37.  
  *Suggested fix:* Refuse NUL in the parsed body's strings with a 400, or add an exception handler for psycopg.DataError that answers 400 (in the {error, code} shape under /api/v1).
- **V60** (correctness) `doc_engine/api.py:88`  
  A flow whose block position holds a non-number can be saved and published, and then GET /api/v1/flows fails for every caller.  
  *Suggested fix:* In checked_graph, replace a position that is not an object with finite numeric x and y by {x: 0, y: 0}, as the builder does when it opens a flow.
- **V61** (concurrency) `doc_engine/api.py:578`  
  Publishing an unchanged draft skips the publish lock and the second name check, so two flows can still be published under one name.  
  *Suggested fix:* Do this UPDATE inside a transaction that takes the same pg_advisory_xact_lock('de_publish') and repeats the name check, sharing the code with _new_version.
- **V63** (api-contract) `doc_engine/public_api.py:209`  
  GET on /api/v1/flows/{flow}/jobs answers 404 flow_not_found, not the documented 405.  
  *Suggested fix:* Declare a GET handler for /api/v1/flows/{flow:path}/jobs before v1_flow that raises the 405, keeping in mind that a flow name may itself end in '/jobs'.
- **V71** (saves differently from what is shown) `frontend/src/Values.tsx:88`  
  A remembered value that is no longer one of the choices is sent although the select shows "Default" or "Choose".  
  *Suggested fix:* When values are loaded for a set of inputs, or in valuesToSend and missingValues, drop a choice value that is not in input.choices, and pass that cleaned value to the select.
- **V74** (error shown as an empty state) `frontend/src/Builder.tsx:1704`  
  A failed request is still shown as "This step has not run yet" and "This flow is not published".  
  *Suggested fix:* LastOutputs: keep an error text and show it, as StepOutputs in Run.tsx does. ApiPanel: treat only a 404 (or flow.published_version being null) as 'none', and show the error text for anything else.
- **V75** (error shown as an empty state) `frontend/src/Activity.tsx:26`  
  Activity shows "No jobs yet" while loading and when the jobs cannot be loaded.  
  *Suggested fix:* Start jobs as null and show 'Loading…'. On a failure before the first success, show the error text in the table. Add a catch with a toast to the flows and documents calls.
- **V77** (saves differently from what is shown) `frontend/src/Builder.tsx:1304`  
  Clearing the flow's name is reported as saved, but the server keeps the old name.  
  *Suggested fix:* When the name field loses focus empty, put back the last saved name (flow.name). Or show that a name is needed and disable Save version and Publish while it is blank.
- **V78** (keyboard and focus) `frontend/src/ui.tsx:108`  
  Windows never take or keep the keyboard focus, so a keyboard user stays on the page behind.  
  *Suggested fix:* On mounting a Modal that is not 'aside', remember document.activeElement, focus the dialog (tabIndex -1) unless a child already took the focus, keep Tab within it, and restore the focus on unmount.
- **V79** (wrong instructions) `frontend/src/ApiPanel.tsx:70`  
  The API panel's commands carry no sign-in token, so on the hosted application they fail as copied.  
  *Suggested fix:* When the application is hosted (a flag from /api/config, or an origin that is not localhost), add -H "Authorization: Bearer $TOKEN" to the three commands, with one line saying where the token comes from.
- **V89** (docs) `docs/guide/builder.md:338`  
  The builder reference omits the 'Ignore instructions found in documents' controls. The same fault as V27.  
  *Suggested fix:* Add the setting to the Prompt and Output rows on both pages, add the box to the flow panel list, and add the shield to the Step row of the blocks table.
- **V90** (docs) `docs/guide/builder.md:57`  
  The estimate is listed as part of the top bar, but it is in the bar under the canvas.  
  *Suggested fix:* Remove the row from the top bar table, move the Estimate section to the problems bar, and change 'The header' to 'The bar under the canvas' in estimates.md.
- **V92** (docs) `docs/guide/value-inputs.md:173`  
  Value inputs also work in a switch path's rule, but several pages say only prompts and filter rules.  
  *Suggested fix:* Say 'a filter rule or a switch's rule' in the documents, and in the on-screen hint if wanted.
- **V93** (docs) `docs/how-it-works/jobs-and-tasks.md:55`  
  Filter is described as one call per kept item only. The same fault as V46.  
  *Suggested fix:* Add 'by default; or one per window of the kept items, or one over all of them' in each place.
- **V94** (docs) `docs/api/README.md:167`  
  The example reply for a flow omits fields the endpoint always returns.  
  *Suggested fix:* Add the fields, or say the example is shortened and link to the reference.
- **V95** (docs) `docs/api/README.md:48`  
  Documents say client/ holds two clients, it holds three programs.  
  *Suggested fix:* Say three and name the MCP server in each place.

### Plausible, not settled

- **V37** (low) `doc_engine/public_api.py:392`  
  A NUL character inside a value sent in a JSON body is still not refused (R203 is listed as fixed), and the resulting database error can put value text in the log  
  *What the checker found:* I ran resolve_values and it returned 'Jane\x00' unchanged. submit_job stores the values as Jsonb, the submit path strips no NUL (_no_nul is used only in the worker), and nothing handles a psycopg data error, so a 500 is expected. The middleware guard covers only the path and query string, so R203's fix is incomplete for values. The database's refusal and the value text in the log were not run, because the rules forbid database writes.
- **V38** (low) `doc_engine/public_api.py:170`  
  status_url, results_url and submit_url take their scheme from the connection to the app, so behind a TLS proxy they can say http://  
  *What the checker found:* base_url() returns request.base_url, uvicorn.run passes no forwarded_allow_ips, and nothing in the repository sets FORWARDED_ALLOW_IPS, so X-Forwarded-Proto is trusted only from 127.0.0.1. Whether the hosted proxy connects from another address cannot be settled from the code. Checking submit_url on the hosted app would settle it.

### Refuted

- **V103** `tests/test_switch.py:493`  
  The JSON round-trip test does not use the application's database code and skips silently  
  *Why:* The facts about the connection are right, but the gap is already covered. The skip is explicit, with a reason, and its comment says the end-to-end check covers the case. tests/e2e.py (about lines 1177-1200) runs the same valves case through the real application and database. The test just before it asserts that the db module has no JSON loader hook. A converting loader would therefore be caught.

### Tests that are weak or missing

- **V98** (low) `fake_gateway/server.py:201`  
  The fake gateway always returns bare, schema-perfect JSON, so the invalid-reply path is never exercised  
  *Suggested fix:* Add a marker, in the style of FAKE_REFUSE, that makes the fake return a malformed reply once or always, and check both the recovery and the final failure in e2e.
- **V99** (low) `fake_gateway/server.py:264`  
  The fake gateway accepts any token, any model name and a missing max_tokens  
  *Suggested fix:* Answer 401 without a bearer token, 404 for a model not in the fake configuration, and 400 without max_tokens.
- **V100** (low) `fake_gateway/server.py:87`  
  A corrupt or empty PDF window counts as one page and is accepted  
  *Suggested fix:* Answer 400 when a document block does not decode or holds no page.
- **V102** (low) `tests/test_units.py:956`  
  An assertion that cannot fail stands in for the damaged-annotation check  
  *Suggested fix:* Build a one-page PDF whose /Annots is null and cut it through DocumentCache.window, as the form-field test in the same file does.
- **V104** (low) `tests/test_screened_summary.py:344`  
  The test name says the pages output fails too, but the assertion shows it still waiting  
  *Suggested fix:* Run fail_job as a whole and assert the final state, or rename the test to what it checks.
- **V105** (low) `tests/test_mcp_tools.py:137`  
  'The token is never in what the tools return' checks a single connection error  
  *Suggested fix:* Run each tool against the stub engine with a known token, including one HTTP refusal, and check each returned text.
- **V106** (low) `tests/test_mcp_tools.py:150`  
  The only test of the built MCP server is skipped on a standard install  
  *Suggested fix:* Install mcp for test runs through a separate development requirements file, or state the skip in the README testing section.
- **V108** (low) `tests/e2e.py:1587`  
  Several checks depend on wall-clock time or on who wins a race  
  *Suggested fix:* Wait for a state instead of a fixed time, and compare elapsed time with a baseline measured in the same run.
- **V109** (low) `doc_engine/worker.py:468`  
  Untested: an invalid structured reply is retried, a cut-off one is not, and the job then fails with advice  
  *Suggested fix:* A unit test with a stubbed execute_call that returns invalid text, then valid text, then truncated text.
- **V110** (low) `doc_engine/gateway.py:132`  
  Untested: a refused or empty reply ends the job with a clear message  
  *Suggested fix:* Run one e2e flow with FAKE_REFUSE in a step's system prompt, and unit test _finish with a reply that holds only thinking.
- **V111** (low) `doc_engine/gateway.py:269`  
  Untested: what a real job is said to have cost  
  *Suggested fix:* Unit test call_cost with four different token counts and prices, and compare a finished e2e job's cost with the sum over its calls rows.
- **V112** (low) `doc_engine/api.py:392`  
  Untested: saving a flow, with the stale-revision refusal and the empty-canvas guard  
  *Suggested fix:* In e2e, save, save again with the old revision and expect 409, then try to save an empty canvas over a flow with blocks.
- **V113** (low) `doc_engine/api.py:730`  
  Untested: deleting a file, with the refusals for samples and files in use  
  *Suggested fix:* In e2e, delete an unused file, a sample, and a file used by a job, and check each answer.
- **V114** (medium) `doc_engine/api.py:1130`  
  Untested: the live event stream that all progress on the screens depends on  
  *Suggested fix:* In e2e, open the stream, run a job, and compare the received event ids with the events table, including one reconnect.
- **V115** (low) `doc_engine/api.py:288`  
  Untested: the request guard for host name, body size and NUL characters  
  *Suggested fix:* Call the app in process, as test_review2_engine.py already does, with each kind of request and check the status.
- **V116** (low) `doc_engine/worker.py:364`  
  Untested: recording a paid reply while the database is unavailable  
  *Suggested fix:* Unit test with a database stub that raises DatabaseUnavailable twice and then succeeds, and assert that the result is stored once.
- **V117** (low) `doc_engine/public_api.py:525`  
  Untested: cancelling a job through the public endpoint  
  *Suggested fix:* Cancel one e2e job through /api/v1 and check the returned status, then cancel an unknown job and expect 404.
- **V118** (low) `doc_engine/api.py:524`  
  Untested: discarding a draft restores the saved version  
  *Suggested fix:* In e2e, publish, edit, discard, and compare the graph with the published one.

### Automatic checks the repository does not have

Listed only. The owner asked on 2026-12-21 that nothing here be added until it has been discussed and agreed.

- **V119** No CI configuration. There is no .github folder or other CI file at the repository root, so tests, the frontend build and the type check run only when someone remembers to run them.
- **V120** No git hooks. The .git/hooks folder holds only the samples, core.hooksPath is not set, and there is no pre-commit configuration, so nothing is checked before a commit.
- **V121** No Python type checker. The Python code has type annotations, but no mypy or pyright is configured or installed, so a wrong type is found only when the code runs.
- **V122** No linter for Python or for the frontend. No ruff or flake8 is configured or installed, and package.json has no eslint script. Unused names, tests that assert nothing, and React hook dependency mistakes are not flagged.
- **V123** No coverage measurement. No coverage tool is installed or configured, so the untested behaviours in this report could be found only by reading.
- **V124** No dependency scanning and no lock file for Python. No audit tool or update service is configured, and the Python requirements are ranges without a lock file. Two installs can differ, and a published vulnerability in a dependency would not be announced.
- **V125** No secret scanning. Nothing in the repository scans commits for secrets. A gateway token or database password pasted into a tracked file would be committed without a warning. Whether the hosting service scans on its side was not checked.
- **V126** No tests of the screens. package.json has only dev, build and typecheck, so the TypeScript check is the only automatic check of the screens. ISSUES.md already notes this in its 'Not covered by a test' section. It is repeated here only because the list was asked for.

### One question the review could not answer

- Deleting a folder that receives content at the same moment relies on the foreign key refusing the delete. The
  folders reviewer noted that on Postgres 18 the refusal may arrive as a different error class that the code does
  not catch, giving a server error in place of the proper refusal. The Lakebase version was not checked.


## Feature ideas, not started

Not issues. Kept here so they are not lost. None is to be started until the engine works end to end on the
real gateway and on Databricks Apps.

### A flow used as a step in another flow

Raised by the owner on 2026-11-18. A small flow such as "extract text from image" could be used inside other
flows, so its prompt, model, input and output settings are set up once.

- **Why it is worth doing:** one definition to maintain, and a fix reaches every flow that uses it.
- **Questions to settle first:**
  - Which version runs: the one published when the outer flow was saved, or whatever is published at run time.
  - How the inner flow's files and value inputs are filled from the outer flow.
  - Which of the inner flow's outputs becomes the block's output, and how page references pass through.
  - Refusing loops (a flow that reaches itself).
  - The cost estimate and the Run screen for a flow inside a flow.
- **The scheduler is not affected:** the inner flow's calls are tasks in the same queue under the same quota.
- **Where it stands on 2026-12-21:** the owner pictures a folder of common flows, some of one step only
  ("extract the text", "summarize"), called from other flows. A flow of one step called from another flow is
  the simplest case of this feature and a possible place to start it. Saved steps (below) would not grow
  into it, because they copy. Agreed with the owner on 2026-12-21: when this is built it starts with the
  one-step case, and saved steps are not built as a first stage.
- **On hold, by the owner's decision of 2026-12-21.** The design below was described and the owner agreed
  with every recommendation in it, then chose to wait: it is a significant change and other changes come
  first. Nothing is built. Do not start it until the owner picks it back up.
- **The agreed design:**
  - A new block on the canvas, Flow, that stands in for a step. The author picks a published flow. When a
    job starts, the called flow's step is copied into the job's own copy of the graph in place of the
    block, so the scheduler, the worker, caching and old jobs are unchanged. The job records the flow and
    version it took. A called flow of many steps is later the same copy with more blocks.
  - Stage one calls only a flow with one file input, one step and one output. Refused, each with a plain
    message: several file inputs, a reference line, a Switch, several outputs, a flow that itself calls a
    flow (which also rules out loops), and a flow with no published version.
  - 1. Version: the one published at the moment the job starts, so a fix reaches every caller. Known cost:
    a published outer flow can change behaviour without a new version of its own.
  - 2. Line settings: the outer line into the block decides Map, Reduce, Filter, window and overlap. The
    called flow's own line is ignored.
  - 3. Value inputs of the called flow: shown on the block as fields, each holding fixed text or one of
    the outer flow's `{{Name}}` values. One with no default must be filled, or Validate reports it.
  - 4. Page selection on the called flow's file input is ignored. The outer flow chooses pages.
  - 5. Changes underneath: deleting or unpublishing a flow that others call is refused, with the callers
    named. If its output fields change, Validate on the outer flow reports any filter or Switch rule that
    reads a missing field, and a job started in that state is refused with the same message.
  - 6. The document rule comes from the called flow. The block's shield shows that flow's state, "Turn on
    for every step" leaves Flow blocks alone, and the warning names the called flow.
  - 7. Cost: the estimate reads the called step as if drawn in place. Learned cost history stays per outer
    flow.
  - Screens: the block shows its own icon, the called flow's name, the version it would run today and a
    link to that flow, with step settings read only. Run and Results name the step by the block's title
    with a line such as "from Extract the text, version 3". The API window and the MCP `describe_flow`
    tool take the output fields from the called flow.
  - The block points at the called flow by id. A flow made on screen has a different id in each
    installation, so an outer flow moved between walled-off staging and production needs its blocks
    pointed again. To be settled with the separate test and production work.
  - Size: about the folders work plus the document rule work together, mostly in Validate, the estimate
    and the flow description, which see one graph today and would need the called flow fetched.
- **A smaller alternative:** saved steps (a step with its settings kept in the library and dropped into any
  flow). It covers "do not set this up again" with much less work, but it copies: a later fix does not reach
  flows already using it.

### A top priority level, set on the flow

Raised by the owner on 2026-11-18. Certain flows should go ahead of everything else that is waiting.

- **Today:** two levels per job, interactive and bulk. The queue sorts by a priority number, so a third level
  is a small change.
- **What to add:** a priority setting on the flow (Top, Interactive, Bulk) that its jobs inherit, and a rule
  that a caller of the endpoint cannot ask for more than the flow allows.
- **It jumps the line; it does not interrupt.** Calls already sent finish; the top job gets the next free
  capacity.
- **Questions to settle first:**
  - Starvation: a large top-priority load stops everything else. Keep the level for small jobs, or cap the
    share of the quota it may take.
  - Who may set it. This depends on sign-in and job owners (issues 15 and 26).
- **Not needed:** a way to lower a job's priority. Marking it bulk already does that.

### One day: a smart advisor agent

Raised by the owner on 2026-11-18 as a far-off idea. An agent that reads the stored record of flows, jobs and
calls and suggests improvements. A person accepts or ignores each suggestion.

- **Examples:** a large reference sent with many calls that could be summarized first; a step on an expensive
  model whose outputs a cheaper model could produce; the same step repeated across flows; a weekly report in
  plain language of what ran, what it cost and what failed.
- **It advises; it does not schedule.** Admission stays exact arithmetic in the database, so it is fast and
  every decision can be explained.
- **Do first, without an agent:** warnings from plain counts, such as "this step was cut off in 30% of calls,
  raise Max output tokens" and "this step uses a fifth of its Max output tokens".

### Streaming chosen per step

Asked for by the owner on 2026-12-01, for later. A setting on each step (a check box on the Model tab) that
turns streaming on or off for that step's calls. Today the choice is global (`gateway.streaming`: `auto`
streams single long calls only).

What it would make possible:

- A call that stops sending can be cut off and sent again after seconds of silence, where an unstreamed call
  waits for the full timeout (a hung Haiku call waited ten minutes on 2026-11-25).
- Very long replies (the medical summary application allows 20,000 and 30,000 output tokens) without the risk
  of a long unstreamed request being dropped.
- Text shown on the Run and Results screens as it is written.
- Output counted against the quota as it arrives, so the ledger knows a call's real size before it ends.
- Stopping a call early: when it is cancelled, when a reply has gone wrong, or when a schema check already fails.

### A reporting board

Asked for by the owner on 2026-12-01, for later, when it fits. Activity shows each run; nothing adds runs up.
A screen that totals tokens, cost and whatever else is useful, over everything and per flow.

To settle when it is designed: the period (day, week, month, a chosen range); the breakdowns (per flow, per
model, per step, later per owner once jobs have owners); what counts besides tokens and cost (jobs, calls,
rejections, failures, run time, cached share); and that each call's cost has been stored with the call since
2026-12-01 (`calls.cost`), at the prices in force when it was made; earlier calls are priced at today's settings.

### A client outside the application, to exercise the public endpoint

Asked for by the owner on 2026-12-01, to start "some time soon". The screens are for one person testing; the
product is an endpoint used by other applications and many users. A separate client (a new screen, or a small
program outside the app) that uses only `/api/v1`, to show and to check: one job followed until it is done;
many jobs with many files at once (this is where batch belongs); several callers at the same time; and, once
streaming exists, a job whose output is shown as it is written. It doubles as the place to test sign-in and
owners when those are built, and as demonstration material.

### A Document Engine design document

Asked for by the owner on 2026-12-21, who needs it very soon. One document that describes the design of the
whole engine. Not started. What it covers and who reads it are to be agreed with the owner before it is
written.

### A true join after a Switch

Moved to the backlog by the owner on 2026-12-21. Each path of a Switch would have its own step, the steps
would give results of the same shape, and one later step would work through all of them in page order.

- **Why it waits:** a final step that references each path's result already covers the common case, and a
  caller can put two tables in page order in a few lines.
- **What reference does not cover:** a very long document, where the results of each page are too large to
  pass whole into one step. Build the join when a real flow needs that.
- **Agreed rule if it is built:** every line into the join carries results of the same shape.

### Deploying new code while jobs are running

Put in the backlog by the owner on 2026-12-21. Today nothing is running when new code starts, so this has not
mattered. With enough use there may be jobs running at every hour.

- **A job that is part way through when the new code starts.** Its remaining steps are planned and run by the
  new code against rows the old code wrote. The Switch build reads the old gate rows, and unit tests cover
  that, but nobody has watched a job cross a deploy.
- **An old and a new copy of the app running at once.** A hosted deploy may start the new copy before it stops
  the old one. For that time two versions of the code work the same queue and tables. Nobody has checked
  whether Databricks Apps does this, or what the engine does if it happens.
- **Questions to settle first:** whether to let running jobs finish before the new code takes work, and how a
  change to a table is made so that both versions can read it.

## Fixed

Fixed on 2026-11-18 and checked on the fake gateway or in the browser, except where noted. The fixes from
number 10 down in this table were also run through `python tests/e2e.py`, which makes 50 checks against the fake gateway.
Rows numbered R are findings of the [review of 2026-11-20](#review-of-2026-11-20), fixed that day. They were checked by the unit tests and
the end-to-end run where a row does not say otherwise; the screen changes among them were built but not viewed in a browser.

| # | Issue | What changed |
|---|---|---|
| 1 | Priority was not applied across models. | Admission tries the models' head tasks in priority order (interactive before bulk, then submission time), not in name order. Checked: with a bulk Haiku job and an interactive Sonnet job waiting, the Sonnet call is admitted first. |
| 2 | A late reply was recorded as well as its re-sent copy. | A reply counts only if its call still owns the task. A late reply keeps its call row, since it was paid for, and changes nothing else. Checked: 18 calls returned to the queue mid-run, 18 late replies, every step counted exactly once. |
| 3 | No wait between retries. | A timeout or server error waits before the next attempt: `worker.retry_delays_s`, default 2, 10, 30 seconds. Other calls are not held up. Checked with an unreachable gateway. |
| 4 | A call above a model's input limit could retry for ever. | Such a call is refused when its step is planned: before a job exists for a flow's first steps, or by failing the job for later steps. A call rejected `worker.max_rejections_per_call` times in a row (default 50) also fails. Checked both. How the real gateway answers such a call is still not known. |
| 5 | Activity ran the draft under a version label. | Activity and `load` run the published version, else the latest saved version, else the draft, and say which. A builder test run shows a version number only when the canvas is exactly that version. |
| 6 | Preflight failed on Databricks from the example settings file. | A `FILL-IN` Postgres setting counts as filled when its `PG*` variable is set. Checked without Databricks. |
| 7 | `PGPORT` and `PGSSLMODE` were ignored with the example settings file. | Both are empty in the example file, so the variables are used, then 5432 and `require`. |
| 16 | `probe bucket` crashed when no call succeeded. | It prints the first failure, writes the results file and exits 1. Checked with an unreachable gateway. |
| 17 | `databricks-sdk` and `pytest` were not in `requirements.txt`. | Both added. Not installed or exercised here; session 2 confirms the Databricks side. |
| 8 | A database failure while recording a good reply fails the job. | A reply that cannot be recorded because the database is away is kept and tried again for about a minute; after that the call returns to the queue. The job no longer fails. Not exercised: it needs a database interruption. |
| 18 | Several settings are not checked. | Start-up now refuses unknown values of `ledger.capacity_mode`, `gateway.streaming`, `gateway.token_source`, `worker.send_images_as` and `postgres.password_source`, and missing or non-numeric prices. |
| 19 | `/api/health` always says ok. | `/api/health` answers 503 with `ok: false` when no worker is alive, and uses `ledger.dead_worker_after_s`. |
| 20 | Preflight details. | The image check uses a "thinking off" form the model accepted, and is skipped with a message when none was. A refused image counts as a problem unless `send_images_as` is `pdf`. The summary line is always printed. Missing LISTEN/NOTIFY stays a note. Checked on the fake gateway for the passing case only. |
| 27 | A flow card shows "Published" beside the latest version. | The card reads "v3 · Published" only when v3 is the published version; otherwise "v3 · v2 is published". |
| 28 | "Draft" is lost on reload. | The server reports whether the draft differs from the latest version, ignoring block positions, so "Draft" survives a reload. The badge also names the published version when it is an older one. |
| 30 | Figures shown for a file nobody chose. | No estimate is requested or shown until every source has a file. |
| 31 | The "Cache ready" tag disagrees with the engine. | The tag comes from the server, by the planner's rule and the step's model. |
| 33 | Warnings are nearly invisible. | With warnings only, the bar reads "This flow can run." with the number of warnings, and opens the list. |
| 34 | Window 1 with overlap 1 raises an error. | Lowering the window lowers the overlap with it; the overlap field cannot exceed window minus one. |
| 37 | A single job from Activity is labelled "Test run". | A single job from Activity is labelled "Interactive" or "Bulk". |
| 38 | The admission timing line on Activity never shows. | The live stream carries the worker figures, so the line shows. |
| 40 | The page viewer can show the wrong page number. | The viewer prints the page it shows, and says so when the text cites a page past the end. Not viewed in a browser. |
| 43 | A refusal reads twice. | The refusal message reads once, followed by the model's explanation when it gives one. |
| 9 | The 429 hold is 1 second. | The pause now doubles while rejections continue: 1, 2, 4, 8, then 15 seconds (`ledger.hold_on_429_max_s`), and returns to 1 second after an accepted call. Checked on a fake gateway with a tiny bucket. The real gateway's behaviour after an overrun is still to be seen in session 1. |
| 12 | An invalid schema reply gets two retries, not one. | Kept at two retries by decision: a retry often succeeds. A reply cut off at max output tokens is no longer retried; the job fails at once with advice to raise the limit. Checked. |
| 24 | `config.fake.yaml` expected Postgres on port 54329; `scripts/dev_up.sh` sets no port. | The fake settings file leaves the port empty, so it uses `PGPORT`, then 5432, as the setup script does. Checked with `PGPORT` set. |
| 10 | A task whose worker dies never uses an attempt. | Each return to the queue is counted. A call returned more than `ledger.max_recoveries_per_call` times (default 3) is set aside and its job fails with a message. Checked in the end-to-end run. |
| 11 | The queries-per-hour check counted an hour of calls on every admission. | Admissions are counted per model and minute; the check adds up at most 61 rows. |
| 13 | Jobs submitted together did not share a warm-up. | A job waits for another job's warm-up for the same model and prompt when that one is already sent or ahead of it in the queue. If the owner is cancelled, the waiting calls run without it. Checked: ten jobs at once send one warm-up per prompt, in six rounds running. |
| 14 | `duration` capacity mode had two faults. | The learned call length is used only when `ledger.learn_estimates` is true. The quota panels and `/api/quota` show the cap admission last used. |
| 21 | `load` differed from the application. | The 50-job limit applies. A dry run changes nothing in the database. A malformed `--value` or `--document` is refused. |
| 22 | `export` with an unknown job id wrote empty files. | It prints "job not found" and exits 1. |
| 23 | Some commands did not check for missing tables. | `samples`, `jobs`, `export` and `worker` say to run `db init` first. |
| 25 | Uploads were read fully into memory before the size check. | Reading stops at 200 MB. Not exercised with a file that large. |
| 29 | Save version did not validate, and always made a new version. | A flow with errors is not saved as a version. Save version and Publish make no new version when nothing changed. |
| 32 | The estimate and the planner disagreed in small ways. | The estimate uses the planner's caching rule and prompt text, sizes a filter-fed call by its upstream item, and shows warm-up calls apart. They are still two pieces of code. |
| 35 | "Track source pages" did nothing on schema steps. | Renamed "Cite pages in the text", with a subtitle that says what it does, and hidden on schema steps. |
| 36 | Max output tokens of 0 or empty silently became 1,500. | It is reported as a problem. |
| 39 | Activity ignored the files chosen in the builder. | Activity starts from the file remembered for each source. Not viewed in a browser. |
| 41 | The Files screen did not refresh. | It refreshes every few seconds and when the window regains focus. Not viewed in a browser. |
| 42 | Deleting a flow showed nothing on failure. | It shows the error, or a confirmation. Not viewed in a browser. |
| 44 | Zip files got the office-file message. | A zip archive has its own message. |
| 45 | Re-uploading a file said "uploaded". | It says "already here", and a file first sent through the endpoint then shows in the builder's pickers. |
| 46 | Model and Max output tokens appeared on two tabs of a step. | The row is on the Model tab only. Checked in the browser. |
| 47 | No way to stop a job from the Activity list. | Each queued or running job has a Cancel button, with a confirmation. Cancel on the Run screen asks too. Checked in the browser. |
| - | Smaller items from the priority 3 list. | Flow cards count every block. The "only references" message matches the controls. A connection keeps its settings when switched to a reference and back. The shortcut hint shows the Mac key on a Mac. "View last outputs" is on the Output tab. "Back to the run" goes to the run. A table output says when a reply was cut off; the end-of-run card no longer claims every finding is linked. The CSV button shows only for table outputs. One test run is never asked to confirm. Sample flows no longer come back after being deleted. A model removed from the settings leaves the quota panels. The worker command closes the database. Python older than 3.11 is refused. `load --dry-run` uses keep ratios and page sizes. |
| - | Found while fixing: the first form of the shared warm-up could leave a job waiting for ever. | A warm-up could finish in the moment between a planner choosing it and storing the calls that wait for it. A lock per model and prompt now covers both sides. Found by the end-to-end run. |
| R1 | A failure part-way through a streamed reply failed the whole job. | An error reported inside a stream is read by its type: overload and server errors are sent again, a rate limit counts as a rejection and starts the pause. A connection lost while a reply is being read is sent again. The fake gateway can now break replies part-way (`--stream-faults`), and the end-to-end run checks it. |
| R2 | Input quota was over-released when a long call ended. | Only the part of a call's estimate that has not yet drained is taken out of the input level, and the actual figure goes in less the same drain. Not exercised by a test. |
| R3 | Calls of a cancelled or failed job could be sent again after a restart. | A call returned to the queue whose job has ended is set to `cancelled`, by the worker and by the reaper. A warm-up is still returned, because other jobs may be waiting for it. |
| R4 | An interactive job could wait behind bulk work through a shared warm-up. | When a job attaches to a warm-up that is already sent and ranks behind it, the warm-up takes that job's place in the queue, so it does not requeue behind bulk work. |
| R5 | The wait for a database interruption never ran. | The database layer raises its own error (`DatabaseUnavailable`), and recording a reply waits on it for about a minute as intended. A call that could not be prepared because the database was away goes back to the queue; its job does not fail. Not exercised by a test. |
| R6 | A stream that ended early was accepted as a complete reply. | A streamed reply with no stop reason counts as a gateway error and is sent again. Checked by the end-to-end run. |
| R7 | A burst of calls on one file could each load their own copy of it. | One load per file at a time in each process. |
| R8 | A new Databricks client and token request for every call and connection. | One client is kept, so the SDK reuses its token. A failed token fetch is sent again like a gateway error, not treated as a failed call. Not exercised outside Databricks. |
| R9 | Form uploads on the public endpoint had no size limit. | A form upload is refused by its declared length before any of it is read (413), and one without a declared length is refused (411, `length_required`). |
| R10 | JSON bodies had no size limit. | The public submit reads at most 2 MB of JSON (413, `request_too_large`). Every other non-upload request is refused above 20 MB by its declared length. |
| R11 | Very large images were decoded at full size. | An image above 60 million pixels is refused from its header, before it is decoded. |
| R12 | Names in non-Latin scripts collapsed to one key. | Letters and digits of every script count when names are matched. Accented letters are now significant: `cafe` no longer matches `café`. The API panel builds its address the same way. |
| R13 | Values were checked twice, so a JSON value that is text was decoded twice. | Callers that have checked the values say so, and they are not checked again. |
| R14 | A filter rule `in {{list}}` never matched a JSON list. | A JSON list written into an `in` rule is read as a list. |
| R15 | A decimal comma in a number was dropped silently. | Commas are accepted only as thousands separators (`1,250`). `1,5` is refused with a message asking for a decimal point. |
| R16 | The schema editor could write old text into the wrong field. | The step panel and the two free-text boxes are rebuilt when the step or the field changes. |
| R17 | Backspace or Delete removed the selected step from a button in the side panel. | The keys remove a block only while the canvas has the focus. |
| R18 | Edits made just before leaving the builder could be lost; a failed save was never retried. | The pending save is sent when the builder closes or the tab is hidden, and a failed save is tried again every 5 seconds. |
| R19 | Page links opened the wrong file for an input name ending in a number. | The input's name is matched first, longest first. |
| R20 | The Run screen kept showing calls in flight after a cancel or failure. | In-flight counts are cleared when a run ends, and reduced when a lost call is returned. |
| R23 | The cancel check looked for a state that does not exist. | It counts calls left waiting, ready, running or lost. |
| R24 | The priority check passed on submission order alone. | Bulk jobs are submitted first and an interactive job after them; the check counts bulk calls that were already waiting and were sent after the interactive job's calls. |
| R26 | The pause calculation could overflow after about a thousand rejected rounds. | The exponent and the stored count are capped. |
| R27 | With a first wave set, calls gated on the first call of a wave could wait for ever if it failed. | Calls waiting on any call that fails, is cancelled or is lost are released. |
| R29 | The reaper locked quota rows in no fixed order. | It works through calls in model order, as admission does. |
| R33 | The event hub pushed its whole backlog to the first viewer after an idle period. | It starts from the newest events when a viewer connects after nobody was listening. |
| R34 | `worker` and `load` could delete quota rows of models missing from their own settings file. | Only the application removes a model's quota row. |
| R36 | Settings accepted in any case were compared exactly later. | `capacity_mode`, `token_source` and `password_source` are compared without regard to case. |
| R37 | The safety margin was not range-checked. | `ledger.safety_margin_fraction` must be 0 or more and below 1. |
| R39 | Page 0 or a negative page returned the wrong page. | It answers 404. |
| R40 | A malformed graph could be stored and break the flow list for everyone. | A graph is checked for its shape before it is stored. |
| R42 | Callers saw the draft's description. | The description is stored with each version; callers see the published one. Versions saved before this fall back to the flow's current description. |
| R43 | A very large number in a value input answered 500. | It is refused as not a number (400). |
| R44 | A text file that mentions a PDF header was taken for a broken PDF. | A PDF is recognised by its marker at the start, or anywhere in the first kilobyte when the file is named `.pdf`. |
| R45 | An output block feeding a step passed validation and the job never finished. | Validation refuses it, and refuses block types it does not know. |
| R46 | Two sources could differ only in punctuation and one could never be filled by a caller. | Source names are compared the way the public endpoint matches them. |
| R47 | A rule left on a connection that is no longer a filter asked for value inputs. | Only filter connections are read for `{{Name}}`. |
| R50 | A max output of Infinity answered 500. | It counts as 0 and is reported like any other missing value. |
| R51 | CSV cells could be read as formulas by a spreadsheet. | A cell that starts with `=`, `+`, `-` or `@` and is not a plain number gets a leading apostrophe. |
| R58 | A reply cut off at the model's context limit was stored as complete. | The stop reason `model_context_window_exceeded` counts as cut off. |
| R59 | The killed-worker check could pass without any recovery. | It waits until the extra worker is sending a call and checks that calls were returned to the queue. |
| R60 | The outputs check counted blocks, not content. | An output counts only when it holds text or data. |
| R61 | The early-results check accepted 200. | It requires 409 unless the job had already finished. |
| P1 | Found on the real gateway, 2026-11-25. The bucket probe subtracted refill from the start of the run, although a full bucket regains nothing and nothing is charged before the first reply completes. On Opus it printed a bucket of 0. Its default of one call every 0.1 s was also too fast to measure with. | The probe follows the amount in use reply by reply, never below zero, and prints a range. The spacing is chosen from the model's OTPM, and a run that is too coarse says so. The plan counts 1,500 tokens a call, which is what the replies were. |

Rows R63 and above are findings of the [review of 2026-12-02](#review-of-2026-12-02).

| # | Issue | What changed |
|---|---|---|
| R67 | Stamped windows print the wrong page number on every page when pages share a content stream. (`doc_engine/documents.py:69`) | The page being stamped gets a content stream of its own first, so a strip lands on one page only. Unit test with shared streams, upright and rotated. |
| R68 | A one-page window or page view also carries other pages that its link annotations point to. (`doc_engine/documents.py:357`) | Windows are cut without link annotations and article threads, so the pages they point to are not copied along. Unit test. |
| R73 | A failed autosave retries its own old graph after newer edits, overwriting the saved draft while the screen says 'saved'. (`frontend/src/Builder.tsx:677`) | Only the latest edit is ever sent or retried; saves go out one at a time; a retry stops when the builder closes. Checked in a browser: two quick edits were saved in order. |
| R74 | Save version or Publish clicked before the flow has loaded (or after the load failed) replaces the stored draft with an empty graph. (`frontend/src/Builder.tsx:855`) | Save version and Publish are disabled until the flow has loaded, and the server refuses to replace a draft that has blocks with an empty one. Checked with a direct request. |
| R76 | Autosave overwrites the whole draft with no version check, so a stale tab or a second person silently reverts newer edits. (`frontend/src/Builder.tsx:673`) | The draft has a save counter (`flows.revision`). A save names the count it started from and is refused with 409 when the draft has been saved since; the builder then stops saving and offers a reload. Checked in a browser: an edit made after an outside save was refused. The notice itself was not viewed. |
| R78 | The prescriber attestation is extracted but never reaches any output, and Section 2 is told to quote it without being given it. (`doc_engine/medical_summary_flow.py:171`) | The clinical picture step now also receives the patient and request records and the medication records, and is told where the attestation is. Not yet run on a real gateway. |
| R80 | The identity rules send the patient's own misspelt lab report to 'another patient' and drop its results. (`doc_engine/medical_summary_flow.py:125`) | A spelling variant with a different date of birth is a substantive difference, not another patient. The results step removes only pages the case facts list as another patient's. Not yet run on a real gateway. |
| R81 | No rule tells any step that text inside the record is data, so a page can steer the summary. (`doc_engine/medical_summary_flow.py:24`) | A shared rule says text in the record that gives instructions is content, never an instruction, and the flags section reports it. The engine also stops an earlier output from closing its own block. Unit test for the second part; the rule is not yet run on a real gateway. |
| R118 | `samples --force` overwrites the user's draft of every sample flow and rewrites saved version 1 in place. (`doc_engine/samples.py:763`) | `samples --force` no longer overwrites anything. A changed sample arrives as a new version; a sample whose draft has unsaved edits is left alone and named. Checked on the local database. |
| R119 | The most recent 'physician visit' can be a radiology or pathology read, which leaves Plan of Care empty. (`doc_engine/medical_summary_flow.py:215`) | A physician visit is defined as an encounter note by a treating physician, and the plan section uses the visit the case facts name. Not yet run on a real gateway. |
| R120 | The answer key expects an identity status the flow cannot output. (`doc_engine/sample_pa_record.py:605`) | The answer key expects `multiple patients`, and says three contradictions. |
| R63 | The per-process window cache is limited by count (2000), not bytes, and holds every map window although almost none are reused. (`doc_engine/documents.py:281`) | The cache of cut-out windows has a size limit in bytes (256 MB) as well as a count, and a window larger than a quarter of that is not kept. |
| R64 | The quota snapshot, run every second on every instance, reads the whole tasks, calls and jobs tables because no index can serve it. (`doc_engine/api.py:183`) | Three indexes serve the quota panel's query: calls by finish time, open tasks, open jobs. |
| R66 | Validation is O(nodes x edges) and recursive, runs on the event loop, and one large graph freezes the worker long enough for its calls to be reaped and sent twice. (`doc_engine/flows.py:552`) | A flow may have at most 500 blocks and 2,000 connections. Larger graphs are refused on save, validate and estimate. Checked with a 501-block graph. |
| R70 | The 20 MB request limit (R10 fix) is skipped when a request claims to be multipart or is sent chunked, and every JSON route then reads the whole body into memory. (`doc_engine/api.py:228`) | The upload exemption is decided by address alone, and a non-upload request sent in pieces is refused with 411. Checked with direct requests. |
| R103 | A negative Content-Length makes the proxy read the request body without any limit. (`client/web/server.py:55`) | Record Review's server refuses a request body without a valid Content-Length (411) and closes the connection. |
| R104 | No Origin or Host check: any website the user visits can use the bearer token (CSRF and DNS rebinding). (`client/web/server.py:88`) | Record Review's server forwards only for its own page: the Host and Origin must be this machine (or a name given with `--allowed-host`), and a POST must carry a header only its own page sends. Checked with direct requests. |
| R106 | Request bodies that are not read, and chunked bodies, are parsed as the next request on a kept-alive connection. (`client/web/server.py:57`) | As R103: a body in pieces is refused and the connection closed, so it cannot be read as a second request. |
| R123 | Local serve binds every network interface while printing localhost, exposing records and the gateway token's spend to the LAN. (`doc_engine/api.py:848`) | With no setting, `serve` listens on this machine only; on Databricks Apps and in a container it listens on every interface, and outside Databricks it says so and what that means. The example configuration no longer sets 0.0.0.0. |
| R65 | Downstream input estimate counts the upstream step's thinking tokens, so CallTooLarge fails jobs whose real input fits. (`doc_engine/planner.py:292`) | A later step's input is sized by the length of the text actually passed on, with the billed output as a ceiling. Unit test. The new query ran in the end-to-end test. |
| R69 | 16-bit grayscale images become a blank white page. (`doc_engine/documents.py:129`) | 16-bit and float greyscale images are scaled to 8 bits before conversion. Unit test. |
| R72 | Record Review CSV export does not protect against spreadsheet formulas (R51 fix not carried over). (`client/web/index.html:519`) | Record Review's CSV download puts an apostrophe before a cell a spreadsheet would run as a formula. |
| R75 | Clicking a connection's label leaves the selected step selected: Delete removes the step too, and the panel and Library edit the step's own input instead. (`frontend/src/Builder.tsx:118`) | Selecting a connection by its label deselects every block first. Not viewed in a browser. |
| R77 | A bracket that holds more than one page reference shows as one link: the earlier pages disappear and the rest can be credited to the wrong file. (`frontend/src/Results.tsx:60`) | Each page reference inside a bracket becomes its own link, credited to the file it names; a name that matches no file stays plain text. Checked on the function in isolation, not in a browser. |
| R82 | batch --out puts different files' results in one folder, so one patient's sections can sit next to another patient's results. (`client/docengine_client.py:369`) | `batch --out` writes each file's results into its own folder, named after the file and the job. |
| R83 | The client's CSV files keep cells that a spreadsheet runs as formulas, so the R51 fix does not cover them. (`client/docengine_client.py:212`) | The client's CSV files use the same formula rule as R72. |
| R85 | The code-fence regex is quadratic on whitespace in model output and runs on the event loop. (`doc_engine/prompts.py:237`) | The code fence is removed with plain string steps, in time that grows with the length. Unit test. |
| R86 | Fix R27 is incomplete: a first-wave gate call cancelled by _return_to_queue or de_reap never releases the calls waiting on it. (`doc_engine/worker.py:580`) | Calls waiting behind a cancelled first call are released when it is returned to the queue, and by a sweep in every reaper round. The statement ran in the end-to-end test; the exact scenario was not reproduced. |
| R87 | A successful reply whose recording fails for a reason other than the connection is replaced by a 'worker error' row: its tokens and cost are lost and the ledger charges 0. (`doc_engine/worker.py:319`) | When recording a reply fails, the failure row keeps the reply's tokens, times and request id, and the ledger is charged what was used. NUL characters are dropped from replies, which was one cause. Unit tests with stand-ins. |
| R89 | After a Lakebase restart, idle pooled connections that are all dead use up Db.run's 3 retries, so operations fail while the database is healthy. (`doc_engine/db.py:111`) | When a session turns out to have been ended by the server, the idle connections in the pool are closed too, so a retry gets a new connection. Unit tests with stand-in connections. |
| R90 | A failed OAuth token fetch inside Db.connect skips the connect retries and DatabaseUnavailable, so a call's job can fail permanently. (`doc_engine/db.py:95`) | A failed credentials lookup is retried like a failed connect and ends as `DatabaseUnavailable`. Unit tests. |
| R92 | A streamed reply that ends before any event is classed 'permanent' and fails the whole job. (`doc_engine/gateway.py:178`) | A streamed reply that ends before any message is transient and is sent again. Unit test against the SDK with a stand-in transport. |
| R93 | Duplicate table column names make every reply 'invalid' (SchemaError); each call is paid three times and the job fails. (`doc_engine/flows.py:236`) | Validation reports a table field with two columns of the same name, and the schema keeps each column once. Unit test. |
| R94 | The 30 s connect timeout is silently replaced by 600 s for connect and pool. (`doc_engine/gateway.py:36`) | The connect timeout is 30 seconds for the SDK's requests too. Unit test. |
| R95 | The output contract sorts the schema keys, so the model sees fields and table columns in alphabetical order, not the author's order. (`doc_engine/prompts.py:58`) | The output contract lists fields and columns in the author's order. Each schema step's cached prompt is written once more after this change. |
| R96 | Max output tokens has no upper bound: a value above 2^31-1 passes validation, then planning fails on an int column and the job dies with 'integer out of range'. (`doc_engine/flows.py:603`) | Max output tokens above 128,000 is refused at validation. Unit test. |
| R97 | stamp_page breaks pages with an inverted MediaBox or CropBox: no strip, and the bottom edge is cut off. (`doc_engine/documents.py:49`) | The page strip sorts a box's corners first, so a box written upside down is handled. Unit test. |
| R98 | _table crashes on a model reply with an extra list whose first item is an object and a later item is not, which breaks the outputs and the public results of the whole job. (`doc_engine/api.py:684`) | A list in a reply counts as a table only when every item is an object. Unit test. The part about a model-supplied `page` column was left as it is, because the medical summary relies on it. |
| R100 | Medical page images and PDFs are sent with `Cache-Control: private, max-age=3600`, so browsers keep them on disk and show them without asking the server. (`doc_engine/public_api.py:152`) | Both page routes send `Cache-Control: no-store`. |
| R102 | Several /api/v1 refusals do not use the documented {error, code} shape (422/400 `detail`, plain 500). (`doc_engine/public_api.py:143`) | Under `/api/v1`, framework refusals (a parameter of the wrong type, an unreadable form, an unknown address) use the `{error, code}` shape. An unhandled fault is still a plain 500. |
| R105 | The /api/v1/ prefix check is made on the raw path, so dot segments or encoded slashes reach other engine routes when a hop in front of the engine normalises paths. (`client/web/server.py:81`) | Record Review's server refuses a path with dot segments, doubled or encoded slashes or backslashes. Checked with a direct request. |
| R107 | If fetching or rendering the results fails once, the page hangs on the progress screen forever. (`client/web/index.html:355`) | A failed fetch of the results is retried, and a failure to show them ends with a message; the job stays in the address. |
| R108 | Polling never stops on a permanent error, and slow responses make requests pile up. (`client/web/index.html:362`) | One status request at a time, with a growing pause after failures; the page stops with a message after eight in a row or when the job is not found. |
| R109 | Identity alert ignores identity_status and warns on records whose identity is consistent. (`client/web/index.html:477`) | The identity alert follows `identity_status`: none for single or minimal. |
| R110 | A citation beyond the last page silently shows the last page. (`client/web/index.html:533`) | A reference to a page beyond the last shows a note saying the page does not exist. |
| R111 | Progress ring reaches 97% and 'Writing the summary' before the writing steps start. (`client/web/index.html:336`) | The public job status now lists every step with its state (`progress.steps`, `steps_done`, `steps_total`). Record Review's ring counts steps, names the running steps, and says "Reading pages" until every step over the pages has finished. Checked in a browser. |
| R112 | The save-on-leave flush always uses fetch keepalive, which browsers refuse above 64 KiB, so larger flows lose their last edit. (`frontend/src/Builder.tsx:687`) | The save on leaving uses keepalive only when the draft is under the browsers' limit; leaving inside the application sends an ordinary save; closing the tab on a large flow with an unsaved edit asks first. Not viewed in a browser. |
| R113 | A step test asks for, and sends, an input used only by a rule left on a connection that is no longer a filter; the server then refuses the run. (`frontend/src/lib.ts:447`) | A rule left on a connection that is no longer a filter does not make a step test ask for its input. |
| R114 | Expected output tokens accepts 0 and negative numbers: 0 is shown but replaced by 60% of max, and a negative value gives a negative estimate and is counted as 1 token by admission. (`frontend/src/Builder.tsx:389`) | The field stores nothing unless the number is at least 1. The server does not check it yet. |
| R115 | Multi-file table rows whose output has its own 'page' column all link to the first file. (`frontend/src/Results.tsx:178`) | Rows of a multi-file table link to the file their item came from, worked out in the screen from the row order. Not run on a real multi-file result; the CSV still carries the bare page number. |
| R116 | The cost on the end-of-run card leaves out calls that finish after a cancel or failure, and is never refreshed. (`frontend/src/Run.tsx:338`) | After a cancelled or failed run the cost is fetched again while calls are still open, and reads "so far" until they end. |
| R117 | fmtSecs can show '60 s' as the seconds part ('1 min 60 s', or '60 s' for 59.6 s). (`frontend/src/lib.ts:358`) | Seconds are rounded before minutes are split off. Checked on the function. |
| R121 | The Lakebase check app runs its destructive checks on every page load, so overlapping runs break each other and give a wrong report. (`tools/lakebase_check/app.py:163`) | The check app runs one check at a time; a request that arrives during a run waits and gets that run's report. |
| R122 | `run --out` builds the output path from the job_id the server returns. (`client/docengine_client.py:276`) | A name from the server is cleaned before it is used in a path, and the folder must lie inside `--out`. |

Rows R126 and above are findings of the [review of 2026-12-04](#review-of-2026-12-04), fixed that day.

| # | Issue | What changed |
|---|---|---|
| R126 | The fix for R68 removed every annotation from a cut-out page, so a form filled in on a computer lost its typed values, ticks, stamps and signatures. (`doc_engine/documents.py`) | Only links and article threads are left behind. Other annotations are copied without the fields that point at other pages. Unit test with a form field and a link. |
| R127 | The builder's Test run saved the draft without naming the save it followed, so the builder's next save was refused as changed elsewhere. (`frontend/src/Builder.tsx`) | Test run uses the builder's own save. Checked in a browser: a test run started from the builder runs. The refused-run case was not staged. |
| R128 | Save version or Publish dropped a waiting autosave; if their own save failed, the edit was not retried and the screen stayed on Saving. (`frontend/src/Builder.tsx`) | One shared "save now" that keeps the edit for another try when it fails. Not staged in a browser. |
| R129 | The medical summary's results step no longer dropped a report naming a clearly different person when that report had no date of birth. (`doc_engine/medical_summary_flow.py`) | The results step again removes a report whose name is clearly another person's; spelling variants stay. Not yet run on a real gateway. |
| R130 | Deleting every block of a flow was refused as an empty save and shown as changed elsewhere, after which nothing was saved. (`doc_engine/api.py`, `frontend/src/Builder.tsx`; reported twice) | A save from a screen that has loaded the flow may be empty, and only a refusal that says the draft changed elsewhere counts as a conflict. Checked with direct requests. |
| R131 | `samples --force` after a sample had been renamed published the new name, so callers using the old name got "not found". (`doc_engine/samples.py`) | A changed name counts as an unsaved edit: the sample is left alone and named. |
| R132 | Record Review's `--allowed-host` never matched when given with a port or a scheme. (`client/web/server.py`) | The value is reduced to the host name, as the request's Host header is. Checked on the function. |
| R133 | The client's `batch --out` stopped with an error on a very long file name. (`client/docengine_client.py`) | That file is reported and the batch goes on. |

Rows R134 to R138, R139 and R144 are findings of the [review of 2026-12-08](#review-of-2026-12-08); the first five were fixed that day, the rest on 2026-12-09.

| # | Issue | What changed |
|---|---|---|
| R134 | Sent view says "Not sent yet" for a call that is in flight. (`frontend/src/Run.tsx`) | The Sent view says a running call has been sent and that its size is checked once the reply is recorded; it no longer says "Not sent yet". Type-checked; not viewed on a live run. |
| R135 | Decide's urgent_pages / upside_down_pages are 'list' fields (array of strings) holding page numbers; a reply with integers fails strict schema validation. (`doc_engine/fax_urgency_flow.py`) | The Decide step is told to write page numbers as strings, and the field descriptions say so. Not run on a real gateway. |
| R136 | Signed PDFs: the cloned signature value reaches the catalog, so a 1-page window carries the whole file (R68 comes back). (`doc_engine/documents.py`) | Signature references and additional actions are left out when an annotation is copied. Unit test with a signed page; the old field list was confirmed to carry the other pages along. |
| R137 | Sent view answers 500 instead of its 409 message when the file cannot be cut into a window (pypdf errors are not caught). (`doc_engine/api.py`) | The route answers 409 with the reason when a file cannot be cut, instead of 500. |
| R138 | batch --out now exits 0 and says the results were written after a disk error lost them. (`client/docengine_client.py`) | `batch --out` says when results could not be saved, counts them, and exits with 1. |
| R139 | On sample flows, a change to the description alone is never saved as a version, and Discard leaves it in place. (`doc_engine/api.py:473`) | Sample versions are stored with their description, and versions that had none take their flow's description once, when the schema is applied. Checked: on a sample flow, a description edit shows as a change and Discard restores it. |
| R144 | The results step now drops a report on its printed name alone, even when the case facts count the page as this patient's. The drop goes beyond what R129 claims and nothing flags it. (`doc_engine/medical_summary_flow.py:186`) | A report with a clearly different name is dropped only when it prints no date of birth or a different one; the flags section reports the drop. Not yet run on a real gateway. |
| R140 | A call refused locally as oversized is labelled 'Matches what was sent' although nothing reached the gateway. (`doc_engine/sent.py:87`) | A request above the size the worker refuses is shown as "Not sent: larger than the gateway accepts", never as matching. |
| R141 | saveNow's retry timer is never cancelled, so after the builder closes it sends the draft a second time. (`frontend/src/Builder.tsx:928`) | The retry stops once the builder has closed; the save on leaving still goes out once. Type-checked; the failure was not staged. |
| R142 | The keepalive size check leaves out the description that putDraft now sends. (`frontend/src/Builder.tsx:899`) | The size check measures the request that is really sent, description included. |
| R143 | Import accepts a graph whose blocks have no position, and opening that flow blanks the whole app. (`doc_engine/api.py:67`) | A block without a place is put at the corner when the flow is opened. Checked in a browser with such a flow: the builder opened and saved. |
