"""Unit tests for page selection on a source: which pages of a file leave it.

They need neither a database nor a gateway. Submitting and planning run for real (planner.submit_job and what it
calls); the database behind them is a small fake that keeps the rows in memory. Requests are built the way
the worker builds them, from a real PDF.  Run:  python -m pytest -q
"""
from __future__ import annotations

import asyncio
import base64
import copy
import io
import json
from collections import OrderedDict
from typing import Any

import pytest
from pypdf import PdfReader, PdfWriter

from doc_engine import checks, flows, page_selection, planner, prompts, public_api, sent
from doc_engine.api import _table
from doc_engine.config import ROOT, load_config
from doc_engine.documents import DocumentCache
from doc_engine.page_selection import PagesError
from doc_engine.samples import medical_flow

CFG = load_config(ROOT / "config.example.yaml")
MODELS = list(CFG.models)


# ------------------------------------------------------------ a flow, a file

def _flow(pages: Any = None, caller: bool | None = None, window: int = 3, overlap: int = 0, stamp: bool = True) -> dict:
    """Record -> Read (a Map in windows) -> Notes."""
    data: dict = {"title": "Record"}
    if pages is not None:
        data["pages"] = pages
    if caller is not None:
        data["pages_caller"] = caller
    return {"nodes": [
        {"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": data},
        {"id": "read", "type": "step", "data": {"title": "Read", "model": "haiku", "max_tokens": 300, "system": "Read the pages.",
                                                "instructions": "Say what they hold.", "stamp_pages": stamp,
                                                "output": {"type": "text", "fields": []}}},
        {"id": "out", "type": "output", "data": {"title": "Notes"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "read", "data": {"instruction": "map", "window": window, "overlap": overlap}},
        {"id": "e2", "source": "read", "target": "out", "data": {}},
    ]}


def _two_sources() -> dict:
    g = _flow("1-2", caller=True)
    g["nodes"][0]["data"]["title"] = "Invoice"
    g["nodes"].append({"id": "po", "type": "source", "position": {"x": 0, "y": 200}, "data": {"title": "Purchase order", "pages": "2-3"}})
    g["edges"].append({"id": "e3", "source": "po", "target": "read", "data": {"role": "reference"}})
    return g


def _doc(pages: int = 12, kind: str = "pdf", name: str = "record.pdf") -> dict:
    return {"document_id": "doc_1", "name": name, "pages": pages, "kind": kind, "page_tokens": None if kind == "pdf" else 400}


def _pdf(pages: int) -> bytes:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=300, height=300)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def _errors(graph: dict) -> list[str]:
    return [p["message"] for p in flows.validate(graph, MODELS) if p["level"] == "error"]


# ------------------------------------------------------------ the parser

def test_every_form_of_a_selection_is_read():
    assert page_selection.parse("1-3") == [(1, 3)]
    assert page_selection.parse("1,5,7") == [(1, 1), (5, 5), (7, 7)]
    assert page_selection.parse("1-5, 9, 56-60") == [(1, 5), (9, 9), (56, 60)]
    assert page_selection.parse("10-") == [(10, None)]                      # page 10 to the end
    assert page_selection.parse("  1 - 3 ,7 , 10 -  ") == [(1, 3), (7, 7), (10, None)]      # spaces are allowed
    assert page_selection.parse("4-4") == [(4, 4)]
    # nothing written means every page: there is no word for it
    assert page_selection.parse("") == [] and page_selection.parse("   ") == [] and page_selection.parse(None) == []
    assert page_selection.problem("1-5, 9") is None and page_selection.problem("") is None
    for word in ("all", "ALL", "every", "*"):
        assert page_selection.problem(word) is not None


def test_what_is_refused_and_what_it_is_told():
    def why(spec: Any) -> str:
        with pytest.raises(PagesError) as e:
            page_selection.parse(spec)
        return str(e.value)
    assert why("60-56") == '"60-56" runs backwards. Write it as 56-60.'          # a mistake, not a range to turn round
    assert "names page 0" in why("0") and "names page 0" in why("0-4") and "names page 0" in why("3-0")
    assert "page numbers start at 1" in why("-3") and "page numbers start at 1" in why("1, -2")      # a negative number
    for bad in ("abc", "1.5", "1--3", "1-2-3", "3 5", "1;2", "p4", "+3", "1-b", "１"):
        assert "is not a page or a range of pages" in why(bad), bad
    for bad in ("1,,3", "1,3,", ",", ", 4"):
        assert "comma with no page beside it" in why(bad), bad
    assert "Pages must be written as text" in why(["1-3"]) and "Pages must be written as text" in why(True)
    assert "characters long" in why("1," * 1500 + "1")
    # every refusal is a ValueError, so the screens and the endpoint answer 400 with these words
    assert issubclass(PagesError, ValueError)


def test_pages_are_sent_in_the_files_order_once_each():
    assert page_selection.select("7, 3, 1-2", 10)["pages"] == [1, 2, 3, 7]
    assert page_selection.select("5,1,5,1-2,2,5", 10) == {"pages": [1, 2, 5], "notes": []}
    assert page_selection.select("9-10, 1-3, 2-4", 10)["pages"] == [1, 2, 3, 4, 9, 10]
    assert page_selection.select("", 4) == {"pages": [1, 2, 3, 4], "notes": []}          # nothing set: every page
    assert page_selection.page_ranges([1, 2, 3, 7, 9, 10]) == "1-3, 7, 9-10"


