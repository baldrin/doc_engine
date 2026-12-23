"""Unit tests for the fixes of 2026-12-23: open findings of the earlier reviews (R21, R22, R25, R48, R49, R57, R177,
R234, R254) and of the review of 2026-12-21 (V9, V58, V111, V115 and the cross-site refusal, R99).

They need neither a database nor a gateway.  Run:  python -m pytest -q
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))      # the helpers of two earlier test files are used again

import test_pages  # noqa: E402
from test_review7 import TASK, _bare_worker, _schema_job  # noqa: E402
from doc_engine import checks, flows, planner, prompts, public_api  # noqa: E402
from doc_engine import worker as worker_module
from doc_engine.config import ROOT, load_config
from doc_engine.gateway import CallResult, call_cost

CFG = load_config(ROOT / "config.example.yaml")
PER_PAGE = float(CFG.models["haiku"].get("input_tokens_per_page", 1728))


def _cfg_with(tmp_path, **haiku):
    """The example settings with some keys of the haiku model set."""
    raw = yaml.safe_load((ROOT / "config.example.yaml").read_text())
    raw["models"]["haiku"].update(haiku)
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(raw))
    return load_config(p)


# ------------------------------------------------------------ R177: pages written without square brackets

def test_r177_pages_in_round_brackets_and_in_a_pages_column_are_found_as_references():
    text = ("The patient fell at home (p. 22) and was seen the next day, see page 17 for the note.\n"
            "| Finding | Pages |\n|---|---|\n"
            "| Fracture of the left wrist, set under sedation | 12, 14-15 |\n"
            "A square-bracket reference is counted once only [p. 3].\n"
            "A line with no page in it at all, which says something or other.\n")
    found = checks.loose_citations(text)
    assert [r["pages"] for c in found for r in c["refs"]] == [[22], [17], [12, 14, 15]]
    assert all(r["name"] == "" for c in found for r in c["refs"])
    assert [c["text"] for c in found] == ["p. 22", "page 17", "12, 14-15"]
    assert text[found[0]["at"]:].startswith("p. 22") and text[found[2]["at"]:].startswith("12, 14-15")
    # What citations() finds is not found a second time, and a table's rule and header rows hold no reference.
    assert [r["pages"] for c in checks.citations(text) for r in c["refs"]] == [[3]]
    assert checks.loose_citations("| Finding | Pages |\n|---|---|") == []
    # A bare number is a page only under a column headed as pages. The last column of other tables is a
    # quantity, a year or a value, and is not judged as a page of the file.
    labs = "| Test | Value |\n|---|---|\n| Sodium, serum, drawn fasting in the morning | 140 |\n| Year of the first visit | 2019 |\n"
    assert checks.loose_citations(labs) == []
    for head in ("Page", "**Pages**", "pp.", "Source pages", "Page(s)"):
        assert [r["pages"] for c in checks.loose_citations(f"| Finding | {head} |\n|---|---|\n| A fracture | 12 |") for r in c["refs"]] == [[12]], head
    # a second table further down starts again from its own header
    both = "| Finding | Pages |\n|---|---|\n| A fracture | 12 |\n\nSome words between the two.\n\n" + labs
    assert [r["pages"] for c in checks.loose_citations(both) for r in c["refs"]] == [[12]]
    # The lines these make "referenced" are the ones the count of unreferenced lines has always let through.
    assert checks.uncited_lines(text) == ["A line with no page in it at all, which says something or other."]


# ------------------------------------------------------------ R48, R254: the estimate

def _chain(second: dict, third: dict | None = None) -> dict:
    def step(nid: str, fields: list | None = None) -> dict:
        return {"id": nid, "type": "step", "data": {
            "title": nid, "model": "haiku", "max_tokens": 300, "expected_output": 100, "system": "Read.", "instructions": "Say.",
            "output": {"type": "schema", "fields": fields} if fields else {"type": "text", "fields": []}}}
    nodes = [{"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": {"title": "Record"}},
             step("a", [{"name": "kind", "type": "enum", "values": ["x", "y"]}]), step("b")]
    edges = [{"id": "e1", "source": "src", "target": "a", "data": {"instruction": "map", "window": 4, "overlap": 0}},
             {"id": "e2", "source": "a", "target": "b", "data": second}]
    last = "b"
    if third:
        nodes.append(step("c"))
        edges.append({"id": "e3", "source": "b", "target": "c", "data": third})
        last = "c"
    nodes.append({"id": "out", "type": "output", "data": {"title": "Notes"}})
    edges.append({"id": "e9", "source": last, "target": "out", "data": {}})
    return {"nodes": nodes, "edges": edges}


def _pages_of(est: dict, nid: str, graph: dict) -> float:
    """The pages one call of a step is estimated to carry, from its input per call."""
    static = flows.text_tokens(prompts.system_text(flows.step_data(flows.nodes_by_id(graph)[nid]), False)) + 150
    return (est["per_node"][nid]["input_per_call"] - static) / PER_PAGE


def test_r48_a_window_over_a_steps_results_counts_the_pages_of_each_result():
    # a reads 4 pages per call. b reads a's results one at a time and is sent their pages too: 4 pages a call, not 1.
    g = _chain({"instruction": "map", "window": 1, "consume": "pages"})
    est = flows.estimate(g, 40, CFG)
    assert est["per_node"]["a"]["calls"] == 10 and est["per_node"]["b"]["calls"] == 10
    assert _pages_of(est, "a", g) == pytest.approx(4) and _pages_of(est, "b", g) == pytest.approx(4)
    # two of a's results per call: 8 pages
    g2 = _chain({"instruction": "map", "window": 2, "consume": "pages"})
    assert _pages_of(flows.estimate(g2, 40, CFG), "b", g2) == pytest.approx(8)


def test_r48_a_reduce_behind_a_filter_counts_only_the_pages_that_were_kept():
    # The filter keeps a quarter of a's ten results (assumed), each of 4 pages. The reduce after it is sent the
    # pages of what was kept, not the whole file.
    g = _chain({"instruction": "filter", "rule": {"field": "kind", "op": "equals", "value": "x"}},
               {"instruction": "reduce", "consume": "pages"})
    est = flows.estimate(g, 40, CFG)
    kept = est["per_node"]["b"]["items_kept"]
    assert kept == 2 and _pages_of(est, "c", g) == pytest.approx(kept * 4)
    # and never more than the file has
    whole = _chain({"instruction": "reduce", "consume": "pages"})
    assert _pages_of(flows.estimate(whole, 40, CFG), "b", whole) == pytest.approx(40)


def test_r254_each_filter_says_for_itself_whether_its_kept_share_is_assumed():
    g = _chain({"instruction": "filter", "rule": {"field": "kind", "op": "equals", "value": "x"}})
    assumed = flows.estimate(g, 40, CFG)
    assert assumed["per_node"]["b"]["ratio_assumed"] is True and assumed["per_node"]["a"]["ratio_assumed"] is False
    measured = flows.estimate(g, 40, CFG, keep_ratios={"b": 0.5})
    assert measured["per_node"]["b"]["ratio_assumed"] is False and measured["per_node"]["b"]["items_kept"] == 5


# ------------------------------------------------------------ R49: one step of a flow with several files

def test_r49_a_step_cut_out_of_a_flow_with_several_files_still_counts_as_one():
    g = test_pages._two_sources()
    assert flows.multi_source(g)
    target = next(n["id"] for n in g["nodes"] if n["type"] == "step")
    cut = flows.prune_to(g, target)
    kept_sources = len(flows.sources(cut))
    assert flows.multi_source(cut), "the part kept for the test writes its prompts as the whole flow does"
    # It survives what a job does to a graph before it is stored.
    assert flows.multi_source(flows.apply_values(flows.upgrade(cut), {}))
    one = flows.prune_to(test_pages._flow(), "read")
    assert not flows.multi_source(one) and kept_sources >= 1


# ------------------------------------------------------------ R22, R57: what one request may hold

def test_r22_a_call_with_more_pdf_pages_than_one_request_may_hold_is_refused_when_planned(tmp_path, monkeypatch):
    monkeypatch.setattr(test_pages, "CFG", _cfg_with(tmp_path, max_pages_per_request=5))
    run = test_pages._Db().submit(test_pages._flow(window=5), test_pages._doc(12))      # five pages a call: allowed
    assert max(len(t["pages"]) for t in run.tasks) == 5
    with pytest.raises(planner.CallTooLarge, match=r"one call would send 6 PDF pages.*accepts 5 in one request"):
        test_pages._Db().submit(test_pages._flow(window=6), test_pages._doc(12))
    # Not a PDF: its pages are text, which this limit does not count.
    test_pages._Db().submit(test_pages._flow(window=6), test_pages._doc(12, kind="text", name="notes.txt"))


def test_r22_a_call_larger_than_the_models_context_is_refused_when_planned(tmp_path, monkeypatch):
    monkeypatch.setattr(test_pages, "CFG", _cfg_with(tmp_path, context_tokens=6000))
    test_pages._Db().submit(test_pages._flow(window=3), test_pages._doc(12))            # about 5,400 tokens with the output
    with pytest.raises(planner.CallTooLarge, match=r"one call would hold about [\d,]+ tokens.*holds 6,000"):
        test_pages._Db().submit(test_pages._flow(window=4), test_pages._doc(12))


def test_r22_neither_limit_is_checked_when_the_settings_do_not_give_it():
    assert CFG.models["haiku"].get("max_pages_per_request") is None and CFG.models["haiku"].get("context_tokens") is None
    run = test_pages._Db().submit(test_pages._flow(window=12), test_pages._doc(12))
    assert [len(t["pages"]) for t in run.tasks] == [12]


def test_r57_a_prompt_a_little_too_short_to_be_cached_for_sure_is_counted_as_input(tmp_path, monkeypatch):
    def planned(words: int, cfg) -> tuple[float, float, bool]:
        monkeypatch.setattr(test_pages, "CFG", cfg)
        g = test_pages._flow(window=1)
        g["nodes"][1]["data"]["system"] = "word " * words
        run = test_pages._Db().submit(g, test_pages._doc(2))        # two calls: too few for a warm-up
        system = prompts.system_text(flows.step_data(run.job["graph"]["nodes"][1]))
        return run.tasks[0]["input_estimate"], float(flows.text_tokens(system)), prompts.is_cacheable(cfg, "haiku", system)

    cfg = _cfg_with(tmp_path, cache_min_tokens=1000)
    est, static, marked = planned(650, cfg)             # between three quarters of the minimum and the minimum
    assert 750 <= static < 1000 and marked, "still marked for caching: the count is rough"
    assert est == pytest.approx(150 + static + PER_PAGE), "but counted against the input limit, since it may not be cached"
    est, static, marked = planned(900, cfg)             # surely long enough
    assert static >= 1000 and marked and est == pytest.approx(150 + PER_PAGE)


# ------------------------------------------------------------ R21: thinking that used every output token

def test_r21_a_reply_with_no_answer_because_thinking_used_the_limit_says_what_to_change(monkeypatch):
    w = _bare_worker()
    job = _schema_job()
    job["nodes"]["read"]["data"]["thinking"] = "high"
    w._jobs = {"job_1": job}

    async def execute_call(client, cfg, params, **kwargs) -> CallResult:
        return CallResult(outcome="empty", text="", stop_reason="max_tokens", output_tokens=300)
    monkeypatch.setattr(worker_module, "execute_call", execute_call)
    res, parsed, _ = asyncio.run(w._call(TASK))
    assert res.outcome == "empty" and parsed is None
    said = worker_module._err(res)
    assert said.startswith("Empty reply: the model used all of this step's max output tokens (300) before it wrote an answer, on thinking")
    assert "Raise Max output tokens for the step, or turn its thinking down" in said


def test_r21_validate_warns_about_thinking_with_little_room_and_never_refuses():
    g = test_pages._flow()
    g["nodes"][1]["data"].update(thinking="high", max_tokens=1500)
    said = [p for p in flows.validate(g, ["haiku"]) if "thinking on" in p["message"]]
    assert len(said) == 1 and said[0]["level"] == "warning" and "Max output tokens of 1,500" in said[0]["message"]
    g["nodes"][1]["data"]["max_tokens"] = flows.THINKING_ROOM
    assert not [p for p in flows.validate(g, ["haiku"]) if "thinking on" in p["message"]]
    g["nodes"][1]["data"].update(thinking="off", max_tokens=300)
    assert not [p for p in flows.validate(g, ["haiku"]) if "thinking on" in p["message"]]


# ------------------------------------------------------------ R25: a call that got no answer at all

class _Cur:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = rows or []

    async def fetchone(self) -> dict | None:
        return self.rows[0] if self.rows else None

    async def fetchall(self) -> list[dict]:
        return self.rows


class _RecordConn:
    """Enough of a connection for Worker._record to store one result that is sent again. Keeps the release."""

    def __init__(self) -> None:
        self.released: tuple | None = None
        self.calls_row: tuple | None = None

    async def execute(self, sql: str, params: tuple = ()) -> _Cur:
        sql = " ".join(sql.split())
        if sql.startswith("SELECT * FROM jobs"):
            return _Cur([{"job_id": "job_1", "state": "running", "graph": {"nodes": [], "edges": []}}])
        if sql.startswith("INSERT INTO calls"):
            self.calls_row = (sql, params)
            return _Cur([{"call_id": 1}])
        elif sql.startswith("SELECT state, reservation_id FROM tasks"):
            return _Cur([{"state": "running", "reservation_id": 7}])
        elif sql.startswith("SELECT counted_output, counted_input FROM reservations"):
            return _Cur([{"counted_output": 400.0, "counted_input": 5000.0}])
        elif sql.startswith("SELECT de_release"):
            self.released = params
        return _Cur()


def _record(res: CallResult) -> _RecordConn:
    w = _bare_worker()
    conn = _RecordConn()

    async def tx(fn) -> None:
        await fn(conn)
    w.db = SimpleNamespace(tx=tx)
    now = datetime.now(timezone.utc)
    res.sent_at, res.done_at = now - timedelta(seconds=3), now
    task = {**TASK, "attempts": 0, "rejections": 0, "input_estimate": 5000.0}
    asyncio.run(w._record(task, 7, res, None, "off"))
    return conn


def test_r25_a_call_with_no_answer_keeps_its_expected_figures_in_the_ledger():
    # A timeout or a broken connection: the gateway may still finish the call and charge it.
    lost = _record(CallResult(outcome="transient", error={"message": "APITimeoutError: timed out"}))
    assert lost.released == (7, "transient", 400.0, 5000.0)
    # An answered error produced nothing, and a reply that reported its usage is charged what it used.
    answered = _record(CallResult(outcome="transient", http_status=503, error={"message": "overloaded"}))
    assert answered.released == (7, "transient", 0.0, 0.0)
    part = _record(CallResult(outcome="transient", output_tokens=90, input_tokens=4000, error={"message": "stream ended"}))
    assert part.released == (7, "transient", 90.0, 4000.0)
    # No connection was made, so the request never left and nothing can be charged for it.
    unsent = _record(CallResult(outcome="transient", error={"message": "APIConnectionError: Connection error.", "not_sent": True}))
    assert unsent.released == (7, "transient", 0.0, 0.0)


def test_r25_a_call_that_could_not_connect_is_marked_as_never_sent(monkeypatch):
    import httpx2
    from doc_engine import gateway
    monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)
    res = asyncio.run(gateway.execute_call(None, CFG, {"model": "m", "max_tokens": 5, "messages": []}))
    assert res.outcome == "transient" and res.error.get("not_sent") is True          # no token: nothing was sent
    monkeypatch.setenv("DATABRICKS_TOKEN", "x")

    def client(error: Exception):
        async def create(**kwargs):
            raise error
        raw = SimpleNamespace(create=create)
        return SimpleNamespace(messages=SimpleNamespace(create=create, with_raw_response=raw))

    ask = {"model": "m", "max_tokens": 5, "messages": []}
    res = asyncio.run(gateway.execute_call(client(httpx2.ConnectError("All connection attempts failed")), CFG, ask))
    assert res.outcome == "transient" and res.error.get("not_sent") is True
    res = asyncio.run(gateway.execute_call(client(httpx2.ReadTimeout("timed out")), CFG, ask))
    assert res.outcome == "transient" and "not_sent" not in res.error


def test_r234_the_times_of_a_call_are_stored_as_ages_on_the_databases_clock():
    conn = _record(CallResult(outcome="transient", http_status=503, error={"message": "overloaded"}))
    sql, params = conn.calls_row
    assert sql.count("clock_timestamp() - make_interval(secs => %s)") == 3
    sent_age, first_age, done_age = params[6:9]
    assert first_age is None and 0 <= done_age < 2 and sent_age == pytest.approx(done_age + 3, abs=0.5)
    assert worker_module._age(None) is None
    assert worker_module._age(datetime.now(timezone.utc) + timedelta(seconds=30)) == 0.0     # a clock that runs ahead


# ------------------------------------------------------------ V9: the example reply of a flow with a switch

def _switch_flow(mode: str) -> dict:
    def step(nid: str, fields: list | None = None) -> dict:
        return {"id": nid, "type": "step", "position": {"x": 0, "y": 0}, "data": {
            "title": nid.title(), "model": "haiku", "max_tokens": 200, "system": "Read.", "instructions": "Say.",
            "output": {"type": "schema", "fields": fields} if fields else {"type": "text", "fields": []}}}
    return {"inputs": [], "nodes": [
        {"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": {"title": "File"}},
        step("decide", [{"name": "route", "type": "enum", "values": ["URGENT", "LATER"]}]),
        {"id": "sw", "type": "switch", "position": {"x": 0, "y": 0}, "data": {"title": "Urgent?", "mode": mode, "paths": [
            {"id": "urgent", "name": "Urgent", "rule": {"field": "route", "op": "equals", "value": "URGENT"}, "over": "any"}]}},
        step("yes"), {"id": "out", "type": "output", "position": {"x": 0, "y": 0}, "data": {"title": "Answer", "format": "text"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "decide", "data": {"instruction": "map", "window": 1}},
        {"id": "e2", "source": "decide", "target": "sw", "data": {}},
        {"id": "e3", "source": "sw", "target": "yes", "data": {"exit": "urgent", "instruction": "map", "window": 1}},
        {"id": "e4", "source": "yes", "target": "out", "data": {}},
    ]}


@pytest.mark.parametrize("mode", ["document", "item"])
def test_v9_the_example_reply_lists_each_switch_in_the_shape_the_results_give(mode):
    g = _switch_flow(mode)
    c = public_api.contract({"name": "Sort", "flow_id": "flow_1", "published_version": 1}, g)
    [sw] = public_api.results_example(c, g)["switches"]
    # the keys planner.switch_summary gives, with the switch's name and state as the results add them
    real = planner.switch_summary({"switch_result": None, "skip_reason": None, "gate_exit": None, "gate_why": None, "node_type": "switch"})
    assert set(sw) == set(real) | {"switch", "status"}
    assert sw["switch"] == "Urgent?" and sw["status"] == "done" and sw["mode"] == mode
    assert [(p["id"], p["name"], p["items"]) for p in sw["paths"]] == [("urgent", "Urgent", 1), ("else", "Everything else", 0)]
    assert (sw["exit"], sw["path"]) == ((None, None) if mode == "item" else ("urgent", "Urgent"))
    plain = test_pages._flow()
    assert public_api.results_example(public_api.contract({"name": "F", "flow_id": "f", "published_version": 1}, plain), plain)["switches"] == []


# ------------------------------------------------------------ V111: what a call is said to have cost

def test_v111_the_cost_of_a_call_is_each_kind_of_token_at_its_own_price():
    p = CFG.models["sonnet"].pricing
    res = CallResult(outcome="ok", input_tokens=1000, output_tokens=200, cache_read=3000, cache_write=500)
    want = (1000 * p.input + 200 * p.output + 3000 * p.cache_read + 500 * p.cache_write) / 1e6
    assert call_cost(CFG, "sonnet", res) == pytest.approx(want) and want > 0
    for only, price in (("input_tokens", p.input), ("output_tokens", p.output), ("cache_read", p.cache_read), ("cache_write", p.cache_write)):
        assert call_cost(CFG, "sonnet", CallResult(outcome="ok", **{only: 1_000_000})) == pytest.approx(price)
    assert call_cost(CFG, "sonnet", CallResult(outcome="429")) == 0


# ------------------------------------------------------------ V58, V115, R99: the request guard, in process

def _app():
    from doc_engine import api as api_module
    return api_module


def _ask(method: str, path: str, body: bytes = b"", headers: dict | None = None) -> tuple[int, dict]:
    """One request to the application's routes without starting it: no database and no worker are reached by
    the requests made here, which are all answered by the guard or before a query."""
    import json as _json
    api = _app()
    app = api.create_app(CFG)
    sent: list[dict] = []
    hdrs = [(k.lower().encode(), v.encode()) for k, v in {"host": "127.0.0.1", "content-length": str(len(body)),
                                                           "content-type": "application/json", **(headers or {})}.items()]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "headers": hdrs, "client": ("127.0.0.1", 1),
             "server": ("127.0.0.1", 80), "root_path": ""}
    got = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict:
        return got.pop(0) if got else {"type": "http.disconnect"}

    async def send(m: dict) -> None:
        sent.append(m)
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    raw = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    try:
        return status, _json.loads(raw)
    except ValueError:
        return status, {}


def test_r99_a_post_to_the_screens_routes_from_another_site_is_refused():
    for site in ("cross-site", "same-site"):
        status, body = _ask("POST", "/api/jobs/job_x/cancel", headers={"sec-fetch-site": site})
        assert (status, body.get("code")) == (403, "forbidden"), site
    status, body = _ask("POST", "/api/validate", b'{"graph": {"nodes": [], "edges": []}}', {"sec-fetch-site": "same-origin"})
    assert status == 200 and "problems" in body
    status, _ = _ask("POST", "/api/validate", b'{"graph": {"nodes": [], "edges": []}}')       # no browser: a script
    assert status == 200


def test_v58_validate_and_estimate_refuse_json_of_the_wrong_shape_with_a_reason():
    for body in (b'{"graph": [1, 2]}', b'{"graph": {"nodes": 5}}', b'{"graph": {"nodes": [{"id": 1}]}}',
                 b'{"graph": {"nodes": [], "edges": [{"source": "a"}]}}'):
        for path in ("/api/validate", "/api/estimate"):
            status, said = _ask("POST", path, body)
            assert status == 400 and said.get("error"), (path, body, status, said)
    status, said = _ask("POST", "/api/estimate", b'{"graph": {"nodes": [], "edges": []}, "documents": ["doc_1"]}')
    assert status == 400 and "documents must be an object" in said["error"]
    status, said = _ask("POST", "/api/estimate", b'{"graph": {"nodes": [], "edges": []}, "pages": "many"}')
    assert status == 400 and "whole number" in said["error"]
    # A flow that is too large is still a problem in Validate's list, which the builder shows, not a refused request.
    import json
    big = {"nodes": [{"id": f"n{i}", "type": "output", "data": {}} for i in range(501)], "edges": []}
    status, said = _ask("POST", "/api/validate", json.dumps({"graph": big}).encode())
    assert status == 200 and len(said["problems"]) == 1 and "501 blocks" in said["problems"][0]["message"]
    status, said = _ask("POST", "/api/estimate", json.dumps({"graph": big}).encode())
    assert status == 400 and "501 blocks" in said["error"]


def test_v115_the_guard_refuses_a_nul_in_the_address_an_oversized_body_and_a_body_with_no_length():
    status, body = _ask("GET", "/api/flows/abc\x00def")
    assert (status, body.get("code")) == (400, "invalid_request")
    from doc_engine.api import MAX_JSON_BYTES
    status, body = _ask("POST", "/api/validate", b"{}", {"content-length": str(MAX_JSON_BYTES + 1)})
    assert (status, body.get("code")) == (413, "request_too_large")
    status, body = _ask("POST", "/api/validate", b"{}", {"transfer-encoding": "chunked"})
    assert (status, body.get("code")) == (411, "length_required")


# ------------------------------------------------------------ R84: a clean stop keeps the replies that arrived

def _stopped_worker(monkeypatch, reply_arrived: bool) -> tuple[list[str], list[int]]:
    """Runs one call on a worker, stops it as Worker.stop() does (the call's task is cancelled, then the lanes are
    waited for), and returns (what was returned to the queue, the reservations whose reply was recorded)."""
    w = _bare_worker()
    w.record_lanes = 1
    returned, recorded = [], []

    async def scene() -> None:
        w._record_q = [asyncio.Queue()]
        w.record_wait_ms = []
        waiting = asyncio.Event()

        async def call(task):
            if not reply_arrived:
                waiting.set()
                await asyncio.sleep(60)             # still waiting for the gateway when the stop comes
            return CallResult(outcome="ok", text="done"), None, "off"

        async def back(task, reservation_id, why) -> None:
            returned.append(why)

        async def record(task, reservation_id, res, parsed, thinking) -> None:
            recorded.append(reservation_id)
        w._call, w._return_to_queue, w._record_patiently = call, back, record
        run = asyncio.create_task(w._run(TASK, 7))
        w._inflight[TASK["task_id"]] = run
        if reply_arrived:
            while not w._record_q[0].qsize():       # the reply is on the lane, and the lane is busy elsewhere
                await asyncio.sleep(0)
        else:
            await waiting.wait()
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        assert run.cancelled() and not w._inflight
        lane = asyncio.create_task(w._recorder(w._record_q[0]))     # the lane gets to it during the stop's wait
        await asyncio.wait_for(w._record_q[0].join(), 5)
        lane.cancel()
        await asyncio.gather(lane, return_exceptions=True)
    asyncio.run(scene())
    return returned, recorded


def test_r84_a_stop_records_a_reply_that_had_arrived_and_does_not_send_the_call_again(monkeypatch):
    returned, recorded = _stopped_worker(monkeypatch, reply_arrived=True)
    assert returned == [], "the call is not returned to the queue: its reply is paid for and waits on a lane"
    assert recorded == [7], "and the lane records it"


def test_r84_a_stop_still_returns_a_call_that_has_no_reply_yet(monkeypatch):
    returned, recorded = _stopped_worker(monkeypatch, reply_arrived=False)
    assert returned == ["cancelled"] and recorded == []


# ------------------------------------------------------------ R88: recording a reply, run a second time

class _AgainConn(_RecordConn):
    """A database that already holds this admission's call row. `task` is the state the task is in."""

    def __init__(self, task: dict) -> None:
        super().__init__()
        self.task, self.statements = task, []

    async def execute(self, sql: str, params: tuple = ()) -> _Cur:
        flat = " ".join(sql.split())
        self.statements.append(flat)
        if flat.startswith("INSERT INTO calls"):
            assert "ON CONFLICT DO NOTHING RETURNING call_id" in flat and params[-1] == 7, "stored under its reservation"
            return _Cur()                               # the row is there already: nothing is added
        if flat.startswith("SELECT state, reservation_id FROM tasks"):
            return _Cur([self.task])
        return await super().execute(sql, params)


