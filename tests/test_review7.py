"""Unit tests added after the review of 2026-12-21: four behaviours that had no test (V109, V110, V116 and, in
tests/e2e.py, V114), and the fixes made for its open findings.

They need neither a database nor a gateway.  Run:  python -m pytest -q
"""
from __future__ import annotations

import asyncio
import os
import sys
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

from doc_engine import checks, flows
from doc_engine import worker as worker_module
from doc_engine.config import ROOT, load_config
from doc_engine.db import DatabaseUnavailable
from doc_engine.gateway import CallResult, _finish
from doc_engine.worker import Worker

sys.path.insert(0, str(ROOT / "client"))

CFG = load_config(ROOT / "config.example.yaml")
TASK = {"task_id": 11, "job_id": "job_1", "node_id": "read", "model": "haiku", "kind": "call", "max_tokens": 300,
        "pages": [], "payload": {"consume": "outputs"}}


def _bare_worker() -> Worker:
    w = object.__new__(Worker)          # no gateway client, no database
    w.cfg = CFG
    w.worker_id = "test-worker"
    w._inflight = {}
    w._wake = asyncio.Event()
    w.record_ms = deque(maxlen=10)
    w.client = None
    return w


# ------------------------------------------------------------ V116: a paid reply while the database is away

def _patient(monkeypatch, failures: int) -> tuple[int, list[float], list[str]]:
    """Runs _record_patiently against a database that fails `failures` times. Returns (tries, pauses, returned)."""
    w = _bare_worker()
    tries, pauses, returned = [], [], []

    async def record(task, reservation_id, res, parsed, thinking) -> None:
        tries.append(1)
        if len(tries) <= failures:
            raise DatabaseUnavailable("database operation failed after 3 attempts")

    async def back(task, reservation_id, why) -> None:
        returned.append(why)

    async def no_sleep(seconds: float) -> None:
        pauses.append(seconds)
    w._record, w._return_to_queue = record, back
    monkeypatch.setattr(worker_module.asyncio, "sleep", no_sleep)
    asyncio.run(w._record_patiently(TASK, 77, CallResult(outcome="ok", text="paid for"), None, "off"))
    return len(tries), pauses, returned


def test_v116_a_reply_is_recorded_once_the_database_is_back(monkeypatch):
    tries, pauses, returned = _patient(monkeypatch, failures=2)
    assert tries == 3 and pauses == [1, 3] and returned == []      # stored on the third try, and not sent back


def test_v116_a_reply_goes_back_to_the_queue_only_after_every_wait(monkeypatch):
    tries, pauses, returned = _patient(monkeypatch, failures=99)
    assert tries == 7 and pauses == [1, 3, 6, 10, 15, 25] and returned == ["error"]


# ------------------------------------------------------------ V110: a refused or empty reply

def _msg(stop_reason: str, *blocks: tuple[str, str], details=None) -> SimpleNamespace:
    return SimpleNamespace(stop_reason=stop_reason, stop_details=details,
                           usage=SimpleNamespace(input_tokens=900, output_tokens=40, cache_read_input_tokens=0, cache_creation_input_tokens=0),
                           content=[SimpleNamespace(type=kind, text=text) for kind, text in blocks])


def test_v110_a_reply_with_no_text_is_not_a_success():
    res = CallResult()
    _finish(res, _msg("max_tokens", ("thinking", "still working it out")), is_warmup=False)
    assert res.outcome == "empty" and "held no text" in res.error["message"] and "max_tokens" in res.error["message"]
    assert res.output_tokens == 40                               # it was paid for, so its tokens are kept
    blank = CallResult()
    _finish(blank, _msg("end_turn", ("text", "  \n ")), is_warmup=False)
    assert blank.outcome == "empty"
    warm = CallResult()                                          # a warm-up asks for one token and is read by nobody
    _finish(warm, _msg("max_tokens"), is_warmup=True)
    assert warm.outcome == "ok"