def test_a_range_past_the_end_is_trimmed_and_the_run_is_told():
    out = page_selection.select("1-5, 9, 56-60", 58, "record.pdf")
    assert out["pages"] == [1, 2, 3, 4, 5, 9, 56, 57, 58]
    assert out["notes"] == ["Pages 56-60 were trimmed to 56-58: record.pdf has 58 pages."]
    assert page_selection.select("40-60", 40, "r.pdf") == {"pages": [40], "notes": ["Pages 40-60 were trimmed to page 40: r.pdf has 40 pages."]}
    # a range that ends on the last page is not trimmed, and nothing is said
    assert page_selection.select("36-40", 40) == {"pages": [36, 37, 38, 39, 40], "notes": []}
    # a range that starts on the last page and runs past the end is still a range that starts inside the file
    assert page_selection.select("30-50", 40, "r.pdf") == {"pages": list(range(30, 41)),
                                                            "notes": ["Pages 30-50 were trimmed to 30-40: r.pdf has 40 pages."]}


def test_a_range_wholly_past_the_end_of_the_file_is_refused():
    # as a single page the file does not have is: the person named pages that are not there
    with pytest.raises(PagesError) as e:
        page_selection.select("45-50", 40, "record.pdf")
    assert str(e.value) == "Pages 45-50 were asked for, and record.pdf has 40 pages."
    # the other parts of the selection do not save it, as they do not save a missing single page
    for spec in ("3, 45-50", "45-50, 1-5", "41-41, 2", "41-42"):
        with pytest.raises(PagesError, match="were asked for, and r.pdf has 40 pages|Page 41 was asked for"):
            page_selection.select(spec, 40, "r.pdf")
    assert page_selection.file_problem("45-50", 40) == "Pages 45-50 were asked for, and the file has 40 pages."
    assert page_selection.file_problem("2-2", 1, "one.pdf") == "Page 2 was asked for, and one.pdf has 1 page."
    # unchanged: a range that starts inside the file is trimmed, and an open range past the end selects nothing
    assert page_selection.file_problem("30-50", 40) is None and page_selection.file_problem("40-50", 40) is None
    assert page_selection.select("2, 45-", 40, "r.pdf") == {"pages": [2], "notes": ["Pages 45- selected nothing: r.pdf has 40 pages."]}
    # the estimate never refuses: it counts every page and says that the run will be refused
    assert page_selection.count("45-50", 40) == 40


def test_a_single_page_the_file_does_not_have_is_refused():
    with pytest.raises(PagesError) as e:
        page_selection.select("45", 40, "record.pdf")
    assert str(e.value) == "Page 45 was asked for, and record.pdf has 40 pages."
    with pytest.raises(PagesError):
        page_selection.select("1-5, 41", 40)                      # one missing page refuses the whole selection
    assert page_selection.select("40", 40)["pages"] == [40]       # the last page is a page
    with pytest.raises(PagesError) as e:
        page_selection.select("2", 1, "scan.pdf")
    assert "scan.pdf has 1 page." in str(e.value)


def test_open_ends():
    assert page_selection.select("10-", 12)["pages"] == [10, 11, 12]
    assert page_selection.select("12-", 12) == {"pages": [12], "notes": []}
    assert page_selection.select("1-", 3)["pages"] == [1, 2, 3]
    assert page_selection.select("1-2, 5-", 6)["pages"] == [1, 2, 5, 6]
    # an open end that starts past the end selects nothing from that part, and the run is told
    out = page_selection.select("2, 50-", 40, "r.pdf")
    assert out == {"pages": [2], "notes": ["Pages 50- selected nothing: r.pdf has 40 pages."]}
    # when the whole selection is then empty, the run is refused
    for spec in ("50-", "50-, 60-"):
        with pytest.raises(PagesError) as e:
            page_selection.select(spec, 40, "r.pdf")
        assert str(e.value) == f"The pages asked for ({spec}) select no page: r.pdf has 40 pages."
    with pytest.raises(PagesError) as e:
        page_selection.select("50-", 40)
    assert str(e.value) == "The pages asked for (50-) select no page: the file has 40 pages."     # no capital mid-sentence


# ------------------------------------------------------------ the three settings an author has