def _record_again(task_now: dict) -> _AgainConn:
    w = _bare_worker()
    conn = _AgainConn(task_now)

    async def tx(fn) -> None:
        await fn(conn)
    w.db = SimpleNamespace(tx=tx)
    now = datetime.now(timezone.utc)
    res = CallResult(outcome="transient", http_status=503, sent_at=now - timedelta(seconds=3), done_at=now)
    asyncio.run(w._record({**TASK, "attempts": 0, "rejections": 0, "input_estimate": 5000.0}, 7, res, None, "off"))
    return conn


def test_r88_recording_a_reply_a_second_time_after_it_was_committed_changes_nothing():
    conn = _record_again({"state": "ready", "reservation_id": None})        # the first run sent it back for a retry
    after = conn.statements[conn.statements.index(next(s for s in conn.statements if s.startswith("SELECT state"))) + 1:]
    assert after == [], f"no late-reply event, no release, no change to the task: {after}"
    assert conn.released is None


def test_r88_a_call_row_that_is_there_while_the_task_still_waits_does_not_strand_the_task():
    conn = _record_again({"state": "running", "reservation_id": 7})
    assert conn.released is not None and any(s.startswith("UPDATE tasks SET state = 'ready'") for s in conn.statements)


# ------------------------------------------------------------ the page selection, checked twice