def test_v110_a_refusal_is_recorded_as_one_with_its_reason():
    res = CallResult()
    _finish(res, _msg("refusal", ("text", "I can not help with that."),
                      details=SimpleNamespace(category="cyber", explanation="declined by a safety check")), is_warmup=False)
    assert res.outcome == "refusal" and res.error["category"] == "cyber"
    assert worker_module._err(res) == "The model declined this request: declined by a safety check"
    plain = CallResult()
    _finish(plain, _msg("end_turn", ("text", "fine")), is_warmup=False)
    assert plain.outcome == "ok" and plain.error is None and plain.text == "fine"


# ------------------------------------------------------------ V109: a structured reply that breaks its schema

def _schema_job() -> dict:
    graph = {"nodes": [
        {"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": {"title": "Record"}},
        {"id": "first", "type": "step", "data": {"title": "First", "model": "haiku", "max_tokens": 300, "system": "Read.",
                                                 "instructions": "Say.", "output": {"type": "text", "fields": []}}},
        {"id": "read", "type": "step", "data": {"title": "Read", "model": "haiku", "max_tokens": 300, "system": "Read.",
                                                "instructions": "Sort it.", "output": {"type": "schema", "fields": [
                                                    {"name": "kind", "type": "enum", "values": ["letter", "report"]}]}}},
        {"id": "out", "type": "output", "data": {"title": "Kind"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "first", "data": {"instruction": "map", "window": 1}},
        {"id": "e2", "source": "first", "target": "read", "data": {"instruction": "reduce"}},
        {"id": "e3", "source": "read", "target": "out", "data": {}},
    ]}
    return {"job_id": "job_1", "graph": graph, "nodes": flows.nodes_by_id(graph), "multi": False,
            "documents": {"src": {"document_id": "doc_1", "name": "record.pdf", "pages": 3, "kind": "pdf"}}}


def _reply(monkeypatch, text: str, stop_reason: str = "end_turn") -> tuple[CallResult, object]:
    w = _bare_worker()
    w._jobs = {"job_1": _schema_job()}

    async def execute_call(client, cfg, params, **kwargs) -> CallResult:
        return CallResult(outcome="ok", text=text, stop_reason=stop_reason, output_tokens=12)
    monkeypatch.setattr(worker_module, "execute_call", execute_call)
    res, parsed, _ = asyncio.run(w._call(TASK))
    return res, parsed


def test_v109_a_reply_that_breaks_the_schema_is_invalid_and_may_be_tried_again(monkeypatch):
    res, parsed = _reply(monkeypatch, '{"kind": "postcard"}')
    assert res.outcome == "invalid" and "did not match the output schema" in res.error["message"] and not res.truncated
    assert res.error["reply"] == '{"kind": "postcard"}'
    words, _ = _reply(monkeypatch, "It is a letter.")
    assert words.outcome == "invalid"
    good, parsed = _reply(monkeypatch, '{"kind": "letter"}')
    assert good.outcome == "ok" and parsed == {"kind": "letter"} and good.error is None


def test_v109_a_reply_cut_off_at_max_output_says_so_and_is_marked_as_not_worth_repeating(monkeypatch):
    res, _ = _reply(monkeypatch, '{"kind": "let', stop_reason="max_tokens")
    assert res.outcome == "invalid" and res.truncated
    assert "cut off at this step's max output tokens (300)" in res.error["message"] and "Raise Max output tokens" in res.error["message"]
    # What _record goes by when it decides whether to send the call again: never for a cut-off reply.
    again = lambda r, attempts: (r.outcome in ("transient", "invalid") and attempts + 1 < 3     # noqa: E731
                                 and not (r.outcome == "invalid" and r.truncated))
    wrong, _ = _reply(monkeypatch, '{"kind": "postcard"}')
    assert again(wrong, 0) and not again(wrong, 2) and not again(res, 0)


# ------------------------------------------------------------ fixes for the open findings

def test_v35_a_long_range_in_a_reference_is_not_listed_page_by_page():
    assert checks.page_numbers("12-14") == [12, 13, 14] and checks.page_numbers("1-201") == list(range(1, 202))
    assert checks.page_numbers("1-900000") == [1, 900000] and checks.page_numbers("9-3") == [9, 3]
    text = "Seen [" + "; ".join("p. 1-99999" for _ in range(3)) + "]"
    assert [r["pages"] for c in checks.citations(text) for r in c["refs"]] == [[1, 99999]] * 3
    assert checks.split_broad("1-99999") == ([], [(1, 99999)])           # still one broad reference to Checks


def test_v49_a_page_field_keeps_the_name_of_the_file_it_points_at():
    found = checks._data_pages({"rows": [{"page": 5}, {"page": "Invoice p. 2; p. 4"}, {"pages": "Form 2 p. 7"},
                                         {"page": "ORIGINAL DOCUMENT PAGE 3"}, {"page": "9-10"}]})
    assert found == [("page", 5, ""), ("page", 2, "Invoice"), ("page", 4, "Invoice"), ("pages", 7, "Form 2"),
                     ("page", 3, ""), ("page", 9, ""), ("page", 10, "")]


def test_v6_an_empty_table_field_adds_no_column_of_its_own():
    from doc_engine.api import _table
    fields = [{"name": "medications", "type": "table", "columns": ["drug", "dose"]}, {"name": "facility", "type": "string"}]
    t = _table([{"pages": [3], "output_data": {"medications": [], "facility": "X"}},
                {"pages": [4], "output_data": {"medications": [{"drug": "a", "dose": "1"}], "facility": "Y"}}], fields)
    assert t["columns"] == flows.table_columns(fields) == ["page", "drug", "dose", "facility"]
    assert [(str(r["page"]), r.get("drug"), r["facility"]) for r in t["rows"]] == [("3", None, "X"), ("4", "a", "Y")]


def test_v12_field_names_are_columns_without_the_spaces_around_them():
    assert flows.table_columns([{"name": " kind ", "type": "string"}, {"name": "  ", "type": "string"},
                                {"name": "rows", "type": "table", "columns": ["a"]}]) == ["page", "a", "kind"]


def test_v8_blocks_at_one_height_come_in_one_order_and_a_bad_position_is_no_obstacle():
    graph = {"nodes": [{"id": "b", "type": "output", "position": {"x": 300, "y": 100}},
                       {"id": "a", "type": "output", "position": {"x": 100, "y": 100}},
                       {"id": "c", "type": "output", "position": {"x": "left", "y": None}},
                       {"id": "d", "type": "output"}]}
    key = flows.drawn_order(graph)
    assert sorted("abcd", key=key) == ["c", "d", "a", "b"]
    from doc_engine.api import checked_graph
    fixed = checked_graph({"nodes": [{"id": "s", "type": "source", "position": {"x": "left", "y": 1}, "data": {}},
                                     {"id": "t", "type": "source", "position": {"x": 4, "y": 5}, "data": {}}], "edges": []})
    assert [n["position"] for n in fixed["nodes"]] == [{"x": 0, "y": 0}, {"x": 4, "y": 5}]


def test_v7_a_default_is_described_in_the_type_the_engine_reads_it_as():
    from doc_engine.public_api import contract, results_example
    graph = {"inputs": [{"name": "Tolerance", "type": "number", "default": "0.5"}, {"name": "Strict", "type": "yesno", "default": "yes"},
                        {"name": "Language", "type": "choice", "choices": ["English", "Dutch"]}, {"name": "Note", "type": "text"}],
             "nodes": [{"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": {"title": "Record"}}], "edges": []}
    c = contract({"name": "F", "flow_id": "flow_1", "published_version": 1}, graph)
    assert [(v["name"], v["default"], v["required"]) for v in c["values"]] == [
        ("Tolerance", 0.5, False), ("Strict", True, False), ("Language", None, True), ("Note", None, True)]
    assert results_example(c, graph)["values"] == {"Tolerance": 0.5, "Strict": True, "Language": "English", "Note": "…"}


def test_v18_saving_results_replaces_a_link_and_never_writes_through_it(tmp_path):
    from docengine_client import save_results
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me")
    folder = tmp_path / "out"
    folder.mkdir()
    for name in ("results.json", "Note.md", "Rows.csv"):
        os.symlink(outside, folder / name)
    res = {"outputs": [{"name": "Note", "format": "text", "text": "the note"},
                       {"name": "Rows", "format": "text", "table": {"columns": ["a"], "rows": [{"a": "1"}]}}]}
    written = save_results(res, folder)
    assert outside.read_text() == "keep me"
    assert all(not p.is_symlink() for p in written) and (folder / "Note.md").read_text() == "the note"
    assert (folder / "Rows.csv").read_text().splitlines() == ["a", "1"]
    assert sorted(p.name for p in folder.iterdir()) == ["Note.md", "Rows.csv", "results.json"]       # no temporary file is left


def test_v16_a_status_request_can_be_given_a_short_timeout(monkeypatch):
    import docengine_client as C
    seen: list[float] = []

    class Answer:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"job_id": "job_1", "status": "running"}'

    def urlopen(req, timeout=None):
        seen.append(timeout)
        return Answer()
    monkeypatch.setattr(C.urllib.request, "urlopen", urlopen)
    eng = C.Engine("http://engine.invalid", timeout=600)
    eng.status("job_1", timeout=12)
    eng.status("job_1")
    assert seen == [12, 600]