def test_nothing_set_fixed_pages_and_caller_may_choose():
    assert flows.source_pages(_flow()["nodes"][0]) == {"mode": "all", "pages": ""}
    assert flows.source_pages(_flow("")["nodes"][0]) == {"mode": "all", "pages": ""}
    assert flows.source_pages(_flow("1-5, 9")["nodes"][0]) == {"mode": "fixed", "pages": "1-5, 9"}
    assert flows.source_pages(_flow("1-5", caller=True)["nodes"][0]) == {"mode": "caller", "pages": "1-5"}
    assert flows.source_pages(_flow(caller=True)["nodes"][0]) == {"mode": "caller", "pages": ""}       # default: every page
    for g in (_flow(), _flow("1-5, 9"), _flow("10-", caller=True), _flow(caller=True)):
        assert _errors(g) == []
    # nothing set: no pages are named and a run that names none gets every page
    assert flows.resolve_pages(_flow()) == {"src": ""} and flows.resolve_pages(_flow(), {}) == {"src": ""}
    # fixed: the author's pages, whatever the run leaves out
    assert flows.resolve_pages(_flow("1-5, 9")) == {"src": "1-5, 9"}
    # the run may choose: its pages when it sends some, the author's entry when it sends none
    g = _flow("1-5", caller=True)
    assert flows.resolve_pages(g) == {"src": "1-5"}
    assert flows.resolve_pages(g, {"src": "7-9"}) == {"src": "7-9"}
    assert flows.resolve_pages(g, {"Record": "7-9"}) == {"src": "7-9"}          # by the input's name
    assert flows.resolve_pages(g, {"record": " 7-9 "}) == {"src": "7-9"}        # as names are matched everywhere
    assert flows.resolve_pages(g, "7-9") == {"src": "7-9"}                      # one source: the pages alone
    assert flows.resolve_pages(g, {"file": "2"}) == {"src": "2"}
    assert flows.resolve_pages(g, {"src": ""}) == {"src": "1-5"} and flows.resolve_pages(g, {"src": None}) == {"src": "1-5"}
    assert flows.resolve_pages(_flow(caller=True)) == {"src": ""}               # an empty default is every page
    assert flows.resolve_pages(_flow(caller=True), "3") == {"src": "3"}


def test_a_caller_who_sends_pages_where_the_author_did_not_allow_it_is_refused():
    with pytest.raises(PagesError) as e:
        flows.resolve_pages(_flow("1-5, 9"), {"Record": "2"})
    assert str(e.value) == 'The file input "Record" does not take pages from a run: the flow fixes them (1-5, 9).'
    with pytest.raises(PagesError) as e:
        flows.resolve_pages(_flow(), "2")
    assert str(e.value) == 'The file input "Record" does not take pages from a run: the flow sends every page.'
    # a caller's pages are checked when the run is submitted
    with pytest.raises(PagesError) as e:
        flows.resolve_pages(_flow(caller=True), {"Record": "60-56"})
    assert str(e.value) == 'Pages for "Record": "60-56" runs backwards. Write it as 56-60.'
    with pytest.raises(PagesError) as e:
        flows.resolve_pages(_flow(caller=True), {"Nope": "1"})
    assert 'no file input named "Nope"' in str(e.value)
    with pytest.raises(PagesError):
        flows.resolve_pages(_flow(caller=True), ["1"])


def test_each_source_of_a_flow_has_its_own_setting():
    g = _two_sources()                       # Invoice lets the run choose (default 1-2); Purchase order is fixed at 2-3
    assert _errors(g) == []
    assert flows.resolve_pages(g) == {"src": "1-2", "po": "2-3"}
    assert flows.resolve_pages(g, {"Invoice": "4"}) == {"src": "4", "po": "2-3"}
    with pytest.raises(PagesError) as e:
        flows.resolve_pages(g, "4")                              # which source? the pages alone do not say
    assert "several file inputs" in str(e.value) and '"Invoice", "Purchase order"' in str(e.value)
    with pytest.raises(PagesError) as e:
        flows.resolve_pages(g, {"Invoice": "0", "Purchase order": "1"})
    assert 'Pages for "Invoice"' in str(e.value) and '"Purchase order" does not take pages from a run' in str(e.value)


def test_fixed_pages_are_checked_when_the_flow_is_checked():
    for bad, said in (("60-56", "runs backwards"), ("0", "names page 0"), ("-2", "page numbers start at 1"),
                      ("all", "is not a page or a range"), ("1,,2", "comma with no page")):
        probs = [p for p in flows.validate(_flow(bad), MODELS) if p["level"] == "error"]
        assert len(probs) == 1 and probs[0]["node_id"] == "src", bad
        assert probs[0]["message"].startswith("Record: its pages cannot be used.") and said in probs[0]["message"]
    # the default of a source that lets the run choose is the author's too, and is checked the same way
    assert any("runs backwards" in m for m in _errors(_flow("9-2", caller=True)))
    assert any("Pages must be written as text" in m for m in _errors(_flow(["1"])))
    # a flow that cannot be checked cannot be run
    with pytest.raises(ValueError) as e:
        _Db().submit(_flow("60-56"), _doc())
    assert "runs backwards" in str(e.value)


def test_the_public_contract_says_what_each_file_input_does_with_pages():
    flow = {"name": "F", "flow_id": "flow_1", "published_version": 2}
    files = public_api.contract(flow, _two_sources())["files"]
    assert files == [{"name": "Invoice", "page_selection": "caller", "selected_pages": "1-2"},
                     {"name": "Purchase order", "page_selection": "fixed", "selected_pages": "2-3"}]
    assert public_api.contract(flow, _flow())["files"] == [{"name": "Record", "page_selection": "all", "selected_pages": ""}]


# ------------------------------------------------------------ against the file