def test_the_screens_check_of_a_page_selection_agrees_with_the_servers():
    """The builder and the run window check a selection as it is typed (frontend/src/Pages.tsx), and the server
    checks it again (page_selection.problem). The two are written twice, in two languages; here each selection
    is given to both, and they must agree on whether it can be read."""
    import json
    import shutil
    import subprocess
    from doc_engine import page_selection
    node, esbuild = shutil.which("node"), ROOT / "frontend" / "node_modules" / "esbuild"
    if not node or not esbuild.exists():
        pytest.skip("needs node and the frontend's packages (npm install in frontend/)")
    specs = ["", " ", "1", "1-5", "1-5, 9, 56-60", "10-", "1 - 5", "5-1", "0", "0-3", "3-0", "-5", "1,,2", "1,", ",1", "a", "1-2-3",
             "1.5", "1 2", "1;2", "  7  ", "12-12", "9, 1-5", "1-5,9", "+1", "1e3", "٣", "1-", "- 4", "1 -", "999999999", "1-5, x"]
    script = f"""
const fs = require('fs');
const out = require({json.dumps(str(esbuild))}).transformSync(fs.readFileSync({json.dumps(str(ROOT / 'frontend/src/Pages.tsx'))}, 'utf8'), {{loader: 'tsx', format: 'cjs'}}).code;
const stub = new Proxy(function () {{}}, {{get: () => stub, apply: () => stub}});
const mod = {{exports: {{}}}};
new Function('require', 'exports', 'module', out)(() => stub, mod.exports, mod);
console.log(JSON.stringify({json.dumps(specs)}.map((s) => mod.exports.pagesProblem(s))));
"""
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-800:]
    screen = json.loads(done.stdout)
    server = [page_selection.problem(s) for s in specs]
    differ = [(s, a, b) for s, a, b in zip(specs, screen, server) if (a is None) != (b is None)]
    assert not differ, f"read differently by the screen and by the server: {differ}"
    assert sum(1 for b in server if b is None) >= 8 and sum(1 for b in server if b is not None) >= 8
