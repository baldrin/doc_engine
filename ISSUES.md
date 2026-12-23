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

- **Keep a table's column names in view on the Results screen.** Asked for by the owner on 2026-12-23: in a long table output, the header row should stay visible while scrolling down to rows far down the list. Not built.
- **Page a long table on the Results screen, or draw only the rows in view.** Asked for by the owner on 2026-12-23, ahead of a run of 6,498 pages: one request returns every row of every output, with each call's reply beside the table, and the screen draws every row at once (`frontend/src/Results.tsx`). Expected to be slow at several thousand rows; not measured. Belongs with the fixed header above. Not built.
- **Show a run's cost by kind of token.** Asked for by the owner on 2026-12-23: the screens show token counts by kind (input, cache read, cache write, output) and one total cost for the run, but not what each kind cost. The stored cost of a call is one figure, so the split has to be worked out from the tokens and the prices, or stored per call. Not built.
- **Show small costs to more decimals.** Asked for by the owner on 2026-12-23: costs are shown to cents, so two runs of about $0.040 and $0.044 both read $0.04. A cost under a dollar should show three or four decimals. Not built.
- **`not_equals` keeps items whose field is missing.** Documented, but may surprise.
- **Scheduler lines in the Run feed** are made in the browser. They vanish on reload and in replay, and count waiting calls of all jobs.
- **Queue positions on Activity** are worked out in the browser from the latest 80 jobs, across models, so they are approximate.
- **`/api/estimate` and some comments still say "documents".** No effect on screen. Looked at again on 2026-12-23 and left: `documents` is the name of a field of the request, which the screens send, so changing it would change the request for no gain.
- **Output contract and "Cite pages in the text" are on both the Prompt and Output tabs of a step.** Left in place: only the Model row was asked to go (issue 46). The same reasoning may apply.
- **A job that fails while its calls are being admitted can meet a database deadlock**, which Postgres resolves by cancelling one side; the recording is then tried again. Admission now skips locked calls, which removes the case that was found. Listed so a reviewer looks for others. One other was found (R30, a cancel that holds the job's row) and fixed on 2026-12-23.

## Review of 2026-11-20

An independent review by reading the code: seven reviewers (Claude Opus 5.5), one area each, and a second
reviewer per area who tried to refute every finding. Nobody ran code. The branch reviewed was `fix-open-issues`.
The missing sign-in (issues 15 and 26) was excluded on purpose.

- **Confirmed** means the second reviewer traced the scenario in the code and it holds.
- **Plausible** means the reasoning holds but depends on something that reading cannot settle, such as timing or the behaviour of the real gateway.
- The severity is the second reviewer's. Findings reported twice are listed once.
- 43 of the 62 were fixed on 2026-11-20 and are listed under [Fixed](#fixed) with the same R numbers. The other 18 that were confirmed or plausible were fixed on 2026-12-23, or found already fixed, and are listed under [Fixes of 2026-12-23](#fixes-of-2026-12-23). None is open.
- The table counts all 62 as reported.

| Severity | Confirmed | Plausible |
|---|---:|---:|
| High | 1 | 0 |
| Medium | 18 | 5 |
| Low | 26 | 11 |

### High

None open.

### Medium

None open.

### Low

None open.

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
- 54 were fixed on 2026-12-02 and are listed under [Fixed](#fixed) with the same R numbers, each with how it was checked. R71, R99 and R124 were fixed on 2026-12-23 and R125 in part ([Fixes of 2026-12-23](#fixes-of-2026-12-23)). The clean stop (R84) and the lost-commit retries (R88, R91, R101) were fixed on 2026-12-23 too, once the owner had agreed to their designs. What follows is what remains open: the rest of R125, and R79, left for the owner's decision.
- The table counts all 63 as reported.

| Severity | Confirmed | Plausible |
|---|---:|---:|
| High | 0 | 0 |
| Medium | 21 | 2 |
| Low | 32 | 8 |

### Medium

- **R79** (plausible, reliability; medical-flow) `doc_engine/medical_summary_flow.py:373`  
  Case facts and Documentation flags get every extractor's output in one call: about 265K input tokens on a 150-page record.  
  *How it shows:* A 150-page record gives 50 windows (window 4, overlap 1) for each of the four extractors. facts (edges f1-f4, lines 363-364) and s_flags (edges g1-g5) each send all four as material or reference in one request. At the flow's own expected_output figures (1100+2200+900+1100 per window) that is about 50 x 5,300 = 265K tokens of records, plus the system prompt. Extractor max_tokens is 6,000, so the input can reach about 1.2M. s_clinical gets x_clinical plus x_results, about 165K. On a model with a 200K context window the call gets a 400 'permanent' and the job fails after its ~200 extractor calls were paid for. Nothing stops it: Sonnet's itpm is 1,000,000, so CallTooLarge never fires, and R22 notes there is no context check. On a long-context model the call is billed at the long-context rate, which config.example.yaml marks as not modelled ('short-context rate'). facts also has thinking 'low' with max_tokens 3,000 (line 337). A truncated schema reply is not retried, so a long identity_findings table on a big record ends the job at the same point.  
  *Second reviewer:* The finding's mechanism is real; the code confirms each step of it. - medical_summary_flow.py:357-364 maps the source to four extractors with window 4, overlap 1. flows.windows (flows.py:186) gives 50 windows for 150 items. - facts reduces x_patient (f1) and takes x_clinical, x_meds and x_results as references (f2-f4). s_flags does the same through g1-g5. s_clinical reduces x_clinical with facts and x_results as references (c1-c3). - In planner.plan_target a reduce is a single group of every item (planner.py:220-221). References are 'sent whole with every call' (planner.py:295-310): ref_tokens is the sum of output_tokens over all upstream tasks. - worker.py:383-392 fetches every referenced task's output (WHERE task_id = ANY(...)) into the request. So facts and s_flags each get every extractor output in one call. - At the flow's own expected_output figures (1100+2200+900+1100 = 5,300 per window) that is about 265K input on 150 pages, and about 200K at around 110 pages. The only planner guard is CallTooLarge against itpm (planner.py:332-338), which is 1,000,000 for sonnet (config.example.yaml:34), so it never fires here. - There is no page limit on uploads (grep of documents.py, api.py, public_api.py and config finds none). gateway.py has no context-window or beta handling. - If the request is over the model's context, the job fails at facts after the roughly 200 extractor calls have been paid for. What I could not establish by reading is the context window of 'system.ai.claude-sonnet-5-5' on the Databricks gateway. If it is 200K, the failure is real for records of roughly 110 pages or more. If it is 1M, the calls succeed (only cost and quality suffer). So this is PLAUSIBLE, not CONFIRMED. Two parts of the report are wrong or weak: - The 'short-context rate' comment in config.example.yaml is on haiku only (line 30), not on sonnet. - The facts max_tokens / truncation point is secondary and speculative. Relation to ISSUES.md: R22 (ISSUES.md:65-68) already records that there is no per-request context-token check, and the finding cites it. But R22 is about reference PDFs. It does not cover this flow's design, which funnels every extractor output into single calls. R22's suggested fix (a check at planning) would also not prevent the loss: facts is planned only after all extractors have finished and been paid for. So the flow-shape problem is not already listed, though the missing guard is. The sample record is 30 pages (sample_pa_record.py:600), about 10 windows and 53K tokens, so tests and demos never reach the limit.  
  *Suggested fix:* First, find out the context window of the gateway's sonnet model and add it to the per-model config as context_tokens. Then, in planner.plan_target, add a check next to the itpm check (planner.py:331-338): if biggest + max_tokens > context_tokens, raise CallTooLarge. Also run the same estimate at submission time: for each reduce or reference step, add up the upstream expected_output values multiplied by the number of windows. That way an oversized record is refused before any extractor runs. In the flow, stop sending whole extractor outputs to facts and s_flags. Either add narrow per-window projections (identities, dates, allergies, other_facts, form_gaps), or put a condensing reduce in front of those steps, so facts and s_flags read a bounded input.

### Low

- **R125** (plausible, resource; cross-dos) `doc_engine/documents.py:236`  
  *Partly fixed on 2026-12-23:* reading a PDF and decoding an image now run on another thread, at most three at a time, so an upload no longer stops the process that sends and records the model calls. What is left: the memory a burst of large uploads takes is still not limited, and the two caches still hold a file twice.  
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
- **3 wait for the owner**, each with the reason (R148, R159, R184). The fourth, R180, was fixed on 2026-12-23.
- **2 are open**, each with the reason it was left (R264, R266). The other 10 were fixed on 2026-12-23 and are listed under [Fixes of 2026-12-23](#fixes-of-2026-12-23).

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
2. In fake-gateway.md:130, change the `postgres.schema` row to that value.
3. Correct the claim at fake-gateway.md:138-139: separate tokens alone do not keep the two setups apart; the separate schema does.
- **R184** (confirmed, medium) `frontend/src/Run.tsx:505`  
  The per-minute quota gauges put the 'ceiling the scheduler stays under' at 95% of OTPM/ITPM, but the ledger drains at the full limit, so under sustained load the bar sits at or above 100%, past the mark  
  *Why it waits:* How the quota gauges are explained is part of what the owner presents; the wording and the mark are theirs to decide.  
  *Suggested fix:* Drop the `mark` prop from the two per-minute Gauges in ModelGauges (Run.tsx:505, 507) and from the finished/replay per-minute gauge (around Run.tsx:741). Otherwise draw it at 100% and call it the endpoint's limit. Reword Activity.tsx:115 and Run.tsx:736, and update run-screen.md:243-245, activity-screen.md:57-58 and monitoring.md:49. They should say the per-minute figure is expected to reach the limit under sustained load and can briefly go past it during the opening burst. The margin applies to the burst budget (out_capacity), which the Burst budget gauge already shows. If the intent is really to stay at 95% of the rate, drain at otpm*(1-margin) and itpm*(1-margin) in de_admit, de_release a

### Open

- **R264** (confirmed, low) `doc_engine/flows.py:237`  
  Table cells are typed string-or-number, so an all-digit reference or ID that the model writes as a JSON number is shown with different digits in Results and Record Review  
  *Suggested fix:* In doc_engine/flows.py:237, change the column schema to `{"type": ["string", "null"]}` so table cells always arrive as strings, as printed. Nothing downstream depends on table cells being numbers: rule_matches and the renderers convert values with str()/String() anyway.  
  *Why it is open:* The fix changes the schema text sent with every table step, so the Sent view of every earlier run would report a difference. Left until that is acceptable.
- **R266** (confirmed, low) `frontend/src/Run.tsx:113`  
  Rejections are counted three different ways: the Run screen misses the final rejection and late 429s, and Checks leaves out warm-up rejections  
  *Suggested fix:* In worker.py's else branch, when res.outcome == '429', add `"rejected": True` to the task_failed data. In Run.tsx, count task_failed events with d.rejected (or d.outcome === "429") toward out.rejections, and on job_done set out.rejections = d.rejections ?? out.rejections, so the tile and card end on the calls-table count. In checks.py, either sum 429 rows from the `calls` query per node (that query is also kind='call'; widen it or add the warm-up  
  *Why it is open:* Three counts of rejections differ at the edges; needs one definition, agreed, then applied in the worker, the Run screen and the checks.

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
- The page-selection check in `frontend/src/Pages.tsx` is held against the Python parser by a unit test since 2026-12-23 (it needs node and is skipped without it).

## Review of 2026-12-21

The whole project on the `switch` branch was reviewed by 12 reviewers, one area each (folders, what a flow
returns, the MCP server and the clients, the document rule, security, the scheduler and worker, rules and
Switches, the public endpoint and commands, the screens, the documents, the tests, and the automatic checks).
Three further agents then checked every finding. 15 agents in all. The owner asked for Opus 5.5 agents; the
agents ran on `claude-opus-5-6`, because the model was named as "opus" and not by its exact id. The owner
accepted that on 2026-12-22.

126 findings were raised, numbered V1 to V126: 115 confirmed, 2 plausible, 1 refuted, and 8 that list automatic
checks the repository does not have. Two were rated high and both are fixed. Severities below are the checkers'.

- **39 were fixed on 2026-12-21** and 44 more on 2026-12-22, both listed below. The first day was checked with 183 unit tests (1 more skipped, it needs the `mcp`
  package) and 205 end-to-end checks, all passing, on the fake gateway only. None of the screen fixes was looked
  at in a browser.
- **27 more were fixed or closed on 2026-12-23**, listed under [Fixes of 2026-12-23](#fixes-of-2026-12-23).
- **The rest are open**, each because it is not a small change or because it changes behaviour the owner should
  decide.

Two fixes of the first day change behaviour. The owner chose on 2026-12-22 to keep both:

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

### Fixed on 2026-12-22

The owner asked for the open mediums, the small fixes and four missing tests. Checked with 197 unit tests (1 more
skipped, it needs the `mcp` package; with it, the 8 MCP tests pass), and 210 end-to-end checks, all passing, on the
fake gateway only. None of the screen fixes was looked at in a browser.

Changes a user or caller can notice:

- **V17.** The MCP server's `save_to` now writes each job's files in a folder named after the job, inside the
  folder given.
- **V1, V2.** Changes to folders take a lock they all share, so one of two crossed moves is refused.
- **V35.** Checks no longer lists a range of more than 200 pages page by page. It was already counted as one
  broad reference.
- **V6.** An empty table field no longer adds a column named after the field.
- **V7.** A flow's description gives defaults in their own type (0.5, not "0.5").
- **V8.** Outputs drawn at the same height now come left to right, in the description and in the results alike.
  Before, the two could differ.
- Lakebase runs Postgres 18.7 (the owner checked on 2026-12-22). Deleting a folder that has just received content
  now also catches the error Postgres 18 raises there, and answers the proper refusal.

| | Severity | Finding |
|---|---|---|
| V41 | medium | Haiku calls above 100,000 prompt tokens are costed at the short-prompt price, about a fifth of the real figure (`doc_engine/gateway.py:269`). The owner asked for it on 2026-12-22. A model can now have `pricing.long_prompt`; Haiku has it, at Anthropic's list prices. Calls stored before the change keep their stored cost. Not compared with the gateway's bill. |
| V35 | medium | Opening Checks expands every cited page range into a list of up to 100,001 numbers, so a short model output can use gigabytes and freeze the engine (`doc_engine/checks.py:74`). |
| V1 | medium | Two folder moves at the same moment can put folders in a cycle, which hides them and their flows and cannot be undone from the app (`doc_engine/api.py:492`). |
| V2 | low | Requests at the same moment get past the unique-name, 500-folder and 8-deep rules; a double click on Create is enough to send two (`doc_engine/api.py:478`). Fixed by the same lock as V1. |
| V3 | low | A folder deleted between the check and the write surfaces as a 500 (`doc_engine/api.py:518`). |
| V17 | medium | save_to writes straight into the named folder, so a second job's results mix with and overwrite the first job's (`client/docengine_mcp.py:218`). |
| V18 | low | Saving results follows a link already in the folder and overwrites a file outside DOC_ENGINE_MCP_ROOT (`client/docengine_client.py:248`). |
| V29 | medium | save_to follows links on the files it writes, so results can be written outside DOC_ENGINE_MCP_ROOT (`client/docengine_mcp.py:218`). |
| V30 | medium | save_to silently overwrites existing files in the folder, including another job's results (`client/docengine_mcp.py:218`). |
| V16 | medium | job_status can block far past wait_seconds and the 50-second limit, because each status request has a 600-second timeout (`client/docengine_mcp.py:170`). |
| V6 | medium | An empty table field adds an undocumented extra column named after the field, so real columns differ from the described ones (`doc_engine/api.py:105`). |
| V54 | medium | load: a --document source name that differs only in case or punctuation passes the check, then is ignored, so the source runs on the bare id's file (`doc_engine/cli.py:228`). |
| V49 | medium | Checks judges page fields in structured replies only against the step's own source, ignoring references and the input name (`doc_engine/checks.py:448`). A unit test covers reading the file name from a page field. No test runs Checks on a job whose page field points at a reference file. |
| V4 | low | The lists are read once and not again when a folder is opened, so a folder deleted in another tab still looks usable (`frontend/src/Flows.tsx:63`). |
| V5 | low | Import stays enabled in a folder that no longer exists (`frontend/src/Flows.tsx:130`). |
| V7 | low | Defaults in the description and the example reply have the wrong type, or are null for required values (`doc_engine/public_api.py:107`). |
| V8 | low | Outputs drawn at the same height can come back in a different order from the flow description (`doc_engine/api.py:938`). |
| V10 | low | In a flow with several files, the example names the first file input on every output, even when the output's pages come from another (`doc_engine/public_api.py:94`). |
| V11 | low | An output title with a leading or trailing space has one name in the description and another in the results (`doc_engine/planner.py:224`). |
| V12 | low | A schema field name with surrounding spaces gives wrong columns in the description and in the table (`doc_engine/flows.py:578`). |
| V15 | low | The sample command shown for the API panel is not the one the panel gives, and uses a form that breaks on semicolons (`docs/guide/publishing.md:156`). |
| V19 | low | Failures other than Refused reach the agent as a bare "Error executing tool ..." with no reason (`client/docengine_mcp.py:75`). |
| V22 | low | The agent is not told that a caller-chosen file input has a default page range, so it can take a partial run for a whole one (`client/docengine_mcp.py:96`). |
| V27 | low | The builder guide's map of the step tabs omits the new switch (`docs/guide/builder.md:338`). |
| V42 | low | With first_wave_size set, a shared warm-up can hold interactive calls behind a bulk job's call (`doc_engine/planner.py:661`). |
| V44 | low | Recovery by a restarted single process takes 45 to 50 seconds, not about 30 (`docs/how-it-works/failures-and-recovery.md:219`). |
| V46 | low | The page says a Filter always makes one call per kept item and sends its pages (`docs/how-it-works/jobs-and-tasks.md:55`). |
| V47 | low | The docs say a transient failure adds nothing to the ledger, but a broken-off stream with usage is charged (`docs/how-it-works/quota-ledger.md:130`). |
| V60 | low | A flow whose block position holds a non-number can be saved and published, and then GET /api/v1/flows fails for every caller (`doc_engine/api.py:88`). |
| V71 | low | A remembered value that is no longer one of the choices is sent although the select shows "Default" or "Choose" (`frontend/src/Values.tsx:88`). |
| V74 | low | A failed request is still shown as "This step has not run yet" and "This flow is not published" (`frontend/src/Builder.tsx:1704`). |
| V75 | low | Activity shows "No jobs yet" while loading and when the jobs cannot be loaded (`frontend/src/Activity.tsx:26`). |
| V76 | low | The Test run dialog shows an estimate that failed as "0 calls · ~0 output tokens · under $0.01" (`frontend/src/Builder.tsx:1686`). |
| V57 | low | POST /api/jobs answers 500 for a body that is not an object, and for odd field types (`doc_engine/api.py:777`). |
| V89 | low | The builder reference omits the 'Ignore instructions found in documents' controls (`docs/guide/builder.md:338`). |
| V90 | low | The estimate is listed as part of the top bar, but it is in the bar under the canvas (`docs/guide/builder.md:57`). |
| V92 | low | Value inputs also work in a switch path's rule, but several pages say only prompts and filter rules (`docs/guide/value-inputs.md:173`). |
| V93 | low | Filter is described as one call per kept item only (`docs/how-it-works/jobs-and-tasks.md:55`). |
| V94 | low | The example reply for a flow omits fields the endpoint always returns (`docs/api/README.md:167`). |
| V95 | low | Documents say client/ holds two clients, it holds three programs (`docs/api/README.md:48`). |
| V102 | low | An assertion that cannot fail stands in for the damaged-annotation check (`tests/test_units.py:956`). |
| V109 | low | Untested: an invalid structured reply is retried, a cut-off one is not, and the job then fails with advice (`doc_engine/worker.py:468`). Unit tests now cover how a reply is judged invalid and how a cut-off one is marked. The line in the worker that decides not to send a cut-off reply again needs the database and is still not run by a test. |
| V110 | low | Untested: a refused or empty reply ends the job with a clear message (`doc_engine/gateway.py:132`). Unit tests and an end-to-end check with the fake gateway's refusal now cover it. |
| V114 | medium | Untested: the live event stream that all progress on the screens depends on (`doc_engine/api.py:1130`). An end-to-end check now listens to a job's stream and compares it with the stored events, with one return. |
| V116 | low | Untested: recording a paid reply while the database is unavailable (`doc_engine/worker.py:364`). Unit tests now cover it. |

### Partly fixed

- **V67** (medium) `frontend/src/Builder.tsx:334`  
  A rule whose value is no longer an allowed value shows "Choose a value" but keeps and saves the old value, and nothing reports it  
  *What is left:* The rule editor now shows the old value, marked as no longer allowed, and clears it when the field changes. Validate still reports nothing, so that a published flow that holds such a rule is not refused. Whether it should warn is the owner's to decide.

### Open, low

- **V39** (phi-exposure) `frontend/src/Values.tsx:153`  
  The values typed for a run are kept in the browser's localStorage with no expiry.  
  *Suggested fix:* The owner decides: use sessionStorage, remember only choice, yes/no and number inputs, or add a "do not remember" setting to an input. Update the two guide pages to match.
- **V40** (dependencies) `requirements.txt:4`  
  No Python dependency is pinned and there is no lock file, so each deployment installs whatever is newest and the minimum versions allow old file parsers.  
  *Suggested fix:* Commit a lock file with exact versions (ideally with hashes) and install from it when hosted. Raise the pypdf and pillow minimums to the versions tested (7.1.0 and 13.0.0), and list httpx2.

- **V52** (correctness) `doc_engine/flows.py:634`  
  "equals", "in" and "not equals" treat different identifiers as the same when both look like numbers.  
  *Suggested fix:* Compare as numbers only when the field's value is a JSON number, or when the schema field type is number, and compare text with text otherwise. At the least, use Decimal so that long digit strings do not collide. How "3" and "3.0" written as text should compare is a choice.
- **V55** (correctness) `doc_engine/public_api.py:351`  
  A value input named "label" (or "priority", "values") sent as a form field is taken as the job option, and the flow silently runs with the default.  
  *Suggested fix:* Choose one: refuse or warn about these reserved names for value inputs in validation, or let the declared input take the field as `pages` does. At the least, document that such inputs must be sent through `values`.

### Plausible, not settled

- **V38** (low) `doc_engine/public_api.py:170`  
  status_url, results_url and submit_url take their scheme from the connection to the app, so behind a TLS proxy they can say http://  
  *What the checker found:* base_url() returns request.base_url, uvicorn.run passes no forwarded_allow_ips, and nothing in the repository sets FORWARDED_ALLOW_IPS, so X-Forwarded-Proto is trusted only from 127.0.0.1. Whether the hosted proxy connects from another address cannot be settled from the code. Checking submit_url on the hosted app would settle it.

### Refuted

- **V103** `tests/test_switch.py:493`  
  The JSON round-trip test does not use the application's database code and skips silently  
  *Why:* The facts about the connection are right, but the gap is already covered. The skip is explicit, with a reason, and its comment says the end-to-end check covers the case. tests/e2e.py (about lines 1177-1200) runs the same valves case through the real application and database. The test just before it asserts that the db module has no JSON loader hook. A converting loader would therefore be caught.

### Tests that are weak or missing

None open. All thirteen were dealt with on 2026-12-23; see [Fixes of 2026-12-23](#fixes-of-2026-12-23).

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

## Fixes of 2026-12-23

On 2026-12-23 the owner asked for a short list of everything open. It came to 107 items across the sections
above. The owner approved work on 68 of them. This section says what was done to each, how it was checked, and
what is left. The findings keep their numbers. Their full write-ups are in the history of this file.

- **Checked with** 225 unit tests (1 more is skipped without the `mcp` package, and one needs node), the 9 tests
  of the MCP server, 233 end-to-end checks, all passing, the screens' type check and build, and a compile of
  the Python code under Python 3.11, which the hosted platform runs. Everything ran against the fake gateway only.
- **Looked at in Chrome**, against the fake gateway: the focus of a window (V78), the flow's name field (V77),
  the API window (V79, on this machine, where no token line is shown), the Filter's mark in the builder with and
  without a measured share (R254), the call count and the replay of a finished run of 94 calls (R251, R54). The other screen fixes were not looked at in a browser.
- **Not run on the real gateway.** The fixes that change admission or release are marked below. They should not
  be relied on until a run on the real gateway has gone through them.

### Built once the owner agreed to the design

Two designs were held back at first, because this file said each needed one and the owner asks to see a design
before it is built. The owner agreed to both on 2026-12-23, and they were built the same day.

- **R84** A clean stop threw away replies that had already arrived, and those calls were made and paid for
  again. A call now notes when its reply has been handed to a record lane (`handed` in `Worker._run`). On a
  stop, only a call with no reply yet goes back to the queue. A reply on a lane is recorded during the ten
  seconds the stop already waited. What a lane has not reached by then stays marked as being sent under this
  worker, and the stop's own last step (`de_reap`) returns it to the queue, as before.
  *Checked by* two unit tests that run the real lane: a stop with a reply waiting returns nothing to the queue
  and the reply is recorded, and a stop with no reply yet still returns the call. The first fails on the old code.
  *Not checked* by a stop of the running application with replies waiting, which needs a slow database to arrange.
- **R88, R91, R101** A transaction that the database had committed was run again when the connection was lost
  before the application heard so. Running it again is still what happens, and is now safe in the two places
  where it did harm.
  - *Recording a reply (R88).* `calls` has a new column, `reservation_id`, with a unique index over the rows
    that have one. The row is inserted with `ON CONFLICT DO NOTHING`. When no row was added and the task has
    moved on from this admission, the reply is already stored and the second run stops there: no second row, no
    late-reply event. Should a row be there while the task still waits for this reply, the reply is recorded and
    a warning is logged, so a task is never left waiting.
  - *Storing a job (R91, R101).* The job is inserted with `ON CONFLICT (job_id) DO NOTHING`. A second run that
    finds its own job stored returns its id, so the request is answered as it should be and the files it brought
    are kept. On a first run, a job id that is already there is refused, as it always was.
  - The column and the index are added by the schema script. Rows from before have no reservation and are not
    in the index, so nothing existing has to change.
  *Checked by* two end-to-end checks against the real database: the answer to a commit is thrown away once, for
  a job and for a reply. One job, one `job_submitted` event, one call row, no late reply, the job done. With the
  change switched off the first fails on a duplicate key. Two unit tests cover the reply's two cases.
  *What is left.* `Db.tx` was not changed to stop at the commit, as R91 first suggested: for these two a second
  run is what settles whether the first went through. The other transactions were read for the same fault. Saving
  or publishing a version, removing a file, cancelling a job, updating a sample and returning a call to the queue
  all come out the same when run twice. One does not: a folder created at such a moment is created, and the
  request is answered that the name is taken. Single statements that are sent again were not gone through one
  by one. And a job whose commit went through, where every later try then finds no database, is still answered
  with an error. Its files are kept, because a file a job uses is never removed.

### Found already fixed

- **R31** Admission retried after a lost connection. `_dispatch` has called `de_admit` directly, without the
  retry, since the fixes of 2026-12-02. Nothing was changed.
- **V106** The README's test section already says that one test needs the `mcp` package and is skipped without
  it. No development requirements file was added: that belongs to the discussion of automatic checks.

### Partly fixed, or looked at and left

- **R125** Parsing an upload no longer stops the process, and at most three are parsed at once. The memory a
  burst of large uploads takes is still not limited. The finding stays open above, with what is left.
- **R28** The schema script takes a lock of its own, so two starts cannot collide, and gives way after ten
  seconds on a lock or a deadlock and is run again, up to six times. So a start no longer fails on either.
  What is left: the script still takes an exclusive lock on each table at every start, for a moment, which
  holds up a worker that is running beside it. Running the script only when the schema has changed would end
  that. *Checked by* the end-to-end run only: every start in it goes through the new path. No test makes two
  starts collide.
- **The "documents" wording** (Priority 3) was left as it is. It is the name of a field of the request.

### Scheduler, worker and database

Five of these change admission or release: R25, R30, R189, R244 and V43. R57, further down, changes the input
estimate that admission uses.

- **R25** A call that got no answer at all (a timeout, a connection that broke) keeps its expected output and
  input in the ledger, as a call whose worker was lost does. An answered error still adds nothing, and neither
  does a request that never left: no connection could be made, or there was no token. *Checked by* unit tests
  of each case.
- **R30** Admission no longer waits for the row of a job that has not started and is locked (a cancel in
  progress). It passes the call over and answers at once. *Checked by* an end-to-end check that holds the row
  locked and calls `de_admit`.
- **R124** Planning a step makes sure its model has a quota row, without changing one that is there. The row is
  looked for with a plain read, and the insert is tried only when it is missing, so planning does not wait
  behind admission. *Checked by* an end-to-end check that removes the row and runs a job on the model.
- **R189** While a model is paused, the dispatcher is told to look again within a second. *Checked by* an
  end-to-end check.
- **R234** The times of a call are stored on the database's clock, as an age measured on the worker's own.
  *Checked by* a unit test of the statement and the ages.
- **R244** A call left ready after its job ended is cancelled by admission and never sent. *Checked by* an
  end-to-end check.
- **V43** The first-wave release locks the calls it is about to release. *Not checked by a test of its own:* the
  first wave is off by default (`worker.first_wave_size: 0`), and no test turns it on with a cancel at the same
  moment.

### Medium findings

- **R21** A reply with no answer because thinking used every output token fails the job with advice to raise
  Max output tokens, and Validate warns (never refuses) about thinking with less than 2,000 output tokens.
  *Checked by* unit tests and an end-to-end check with the new `FAKE_THINK_ALL` marker.
- **R22** A call with more PDF pages, or more tokens, than one request may hold is refused when it is planned.
  Both limits are new optional settings (`models.<name>.max_pages_per_request`, `context_tokens`). **Neither is
  set in any settings file, so nothing is refused until the owner sets them.** *Checked by* unit tests. The fake
  gateway has a matching `--max-pdf-pages` option, which no test uses.
- **R71** A page of a file is shown only if the file is still stored, asked on every view. *Checked by* an
  end-to-end check that removes the row as another instance would.
- **R177** A page written without square brackets is counted and judged as a reference: in round brackets, in
  running text, or as bare numbers in the last cell of a table whose last column is headed as pages. A bare
  number under any other heading is not taken for a page. The count of references in Checks rises for outputs
  written that way. The owner had not settled whether such pages count; the count of lines without a reference
  already treated them as references, and this makes the other counts agree with it. *Checked by* a unit test.
  No test runs Checks on a whole job with such a line.
- **R180** `config.fake.yaml` keeps its tables in a schema of its own, `docengine_fake`. **On a machine that
  used the fake setup before, the earlier flows, files and runs are still in the default schema** and are seen
  again with `DOC_ENGINE_PG_SCHEMA=public`.

### Server and public endpoint

- **R35** A deleted sample that comes back with the `samples` command is installed unpublished when another
  published flow has taken its name. *Checked by* an end-to-end check.
- **R41** A refused request removes a file it brought only if no job uses it, with the file's row locked first.
  *Not checked by a test of its own:* no test makes the two requests arrive together.
- **R48** The estimate counts the pages of every item a step reads. *Checked by* unit tests.
- **R49** A step cut out of a flow with several files is still tested as part of such a flow. *Checked by* a
  unit test.
- **R57** A static prompt a little too short to be cached for sure is counted as input when a call is planned.
  It is still marked for caching. The fake gateway caches from 4,096 tokens for Haiku and Opus, as the settings
  say. *Checked by* a unit test.
- **R99** A request to the screens' routes that a browser says came from another site is refused with 403.
  `/api/v1` is left alone. **To be checked once on the hosted application**, where a proxy stands in front.
  *Checked by* a unit test and an end-to-end check.
- **V9** The example reply lists each switch of the flow. *Checked by* a unit test against the real shape.
- **V37, V59** A NUL character in a request body is refused with 400 and a reason. *Checked by* an end-to-end
  check, with a label. A value with a NUL goes the same way and has no check of its own.
- **V58** Validate and Estimate refuse JSON of the wrong shape with a reason. A flow that is too large is
  still a problem in Validate's list, as before. *Checked by* a unit test.
- **V61** Publishing an unchanged draft takes the publish lock and looks at the names again. *Checked by* an
  end-to-end check with two publishes at once, which would often pass without the fix too.
- **V63** GET on a flow's job-start address answers 405. *Checked by* an end-to-end check.

### Screens

- **R32, R38, R52, R53** The live event stream, as one change. Each event carries its id, and a browser that
  reconnects says where it had got to. A stream starts 300 ids before the place asked for and reads the history
  in pages until there is no more. The hub asks again, for two minutes, for every id it passed over. The Run
  screen takes each event once by its id. *Checked by* the end-to-end checks of the stream. **No test makes an
  event commit late**, so the hub's asking again (R32) is checked by reading only.
- **R54** A replay carries on from where the last tick stopped, and only the last minute of rates is kept.
- **R55** A late answer to Validate or Estimate is not shown over a newer one.
- **R56** A reply that says it succeeded and is not JSON is treated as a failure.
- **R218** Save version goes through the same one-at-a-time chain as the autosave.
- **R251** Calls that warm the prompt cache are not counted on the Run screen, as on Activity and in the public
  endpoint. The owner had not said which way; this is the way two of the three already counted.
- **R254** Each Filter is marked approximate for itself.
- **R269** A failed read of the final cost is tried again, and the cost says "so far" until one succeeds.
- **V77** An emptied flow name is put back to the saved one when the field is left.
- **V78** A window takes the keyboard focus, keeps Tab inside it and gives the focus back.
- **V79** On a hosted address the API window's commands carry a token header, with a line on where it comes from.
- **Priority 3:** the API window says its file names are examples, and the lane tile counts only the models the
  run uses.

R55, R56, R218 and R269 were not looked at in a browser and have no test: the repository has no tests of the
screens.

### Clients and documents

- **V23** `describe_flow` cuts the example to the keys `job_results` gives back.
- **V31** A table in `job_results` is held to `max_chars`: cells are cut at 1,000 characters and rows stop once
  the cells add up to the limit. *Checked by* the MCP tests.
- **V80** The limits page has rows for path names, fields and columns, text boxes, folders and the two new
  request limits.
- **V81** `403 forbidden` is in the reference, with the NUL refusal and the 405 on a job-start address.

### Tests

- **R236** The check on Checks compares the call count with the job's own and no longer compares a sum with
  itself. **R237** A clean stop is judged by its exit, its log, the worker list and the calls left as sent.
- **V98, V99, V100** The fake gateway has markers for a reply that is not JSON, and refuses a request with no
  token, an unknown model, no `max_tokens` or a document that is not a PDF.
- **V104** The test is named for what it checks. **V105** Every MCP tool is held against an unreachable engine
  and one that refuses. **V108** The cancel check and the two-worker check wait for a state, not for a fixed
  time. The unit tests' time limits were left: they are wide.
- **V111, V112, V113, V115, V117, V118** Each untested behaviour now has a check: the cost of a call and of a
  job, saving a flow, removing a file, the request guard, a cancel through the public endpoint, and discarding
  a draft.
- The screen's check of a page selection is held against the server's (see the review of 2026-12-16).

### What someone can notice

- The fake setup starts with an empty set of flows, files and runs (R180).
- The Run screen's **Calls done** is lower by the number of warm-up calls (R251).
- Checks counts more references where pages are written without square brackets (R177).
- Estimates are higher for a step that reads another step's results with their pages, and lower for a Reduce
  behind a Filter (R48).
- A table in `job_results` of the MCP server can be shorter than before (V31).
- The fake gateway answers 401 without a token and 404 for a model it does not know (V99).
- A browser request to the screens' routes from another site is refused (R99).
- Two new optional settings per model, not set anywhere (R22).
- A redeploy no longer makes again the calls whose replies had arrived (R84).
- The `calls` table has a new column, `reservation_id`, empty for earlier rows (R88).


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
whole engine. Two versions of about ten pages were written on 2026-12-22, for the owner to read first and then
for the principal engineers at the demo of 2027-01-04. The owner found them good on 2026-12-23 and asked that
they stay out of the repository: they will change as the engine does.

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