def test_the_job_keeps_which_pages_are_sent_and_what_was_trimmed():
    docs = planner.select_documents(_flow("1-5, 9, 56-60"), {"src": _doc(58)}, {"src": "1-5, 9, 56-60"})
    d = docs["src"]
    assert (d["pages"], d["selection"], d["selected"], d["pages_asked"]) == (58, "1-5, 9, 56-58", 9, "1-5, 9, 56-60")
    assert d["notes"] == ["Pages 56-60 were trimmed to 56-58: record.pdf has 58 pages."]
    assert planner.sent_pages(d) == [1, 2, 3, 4, 5, 9, 56, 57, 58] and planner.sent_count(d) == 9
    # each page that is sent is one item, under its own number in the file
    assert planner.source_items(d, "src") == [{"pages": [p], "task_id": None, "src": "src"} for p in (1, 2, 3, 4, 5, 9, 56, 57, 58)]
    with pytest.raises(PagesError) as e:
        planner.select_documents(_flow("45"), {"src": _doc(40)}, {"src": "45"})
    assert str(e.value) == 'Pages for "Record": Page 45 was asked for, and record.pdf has 40 pages.'
    with pytest.raises(PagesError) as e:
        planner.select_documents(_flow("50-"), {"src": _doc(40)}, {"src": "50-"})
    assert "select no page" in str(e.value)


def test_pages_are_not_selected_from_an_image_or_a_text_file_and_the_run_says_so():
    for kind, name, word, pages in (("image", "scan.png", "an image", 1), ("text", "notes.txt", "a text file", 7)):
        d = planner.select_documents(_flow("2-3"), {"src": _doc(pages, kind, name)}, {"src": "2-3"})["src"]
        assert "selection" not in d and "selected" not in d                      # the setting is ignored for this file
        assert d["notes"] == [f"{name} is {word}, so the pages set for it (2-3) were not applied and all of it was sent. "
                              f"Pages are selected from PDF files only."]
        assert planner.sent_pages(d) == list(range(1, pages + 1)) and planner.sent_count(d) == pages
    # a page the file does not have is no refusal here: nothing is selected from such a file at all
    run = _Db().submit(_flow("45"), _doc(1, "image", "scan.png"))
    assert run.job["pages"] == 1 and [t["pages"] for t in run.tasks] == [[1]]
    assert run.submitted["notes"] == run.job["documents"]["src"]["notes"] and "scan.png is an image" in run.submitted["notes"][0]


# ------------------------------------------------------------ a run: submitted and planned for real

class _Cursor:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = rows or []

    async def fetchall(self) -> list[dict]:
        return self.rows

    async def fetchone(self) -> dict | None:
        return self.rows[0] if self.rows else None

    async def executemany(self, sql: str, rows: list[tuple]) -> None:
        self.db.insert_tasks(rows)

    async def __aenter__(self) -> "_Cursor":
        return self

    async def __aexit__(self, *a: Any) -> None:
        return None


class _Db:
    """One job in memory. It answers the statements planner.submit_job sends for a flow whose prompts are too
    short to be cached, keeps the job, its steps, its events and the calls that were planned, and fails on a
    statement it does not know."""

    def __init__(self) -> None:
        self.job: dict = {}
        self.steps: dict[str, dict] = {}
        self.tasks: list[dict] = []
        self.events: list[tuple[str, dict]] = []
        self.by_block: list[tuple[str, str | None, dict]] = []          # the same events, with the block each is about
        self.seq = 0

    def submit(self, graph: dict, doc: dict | dict[str, dict], pages: Any = None) -> "_Db":
        documents = doc if "document_id" not in doc else {n["id"]: doc for n in flows.sources(graph)}
        asyncio.run(planner.submit_job(self, CFG, graph=copy.deepcopy(graph), flow_id="flow_1", flow_name="F", flow_version=1,
                                       documents=documents, pages=pages))
        return self

    @property
    def submitted(self) -> dict:
        return next(d for k, d in self.events if k == "job_submitted")

    async def tx(self, fn: Any) -> None:
        await fn(self)

    def cursor(self) -> _Cursor:
        c = _Cursor()
        c.db = self
        return c

    def insert_tasks(self, rows: list[tuple]) -> None:
        for r in rows:
            self.tasks.append({"task_id": len(self.tasks) + 1, "job_id": r[0], "node_id": r[1], "seq": r[2], "state": r[3],
                               "model": r[4], "kind": "call", "pages": list(r[8]), "payload": r[9].obj, "max_tokens": r[10],
                               "input_estimate": r[12]})

    async def execute(self, sql: str, params: tuple = ()) -> _Cursor:
        sql = " ".join(sql.split())
        if sql.startswith("SELECT document_id FROM documents WHERE document_id = ANY"):
            return _Cursor([{"document_id": d} for d in params[0]])
        if sql.startswith("INSERT INTO jobs"):
            self.job = {"job_id": params[0], "flow_id": params[1], "graph": params[4].obj, "document_id": params[5],
                        "document_name": params[6], "pages": params[7], "documents": params[8].obj, "priority_rank": params[11],
                        "submitted_at": None}
            return _Cursor([self.job])
        if sql.startswith("INSERT INTO job_steps"):
            self.steps[params[1]] = {"node_id": params[1], "node_type": params[2], "title": params[3], "state": params[6], "items_in": params[7],
                                     "planned": params[8], "items": None, "skip_reason": None, "gate_exit": None, "gate_why": None,
                                     "switch_result": None}
        elif sql.startswith("INSERT INTO events"):
            self.events.append((params[0], params[5].obj))
            self.by_block.append((params[0], params[2], params[5].obj))
        elif sql.startswith("UPDATE job_steps SET items = %s, finished_at"):
            self.steps[params[2]]["items"] = params[0].obj
        elif sql.startswith("SELECT node_id, state, planned, items, title, skip_reason, gate_exit, gate_why, switch_result FROM job_steps"):
            return _Cursor([dict(self.steps[n]) for n in params[1] if n in self.steps])
        elif sql.startswith("UPDATE job_steps SET planned = true"):
            self.steps[params[1]]["planned"] = True
        elif sql.startswith("UPDATE jobs SET next_seq"):
            self.seq += params[0]
            return _Cursor([{"next_seq": self.seq}])
        elif sql.startswith("UPDATE job_steps SET items_in = coalesce"):
            self.steps[params[5]].update(items_in=params[0], items_kept=params[1], tasks_total=params[2])
        elif sql.startswith("INSERT INTO quota"):       # the model's quota row is made sure of; nothing to keep
            pass
        elif sql.startswith("SELECT pg_notify"):
            pass
        else:
            raise AssertionError(f"a statement the test does not know: {sql[:90]}")
        return _Cursor()

    # what sent.request_of reads, to build a call's request again as the worker built it
    async def fetchone(self, sql: str, params: tuple = ()) -> dict | None:
        if "FROM tasks" in sql:
            return next((t for t in self.tasks if t["task_id"] == params[0]), None)
        return self.job if "FROM jobs" in sql else None

    async def fetch(self, sql: str, params: tuple = ()) -> list[dict]:
        return []

    def request(self, task: dict, pdf: bytes) -> dict:
        """The request of a planned call, built as the worker builds it, with the file's real pages."""
        cache = DocumentCache.__new__(DocumentCache)
        cache._windows, cache.max_windows = OrderedDict(), 50
        cache.max_window_bytes, cache._window_bytes = 50_000_000, 0

        async def doc(_id: str) -> dict:
            return {"kind": "pdf", "media_type": "application/pdf", "name": "record.pdf", "reader": PdfReader(io.BytesIO(pdf))}
        cache._doc = doc
        self.docs = cache
        return asyncio.run(sent.request_of(CFG, self, cache, self.job["job_id"], task["task_id"]))