def test_v41_a_call_with_a_long_prompt_is_charged_at_the_long_prompt_prices():
    from doc_engine.config import prices, validate as check_config
    from doc_engine.gateway import call_cost
    haiku = CFG.models.haiku.pricing
    assert haiku.long_prompt.over == 100000 and prices(haiku, 100000) is haiku and prices(haiku, 100001).input == 0.50
    short = CallResult(input_tokens=60_000, cache_read=30_000, cache_write=10_000, output_tokens=1_000)     # 100,000 in all
    assert call_cost(CFG, "haiku", short) == pytest.approx((60_000 * 0.10 + 30_000 * 0.01 + 10_000 * 0.125 + 1_000 * 0.50) / 1e6)
    long = CallResult(input_tokens=60_001, cache_read=30_000, cache_write=10_000, output_tokens=1_000)      # one more
    assert call_cost(CFG, "haiku", long) == pytest.approx((60_001 * 0.50 + 30_000 * 0.05 + 10_000 * 0.625 + 1_000 * 2.50) / 1e6)
    big = CallResult(input_tokens=500_000, output_tokens=1_000)       # a model with no long-prompt prices has one price
    assert call_cost(CFG, "sonnet", big) == pytest.approx((500_000 * 2.00 + 1_000 * 10.00) / 1e6)
    import copy
    bad = copy.deepcopy(CFG)
    bad["models"]["haiku"]["pricing"]["long_prompt"] = {"over": 100000, "input": 0.5}
    assert any("long_prompt.output" in p for p in check_config(bad))


