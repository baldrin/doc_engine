"""The MCP server's tools (client/docengine_mcp.py), without MCP and without an engine: what they send on, what
they give back, and which files they refuse to touch."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
import docengine_mcp as M  # noqa: E402
from docengine_client import Refused  # noqa: E402


class FakeEngine:
    def __init__(self):
        self.submitted, self.states = [], ["running", "running", "done"]

    def flows(self):
        return [{"name": "Sort faxes", "description": "", "version": 2, "flow_id": "flow_1", "submit_url": "http://x",
                 "files": [{"name": "Fax", "page_selection": "caller", "selected_pages": ""}],
                 "values": [{"name": "Tone", "type": "text", "required": False, "default": "plain", "description": ""}],
                 "outputs": [{"name": "Note", "format": "text", "step": "Write", "result": "text"}]}]

    def describe(self, flow):
        if flow != "sort-faxes":
            raise Refused(404, "flow_not_found", f'No published flow is named "{flow}".')
        return {**self.flows()[0], "results_example": {"outputs": []}}

    def submit(self, flow, files, values=None, priority="interactive", label=None, pages=None):
        self.submitted.append((flow, files, values, priority, label, pages))
        return {"job_id": "job_1", "status": "queued", "flow": "Sort faxes", "flow_version": 2}

    def status(self, job_id, timeout=None):
        s = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return {"job_id": job_id, "status": s, "flow": "Sort faxes", "flow_version": 2, "error": None, "notes": [],
                "progress": {"steps_done": 1, "steps_total": 2, "calls_done": 3, "calls_planned": 4,
                             "switches": [{"switch": "Urgent?", "status": "waiting"}]}}

    def results(self, job_id):
        return {"job_id": job_id, "flow": "Sort faxes", "flow_version": 2, "switches": [],
                "outputs": [{"name": "Note", "format": "text", "text": "x" * 50, "skipped": False,
                             "items": [{"pages": [1], "text": "x" * 50, "data": None, "truncated": True}]},
                            {"name": "Rows", "format": "table", "text": "", "skipped": True, "reason": "no pages", "items": [],
                             "table": {"columns": ["page", "drug"], "rows": [{"page": "1", "drug": "A"}] * 250}}]}


@pytest.fixture
def box(tmp_path):
    root = tmp_path / "inbox"
    root.mkdir()
    (root / "fax.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "secret.txt").write_text("not for sending")
    (root / "link.pdf").symlink_to(tmp_path / "secret.txt")
    eng = FakeEngine()
    return M.Tools(eng, root), eng, root


def test_flows_are_described_for_an_agent(box):
    tools, _, _ = box
    (f,) = tools.list_flows()
    assert f["name"] == "Sort faxes" and "flow_id" not in f and "submit_url" not in f
    assert f["files"] == [{"input": "Fax", "pages": 'the caller may choose pages, for example "1-5, 9". Without a choice, every page is sent'}]
    assert f["outputs"] == [{"name": "Note", "format": "text", "result": "text"}]
    assert "results_example" in tools.describe_flow("sort-faxes") and "results_example" not in f
    with pytest.raises(M.Problem, match="No published flow"):
        tools.describe_flow("nope")


def test_only_files_inside_the_folder_are_sent(box):
    tools, eng, root = box
    out = tools.run_flow("sort-faxes", {"Fax": "fax.pdf"}, {"Tone": "plain"}, "1-2", "a label")
    assert out["job_id"] == "job_1" and eng.submitted[-1] == ("sort-faxes", {"Fax": str(root.resolve() / "fax.pdf")}, {"Tone": "plain"},
                                                               "interactive", "a label", "1-2")
    tools.run_flow("sort-faxes", {"Fax": str(root / "fax.pdf")})          # a full path inside the folder is the same file
    tools.run_flow("sort-faxes", {"Fax": "doc_abc123"})                   # a file the engine already holds
    assert eng.submitted[-1][1] == {"Fax": "doc_abc123"}
    sent = len(eng.submitted)
    for bad, said in [("../secret.txt", "outside the folder"), (str(root.parent / "secret.txt"), "outside the folder"),
                      ("link.pdf", "outside the folder"), ("missing.pdf", "There is no file"), ("", "must be a path")]:
        with pytest.raises(M.Problem, match=said):
            tools.run_flow("sort-faxes", {"Fax": bad})
    with pytest.raises(M.Problem, match="priority"):
        tools.run_flow("sort-faxes", {"Fax": "fax.pdf"}, priority="urgent")
    with pytest.raises(M.Problem, match='"files" as an object'):
        tools.run_flow("sort-faxes", {})
    assert len(eng.submitted) == sent                                     # a refused request starts no job


def test_without_a_folder_no_file_on_this_machine_is_read_or_written(box, tmp_path):
    _, eng, root = box
    tools = M.Tools(eng)
    with pytest.raises(M.Problem, match="No folder is set"):
        tools.run_flow("sort-faxes", {"Fax": str(root / "fax.pdf")})
    with pytest.raises(M.Problem, match="No folder is set"):
        tools.job_results("job_1", save_to=str(tmp_path / "out"))
    assert tools.run_flow("sort-faxes", {"Fax": "doc_abc123"})["job_id"] == "job_1" and not (tmp_path / "out").exists()
    with pytest.raises(M.Problem, match="not a folder"):
        M.Tools(eng, tmp_path / "nowhere")


def test_a_file_id_that_is_also_a_file_here_is_not_sent(box, tmp_path, monkeypatch):
    tools, eng, _ = box
    monkeypatch.chdir(tmp_path)
    (tmp_path / "doc_abc").write_text("a file outside the folder whose name looks like an id")
    with pytest.raises(M.Problem, match="also the name of a file"):
        tools.run_flow("sort-faxes", {"Fax": "doc_abc"})
    assert eng.submitted == []


def test_status_waits_until_the_job_ends_and_no_longer_than_asked(box):
    tools, eng, _ = box
    naps = []
    st = tools.job_status("job_1", wait_seconds=30, sleep=naps.append)
    assert st["status"] == "done" and st["finished"] is True and len(naps) == 2 and "switches" not in st
    eng.states = ["running"]
    st = tools.job_status("job_1", sleep=naps.append)                     # no wait asked for: one look
    assert st["status"] == "running" and st["finished"] is False and len(naps) == 2
    assert st["progress"] == {"steps_done": 1, "steps_total": 2, "calls_done": 3, "calls_planned": 4}
    with pytest.raises(M.Problem, match="wait_seconds"):
        tools.job_status("job_1", wait_seconds="soon")


def test_results_are_cut_to_size_and_say_so(box):
    tools, _, root = box
    res = tools.job_results("job_1", max_chars=10, save_to="out")
    note, rows = res["outputs"]
    assert note["text"] == "x" * 10 and "10 of 50" in note["text_cut"] and "cut short by the model" in note["warning"]
    # The table is held to max_chars too: rows stop once their cells add up to it, and at least one is sent.
    assert rows["skipped"] is True and rows["reason"] == "no pages"
    assert 1 <= len(rows["table"]["rows"]) < M.MAX_ROWS and "of 250 rows" in rows["table_cut"]
    full = tools.job_results("job_1")["outputs"][1]
    assert len(full["table"]["rows"]) == M.MAX_ROWS and "first 200 of 250 rows" in full["table_cut"]
    assert sorted(Path(p).name for p in res["saved"]) == ["Note.md", "Rows.csv", "results.json"]
    assert all(Path(p).parent == root.resolve() / "out" / "job_1" for p in res["saved"])
    assert [o["name"] for o in tools.job_results("job_1", output="rows")["outputs"]] == ["Rows"]
    with pytest.raises(M.Problem, match='no output named "Other"'):
        tools.job_results("job_1", output="Other")
    with pytest.raises(M.Problem, match="outside the folder"):
        tools.job_results("job_1", save_to="../out")


def test_the_token_is_never_in_what_the_tools_return(box, monkeypatch):
    from docengine_client import Engine
    eng = Engine("http://127.0.0.1:9", "tok-SECRET", timeout=1)          # nothing listens here
    tools = M.Tools(eng)
    with pytest.raises(M.Problem) as e:
        tools.list_flows()
    assert "tok-SECRET" not in str(e.value) and "could not reach" in str(e.value)
    # Every tool, against an engine that cannot be reached: none of the refusals holds the token.
    asked = [lambda: tools.describe_flow("sort-faxes"), lambda: tools.run_flow("sort-faxes", {"Fax": "doc_abc123"}),
             lambda: tools.job_status("job_1"), lambda: tools.job_results("job_1"), lambda: tools.cancel_job("job_1")]
    for ask in asked:
        with pytest.raises(M.Problem) as e:
            ask()
        assert "tok-SECRET" not in str(e.value)


def test_the_token_is_not_in_a_refusal_the_engine_sends_back_or_in_any_result(box):
    """An engine that answers: its refusals are passed on in words, and neither they nor any result holds the token."""
    import http.server
    import json as _json
    import threading
    from docengine_client import Engine

    class Handler(http.server.BaseHTTPRequestHandler):
        def _reply(self) -> None:
            # What the engine was sent is said back, as a careless server might, apart from the token itself.
            body = _json.dumps({"error": f"No published flow is named here. You asked for {self.path}.", "code": "flow_not_found"}).encode()
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_POST = _reply

        def log_message(self, *args) -> None:
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        tools = M.Tools(Engine(f"http://127.0.0.1:{server.server_port}", "tok-SECRET", timeout=5))
        for ask in (tools.list_flows, lambda: tools.describe_flow("x"), lambda: tools.job_status("job_1"),
                    lambda: tools.job_results("job_1"), lambda: tools.cancel_job("job_1")):
            with pytest.raises(M.Problem) as e:
                ask()
            assert "tok-SECRET" not in str(e.value) and "No published flow" in str(e.value)
    finally:
        server.shutdown()
    held, _, _ = box
    for out in (held.list_flows(), held.describe_flow("sort-faxes"), held.job_status("job_1"), held.job_results("job_1")):
        assert "tok-SECRET" not in _json.dumps(out, default=str)


def test_a_refusal_reaches_the_agent_in_words():
    """Through the MCP package itself, when it is installed: a refused call comes back as an error the agent can
    read, with the reason, not as a crash with the reason withheld."""
    pytest.importorskip("mcp.server.mcpserver", reason="the mcp package is not installed")
    import asyncio
    from mcp import Client

    async def go():
        async with Client(M.build(M.Tools(FakeEngine()))) as c:
            names = sorted(t.name for t in (await c.list_tools()).tools)
            bad = await c.call_tool("run_flow", {"flow": "sort-faxes", "files": {"Fax": "/etc/hosts"}})
            good = await c.call_tool("run_flow", {"flow": "sort-faxes", "files": {"Fax": "doc_abc123"}})
            return names, bad, good
    names, bad, good = asyncio.run(go())
    assert names == ["cancel_job", "describe_flow", "job_results", "job_status", "list_flows", "run_flow"]
    assert bad.is_error and "No folder is set" in "".join(getattr(b, "text", "") for b in bad.content)
    assert not good.is_error and "job_1" in "".join(getattr(b, "text", "") for b in good.content)