def test_only_the_selected_pages_are_planned_sent_and_counted():
    run = _Db().submit(_flow("1-5, 9, 56-60", window=1), _doc(58))
    assert [t["pages"] for t in run.tasks] == [[1], [2], [3], [4], [5], [9], [56], [57], [58]]      # one call per selected page
    assert run.job["pages"] == 9 and run.steps["src"]["items_in"] == 9 and run.steps["read"]["tasks_total"] == 9
    assert run.steps["src"]["items"] == planner.source_items(run.job["documents"]["src"], "src")
    # the run says what was trimmed: in the job, and in the event the Run screen shows
    assert run.submitted["pages"] == 9 and run.submitted["documents"]["src"] == {"name": "record.pdf", "pages": 58, "selection": "1-5, 9, 56-58"}
    assert run.submitted["notes"] == ["Pages 56-60 were trimmed to 56-58: record.pdf has 58 pages."]
    # a call's input is sized from its own pages, so an unselected page is not counted against the quota either
    per_page = float(CFG.models["haiku"].get("input_tokens_per_page", 1728))
    assert all(t["input_estimate"] == pytest.approx(150 + flows.text_tokens(prompts.system_text(flows.step_data(run.job["graph"]["nodes"][1]))) + per_page)
               for t in run.tasks)


def test_a_run_supplies_the_pages_where_the_author_lets_it():
    g = _flow("1-2", caller=True, window=1)
    assert [t["pages"] for t in _Db().submit(g, _doc()).tasks] == [[1], [2]]                         # the author's default
    assert [t["pages"] for t in _Db().submit(g, _doc(), pages={"Record": "7, 3"}).tasks] == [[3], [7]]
    assert [t["pages"] for t in _Db().submit(g, _doc(), pages="11-").tasks] == [[11], [12]]
    run = _Db().submit(_flow(caller=True, window=1), _doc(3))                                          # an empty default: every page
    assert [t["pages"] for t in run.tasks] == [[1], [2], [3]] and "selection" not in run.job["documents"]["src"]
    # refused: pages for a source that does not take them, a mistake, a page the file does not have
    for graph, pages, said in ((_flow("1-2", window=1), {"Record": "3"}, "does not take pages from a run"),
                               (g, "60-56", "runs backwards"), (g, "45", "Page 45 was asked for, and record.pdf has 12 pages"),
                               (g, "50-", "select no page")):
        db = _Db()
        with pytest.raises(PagesError) as e:
            db.submit(graph, _doc(), pages=pages)
        assert said in str(e.value) and db.job == {} and db.tasks == []          # nothing was stored, nothing was planned


def test_windows_and_overlap_are_built_over_the_selected_pages_in_order():
    run = _Db().submit(_flow("9-10, 1-4, 20", window=3, overlap=1), _doc(24))
    assert [t["pages"] for t in run.tasks] == [[1, 2, 3], [3, 4, 9], [9, 10, 20]]
    # exactly the windows the same step would get from seven consecutive pages, with the selected pages in their places
    sel = [1, 2, 3, 4, 9, 10, 20]
    assert [t["pages"] for t in run.tasks] == [[sel[i] for i in g] for g in flows.windows(7, 3, 1)]
    whole = _Db().submit(_flow(window=3, overlap=1), _doc(7))
    assert [t["pages"] for t in whole.tasks] == [[1, 2, 3], [3, 4, 5], [5, 6, 7]]