def test_v41_the_estimate_prices_a_step_with_long_prompts_at_the_long_prompt_prices():
    def flow(model: str) -> dict:
        g = _schema_job()["graph"]
        g["nodes"][1]["data"]["model"] = model
        g["edges"][0]["data"] = {"instruction": "reduce"}
        return {**g, "nodes": [g["nodes"][0], g["nodes"][1], {"id": "out", "type": "output", "data": {"title": "O"}}],
                "edges": [g["edges"][0], {"id": "e9", "source": "first", "target": "out", "data": {}}]}
    per_page = float(CFG.models.haiku.input_tokens_per_page)
    small, large = int(90_000 / per_page), int(110_000 / per_page) + 1
    a, b = flows.estimate(flow("haiku"), small, CFG), flows.estimate(flow("haiku"), large, CFG)
    # one Reduce call each: below the line at the usual input price, above it at five times that for all of it
    assert a["per_node"]["first"]["input_per_call"] < 100_000 < b["per_node"]["first"]["input_per_call"]
    rate = lambda e: e["cost"] / (e["per_node"]["first"]["input_per_call"] * 0.10 / 1e6 + e["per_node"]["first"]["output_tokens"] * 0.50 / 1e6)  # noqa: E731
    assert rate(a) == pytest.approx(1.0) and rate(b) == pytest.approx(5.0)