def test_each_page_reaches_the_model_under_its_real_number_and_a_gap_is_said():
    pdf = _pdf(24)
    run = _Db().submit(_flow("9-10, 1-4, 20", window=3, overlap=1), _doc(24))
    first, gap, wide = (run.request(t, pdf) for t in run.tasks)

    def said(req: dict) -> str:
        return req["messages"][0]["parts"][-1]["text"]

    def stamps(task: dict) -> list[str]:
        """The page number written on each page of the PDF that the call carries."""
        window = asyncio.run(run.docs.window("doc_1", task["pages"], True))
        return [(p.extract_text() or "").strip() for p in PdfReader(io.BytesIO(window)).pages]

    # the PDF holds those pages of the file and no others, each marked with its own number
    assert stamps(run.tasks[1]) == ["[ORIGINAL DOCUMENT PAGE 3]", "[ORIGINAL DOCUMENT PAGE 4]", "[ORIGINAL DOCUMENT PAGE 9]"]
    assert gap["messages"][0]["parts"][0]["pages"] == [3, 4, 9] and gap["messages"][0]["parts"][0]["stamped"] is True
    # and the request says which page of the PDF is which page of the file
    assert "holds pages 3-4, 9 of \"record.pdf\" (PDF page 1 = document page 3, PDF page 2 = document page 4, PDF page 3 = document page 9)" in said(gap)
    # a window with a gap tells the model its pages are not consecutive, and which pages lie between
    assert "These pages are not consecutive: pages 5-8 of the file are not in this request." in said(gap)
    assert "pages 11-19 of the file are not in this request" in said(wide)
    assert "not consecutive" not in said(first)                                  # pages 1-3 are neighbours: nothing is added
    assert prompts.gap_note([3, 4, 9]).startswith("These pages are not consecutive: pages 5-8 of the file are")
    assert prompts.gap_note([4, 6]).startswith("These pages are not consecutive: page 5 of the file is not in this request")
    assert prompts.gap_note([1, 2, 3]) == "" and prompts.gap_note([7]) == "" and prompts.gap_note([]) == ""
    # a text window says the same (pages are selected from PDFs only, but the wording does not depend on that)
    assert "not consecutive" in prompts.closing_text("r.txt", [2, 5], "text", 0, "map", selected=True)


def test_a_source_used_as_a_reference_is_attached_as_its_selected_pages():
    g = _two_sources()
    docs = {"src": _doc(6, name="invoice.pdf"), "po": {**_doc(5, name="po.pdf"), "document_id": "doc_po"}}
    run = _Db().submit(g, docs)
    ref = run.tasks[0]["payload"]["refs"][0]
    assert ref["page_list"] == [2, 3] and ref["pages"] == 5 and ref["name"] == "po.pdf"
    req = run.request(run.tasks[0], _pdf(6))
    texts = [p["text"] for p in req["messages"][0]["parts"] if p["type"] == "text"]
    assert any('File: "po.pdf", 5 pages. Only pages 2-3 are attached (PDF page 1 = document page 2, PDF page 2 = document page 3).' in t
               for t in texts)
    files = [p for p in req["messages"][0]["parts"] if p["type"] == "file"]
    assert files[0]["pages"] == [2, 3] and files[1]["pages"] == [1, 2]            # the reference, then the window
    # the limit on a file attached to every call counts the pages that are attached, not the file's length
    long = {"src": _doc(6), "po": {**_doc(400, name="po.pdf"), "document_id": "doc_po"}}
    assert _Db().submit(g, long).tasks                                            # 2 of 400 pages: allowed
    next(n for n in g["nodes"] if n["id"] == "po")["data"]["pages"] = "1-"
    with pytest.raises(ValueError) as e:
        _Db().submit(g, long)
    assert "400 pages of po.pdf are selected" in str(e.value) and "the limit is 100 pages" in str(e.value)
    # with nothing selected a reference is described exactly as before
    plain = {"kind": "source", "label": "Purchase order", "name": "po.pdf", "pages": 5, "pdf": b"%PDF-"}
    assert prompts.reference_blocks([plain])[0]["text"] == ('Reference document. Input name: "Purchase order". File: "po.pdf", 5 pages, '
                                                            'attached in full. Cite its pages as [Purchase order p. N].')


# ------------------------------------------------------------ page numbers in results

def test_results_and_checks_use_the_files_own_page_numbers():
    run = _Db().submit(_flow("9-10, 1-4, 20", window=3, overlap=1), _doc(24))
    outputs = [dict(t, output_text=f"Seen [p. {t['pages'][-1]}].", output_data=None) for t in run.tasks]
    assert [o["pages"] for o in outputs] == [[1, 2, 3], [3, 4, 9], [9, 10, 20]]                    # what an output's items carry
    rows = _table([dict(t, output_data={"kind": "note"}) for t in run.tasks], [{"name": "kind", "type": "string"}])["rows"]
    assert [r["page"] for r in rows] == ["1-3", "3-4, 9", "9-10, 20"]                              # the Page column of a table
    assert '<item pages="3-4, 9">' in prompts.items_text([outputs[1]])                             # what a later step is told

    # Checks: a reference to a selected page is sound; a page that was not sent is neither sound nor "never referred to"
    graph = run.job["graph"]
    base = {"state": "done", "output_data": None, "output_tokens": 10, "attempts": 0, "rejections": 0, "stop_reason": "end_turn", "error": None}
    tasks = [dict(base, **{k: t[k] for k in ("task_id", "node_id", "pages", "payload")}) for t in run.tasks]
    tasks[0]["output_text"] = "The first pages hold the referral letter and the history [pp. 1-3]."
    tasks[1]["output_text"] = "A later page holds the operation note in full [p. 9], and not this one [p. 6]."
    tasks[2]["output_text"] = "The last page that was sent is the discharge letter [p. 20]."

    class Db:
        async def fetchone(self, sql: str, params: tuple = ()) -> dict:
            return {**run.job, "state": "done", "flow_name": "F", "flow_version": 1, "label": "", "submitted_at": None}

        async def fetch(self, sql: str, params: tuple = ()) -> list[dict]:
            return tasks if "FROM tasks" in sql else []

    c = asyncio.run(checks.check_job(Db(), "j"))
    assert (c["references"]["in_text"], c["references"]["in_text_sound"]) == (6, 5)
    assert [(b["page"], b["why"]) for b in c["references"]["unsound"]] == [(6, "this call was not shown that page")]
    cov = c["coverage"][0]
    assert cov["pages"] == 24 and cov["selection"] == "1-4, 9-10, 20" and cov["selected"] == 7
    assert cov["never_cited"] == [4, 10]                    # only pages that were sent can be missed

    # Two runs side by side: a page that neither run was sent is not a page "neither refers to"
    cmp = asyncio.run(checks.compare_jobs(Db(), "j", "k"))
    f = cmp["files"][0]
    assert (f["pages"], f["pages_sent"], f["both"]) == (24, 7, 5)
    assert f["neither"] == {"count": 2, "ranges": "4, 10"} and f["only_a"]["count"] == f["only_b"]["count"] == 0

    # One run selected pages and the other was sent the whole file: every page was sent to one of them
    whole = _Db().submit(_flow(window=3, overlap=1), _doc(24))

    class Mixed(Db):
        async def fetchone(self, sql: str, params: tuple = ()) -> dict:
            job = whole.job if params[0] == "whole" else run.job
            return {**job, "state": "done", "flow_name": "F", "flow_version": 1, "label": "", "submitted_at": None}

    f = asyncio.run(checks.compare_jobs(Mixed(), "j", "whole"))["files"][0]
    assert (f["pages"], f["pages_sent"]) == (24, 24) and f["neither"]["count"] == 24 - 5


# ------------------------------------------------------------ the estimate

def test_the_estimate_counts_only_the_selected_pages():
    whole = flows.estimate(_flow(window=1), 40, CFG)
    fixed = flows.estimate(_flow("1-5, 9", window=1), 40, CFG)
    assert (whole["pages"], whole["calls"]) == (40, 40) and (fixed["pages"], fixed["calls"]) == (6, 6)
    assert fixed["cost"] == pytest.approx(whole["cost"] * 6 / 40)
    assert fixed["per_node"]["src"] == {"items_out": 6, "file_pages": 40, "selection": "1-5, 9"}
    assert fixed["per_node"]["read"]["items_in"] == 6
    # the default of a source that lets the run choose, counted against the sample file's length
    assert flows.estimate(_flow("30-", caller=True, window=1), {"src": 40}, CFG)["calls"] == 11
    assert flows.estimate(_flow("30-", caller=True, window=1), {"src": 150}, CFG)["calls"] == 121
    assert flows.estimate(_flow(caller=True, window=1), {"src": 40}, CFG)["calls"] == 40             # an empty default: every page
    # a range is trimmed to the file, as a run trims it; windows are counted over the selected pages
    assert flows.estimate(_flow("36-60", window=1), 40, CFG)["calls"] == 5
    assert flows.estimate(_flow("1-4, 9-10, 20", window=3, overlap=1), 24, CFG)["calls"] == 3
    # the pages a run is about to supply replace the source's own
    assert flows.estimate(_flow("1-5", caller=True, window=1), 40, CFG, selections={"src": "7-8"})["calls"] == 2
    # a file that is not a PDF is sent whole, so every page of it is counted
    img = flows.estimate(_flow("2-3", window=1), {"src": 7}, CFG, kinds={"src": "text"}, page_tokens={"src": 400.0})
    assert img["calls"] == 7 and img["per_node"]["src"] == {"items_out": 7}
    # an estimate never refuses: pages that cannot be read, or that the file does not have, count as every page
    assert flows.estimate(_flow("60-56", window=1), 40, CFG)["calls"] == 40
    assert flows.estimate(_flow("45", window=1), 40, CFG)["calls"] == 40
    # it says so when a run on that file would be refused, in the words the run would use
    assert flows.estimate(_flow("45", window=1), 40, CFG)["per_node"]["src"]["selection_problem"] == "Page 45 was asked for, and the file has 40 pages."
    part = flows.estimate(_flow("1-5, 9", window=1), {"src": 7}, CFG)
    assert part["calls"] == 5 and part["per_node"]["src"]["selection_problem"] == "Page 9 was asked for, and the file has 7 pages."
    assert "select no page" in flows.estimate(_flow("50-", window=1), {"src": 40}, CFG)["per_node"]["src"]["selection_problem"]
    assert "runs backwards" in flows.estimate(_flow("60-56", window=1), 40, CFG)["per_node"]["src"]["selection_problem"]
    refused = flows.estimate(_flow("1-5", caller=True, window=1), {"src": 40}, CFG, selections={"src": "45"})
    assert refused["per_node"]["src"]["selection_problem"].startswith("Page 45 was asked for")       # the run's own pages too
    # nothing is said for pages a run accepts (a trimmed range is a note, not a refusal), for a file whose length
    # is not known, or for a file that is not a PDF
    for est in (fixed, flows.estimate(_flow("36-60", window=1), 40, CFG), flows.estimate(_flow("145-160", window=1), {}, CFG),
                flows.estimate(_flow("9", window=1), {"src": 7}, CFG, kinds={"src": "text"}, page_tokens={"src": 400.0})):
        assert "selection_problem" not in est["per_node"]["src"]
    assert page_selection.file_problem("1-3", 40) is None and page_selection.file_problem("", 40) is None
    assert page_selection.count("1-5, 9", 40) == 6 and page_selection.count("", 40) == 40 and page_selection.count("3, 3, 2-4", 40) == 3
    # a source attached as a reference costs its selected pages on every call
    two = flows.estimate(_two_sources(), {"src": 6, "po": 5}, CFG)
    per_page = float(CFG.models["haiku"].get("input_tokens_per_page", 1728))
    assert two["per_node"]["read"]["reference_tokens"] == pytest.approx(2 * per_page) and two["pages"] == 4


# ------------------------------------------------------------ nothing set: exactly as before

def test_a_flow_with_nothing_set_behaves_exactly_as_before():
    # the job keeps the same five facts about each file, and nothing else
    before = {k: _doc(12).get(k) for k in ("document_id", "name", "pages", "kind", "page_tokens")}
    for specs in (None, {}, {"src": ""}, flows.resolve_pages(_flow())):
        assert planner.select_documents(_flow(), {"src": {**_doc(12), "extra": 1}}, specs) == {"src": before}
    # every page is one item, in order
    assert planner.source_items(before, "src") == [{"pages": [p], "task_id": None, "src": "src"} for p in range(1, 13)]
    run = _Db().submit(_flow(window=4, overlap=1), _doc(12))
    assert [t["pages"] for t in run.tasks] == [[i + 1 for i in g] for g in flows.windows(12, 4, 1)]
    assert run.job["pages"] == 12 and run.job["documents"] == {"src": before} and run.steps["src"]["items_in"] == 12
    assert run.submitted == {"flow": "F", "document": "record.pdf", "pages": 12, "priority": "interactive", "label": "",
                             "documents": {"src": {"name": "record.pdf", "pages": 12}}}
    assert all("page_list" not in r for t in run.tasks for r in t["payload"]["refs"])
    # a request is word for word what it was: no note is added, even where a filter left pages that are not neighbours
    step = flows.step_data(_flow()["nodes"][1])
    args = dict(step=step, model="haiku", doc_name="record.pdf", pdf=_pdf(2), sources=[], instruction="map", max_tokens=300)
    old = prompts.build_request(CFG, pages=[3, 9], **args)
    text = old["messages"][0]["content"][-1]["text"]
    assert text == ('The document above holds pages 3, 9 of "record.pdf" (PDF page 1 = document page 3, PDF page 2 = document page 9). '
                    "Use the document page numbers when you cite. Follow your instructions now.")
    assert prompts.build_request(CFG, pages=[3, 4], selected=True, **args) == prompts.build_request(CFG, pages=[3, 4], **args)
    assert json.dumps(prompts.build_request(CFG, pages=[3, 9], selected=True, **args)) != json.dumps(old)
    assert base64.standard_b64decode(old["messages"][0]["content"][0]["source"]["data"]) == args["pdf"]
    # the estimate of a flow that sets nothing is the same whatever is said about kinds and selections
    g = medical_flow()
    assert flows.estimate(g, 150, CFG) == flows.estimate(g, 150, CFG, kinds={}, selections={})
    assert flows.estimate(_flow(), 40, CFG)["per_node"]["src"] == {"items_out": 40}
    # the sample flows set no pages
    assert all(flows.source_pages(n)["mode"] == "all" for n in flows.sources(g))


# ------------------------------------------------------------ the client's --pages

def test_the_client_reads_pages_for_one_file_or_by_input_and_refuses_a_mix():
    import sys
    sys.path.insert(0, str(ROOT / "client"))
    try:
        from docengine_client import parse_pages
    finally:
        sys.path.remove(str(ROOT / "client"))
    assert parse_pages([]) is None and parse_pages(["1-5, 9"]) == "1-5, 9"
    assert parse_pages(["Invoice=1-2", "Purchase order=3-"]) == {"Invoice": "1-2", "Purchase order": "3-"}
    for mixed in (["1-5", "Invoice=1-2"], ["1-5", "7-9"]):
        with pytest.raises(SystemExit) as stop:
            parse_pages(mixed)
        assert "give the pages once" in str(stop.value)
