"""End-to-end check against the fake gateway. Not collected by pytest; run it directly:

    python tests/e2e.py            # all checks, a few minutes
    python tests/e2e.py --keep     # leave the test schema in place afterwards

It needs a reachable Postgres (the same PG* variables or settings the application uses) and nothing else.
It starts its own fake gateway and its own copy of the application on free ports, and keeps its tables in a
separate schema (`de_e2e`), so a development database is not touched.

Nothing here says anything about the real gateway. It shows that the code still does what it did.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import psycopg
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from doc_engine.config import load_config, postgres_conninfo  # noqa: E402

SCHEMA = "de_e2e"
PY = sys.executable
results: list[tuple[bool, str]] = []
procs: list[subprocess.Popen] = []


class Reply:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code, self.text = status, body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}: {self.text[:300]}")


class Http:
    """A few lines of urllib, so the check needs no package the application does not."""

    def __init__(self, base_url: str, timeout: float = 60) -> None:
        self.base, self.timeout = base_url, timeout

    def _send(self, method: str, path: str, body=None, params: dict | None = None) -> Reply:
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return Reply(r.status, r.read())
        except urllib.error.HTTPError as e:
            return Reply(e.code, e.read())

    def get(self, path: str, params: dict | None = None) -> Reply:
        return self._send("GET", path, params=params)

    def post(self, path: str, json=None) -> Reply:  # noqa: A002
        return self._send("POST", path, body=json)

    def put(self, path: str, json=None) -> Reply:  # noqa: A002
        return self._send("PUT", path, body=json)

    def delete(self, path: str) -> Reply:
        return self._send("DELETE", path)

    def upload(self, path: str, data: bytes, params: dict | None = None) -> Reply:
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return Reply(r.status, r.read())
        except urllib.error.HTTPError as e:
            return Reply(e.code, e.read())


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def check(ok: bool, what: str, detail: str = "") -> bool:
    results.append((bool(ok), what))
    print(("  ok    " if ok else "  FAIL  ") + what + (f"   [{detail}]" if detail and not ok else ""), flush=True)
    return bool(ok)


def start(cmd: list[str], env: dict, log: Path) -> subprocess.Popen:
    p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log.open("w"), stderr=subprocess.STDOUT)
    procs.append(p)
    return p


def stop(p: subprocess.Popen, hard: bool = False) -> None:
    if p.poll() is None:
        p.send_signal(signal.SIGKILL if hard else signal.SIGTERM)
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()
    if p in procs:
        procs.remove(p)


def wait_http(url: str, seconds: float = 40) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if Http(url, 2).get("").status_code < 500:
                return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


class App:
    def __init__(self, base: str, conninfo: dict) -> None:
        self.base = base
        self.http = Http(base)
        self.pg = psycopg.connect(**conninfo, options=f"-c search_path={SCHEMA}", autocommit=True)

    def sql(self, q: str, *args) -> list[tuple]:
        return self.pg.execute(q, args).fetchall()

    def sample_files(self, flow_id: str) -> dict[str, str]:
        """The sample file each source of a sample flow names, as the Activity screen prefills them."""
        graph = self.http.get(f"/api/flows/{flow_id}/runnable").json()["graph"]
        return {n["id"]: n["data"]["default_document"] for n in graph["nodes"]
                if n["type"] == "source" and n["data"].get("default_document")}

    def submit(self, flow_id: str, count: int = 1, bulk: int = 0, **extra) -> list[str]:
        r = self.http.post("/api/jobs", json={"flow_id": flow_id, "count": count, "bulk_count": bulk,
                                              "documents": self.sample_files(flow_id),
                                              "confirm_saturation": True, **extra})
        r.raise_for_status()
        return r.json()["job_ids"]

    def wait_jobs(self, ids: list[str], seconds: float = 240) -> list[dict]:
        end = time.time() + seconds
        while True:
            jobs = [self.http.get(f"/api/jobs/{j}", params={"events": "false"}).json() for j in ids]
            if all(j["state"] in ("done", "failed", "cancelled") for j in jobs) or time.time() > end:
                return jobs
            time.sleep(0.5)

    def until(self, ready, seconds: float = 20) -> bool:
        """Waits for a state, not for a fixed time: True as soon as ready() is, False when the time runs out."""
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return True
            time.sleep(0.05)
        return bool(ready())

    def steps_exact(self, ids: list[str]) -> bool:
        """Every step of every job finished exactly its planned number of tasks."""
        rows = self.sql("SELECT count(*) FROM job_steps WHERE job_id = ANY(%s) AND tasks_done <> tasks_total", ids)
        return rows[0][0] == 0


def problems_of(a: "App", graph: dict) -> list[dict]:
    """What Validate says of a graph, without the one warning that every flow drawn here by hand gets: that its
    steps are not told to ignore instructions found in documents. That warning has checks of its own."""
    said = a.http.post("/api/validate", json={"graph": graph}).json()["problems"]
    return [p for p in said if "instructions found in documents" not in p["message"]]


def switch_graph(op: str = "equals", starve: bool = False) -> dict:
    """A small flow with a switch whose path is known in advance, whatever the fake gateway answers.

    Decide can only answer URGENT (its field allows one value), so the rule "route equals URGENT" is always met
    and "route not_equals URGENT" never is. With `starve`, a filter before Decide keeps nothing, so Decide
    does not run and the switch has nothing to test. Yes is on the path Urgent, No on Everything else, and Join
    references both."""
    def step(nid: str, title: str, y: int, x: int, fields: list[dict] | None = None) -> dict:
        out = {"type": "schema", "fields": fields} if fields else {"type": "text", "fields": []}
        return {"id": nid, "type": "step", "position": {"x": x, "y": y}, "data": {
            "title": title, "model": "haiku", "max_tokens": 200, "expected_output": 40, "thinking": "off",
            "system": "Answer briefly.", "instructions": "Do the step.", "output": out}}

    def out(nid: str, title: str, y: int) -> dict:
        return {"id": nid, "type": "output", "position": {"x": 1500, "y": y}, "data": {"title": title, "format": "text"}}

    into_decide = ({"instruction": "filter", "rule": {"field": "kind", "op": "equals", "value": "NEVER"}} if starve
                   else {"instruction": "reduce"})
    return {"inputs": [], "nodes": [
        {"id": "src", "type": "source", "position": {"x": 0, "y": 200}, "data": {"title": "File", "default_document": "doc_sample_trade_po"}},
        step("first", "First", 200, 300, [{"name": "kind", "type": "enum", "values": ["A"]}]),
        step("decide", "Decide", 200, 600, [{"name": "route", "type": "enum", "values": ["URGENT"]}]),
        {"id": "switch", "type": "switch", "position": {"x": 900, "y": 200},
         "data": {"title": "Urgent?", "mode": "document", "paths": [
             {"id": "urgent", "name": "Urgent", "rule": {"field": "route", "op": op, "value": "URGENT"}, "over": "any"}]}},
        step("yes", "Yes", 60, 1200), step("no", "No", 340, 1200), step("join", "Join", 520, 1200),
        out("o_yes", "Yes out", 60), out("o_no", "No out", 340), out("o_join", "Join out", 520),
    ], "edges": [
        {"id": "e1", "source": "src", "target": "first", "data": {"instruction": "map", "window": 1, "overlap": 0}},
        {"id": "e2", "source": "first", "target": "decide", "data": into_decide},
        {"id": "e3", "source": "decide", "target": "switch", "data": {}},
        {"id": "e4", "source": "switch", "target": "yes", "data": {"exit": "urgent", "instruction": "reduce"}},
        {"id": "e5", "source": "switch", "target": "no", "data": {"exit": "else", "instruction": "reduce"}},
        {"id": "e6", "source": "first", "target": "join", "data": {"instruction": "reduce"}},
        {"id": "e7", "source": "yes", "target": "join", "data": {"role": "reference"}},
        {"id": "e8", "source": "no", "target": "join", "data": {"role": "reference"}},
        {"id": "e9", "source": "yes", "target": "o_yes", "data": {}},
        {"id": "e10", "source": "no", "target": "o_no", "data": {}},
        {"id": "e11", "source": "join", "target": "o_join", "data": {}},
    ]}


def one_step(system: str, fields: list[dict] | None = None, model: str = "haiku", thinking: str = "off",
             max_tokens: int = 200) -> dict:
    """File -> Ask -> Answer: one call that reads the whole of a small sample file."""
    out = {"type": "schema", "fields": fields} if fields else {"type": "text", "fields": []}
    return {"inputs": [], "nodes": [
        {"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": {"title": "File", "default_document": "doc_sample_trade_po"}},
        {"id": "ask", "type": "step", "position": {"x": 300, "y": 0}, "data": {
            "title": "Ask", "model": model, "max_tokens": max_tokens, "expected_output": 40, "thinking": thinking,
            "system": system, "instructions": "Do the step.", "output": out}},
        {"id": "out", "type": "output", "position": {"x": 600, "y": 0}, "data": {"title": "Answer", "format": "text"}}],
        "edges": [{"id": "e1", "source": "src", "target": "ask", "data": {"instruction": "reduce"}},
                  {"id": "e2", "source": "ask", "target": "out", "data": {}}]}


def fixes_2026_12_23(a: "App", conninfo: dict, gw_port: int, st_job: str, stored: list[int]) -> None:
    """Checks for the fixes of 2026-12-23, each named by the finding it closes."""
    import threading
    print("fixes of 2026-12-23")

    def run(graph: dict, name: str) -> tuple[dict, list[tuple]]:
        r = a.http.post("/api/jobs", json={"graph": graph, "flow_name": name, "document_id": "doc_sample_trade_po"})
        jid = r.json()["job_ids"][0] if r.status_code == 200 else ""
        job = a.wait_jobs([jid])[0] if jid else {"error": r.text[:200]}
        return job, (a.sql("SELECT outcome, count(*) FROM calls WHERE job_id = %s GROUP BY 1 ORDER BY 1", jid) if jid else [])

    # R21. Thinking that uses every output token leaves no answer. The call is not sent again, and the job's
    # error says what to change.
    job, calls = run(one_step("FAKE_THINK_ALL Answer briefly.", thinking="high"), "Thought too long")
    check(job.get("state") == "failed" and "before it wrote an answer, on thinking" in str(job.get("error"))
          and "Raise Max output tokens" in str(job.get("error")) and calls == [("empty", 1)],
          "a reply with no answer because thinking used the limit fails the job with advice, and is not sent again",
          f"{job.get('state')} {str(job.get('error'))[:240]} {calls}")

    # V98. A reply that is not the JSON asked for is sent again; when it never is, the job fails and says why.
    kind = [{"name": "kind", "type": "enum", "values": ["A"]}]
    job, calls = run(one_step("FAKE_BAD_JSON_ONCE Answer briefly.", kind), "Bad once")
    check(job.get("state") == "done" and calls == [("invalid", 1), ("ok", 1)],
          "a structured reply that is not valid JSON is asked for again, and the job finishes", f"{job.get('state')} {job.get('error')} {calls}")
    job, calls = run(one_step("FAKE_BAD_JSON Answer briefly.", kind), "Bad always")
    check(job.get("state") == "failed" and "did not match the output schema" in str(job.get("error")) and calls == [("invalid", 3)],
          "one that is never valid JSON fails the job after its attempts, with words that say so",
          f"{job.get('state')} {str(job.get('error'))[:200]} {calls}")

    # V99, V100. The fake gateway refuses what a real endpoint refuses.
    def gateway(body: dict, token: str | None = "x") -> int:
        req = urllib.request.Request(f"http://127.0.0.1:{gw_port}/v1/messages", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
    ask = {"model": "system.ai.claude-haiku-5-5", "max_tokens": 5, "messages": [{"role": "user", "content": "hello"}]}
    bad_pdf = {**ask, "messages": [{"role": "user", "content": [
        {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "bm90IGEgcGRm"}}]}]}
    got = [gateway(ask), gateway(ask, None), gateway({**ask, "model": "system.ai.no-such-model"}),
           gateway({k: v for k, v in ask.items() if k != "max_tokens"}), gateway(bad_pdf)]
    check(got == [200, 401, 404, 400, 400],
          "the fake gateway refuses a request with no token, an unknown model, no max_tokens, or a file that is not a PDF", str(got))

    # R189, R30, R244. The model is paused for the length of these, so nothing of the job below is sent.
    a.sql("UPDATE quota SET hold_until = clock_timestamp() + interval '10 minutes' WHERE model = 'haiku' RETURNING 1")
    other = psycopg.connect(**conninfo, options=f"-c search_path={SCHEMA}")       # a second session, with a transaction open
    try:
        r = a.http.post("/api/jobs", json={"graph": one_step("Answer briefly."), "flow_name": "Held", "document_id": "doc_sample_trade_po"})
        jid = r.json()["job_ids"][0]
        a.until(lambda: a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND state = 'ready'", jid)[0][0] == 1, 10)
        said = a.sql("SELECT de_admit('e2e-check', 900)")[0][0]
        check(said.get("kind") == "held" and 0 < float(said.get("wait_s") or 0) <= 1.0,
              "while a model is paused, the dispatcher is told to look again within a second", str(said)[:200])
        # A cancel holds the job's row and then waits for the job's calls. Admission must not wait for that row
        # while it holds the quota rows: it passes the call over and answers at once.
        other.execute("SELECT 1 FROM jobs WHERE job_id = %s FOR UPDATE", (jid,))
        a.pg.execute("SET statement_timeout = '5s'")
        t0 = time.time()
        try:
            said = a.sql("SELECT de_admit('e2e-check', 900)")[0][0]
        except psycopg.Error as e:
            said = {"error": str(e).strip()[:120]}
        took = time.time() - t0
        a.pg.execute("RESET statement_timeout")
        other.rollback()
        check(said.get("reason") == "job_busy" and took < 3,
              "admission does not wait for a job whose row is locked: the call is passed over and tried again", f"{said} after {took:.1f} s")
        # The job has ended and one of its calls is still ready, as when a call is returned to the queue in the
        # moment its job is cancelled. It is not sent: admission cancels it.
        a.sql("UPDATE jobs SET state = 'cancelled', finished_at = clock_timestamp() WHERE job_id = %s RETURNING 1", jid)
        a.until(lambda: a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND state = 'ready'", jid)[0][0] == 0, 10)
        left = a.sql("SELECT state, count(*) FROM tasks WHERE job_id = %s GROUP BY 1", jid)
        check(left == [("cancelled", 1)] and a.sql("SELECT count(*) FROM calls WHERE job_id = %s", jid)[0][0] == 0,
              "a call left ready after its job ended is cancelled by admission and never sent", str(left))
    finally:
        other.close()
        a.sql("UPDATE quota SET hold_until = NULL WHERE model = 'haiku' RETURNING 1")

    # R124. Another process starting with other settings can remove a model's quota row. A job that uses the
    # model puts the row back when its calls are planned, so they are not left waiting for ever.
    gone = a.sql("DELETE FROM quota WHERE model = 'opus' RETURNING 1")
    job, calls = run(one_step("Answer briefly.", model="opus"), "Row put back")
    check(len(gone) == 1 and job.get("state") == "done" and a.sql("SELECT count(*) FROM quota WHERE model = 'opus'")[0][0] == 1,
          "a job on a model whose quota row was removed puts the row back and runs", f"{len(gone)} {job.get('state')} {job.get('error')}")

    # R71. A file removed through another instance is not shown from this one's memory.
    page = urllib.request.urlopen(f"{a.base}/api/documents/doc_sample_trade_po/pages/1", timeout=30).read()
    up = a.http.upload("/api/documents", page, {"name": "e2e removed elsewhere.pdf"})
    fid = up.json().get("document_id", "")
    first = a.http.get(f"/api/documents/{fid}/pages/1").status_code          # now in this process's memory
    a.sql("DELETE FROM documents WHERE document_id = %s RETURNING 1", fid)   # as another instance would remove it
    after = [a.http.get(f"/api/documents/{fid}/pages/1").status_code, a.http.get(f"/api/v1/files/{fid}/pages/1").status_code]
    check(first == 200 and after == [404, 404], "a page of a file that was removed elsewhere is no longer shown", f"{first} {after}")

    # V113. Removing a file: one nothing uses is removed, a sample is refused, and so is one a waiting job uses.
    spare = a.http.upload("/api/documents", page, {"name": "e2e spare.pdf"}).json().get("document_id", "")
    used = a.http.upload("/api/documents", page, {"name": "e2e in use.pdf"}).json().get("document_id", "")
    a.sql("UPDATE quota SET hold_until = clock_timestamp() + interval '10 minutes' WHERE model = 'haiku' RETURNING 1")
    try:
        graph = one_step("Answer briefly.")
        graph["nodes"][0]["data"].pop("default_document")
        waiting = a.http.post("/api/jobs", json={"graph": graph, "flow_name": "Uses a file", "document_id": used}).json()["job_ids"][0]
        got = [a.http.delete(f"/api/documents/{spare}").status_code, a.http.delete("/api/documents/doc_sample_trade_po").status_code,
               a.http.delete(f"/api/documents/{used}").status_code, a.http.delete("/api/documents/doc_not_there").status_code]
        kept = a.sql("SELECT count(*) FROM documents WHERE document_id = ANY(%s)", [spare, used, "doc_sample_trade_po"])[0][0]
        check(got[0] == 200 and got[1] == 400 and got[2] in (400, 409) and got[3] == 404 and kept == 2,
              "an unused file is removed; a sample, a file a waiting job uses and an unknown file are each refused", f"{got} kept {kept}")
        # V117. A caller cancels its job through the public endpoint.
        r = a.http.post(f"/api/v1/jobs/{waiting}/cancel")
        r2 = a.http.post("/api/v1/jobs/job_not_there/cancel")
        check(r.status_code == 200 and r.json().get("status") == "cancelled" and a.wait_jobs([waiting], 20)[0]["state"] == "cancelled"
              and r2.status_code == 404 and r2.json().get("code") == "job_not_found",
              "a job is cancelled through the public endpoint, and an unknown job is not found", f"{r.status_code} {r.text[:120]} {r2.status_code}")
    finally:
        a.sql("UPDATE quota SET hold_until = NULL WHERE model = 'haiku' RETURNING 1")

    # V112. Saving a flow: a save that follows an older save is refused, and an empty canvas from a screen that
    # never loaded the flow does not replace a draft that has blocks.
    made = a.http.post("/api/flows", json={"name": "e2e save", "graph": one_step("Answer briefly.")}).json()
    fl = made["flow_id"]
    rev = a.http.get(f"/api/flows/{fl}").json().get("revision", 0)
    ok1 = a.http.put(f"/api/flows/{fl}", json={"name": "e2e save 2", "graph": one_step("Answer."), "revision": rev})
    stale = a.http.put(f"/api/flows/{fl}", json={"name": "e2e save 3", "graph": one_step("Other."), "revision": rev})
    empty = a.http.put(f"/api/flows/{fl}", json={"graph": {"nodes": [], "edges": []}})
    now = a.http.get(f"/api/flows/{fl}").json()
    check(ok1.status_code == 200 and stale.status_code == 409 and stale.json().get("code") == "changed_elsewhere"
          and empty.status_code == 409 and now["name"] == "e2e save 2" and len(now["graph"]["nodes"]) == 3,
          "a save that follows an older save is refused, and so is an empty canvas over a draft with blocks",
          f"{ok1.status_code} {stale.status_code} {empty.status_code} {now['name']}")

    # V118. Discarding a draft puts back the saved version: its name and its blocks.
    a.http.post(f"/api/flows/{fl}/versions").raise_for_status()
    saved = a.http.get(f"/api/flows/{fl}").json()
    a.http.put(f"/api/flows/{fl}", json={"name": "e2e edited", "graph": one_step("Changed after saving."), "revision": saved["revision"]}).raise_for_status()
    edited = a.http.get(f"/api/flows/{fl}").json()
    r = a.http.post(f"/api/flows/{fl}/discard", json={"revision": edited["revision"]})
    back = a.http.get(f"/api/flows/{fl}").json()
    system = lambda f: next(n["data"]["system"] for n in f["graph"]["nodes"] if n["id"] == "ask")       # noqa: E731
    check(r.status_code == 200 and system(edited) == "Changed after saving." and system(back) == "Answer."
          and back["name"] == "e2e save 2" and back["version"] == saved["version"],
          "discarding a draft puts back the name and the blocks of the saved version", f"{r.status_code} {back['name']} {system(back)}")

    # V61. Two flows of one name, each with a saved version and nothing changed since, published at the same
    # moment: one is published and the other refused.
    twins = []
    for _ in range(2):
        t = a.http.post("/api/flows", json={"name": "e2e twin", "graph": one_step("Answer briefly.")}).json()["flow_id"]
        a.http.post(f"/api/flows/{t}/versions").raise_for_status()
        twins.append(t)
    got2: dict[str, int] = {}
    threads = [threading.Thread(target=lambda t=t: got2.__setitem__(t, Http(a.base).post(f"/api/flows/{t}/publish").status_code)) for t in twins]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    live = a.sql("SELECT count(*) FROM flows WHERE flow_id = ANY(%s) AND published_version IS NOT NULL", twins)[0][0]
    check(sorted(got2.values()) == [200, 400] and live == 1,
          "of two flows of one name published at the same moment without a change, one is refused", f"{got2} published {live}")
    for t in twins + [fl]:
        a.http.delete(f"/api/flows/{t}")

    # V63. GET on the address that starts a job is the wrong method, not a flow that does not exist.
    r = a.http.get("/api/v1/flows/contract-file-review/jobs")
    r2 = a.http.get("/api/v1/flows/no-such-flow/jobs")
    check(r.status_code == 405 and r.json().get("code") == "method_not_allowed" and r2.status_code == 404 and r2.json().get("code") == "flow_not_found",
          "GET on a flow's job-start address answers 405, and 404 when there is no such flow", f"{r.status_code} {r.text[:120]} {r2.status_code}")

    # V37, V59. A NUL character in a request body cannot be stored. It is refused with a reason, in the shape
    # every refusal of the public endpoint has, and no job is made.
    before = a.sql("SELECT count(*) FROM jobs")[0][0]
    graph_ = a.http.get("/api/flows/flow_sample_contract").json()["graph"]
    titles_ = {n_["id"]: (n_.get("data") or {}).get("title") for n_ in graph_["nodes"]}
    files_ = {titles_[k_]: v_ for k_, v_ in a.sample_files("flow_sample_contract").items()}
    r = a.http.post("/api/v1/flows/contract-file-review/jobs", json={"files": files_, "label": "night\u0000run"})
    r2 = a.http.post("/api/jobs", json={"flow_id": "flow_sample_contract", "documents": a.sample_files("flow_sample_contract"), "label": "night\u0000run"})
    check(r.status_code == 400 and r.json().get("code") == "invalid_request" and "NUL" in r.json().get("error", "")
          and r2.status_code == 400 and a.sql("SELECT count(*) FROM jobs")[0][0] == before,
          "a NUL character in a request body is refused with a reason, and no job is made", f"{r.status_code} {r.text[:160]} {r2.status_code} {r2.text[:120]}")

    # R99. A request to the screens' routes that a browser says came from another site is refused.
    req = urllib.request.Request(f"{a.base}/api/jobs/{st_job}/cancel", data=b"", method="POST", headers={"Sec-Fetch-Site": "cross-site"})
    try:
        urllib.request.urlopen(req, timeout=30)
        crossed = 200
    except urllib.error.HTTPError as e:
        crossed = e.code
    check(crossed == 403, "a POST to the screens' routes from another site is refused", str(crossed))

    # R53. Each event of the stream carries its id, so a browser that reconnects by itself says where it had got
    # to (Last-Event-ID) and is sent what follows, not everything since the page was opened.
    def frames(headers: dict, upto: int) -> tuple[list[int], list[int]]:
        marks, ids = [], []
        req_ = urllib.request.Request(f"{a.base}/api/stream?job_id={st_job}&after=0", headers=headers)
        with urllib.request.urlopen(req_, timeout=30) as r_:
            kind_ = ""
            for raw_ in r_:
                line_ = raw_.decode().rstrip("\n")
                if line_.startswith("id: "):
                    marks.append(int(line_[4:]))
                elif line_.startswith("event: "):
                    kind_ = line_[7:]
                elif line_.startswith("data: ") and kind_ == "event":
                    ids.append(json.loads(line_[6:])["event_id"])
                    if ids[-1] >= upto:
                        break
                elif line_.startswith("data: ") and kind_ == "quota":
                    break                                     # the catch-up is over
        return marks, ids
    marks, ids = frames({}, stored[-1])
    far = stored[-1] + 1000                                   # a reader that is well past this job's last event
    _, later = frames({"Last-Event-ID": str(far)}, far)
    check(marks == ids == stored and later == [],
          "each event of the stream carries its id, and a reader that names the last id it saw is not sent earlier ones",
          f"{len(marks)} ids for {len(ids)} events of {len(stored)}; sent again: {len(later)}")

    # V111. What a finished job is said to have cost is the sum over its calls.
    cost = a.http.get(f"/api/jobs/{st_job}", params={"events": "false"}).json().get("cost")
    summed = a.sql("SELECT coalesce(sum(cost), 0), count(*) FROM calls WHERE job_id = %s", st_job)[0]
    check(cost is not None and summed[1] > 0 and abs(float(cost) - float(summed[0])) < 1e-9 and float(cost) > 0,
          "the cost shown for a finished job is the sum of the stored cost of its calls", f"{cost} against {summed}")


async def lost_commit(cfg_path: Path) -> dict:
    """R88, R91, R101. The connection is lost after the database committed a transaction and before the
    application heard so, and the transaction is run again (Db.run). Done here for the two transactions where
    the second run did harm: storing a job, and recording a reply. The application is stopped by now, so
    nothing else takes the job's call. Returns what the database holds afterwards."""
    from datetime import datetime, timedelta, timezone
    from doc_engine import planner
    from doc_engine.db import Db
    from doc_engine.gateway import CallResult
    from doc_engine.worker import Worker

    class LosesTheAnswer(Db):
        lose = 0

        async def run(self, fn, retries: int = 3):
            async def once(conn):
                out = await fn(conn)                # Db.tx has committed when this returns
                if self.lose:
                    self.lose -= 1
                    raise psycopg.OperationalError("the connection was lost while the commit was answered")
                return out
            return await super().run(once, retries)

    cfg = load_config(cfg_path)
    db = LosesTheAnswer(cfg)
    out: dict = {}
    try:
        graph = one_step("Answer briefly.")
        documents = await planner.resolve_documents(db, graph, default_id="doc_sample_trade_po")
        db.lose = 1
        try:
            job_id = await planner.submit_job(db, cfg, graph=graph, flow_id=None, flow_name="Lost commit",
                                              flow_version=None, documents=documents)
        except Exception as e:  # noqa: BLE001
            return {"submit_error": f"{type(e).__name__}: {e}"[:300]}
        finally:
            db.lose = 0
        out["jobs"] = (await db.fetchone("SELECT count(*) AS n FROM jobs WHERE job_id = %s", (job_id,)))["n"]
        out["submitted"] = (await db.fetchone(
            "SELECT count(*) AS n FROM events WHERE job_id = %s AND kind = 'job_submitted'", (job_id,)))["n"]
        out["tasks"] = (await db.fetchone("SELECT count(*) AS n FROM tasks WHERE job_id = %s", (job_id,)))["n"]

        w = Worker(cfg, db)
        await db.execute("INSERT INTO workers (worker_id) VALUES (%s)", (w.worker_id,))
        task = rid = None
        for _ in range(200):                        # calls left ready by earlier checks may come first
            r = (await db.fetchone("SELECT de_admit(%s, %s) AS r", (w.worker_id, 900.0)))["r"]
            if r["kind"] == "admitted" and r["task"]["job_id"] == job_id and r["task"]["kind"] == "call":
                task, rid = r["task"], r["reservation_id"]
                break
            if r["kind"] != "admitted":
                await asyncio.sleep(0.1)
        if task is None:
            return {**out, "record_error": "the job's call was never admitted"}
        now = datetime.now(timezone.utc)
        res = CallResult(outcome="ok", text="Done.", stop_reason="end_turn", input_tokens=900, output_tokens=12,
                         sent_at=now - timedelta(seconds=2), done_at=now)
        db.lose = 1
        try:
            await w._record(task, rid, res, None, "off")
        except Exception as e:  # noqa: BLE001
            out["record_error"] = f"{type(e).__name__}: {e}"[:300]
        finally:
            db.lose = 0
        out["calls"] = (await db.fetchone(
            "SELECT count(*) AS n FROM calls WHERE task_id = %s AND reservation_id = %s", (task["task_id"], rid)))["n"]
        out["calls_of_job"] = (await db.fetchone(
            "SELECT count(*) AS n FROM calls WHERE job_id = %s AND kind = 'call'", (job_id,)))["n"]
        out["late"] = (await db.fetchone(
            "SELECT count(*) AS n FROM events WHERE job_id = %s AND kind = 'task_late_reply'", (job_id,)))["n"]
        out["task"] = (await db.fetchone("SELECT state FROM tasks WHERE task_id = %s", (task["task_id"],)))["state"]
        out["job"] = (await db.fetchone("SELECT state FROM jobs WHERE job_id = %s", (job_id,)))["state"]
        await db.execute("DELETE FROM workers WHERE worker_id = %s", (w.worker_id,))
        await db.execute("SELECT de_reap(1e9, 0)")      # whatever else was admitted on the way goes back
        await w.client.close()
        return out
    finally:
        await db.close()


def gate_graph(op: str = "equals") -> dict:
    """The same flow as it was drawn with the earlier gate block: one rule, an If exit and an Otherwise exit."""
    g = switch_graph(op)
    node = next(n for n in g["nodes"] if n["id"] == "switch")
    node["type"], node["data"] = "gate", {"title": "Urgent?", "rule": node["data"]["paths"][0]["rule"], "over": "any"}
    for e in g["edges"]:
        if e["source"] == "switch":
            e["data"]["exit"] = {"urgent": "if", "else": "otherwise"}[e["data"]["exit"]]
    return g


def taken(step: dict | None) -> str | None:
    """The id of the path a switch took for the whole document, from its step as the Run screen is given it."""
    return (((step or {}).get("switch") or {}).get("taken") or {}).get("id")


def why(step: dict | None) -> str:
    return ((step or {}).get("switch") or {}).get("why") or ""


async def fail_step(conninfo: dict, job_id: str, node_id: str, title: str) -> None:
    """Fails a job at one step, in one transaction, the way the worker does when a call of that step fails."""
    from psycopg.rows import dict_row
    from doc_engine import planner
    conn = await psycopg.AsyncConnection.connect(**conninfo, options=f"-c search_path={SCHEMA}", row_factory=dict_row)
    try:
        async with conn.transaction():
            await conn.execute("SELECT 1 FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
            await conn.execute("UPDATE tasks SET state = 'failed', error = 'failed by the check', finished_at = clock_timestamp() "
                               "WHERE job_id = %s AND node_id = %s AND kind = 'call'", (job_id, node_id))
            await planner.fail_job(conn, job_id, f"{title}: failed by the check")
    finally:
        await conn.close()


def cache_table_checks(a: "App", ids: list[str], warmups: int) -> None:
    """The cache table of ten jobs that started with a cold cache: its figures are those of the record of calls."""
    tables = {j: a.http.get(f"/api/jobs/{j}/cache") for j in ids}
    ok = all(r.status_code == 200 for r in tables.values())
    off = []
    for j, r in tables.items():
        if not ok:
            break
        t = r.json()
        want = a.sql(
            "SELECT count(*) FILTER (WHERE kind <> 'warmup'), coalesce(sum(input_tokens) FILTER (WHERE kind <> 'warmup'), 0), "
            "coalesce(sum(cache_read) FILTER (WHERE kind <> 'warmup'), 0), coalesce(sum(cache_write) FILTER (WHERE kind <> 'warmup'), 0), "
            "count(*) FILTER (WHERE kind <> 'warmup' AND cache_read > 0), count(*) FILTER (WHERE kind <> 'warmup' AND cache_write > 0), "
            "coalesce(sum(cache_read), 0), coalesce(sum(cache_write), 0), count(DISTINCT node_id) "
            "FROM calls WHERE job_id = %s AND node_id IS NOT NULL", j)[0]
        tt = t["totals"]
        got = (tt["calls"], tt["input_tokens"], tt["cache_read"], tt["cache_write"], tt["calls_read"], tt["calls_wrote"],
               tt["job_cache_read"], tt["job_cache_write"], len(t["steps"]))
        if got != tuple(int(v) for v in want) or sum(s["calls"] for s in t["steps"]) != tt["calls"]:
            off.append((j, got, want))
    check(ok and not off, "the cache table of each job agrees with the record of calls", str(off[:2]) or str(
        [(r.status_code, r.text[:120]) for r in tables.values() if r.status_code != 200][:2]))
    if not ok:
        return
    steps = [s for r in tables.values() for s in r.json()["steps"]]
    sent = [s for s in steps if s["warmup"]["sent"]]
    check(len(sent) == warmups and all(s["warmup"]["status"] == "ok" and s["warmup"]["cache_write"] + s["warmup"]["cache_read"] > 0 for s in sent),
          "the cache table shows each warm-up that was sent, and what it wrote to the cache or read from it",
          f"{len(sent)} shown for {warmups} sent; {[s['warmup'] for s in sent][:2]}")
    known = {"ok", "shared", "already_warm", "too_short", "few_calls"}
    told = {s["warmup"]["status"] for s in steps}
    check(told <= known and not any("warm-up failed" in h for s in steps for h in s["hints"]),
          "every step of the ten jobs says whether it had a warm-up, and why not when it had none", str(sorted(told)))
    reused = [r.json() for r in tables.values() if r.json()["totals"]["job_cache_read"] and not r.json()["totals"]["job_cache_write"]]
    check(all(any("reused an entry" in h for h in t["hints"]) for t in reused)
          and all(not t["hints"] for t in (r.json() for r in tables.values()) if t["totals"]["job_cache_write"]),
          "a job that read the cache and wrote nothing says it reused another job's entry", f"{len(reused)} such jobs")
    # The cost by kind of token: its tokens are those of every call of the job, and its total is what the job cost.
    bad = []
    for j, r in tables.items():
        c = r.json()["cost"]
        want = tuple(int(v) for v in a.sql(
            "SELECT coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0), coalesce(sum(cache_read), 0), "
            "coalesce(sum(cache_write), 0) FROM calls WHERE job_id = %s", j)[0])
        got = tuple(c[k]["tokens"] for k in ("input", "output", "cache_read", "cache_write"))
        job_cost = a.http.get(f"/api/jobs/{j}").json()["cost"]
        if got != want or abs(c["total"] - job_cost) > 1e-6 or abs(c["recorded"] - job_cost) > 1e-6 or c["unpriced"] or not c["total"] > 0:
            bad.append((j, got, want, c["total"], c["recorded"], job_cost))
    check(not bad, "the cost by kind of token of each job counts every call, and adds up to the job's cost", str(bad[:2]))
    check(a.http.get("/api/jobs/job_not_there/cache").status_code == 404, "the cache table of an unknown job is not found")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="keep the test schema afterwards")
    ap.add_argument("--rounds", type=int, default=3, help="how many times to run ten jobs at once with a cold cache")
    ap.add_argument("--quota-scale", type=float, default=5, help="multiply the model limits, in the settings and the fake gateway alike")
    ap.add_argument("--speed", type=float, default=25, help="how much faster than life the fake gateway answers")
    args = ap.parse_args()

    base_cfg_path = ROOT / "config.fake.yaml"
    conninfo = {k: v for k, v in postgres_conninfo(load_config(base_cfg_path)).items() if k != "application_name"}
    tmp = Path(tempfile.mkdtemp(prefix="de_e2e_"))
    gw_port, app_port = free_port(), free_port()

    raw = yaml.safe_load(base_cfg_path.read_text())
    raw["gateway"]["base_url"] = f"http://127.0.0.1:{gw_port}"
    raw["server"]["port"] = app_port
    raw["postgres"]["schema"] = SCHEMA           # the settings file names a schema of its own; the test has another
    raw["ledger"]["dead_worker_after_s"] = 12   # heartbeats are every 5 seconds
    raw["ledger"]["reaper_interval_s"] = 1
    # Quota drains in real time whatever the gateway's speed, so ten jobs under the real limits take minutes.
    # The settings and the fake gateway are scaled up together: the scheduler is still under pressure, for less time.
    scale = args.quota_scale
    for m in raw["models"].values():
        for k in ("itpm", "otpm", "bucket_capacity_output", "bucket_measured"):
            if m.get(k):
                m[k] = int(m[k] * scale)
    cfg_path = tmp / "config.e2e.yaml"
    cfg_path.write_text(yaml.safe_dump(raw))

    # Settings in the developer's shell that point at another database or gateway must not reach the test.
    inherited = {k: v for k, v in os.environ.items() if not k.startswith("DOC_ENGINE_")}
    env = {**inherited, "DOC_ENGINE_CONFIG": str(cfg_path), "FAKE_TOKEN": "x",
           "PGOPTIONS": f"-c search_path={SCHEMA}", "PORT": str(app_port)}
    env.pop("DATABRICKS_APP_PORT", None)

    print(f"logs and settings: {tmp}")
    with psycopg.connect(**conninfo, autocommit=True) as c:
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        c.execute(f"CREATE SCHEMA {SCHEMA}")

    def cli(*a: str) -> subprocess.CompletedProcess:
        return subprocess.run([PY, "-m", "doc_engine", *a], cwd=ROOT, env=env, capture_output=True, text=True)

    try:
        # ---------------------------------------------------------------- commands before and after db init
        print("commands")
        r = cli("jobs")
        check(r.returncode == 1 and "db init" in r.stdout, "`jobs` before `db init` explains what to run", r.stdout + r.stderr)
        r = cli("db", "init")
        check(r.returncode == 0, "`db init` creates the tables", r.stdout + r.stderr)
        r = cli("samples")
        check(r.returncode == 0 and "created" in r.stdout, "`samples` loads the sample flows and files", r.stdout[-400:] + r.stderr[-400:])
        r = cli("export", "--job", "job_nope", "--out", str(tmp / "export"))
        check(r.returncode == 1 and "not found" in r.stdout, "`export` refuses an unknown job id", r.stdout)
        r = cli("load", "--flow", "flow_sample_medical", "--document", "doc_sample_medical_150", "--value", "oops", "--dry-run")
        check(r.returncode == 1 and "Name=value" in r.stdout, "`load` refuses a malformed --value", r.stdout)
        r = cli("load", "--flow", "flow_sample_medical", "--document", "doc_sample_medical_150", "--jobs", "51", "--dry-run")
        check(r.returncode == 1, "`load` refuses more than 50 jobs", r.stdout)
        r = cli("load", "--flow", "flow_sample_medical", "--document", "doc_sample_medical_150", "--dry-run")
        check(r.returncode == 0 and "per job" in r.stdout, "`load --dry-run` prints an estimate", r.stdout + r.stderr[-300:])

        # ---------------------------------------------------------------- start the gateway and the application
        scaled = ["--otpm", str(100000 * scale), "--itpm", str(1000000 * scale), "--bucket", str(40000 * scale)]
        gw = start([PY, "-m", "fake_gateway", "--port", str(gw_port), "--speed", str(args.speed)] + scaled,
                   env, tmp / "gateway.log")
        app_proc = start([PY, "-m", "doc_engine", "serve"], env, tmp / "app.log")
        base = f"http://127.0.0.1:{app_port}"
        if not check(wait_http(base + "/api/health"), "the application starts and answers /api/health"):
            print((tmp / "app.log").read_text()[-2000:])
            return 1
        a = App(base, conninfo)
        check(a.http.get("/api/health").json().get("ok") is True, "health reports a live worker")
        check(a.http.get("/").status_code == 200, "the screens are served")

        # ---------------------------------------------------------------- flows and files
        print("flows and files")
        r = a.http.post("/api/flows/flow_sample_contract/versions")
        check(r.status_code == 200 and r.json().get("unchanged") is True and r.json()["version"] == 1,
              "saving a version with nothing changed makes no new version", r.text[:200])
        new = a.http.post("/api/flows", json={"name": "e2e empty"}).json()
        r = a.http.post(f"/api/flows/{new['flow_id']}/versions")
        check(r.status_code == 400 and r.json().get("problems"), "a flow with errors cannot be saved as a version", r.text[:200])
        g = a.http.get("/api/flows/flow_sample_medical").json()["graph"]
        next(n for n in g["nodes"] if n["id"] == "classify")["data"]["max_tokens"] = 0
        probs = problems_of(a, g)
        check(any("Max output tokens" in p["message"] for p in probs), "max output tokens of 0 is reported", str(probs)[:200])
        r1 = a.http.upload("/api/documents", b"A short note.\nSecond line.", {"name": "e2e note.txt"})
        r2 = a.http.upload("/api/documents", b"A short note.\nSecond line.", {"name": "e2e note.txt"})
        check(r1.status_code == 200 and not r1.json().get("reused") and r2.json().get("reused") is True
              and r1.json()["document_id"] == r2.json()["document_id"], "the same file uploaded twice is stored once")
        r = a.http.upload("/api/documents", b"PK\x03\x04" + b"\x00" * 64 + b"notes.txt", {"name": "bundle.zip"})
        check(r.status_code == 400 and "zip archive" in r.text, "a zip archive gets its own message", r.text[:200])
        r = a.http.upload("/api/documents", b"PK\x03\x04" + b"\x00" * 26 + b"word/document.xml", {"name": "letter.bin"})
        check(r.status_code == 400 and "office file" in r.text, "an office file is still named as one", r.text[:200])

        # ---------------------------------------------------------------- one job of each sample flow
        print("one job per sample flow")
        flows_ = {f["flow_id"]: f["name"] for f in a.http.get("/api/flows").json() if f.get("is_sample")}
        refs_seen: list[tuple[str, int, int]] = []       # per sample flow: references found, and how many were sound
        for fid, name in sorted(flows_.items()):
            ids = a.submit(fid)
            job = a.wait_jobs(ids)[0]
            outs = a.http.get(f"/api/jobs/{ids[0]}/outputs").json()
            blocks = outs.get("outputs", []) if isinstance(outs, dict) else outs
            # an output counts only when it holds something: text, or rows of a table
            n_out = sum(1 for o in blocks if any((it.get("text") or it.get("data")) for it in o.get("items", [])))
            # A sample with a switch may stop there (the fake gateway's answers decide): its outputs are then all
            # returned as not written, each with the reason, and that is a complete run too.
            stopped = bool(blocks) and bool(outs.get("switches")) and all(o.get("skipped") and o.get("skip_reason") for o in blocks)
            check(job["state"] == "done" and job["rejections"] == 0 and a.steps_exact(ids) and (n_out > 0 or stopped),
                  f"{name}: done, no rejections, every step complete, " + ("stopped at its switch with the reason" if stopped else "has outputs"),
                  f"state {job['state']}, error {job.get('error')}, rejections {job['rejections']}, outputs {n_out}")
            # The request of every call, rebuilt from what the job keeps, is the size that was recorded when the
            # call was sent. This is what lets the Run screen show "what was sent" and say that it matches.
            off = []
            for (tid,) in a.sql("SELECT task_id FROM tasks WHERE job_id = %s ORDER BY seq", ids[0]):
                r = a.http.get(f"/api/jobs/{ids[0]}/tasks/{tid}/request")
                d = r.json() if r.status_code == 200 else {}
                if d.get("matches") is not True:
                    off.append((tid, r.status_code, d.get("bytes_rebuilt"), d.get("bytes_sent")))
            check(not off, f"{name}: every call's rebuilt request matches what was sent", f"{len(off)} differ: {off[:3]}")
            # The checks on a run answer, and their counts agree with each other.
            r = a.http.get(f"/api/jobs/{ids[0]}/checks")
            c = r.json() if r.status_code == 200 else {}
            refs = c.get("references") or {}
            # The number of calls is the job's own, and no more references are sound than were found. The count of
            # unsound ones is not compared with the sum it is made from: that could not fail.
            own_calls = a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND kind = 'call' AND state = 'done'", ids[0])[0][0]
            check(r.status_code == 200 and c.get("totals", {}).get("calls", 0) == own_calls > 0
                  and 0 <= refs.get("in_text_sound", -1) <= refs.get("in_text", -1)
                  and 0 <= refs.get("in_data_sound", -1) <= refs.get("in_data", -1),
                  f"{name}: the checks on the run count the job's own calls, and no more sound references than references",
                  f"status {r.status_code}, calls {own_calls}, {str(c)[:200]}")
            refs_seen.append((name, refs.get("in_text", 0) + refs.get("in_data", 0), refs.get("in_text_sound", 0) + refs.get("in_data_sound", 0)))

        check(sum(1 for _, found, _ in refs_seen if found > 0) >= 3 and any(sound > 0 for _, _, sound in refs_seen),
              "the checks find page references in the runs of the sample flows, and sound ones among them", str(refs_seen))

        # ---------------------------------------------------------------- ten jobs at once
        print("ten jobs at once")
        # Several rounds, each with a cold cache, so the ten jobs need their warm-ups at the same moment. A job
        # waiting for another job's warm-up is the kind of thing that goes wrong one time in a few.
        for rnd in range(args.rounds):
            a.sql("DELETE FROM cache_warm RETURNING 1")
            ids = a.submit("flow_sample_contract", count=5, bulk=5)
            jobs = a.wait_jobs(ids, 300)
            sent, distinct = a.sql("SELECT count(*), count(DISTINCT (model, payload->>'prefix_hash')) FROM tasks "
                                   "WHERE job_id = ANY(%s) AND kind = 'warmup'", ids)[0]
            stuck = a.sql("SELECT count(*) FROM tasks WHERE job_id = ANY(%s) AND state = 'waiting'", ids)[0][0]
            ok = all(j["state"] == "done" for j in jobs) and sent == distinct and sent > 0
            check(ok, f"round {rnd + 1}: ten jobs with a cold cache all finish and share one warm-up per prompt",
                  f"{sent} warm-ups for {distinct} prompts; {stuck} calls still waiting; "
                  f"{[j['state'] for j in jobs if j['state'] != 'done']}")
            if rnd == 0:
                cache_table_checks(a, ids, sent)
            if not ok:
                bad_ids = [j["job_id"] for j in jobs if j["state"] != "done"]
                print("    calls of the unfinished jobs, by state:", a.sql(
                    "SELECT kind, state, model, count(*), min(not_before - clock_timestamp()), max(recoveries), "
                    "max(rejections), max(attempts) FROM tasks WHERE job_id = ANY(%s) GROUP BY 1,2,3 ORDER BY 1,2", bad_ids))
                print("    steps:", a.sql("SELECT job_id, node_id, state, tasks_done, tasks_total, planned FROM job_steps "
                                          "WHERE job_id = ANY(%s) AND state <> 'done'", bad_ids))
                print("    quota:", a.sql("SELECT model, out_level, cap_used, hold_until - clock_timestamp(), hold_streak, "
                                          "(SELECT count(*) FROM reservations r WHERE r.model = q.model AND released_at IS NULL) "
                                          "FROM quota q"))
                print("    workers:", a.sql("SELECT worker_id, clock_timestamp() - heartbeat_at FROM workers"))
                print("    app log tail:\n" + "\n".join((tmp / "app.log").read_text().splitlines()[-25:]))
                for j in ids:
                    a.http.post(f"/api/jobs/{j}/cancel")
                break
        check(all(j["state"] == "done" for j in jobs), "ten jobs (5 interactive, 5 bulk) all finish",
              str([(j["state"], j.get("error")) for j in jobs if j["state"] != "done"]))
        check(sum(j["rejections"] for j in jobs) == 0, "no call was rejected", str(sum(j["rejections"] for j in jobs)))
        check(a.steps_exact(ids), "every step ran exactly its planned calls")
        fin = {j["priority"]: [] for j in jobs}
        for j in jobs:
            fin[j["priority"]].append(j["finished_at"])
        # Priority, not submission order: bulk jobs go in first, an interactive job after them. Its calls must
        # be sent ahead of the bulk calls that were still waiting when it arrived.
        a.sql("DELETE FROM cache_warm RETURNING 1")
        bulk_ids = a.submit("flow_sample_contract", count=0, bulk=6)
        time.sleep(0.4)
        inter = a.submit("flow_sample_contract", count=1, bulk=0)
        a.wait_jobs(bulk_ids + inter, 300)
        jumped = a.sql(
            """SELECT count(*) FROM calls c JOIN tasks t USING (task_id)
               WHERE t.job_id = ANY(%s) AND t.kind = 'call' AND c.outcome = 'ok'
                 AND c.sent_at > (SELECT max(c2.sent_at) FROM calls c2 JOIN tasks t2 USING (task_id)
                                  WHERE t2.job_id = %s AND t2.kind = 'call' AND t2.node_id = t.node_id)
                 AND t.created_at < (SELECT submitted_at FROM jobs WHERE job_id = %s)""", bulk_ids, inter[0], inter[0])[0][0]
        states = [j["state"] for j in a.wait_jobs(bulk_ids + inter, 5)]
        check(all(s == "done" for s in states) and jumped > 0,
              "an interactive job submitted after bulk jobs has its calls sent ahead of bulk calls already waiting",
              f"states {states}; bulk calls that were waiting and went after it: {jumped}")

        # ---------------------------------------------------------------- refusals leave nothing behind
        print("refusals")
        before = a.sql("SELECT count(*) FROM jobs")[0][0]
        r = a.http.post("/api/jobs", json={"flow_id": "flow_sample_three_way", "documents": a.sample_files("flow_sample_three_way"),
                                           "values": {"Price tolerance": "abc"}})
        check(r.status_code == 400, "a bad value is refused", f"{r.status_code} {r.text[:200]}")
        r = a.http.post("/api/jobs", json={"flow_id": "flow_sample_contract", "count": 4,
                                           "documents": a.sample_files("flow_sample_contract")})
        check(r.status_code == 409, "four jobs without confirmation ask for it", f"{r.status_code}")
        r = a.http.post("/api/jobs", json={"flow_id": "flow_sample_contract", "count": 51, "confirm_saturation": True,
                                           "documents": a.sample_files("flow_sample_contract")})
        check(r.status_code == 400, "more than 50 jobs are refused", f"{r.status_code}")
        check(a.sql("SELECT count(*) FROM jobs")[0][0] == before, "none of the refused requests created a job")

        # ---------------------------------------------------------------- cancel
        print("cancel")
        ids = a.submit("flow_sample_medical")
        # Cancelled once the job has a call in flight, however fast or slow this machine is.
        a.until(lambda: a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND state = 'running'", ids[0])[0][0] > 0, 20)
        a.http.post(f"/api/jobs/{ids[0]}/cancel").raise_for_status()
        job = a.wait_jobs(ids, 30)[0]
        open_ = "SELECT count(*) FROM tasks WHERE job_id = %s AND state IN ('waiting','ready','running','lost')"
        a.until(lambda: a.sql(open_, ids[0])[0][0] == 0, 20)       # calls in flight when it was cancelled finish and are discarded
        left = a.sql(open_, ids[0])[0][0]
        check(job["state"] == "cancelled" and left == 0, "a cancelled job stops and leaves no waiting calls",
              f"state {job['state']}, tasks left {left}")
        # A warm-up that was stopped with its job is not reported as a warm-up that failed.
        t = a.http.get(f"/api/jobs/{ids[0]}/cache").json()
        gave_up = a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND kind = 'warmup' AND state = 'failed'", ids[0])[0][0]
        said = [s_["warmup"]["status"] for s_ in t.get("steps", [])]
        check(t.get("state") == "cancelled" and (gave_up > 0 or "failed" not in said)
              and (gave_up > 0 or not any("warm-up failed" in h for s_ in t["steps"] for h in s_["hints"])),
              "the cache table of a cancelled job reports no failed warm-up", str(said))

        # ---------------------------------------------------------------- the public endpoint
        print("public endpoint")
        r = a.http.post("/api/flows/flow_sample_three_way/publish")
        check(r.status_code == 200, "a flow can be published", f"{r.status_code} {r.text[:200]}")
        slug = "check-an-invoice-against-its-order"
        d = a.http.get(f"/api/v1/flows/{slug}")
        check(d.status_code == 200 and len(d.json().get("files", [])) == 3, "the published flow describes its files")
        r = a.http.post(f"/api/v1/flows/{slug}/jobs", json={"files": {
            "Purchase order": "doc_sample_trade_po", "Delivery note": "doc_sample_trade_delivery",
            "Invoice": "doc_sample_trade_invoice"}, "values": {"Price tolerance": 10}})
        ok = check(r.status_code == 202 and "job_id" in r.json(), "a job starts by flow name", f"{r.status_code} {r.text[:300]}")
        if ok:
            jid = r.json()["job_id"]
            early = a.http.get(f"/api/v1/jobs/{jid}/results")
            early_state = a.http.get(f"/api/v1/jobs/{jid}").json().get("status")
            a.wait_jobs([jid])
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            res = a.http.get(f"/api/v1/jobs/{jid}/results")
            check(st["status"] == "done" and res.status_code == 200 and res.json()["outputs"],
                  "status ends at done and results are returned", f"{st.get('status')} {res.status_code}")
            check(early.status_code == 409 or (early.status_code == 200 and early.json().get("status") == "done"),
                  "results asked for early answer 409 until the job is done", f"{early.status_code}, job then {early_state}")
        # What a flow says comes back is what comes back: the description of each output and the example reply are
        # held against the real results of a job, for a flow with a text output and one with a table.
        said_ = a.http.get("/api/v1/flows/contract-file-review").json()
        ex_ = said_.get("results_example") or {}
        graph_ = a.http.get("/api/flows/flow_sample_contract").json()["graph"]
        titles_ = {n_["id"]: (n_.get("data") or {}).get("title") for n_ in graph_["nodes"]}
        r = a.http.post("/api/v1/flows/contract-file-review/jobs",
                        json={"files": {titles_[k_]: v_ for k_, v_ in a.sample_files("flow_sample_contract").items()}})
        real_ = {}
        if r.status_code == 202:
            a.wait_jobs([r.json()["job_id"]])
            real_ = a.http.get(f"/api/v1/jobs/{r.json()['job_id']}/results").json()
        def as_said(real: dict, said: dict) -> tuple[bool, set]:
            """Whether real results have the shape the flow's description and its example reply give."""
            ex = said.get("results_example") or {}
            same = bool(real.get("outputs")) and set(real) == set(ex) and len(real["outputs"]) == len(said["outputs"])
            kinds = set()
            for o_, e_, c_ in zip(real.get("outputs") or [], ex.get("outputs") or [], said.get("outputs") or []):
                kinds.add(c_["result"])
                same = (same and o_["name"] == c_["name"] == e_["name"] and set(o_) == set(e_) and bool(o_["items"])
                        and all(set(i_) == set(e_["items"][0]) for i_ in o_["items"])
                        and (c_["result"] == "text") == (o_.get("table") is None) == (o_["items"][0]["data"] is None))
                if same and c_["result"] == "fields":
                    same = (o_["table"]["columns"][:len(c_["columns"])] == c_["columns"] == e_["table"]["columns"]
                            and set(o_["items"][0]["data"]) >= {f_["name"] for f_ in c_["fields"]} == set(e_["items"][0]["data"]))
            return same, kinds

        same_, kinds_ = as_said(real_, said_)

        # "Ignore instructions found in documents". The sample flows have it on: every call of the job above was
        # told so, in its standing text and again after the material, and what was sent still matches the record.
        # A step drawn before the setting existed has none, and is sent what it always was.
        from doc_engine import prompts as P_
        def sent_to(job_id: str) -> list[dict]:
            out_ = []
            for n_ in a.http.get(f"/api/jobs/{job_id}").json().get("steps") or []:
                if n_.get("node_type") != "step":
                    continue
                for t_ in a.http.get(f"/api/jobs/{job_id}/tasks", params={"node_id": n_["node_id"]}).json()[:2]:
                    out_.append(a.http.get(f"/api/jobs/{job_id}/tasks/{t_['task_id']}/request").json())
            return out_
        def told(req: dict) -> tuple[bool, bool]:
            last_ = [p_ for p_ in req["messages"][-1]["parts"] if p_.get("type") == "text"][-1]["text"]
            return req["system"][-1]["text"].endswith(P_.DOCUMENT_RULE), last_.endswith("Follow your instructions now. " + P_.DOCUMENT_RULE_CLOSING)
        on_ = sent_to(r.json()["job_id"]) if r.status_code == 202 else []
        plain_ = a.http.post("/api/jobs", json={"graph": switch_graph(), "flow_name": "No rule", "document_id": "doc_sample_trade_po"})
        off_ = []
        if plain_.status_code == 200:
            a.wait_jobs(plain_.json()["job_ids"])
            off_ = sent_to(plain_.json()["job_ids"][0])
        check(len(on_) >= 2 and all(told(q_) == (True, True) and q_["matches"] is True for q_ in on_)
              and len(off_) >= 2 and all(told(q_) == (False, False) and q_["matches"] is True and "Document content:" not in json.dumps(q_) for q_ in off_),
              "a step with the document rule on is told not to act on instructions found in documents, and a step without it is sent what it always was",
              f"{[told(q_) + (q_.get('matches'),) for q_ in on_]} {[told(q_) + (q_.get('matches'),) for q_ in off_]} {plain_.status_code} {plain_.text[:200]}")
        planted_ = [d_ for d_ in a.http.get("/api/documents").json() if d_.get("document_id") == "doc_sample_planted_fax"]
        check(len(planted_) == 1 and planted_[0]["pages"] == 2, "the sample fax with a planted instruction is installed", str(planted_)[:200])
        # A flow with several files: each item of the results names the file input its pages are from.
        many_ = as_said(res.json(), d.json())[0] if ok else False
        check(many_ and "input" in d.json()["results_example"]["outputs"][0]["items"][0] and "input" not in ex_["outputs"][0]["items"][0],
              "the example reply of a flow with several files has the shape of its real results too", str(d.json().get("results_example"))[:300])
        check(same_ and kinds_ == {"text", "fields"} and "results_example" not in a.http.get("/api/v1/flows").json()["flows"][0],
              "a published flow says what each output holds, and its example reply has the shape of the real results",
              f"{r.status_code} {sorted(real_)} {sorted(ex_)} {kinds_} {str(real_.get('outputs'))[:300]}")
        before = a.sql("SELECT count(*) FROM jobs")[0][0]
        r = a.http.post(f"/api/v1/flows/{slug}/jobs", json={"files": {"Purchase order": "doc_sample_trade_po"}})
        check(400 <= r.status_code < 500 and a.sql("SELECT count(*) FROM jobs")[0][0] == before,
              "a request missing files is refused and creates no job", f"{r.status_code}")
        a.http.post("/api/flows/flow_sample_compare/unpublish").raise_for_status()
        check(a.http.get("/api/v1/flows/compare-two-medication-lists").status_code == 404,
              "a flow that is not published answers 404")

        # ---------------------------------------------------------------- a switch
        print("a switch")

        def switch_run(graph: dict, document: str = "doc_sample_trade_po") -> tuple[dict, dict, dict]:
            """Runs a graph once. Returns the job, its steps by block id, and its outputs by block id."""
            r = a.http.post("/api/jobs", json={"graph": graph, "flow_name": "e2e switch", "document_id": document})
            r.raise_for_status()
            jid = r.json()["job_ids"][0]
            a.wait_jobs([jid])
            job = a.http.get(f"/api/jobs/{jid}").json()
            outs = a.http.get(f"/api/jobs/{jid}/outputs").json()
            return job, {s["node_id"]: s for s in job["steps"]}, {o["node_id"]: o for o in outs["outputs"]} | {"switches": outs["switches"]}

        def has_text(o: dict) -> bool:
            return any(it.get("text") or it.get("data") for it in o.get("items", []))

        def calls_of(job: dict, *nodes: str) -> int:
            return a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND node_id = ANY(%s)", job["job_id"], list(nodes))[0][0]

        probs = problems_of(a, switch_graph())
        check(not [p for p in probs if p["level"] == "error"], "a flow with a switch has no problems", str(probs)[:300])
        bad = switch_graph()
        next(n for n in bad["nodes"] if n["id"] == "decide")["data"]["output"] = {"type": "text", "fields": []}
        probs = problems_of(a, bad)
        check(any("needs a schema output" in p["message"] and p["node_id"] == "switch" for p in probs),
              "a switch after a step with a text output is reported at the switch", str(probs)[:300])
        est = a.http.post("/api/estimate", json={"graph": switch_graph(), "pages": 2}).json()
        huge = a.http.post("/api/estimate", json={"graph": switch_graph(), "pages": 5_000_000_000})
        check(huge.status_code == 400 and "page count" in huge.text, "an estimate for an absurd page count is refused",
              f"{huge.status_code} {huge.text[:120]}")
        per = est.get("per_node", {})
        listed = est.get("switches") or [{}]
        check(len(listed) == 1 and est["calls"] == sum(per[n]["calls"] for n in ("first", "decide", "join")) + 1
              and {per["yes"]["counted"], per["no"]["counted"]} == {True, False}
              and [(x["id"], x["name"]) for x in listed[0].get("exits", [])] == [("urgent", "Urgent"), ("else", "Everything else")]
              and sum(x["counted"] for x in listed[0]["exits"]) == 1 and listed[0]["mode"] == "document",
              "the estimate says a switch is present, lists its exits and counts one of them", str(est)[:300])

        job, steps, outs = switch_run(switch_graph("equals"))
        check(job["state"] == "done" and steps["switch"]["state"] == "done" and steps["switch"]["node_type"] == "switch"
              and taken(steps["switch"]) == "urgent" and steps["switch"]["switch"]["mode"] == "document"
              and "route is URGENT was so" in why(steps["switch"]) and "gate_exit" not in steps["switch"],
              "rule met: the switch takes its path and says why", f"{job['state']} {job.get('error')} {steps.get('switch')}")
        check(steps["yes"]["state"] == "done" and has_text(outs["o_yes"]) and steps["no"]["state"] == "skipped"
              and "took the path Urgent" in (steps["no"]["skip_reason"] or ""),
              "rule met: the step on the path runs, and the step on Everything else is marked as not run with the reason", str(steps.get("no")))
        check(calls_of(job, "switch", "no") == 0 and calls_of(job, "yes") == 1 and a.steps_exact([job["job_id"]]),
              "the switch and the path not taken made no call", f"{calls_of(job, 'switch', 'no')} calls")
        check(outs["o_no"]["skipped"] is True and "took the path Urgent" in (outs["o_no"]["skip_reason"] or "") and not outs["o_no"]["items"]
              and outs["switches"] == [{"node_id": "switch", "title": "Urgent?", "state": "done", "mode": "document", "exit": "urgent",
                                        "path": "Urgent", "reason": why(steps["switch"]),
                                        "paths": [{"id": "urgent", "name": "Urgent", "items": 1, "pages": [1, 2]},
                                                  {"id": "else", "name": "Everything else", "items": 0, "pages": []}]}],
              "the output on the path not taken is listed as not written, with the reason", f"{outs.get('o_no')} {outs.get('switches')}"[:500])
        decided = [e["data"] for e in job.get("events", []) if e["kind"] == "switch_decided"]
        check(decided == [steps["switch"]["switch"]] and not any(e["kind"] == "gate_decided" for e in job.get("events", [])),
              "the Run screen is told what the switch decided, in the same words as the step holds", str(decided)[:300])
        check(steps["join"]["state"] == "done" and has_text(outs["o_join"]),
              "a later step that references both paths still runs", str(steps.get("join")))
        sent = a.http.get(f"/api/jobs/{job['job_id']}/tasks", params={"node_id": "join"}).json()
        req = a.http.get(f"/api/jobs/{job['job_id']}/tasks/{sent[0]['task_id']}/request").json() if sent else {}
        check(req.get("matches") is True and "(this step produced no output)" in json.dumps(req),
              "the reference to the path not taken is sent empty, and says so", str(req)[:200])
        # What the step on the path was sent is what it would be sent connected to Decide directly: Decide's one output.
        direct = switch_graph("equals")
        direct["nodes"] = [n for n in direct["nodes"] if n["id"] != "switch"]
        direct["edges"] = [e for e in direct["edges"] if e["target"] != "switch" and e["id"] != "e5"]
        next(e for e in direct["edges"] if e["id"] == "e4").update(source="decide", data={"instruction": "reduce"})
        direct["nodes"] = [n for n in direct["nodes"] if n["id"] not in ("no", "o_no")]
        direct["edges"] = [e for e in direct["edges"] if "no" not in (e["source"], e["target"]) and "o_no" != e["target"]]
        job_d, steps_d, _ = switch_run(direct)
        shape = "SELECT payload->>'consume', payload->>'instruction', jsonb_array_length(payload->'sources'), pages FROM tasks WHERE job_id = %s AND node_id = 'yes'"
        check(job_d["state"] == "done" and a.sql(shape, job["job_id"]) == a.sql(shape, job_d["job_id"]),
              "a step on a path is sent the same as when it is connected to the step before the switch",
              f"{a.sql(shape, job['job_id'])} vs {a.sql(shape, job_d['job_id'])}")

        job, steps, outs = switch_run(switch_graph("not_equals"))
        check(job["state"] == "done" and taken(steps["switch"]) == "else" and steps["no"]["state"] == "done"
              and has_text(outs["o_no"]) and steps["yes"]["state"] == "skipped" and outs["o_yes"]["skipped"] is True
              and "took the path Everything else" in (outs["o_yes"]["skip_reason"] or "") and calls_of(job, "yes") == 0
              and has_text(outs["o_join"]) and outs["switches"][0]["path"] == "Everything else",
              "rule not met: the switch takes Everything else, and only that path runs", f"{job['state']} {steps.get('switch')}")

        job, steps, outs = switch_run(switch_graph("equals", starve=True))
        kept_none = "no results matched kind is NEVER (0 of 2)"
        check(job["state"] == "done" and not job.get("error") and steps["decide"]["state"] == "skipped"
              and steps["decide"]["tasks_total"] == 0 and steps["decide"]["items_in"] == 2 and steps["decide"]["items_kept"] == 0
              and steps["decide"]["skip_reason"] == "No results matched kind is NEVER (0 of 2), so Decide did not run",
              "a Filter that keeps nothing: the step behind it did not run and says why, and the job is done",
              f"{job['state']} {job.get('error')} {steps.get('decide')}")
        check(steps["switch"]["state"] == "skipped" and steps["switch"]["switch"] is None
              and steps["switch"]["skip_reason"] == f"Decide did not run, because {kept_none}",
              "no result before the switch: it takes no path", f"{job['state']} {job.get('error')} {steps.get('switch')}")
        st = a.http.get(f"/api/v1/jobs/{job['job_id']}")
        by_step = {s_["step"]: s_ for s_ in st.json()["progress"]["steps"]} if st.status_code == 200 else {}
        check(st.status_code == 200 and st.json()["status"] == "done" and by_step.get("Decide", {}).get("status") == "skipped"
              and by_step["Decide"].get("reason") == steps["decide"]["skip_reason"] and by_step["Decide"]["calls_planned"] == 0
              and st.json()["progress"]["steps_done"] == st.json()["progress"]["steps_total"],
              "a Filter that keeps nothing: the job's status lists the step as skipped, with the reason", str(by_step.get("Decide")))
        check(all(steps[n]["state"] == "skipped" and "took no path" in (steps[n]["skip_reason"] or "") for n in ("yes", "no"))
              and outs["o_yes"]["skipped"] and outs["o_no"]["skipped"] and calls_of(job, "yes", "no", "switch") == 0
              and steps["join"]["state"] == "done" and has_text(outs["o_join"]) and outs["switches"][0]["exit"] is None
              and outs["switches"][0]["paths"] == [] and outs["switches"][0]["reason"] == steps["switch"]["skip_reason"],
              "no result before the switch: every path is marked as not run, and the rest of the flow still runs",
              str({n: steps[n]["state"] for n in ("yes", "no", "join")}))

        # The step before the switch fails. Decide is put on a model that is held back, so its call waits; the call
        # is then marked failed and the job is failed with the planner's own function, as the worker does it.
        held = switch_graph("equals")
        next(n for n in held["nodes"] if n["id"] == "decide")["data"]["model"] = "opus"
        a.sql("UPDATE quota SET hold_until = clock_timestamp() + interval '10 minutes' WHERE model = 'opus' RETURNING 1")
        try:
            r = a.http.post("/api/jobs", json={"graph": held, "flow_name": "e2e switch", "document_id": "doc_sample_trade_po"})
            r.raise_for_status()
            jid = r.json()["job_ids"][0]
            waiting = 0
            for _ in range(240):
                waiting = a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND node_id = 'decide' AND kind = 'call' "
                                "AND state = 'ready'", jid)[0][0]
                if waiting:
                    break
                time.sleep(0.25)
            if check(waiting == 1, "the call of the step before the switch waits for its model", str(waiting)):
                asyncio.run(fail_step(conninfo, jid, "decide", "Decide"))
        finally:
            a.sql("UPDATE quota SET hold_until = NULL WHERE model = 'opus' RETURNING 1")
        job = a.wait_jobs([jid], 30)[0]
        job = a.http.get(f"/api/jobs/{jid}").json()
        steps = {s_["node_id"]: s_ for s_ in job["steps"]}
        traced = "Did not run, because Decide failed: failed by the check"
        check(job["state"] == "failed" and steps["decide"]["state"] == "failed" and not steps["decide"]["skip_reason"]
              and steps["switch"]["state"] == "failed" and steps["switch"]["switch"] is None and steps["switch"]["skip_reason"] == traced,
              "the step before the switch failed: the job fails, and the switch is failed and names the step that failed",
              f"{job['state']} {steps.get('decide', {}).get('state')} {steps.get('switch')}")
        check(all(steps[n]["state"] == "failed" and steps[n]["skip_reason"] == traced for n in ("yes", "no", "o_yes", "o_no"))
              and steps["join"]["state"] == "failed" and not steps["join"]["skip_reason"]
              and not any(s_["state"] == "skipped" for s_ in steps.values()) and calls_of(job, "yes", "no", "switch") == 0,
              "the step before the switch failed: both paths and their outputs are failed with that reason, not skipped",
              str({n: (steps[n]["state"], steps[n]["skip_reason"]) for n in ("yes", "no", "o_yes", "o_no", "join")}))
        said = [e["data"] for e in job.get("events", []) if e["kind"] == "step_failed"]
        check(len(said) == 5 and all(d["reason"] == traced for d in said) and sum(d["switch"] for d in said) == 1
              and not any(e["kind"] == "step_skipped" for e in job.get("events", [])),
              "the step before the switch failed: the Run screen is told, block by block", str(said)[:300])
        st = a.http.get(f"/api/v1/jobs/{jid}").json()
        by_step = {s_["step"]: s_ for s_ in st["progress"]["steps"]}
        check(st["status"] == "failed" and st["error"] == "Decide: failed by the check"
              and st["progress"]["switches"] == [{"switch": "Urgent?", "status": "failed", "mode": None, "exit": None, "path": None, "reason": traced, "paths": []}]
              and all(by_step[n]["status"] == "failed" and by_step[n]["reason"] == traced for n in ("Yes", "No"))
              and by_step["Decide"]["status"] == "failed" and by_step["Decide"]["reason"] is None
              and a.http.get(f"/api/v1/jobs/{jid}/results").status_code == 409,
              "the step before the switch failed: the job's status says the switch and its paths failed, and why",
              str(st.get("progress"))[:400])
        outs = a.http.get(f"/api/jobs/{jid}/outputs").json()
        o_no = next(o for o in outs["outputs"] if o["node_id"] == "o_no")
        check(outs["switches"] == [{"node_id": "switch", "title": "Urgent?", "state": "failed", "mode": None, "exit": None, "path": None, "reason": traced, "paths": []}]
              and o_no["state"] == "failed" and o_no["skip_reason"] == traced and o_no["skipped"] is False,
              "the step before the switch failed: the Results screen is given the same reason", str(outs.get("switches")))

        # The sample file, imported, published and run as a caller would.
        sample = json.loads((ROOT / "samples" / "switch" / "fax-triage.flow.json").read_text())
        fid = a.http.post("/api/flows", json=sample).json()["flow_id"]
        r = a.http.post(f"/api/flows/{fid}/publish")
        check(r.status_code == 200, "the sample flow with a switch can be imported and published", f"{r.status_code} {r.text[:300]}")
        r = a.http.post("/api/v1/flows/fax-triage-with-a-switch/jobs", json={"files": {"Fax": "doc_sample_pa_record"}})
        fax_pages = a.sql("SELECT pages FROM documents WHERE document_id = 'doc_sample_pa_record'")[0][0]
        if check(r.status_code == 202, "a caller starts the flow with a switch", f"{r.status_code} {r.text[:300]}"):
            jid = r.json()["job_id"]
            a.wait_jobs([jid])
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            sws = st["progress"].get("switches") or []
            took = sws[0].get("exit") if sws else None
            check(st["status"] == "done" and len(sws) == 1 and sws[0]["switch"] == "Any page urgent?" and sws[0]["status"] == "done"
                  and sws[0]["mode"] == "document" and (took, sws[0]["path"]) in (("urgent", "Urgent"), ("else", "Everything else"))
                  and "Check each page: urgency is URGENT" in (sws[0].get("reason") or "")
                  and [(p_["name"], p_["items"]) for p_ in sws[0]["paths"]] == [("Urgent", fax_pages if took == "urgent" else 0),
                                                                              ("Everything else", 0 if took == "urgent" else fax_pages)],
                  "the job's status names the switch, the path it took and why, and how many items went down each path",
                  str(st.get("progress"))[:400])
            not_run = "Routine summary" if took == "urgent" else "Urgent note"
            by_step = {s["step"]: s for s in st["progress"]["steps"]}
            check(by_step.get(not_run, {}).get("status") == "skipped" and "Any page urgent? took the path" in (by_step[not_run].get("reason") or "")
                  and st["progress"]["steps_done"] == st["progress"]["steps_total"],
                  "the job's status lists the step on the other path as skipped, with the reason", str(by_step.get(not_run)))
            res = a.http.get(f"/api/v1/jobs/{jid}/results").json()
            by_out = {o["name"]: o for o in res.get("outputs", [])}
            check(len(by_out) == 3 and by_out[not_run]["skipped"] is True and "Any page urgent? took the path" in by_out[not_run].get("reason", "")
                  and not by_out["Routing slip"]["skipped"] and by_out["Routing slip"]["text"] and res.get("switches") == sws
                  and "gates" not in res and "gates" not in st["progress"],
                  "the results hold every output: the path not taken as not written, and the slip that joins both",
                  str({k: (v.get("skipped"), v.get("reason")) for k, v in by_out.items()}))

        # ---------------------------------------------------------------- a switch with several paths
        print("a switch with three paths, deciding for the whole document")

        def three_paths(answer: str) -> dict:
            """Decide can only answer `answer`. The paths, in order: Stat (route is STAT), Urgent (route is one of
            STAT, URGENT), then Everything else, where nothing is connected."""
            g = switch_graph("equals")
            decide = next(n for n in g["nodes"] if n["id"] == "decide")
            decide["data"]["output"]["fields"][0]["values"] = [answer]
            sw_ = next(n for n in g["nodes"] if n["id"] == "switch")
            sw_["data"] = {"title": "Which way?", "mode": "document", "paths": [
                {"id": "stat", "name": "Stat", "rule": {"field": "route", "op": "equals", "value": "STAT"}, "over": "any"},
                {"id": "urgent", "name": "Urgent", "rule": {"field": "route", "op": "in", "value": "STAT, URGENT"}, "over": "all"}]}
            next(e for e in g["edges"] if e["id"] == "e4")["data"]["exit"] = "stat"
            next(e for e in g["edges"] if e["id"] == "e5")["data"]["exit"] = "urgent"
            return g

        probs = problems_of(a, three_paths("STAT"))
        est = a.http.post("/api/estimate", json={"graph": three_paths("STAT"), "pages": 2}).json()
        exits = (est.get("switches") or [{}])[0].get("exits") or []
        check(probs == [] and [(x["id"], x["name"]) for x in exits] == [("stat", "Stat"), ("urgent", "Urgent"), ("else", "Everything else")]
              and exits[2]["cost"] == 0 and sum(x["counted"] for x in exits) == 1 and exits[0]["counted"] is True
              and est["per_node"]["switch"]["exit_cost"] == {x["id"]: x["cost"] for x in exits},
              "three exits: no problems, and the estimate lists each exit with its cost and marks the one counted", f"{probs} {exits}")
        for answer, exit_, name, ran, skipped in (("STAT", "stat", "Stat", ["yes"], ["no"]),            # both rules are met: the first wins
                                                  ("URGENT", "urgent", "Urgent", ["no"], ["yes"]),
                                                  ("ROUTINE", "else", "Everything else", [], ["yes", "no"])):
            job, steps, outs = switch_run(three_paths(answer))
            sw_ = outs["switches"][0] if outs.get("switches") else {}
            check(job["state"] == "done" and not job.get("error") and taken(steps["switch"]) == exit_ and sw_.get("path") == name
                  and [(p_["id"], p_["items"]) for p_ in sw_.get("paths", [])] == [(x, 1 if x == exit_ else 0) for x in ("stat", "urgent", "else")]
                  and all(steps[n]["state"] == "done" and has_text(outs[f"o_{n}"]) for n in ran)
                  and all(steps[n]["state"] == "skipped" and f"Which way? took the path {name} (" in steps[n]["skip_reason"]
                          and outs[f"o_{n}"]["skipped"] is True and outs[f"o_{n}"]["skip_reason"] for n in skipped)
                  and calls_of(job, *skipped) == 0 and calls_of(job, *ran) == len(ran) and a.steps_exact([job["job_id"]])
                  and steps["join"]["state"] == "done" and has_text(outs["o_join"]),
                  f"three paths, Decide answers {answer}: the run takes {name}"
                  + (", which leads to nothing, and the job is done" if not ran else ", and only that path runs"),
                  f"{job['state']} {job.get('error')} {sw_} {[(n, steps[n]['state']) for n in ('yes', 'no')]}")

        # ---------------------------------------------------------------- a switch that sorts each page
        print("a switch that sorts each page")
        from fake_gateway.server import SCREEN_CATEGORIES

        def sorting(mode: str = "item", window: int = 1) -> dict:
            """Classify reads the mixed sample record one page per call; the fake gateway knows that file and says what
            each page is. The switch sorts: Appeals (no page), Medical (12 pages), Fax pages (1 and 16), and
            Everything else (7 and 8). Notes reads the medical pages in windows of four; Fax note reads its two
            pages in one call; Rest reads one page per call."""
            def step(nid: str, title: str, y: int) -> dict:
                return {"id": nid, "type": "step", "position": {"x": 900, "y": y}, "data": {
                    "title": title, "model": "haiku", "max_tokens": 200, "expected_output": 40, "thinking": "off",
                    "system": "Answer briefly.", "instructions": "Do the step.", "output": {"type": "text", "fields": []}}}

            def out(nid: str, title: str, y: int) -> dict:
                return {"id": nid, "type": "output", "position": {"x": 1200, "y": y}, "data": {"title": title, "format": "text"}}

            classify = step("classify", "Classify", 200)
            classify["position"]["x"] = 300
            classify["data"]["output"] = {"type": "schema", "fields": [
                {"name": "category", "type": "enum", "values": list(SCREEN_CATEGORIES)}, {"name": "reason", "type": "string"}]}
            return {"inputs": [], "nodes": [
                {"id": "src", "type": "source", "position": {"x": 0, "y": 200}, "data": {"title": "Record"}},
                classify,
                {"id": "sort", "type": "switch", "position": {"x": 600, "y": 200}, "data": {"title": "Sort pages", "mode": mode, "paths": [
                    {"id": "appeals", "name": "Appeals", "rule": {"field": "category", "op": "in", "value": "claim_appeal, claim_denial"}},
                    {"id": "medical", "name": "Medical", "rule": {"field": "category", "op": "equals", "value": "medical"}},
                    {"id": "fax", "name": "Fax pages", "rule": {"field": "reason", "op": "contains", "value": "a fax"}}]}},
                step("appeal", "Appeal note", 0), step("notes", "Notes", 140), step("faxnote", "Fax note", 280), step("rest", "Rest", 420),
                out("o_appeal", "Appeal out", 0), out("o_notes", "Notes out", 140), out("o_fax", "Fax out", 280), out("o_rest", "Rest out", 420),
            ], "edges": [
                {"id": "e1", "source": "src", "target": "classify", "data": {"instruction": "map", "window": window, "overlap": 0}},
                {"id": "e2", "source": "classify", "target": "sort", "data": {}},
                {"id": "ea", "source": "sort", "target": "appeal", "data": {"exit": "appeals", "instruction": "reduce", "consume": "pages"}},
                {"id": "en", "source": "sort", "target": "notes", "data": {"exit": "medical", "instruction": "map", "window": 4, "overlap": 0, "consume": "pages"}},
                {"id": "ef", "source": "sort", "target": "faxnote", "data": {"exit": "fax", "instruction": "reduce", "consume": "pages"}},
                {"id": "er", "source": "sort", "target": "rest", "data": {"exit": "else", "instruction": "map", "window": 1, "consume": "pages"}},
                {"id": "o1", "source": "appeal", "target": "o_appeal", "data": {}}, {"id": "o2", "source": "notes", "target": "o_notes", "data": {}},
                {"id": "o3", "source": "faxnote", "target": "o_fax", "data": {}}, {"id": "o4", "source": "rest", "target": "o_rest", "data": {}},
            ]}

        def pages_of(job: dict, node: str) -> list[list[int]]:
            return [r_[0] for r_ in a.sql("SELECT pages FROM tasks WHERE job_id = %s AND node_id = %s AND kind = 'call' ORDER BY seq",
                                          job["job_id"], node)]

        def told(job: dict, node: str, i: int = 0) -> tuple[bool, str]:
            """Whether the request of a step's i-th call, rebuilt, is what was sent, and the words it was sent."""
            sent_ = [t for t in a.http.get(f"/api/jobs/{job['job_id']}/tasks", params={"node_id": node}).json() if t.get("kind", "call") == "call"]
            req_ = a.http.get(f"/api/jobs/{job['job_id']}/tasks/{sent_[i]['task_id']}/request").json() if len(sent_) > i else {}
            return req_.get("matches") is True, " ".join(p_["text"] for m in req_.get("messages", []) for p_ in m["parts"] if p_["type"] == "text")

        probs = problems_of(a, sorting(window=4))
        check([p_["message"] for p_ in probs if p_["level"] == "error"] == [
            "Sort pages sorts each page, so Classify, the step that decides, must read one page per call. Set the line into Classify "
            "to Map with a window of 1 from a file, or set Sort pages to decide for the whole document."]
            and a.http.post("/api/jobs", json={"graph": sorting(window=4), "flow_name": "e2e sort", "document_id": "doc_sample_medical_mixed"}).status_code == 400,
            "sorting each page is refused when the deciding step reads four pages per call, and such a flow does not run", str(probs)[:300])
        probs = problems_of(a, sorting())
        est = a.http.post("/api/estimate", json={"graph": sorting(), "documents": {"src": "doc_sample_medical_mixed"}}).json()
        sw_ = (est.get("switches") or [{}])[0]
        check(probs == [] and sw_.get("mode") == "item" and [x["id"] for x in sw_.get("exits", [])] == ["appeals", "medical", "fax", "else"]
              and sum(x["counted"] for x in sw_["exits"]) == 1
              and all(est["per_node"][n]["items_in"] == 16 for n in ("appeal", "notes", "faxnote", "rest"))
              and abs(est["cost"] - est["per_node"]["classify"]["cost"] - max(x["cost"] for x in sw_["exits"])) < 1e-9,
              "sorting each page: no problems, and the estimate counts the dearest exit as if every page went down it", f"{probs} {sw_}")
        job, steps, outs = switch_run(sorting(), "doc_sample_medical_mixed")
        medical = [2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15]
        want = [{"id": "appeals", "name": "Appeals", "items": 0, "pages": []},
                {"id": "medical", "name": "Medical", "items": 12, "pages": medical},
                {"id": "fax", "name": "Fax pages", "items": 2, "pages": [1, 16]},
                {"id": "else", "name": "Everything else", "items": 2, "pages": [7, 8]}]
        rec = steps["sort"].get("switch") or {}
        check(job["state"] == "done" and not job.get("error") and rec.get("mode") == "item" and rec.get("taken") is None
              and rec.get("results") == 16 and rec.get("paths") == want and steps["sort"]["items_in"] == 16,
              "each page is sorted to the first path it meets: 12 medical pages, the two fax pages, and two to Everything else",
              f"{job['state']} {job.get('error')} {rec}")
        check(pages_of(job, "notes") == [[2, 3, 4, 5], [6, 9, 10, 11], [12, 13, 14, 15]] and steps["notes"]["items_in"] == 12
              and steps["notes"]["tasks_total"] == 3,
              "a Map on one path runs in windows over that path's pages only, in the order of the file", str(pages_of(job, "notes")))
        check(pages_of(job, "faxnote") == [[1, 16]] and steps["faxnote"]["instruction"] == "reduce" and steps["faxnote"]["items_in"] == 2,
              "a Reduce on another path is one call over that path's pages only", str(pages_of(job, "faxnote")))
        check(pages_of(job, "rest") == [[7], [8]] and calls_of(job, "sort", "appeal") == 0 and a.steps_exact([job["job_id"]])
              and sorted(p_ for n in ("notes", "faxnote", "rest") for ps in pages_of(job, n) for p_ in ps) == list(range(1, 17)),
              "Everything else receives the rest, and every page went down exactly one path", str(pages_of(job, "rest")))
        check(steps["appeal"]["state"] == "skipped" and steps["appeal"]["skip_reason"] == "No pages went to Appeals at Sort pages"
              and outs["o_appeal"]["skipped"] is True
              and outs["o_appeal"]["skip_reason"] == "Appeal note did not run, because no pages went to Appeals at Sort pages"
              and all(has_text(outs[o_]) and not outs[o_]["skipped"] for o_ in ("o_notes", "o_fax", "o_rest")),
              "a path that no page went to is skipped with the reason, and its output is returned as not written",
              f"{steps['appeal']} {outs['o_appeal'].get('skip_reason')}")
        ok1, said1 = told(job, "notes", 1)
        ok2, said2 = told(job, "faxnote")
        ok3, said3 = told(job, "notes", 0)
        check(ok1 and ok2 and ok3 and "pages 7-8 of the file are not in this request" in said1
              and "pages 2-15 of the file are not in this request" in said2 and "not consecutive" not in said3,
              "a call whose pages are not neighbours is told which pages are missing, and one whose pages are neighbours is not",
              f"{said1[-300:]} | {said2[-300:]}")
        check(outs["switches"] == [{"node_id": "sort", "title": "Sort pages", "state": "done", "mode": "item", "exit": None, "path": None,
                                    "reason": None, "paths": want}]
              and [e["data"] for e in job["events"] if e["kind"] == "switch_decided"] == [rec],
              "the Results screen and the Run screen are given every path with its count and its pages", str(outs.get("switches"))[:300])
        st = a.http.get(f"/api/v1/jobs/{job['job_id']}").json()
        res = a.http.get(f"/api/v1/jobs/{job['job_id']}/results").json()
        pub = {o_["name"]: o_ for o_ in res.get("outputs") or []}
        check(st["status"] == "done" and st["progress"]["switches"] == [{"switch": "Sort pages", "status": "done", "mode": "item", "exit": None,
                                                                         "path": None, "reason": None, "paths": want}]
              and res.get("switches") == st["progress"]["switches"] and pub["Appeal out"]["skipped"] is True
              and pub["Appeal out"]["reason"] == outs["o_appeal"]["skip_reason"] and bool(pub["Notes out"]["text"]),
              "a caller is given the same: the switch's mode, every path with its pages, and the output not written with its reason",
              str(st.get("progress", {}).get("switches"))[:300])
        # A second step after the sort. Notes reads the medical pages one at a time, and Digest reads Notes' pages in
        # windows of four: the pages were thinned out two steps back, and the window that holds 6 and 9 still says so.
        later = sorting()
        next(e for e in later["edges"] if e["id"] == "en")["data"]["window"] = 1
        digest = json.loads(json.dumps(next(n for n in later["nodes"] if n["id"] == "notes")))
        digest.update(id="digest", position={"x": 900, "y": 560})
        digest["data"]["title"] = "Digest"
        later["nodes"] += [digest, {"id": "o_digest", "type": "output", "position": {"x": 1200, "y": 560}, "data": {"title": "Digest out", "format": "text"}}]
        later["edges"] += [{"id": "ed", "source": "notes", "target": "digest", "data": {"instruction": "map", "window": 4, "overlap": 0, "consume": "pages"}},
                           {"id": "o5", "source": "digest", "target": "o_digest", "data": {}}]
        job, steps, outs = switch_run(later, "doc_sample_medical_mixed")
        ok0, said0 = told(job, "digest", 0)
        ok1, said1 = told(job, "digest", 1)
        check(job["state"] == "done" and pages_of(job, "notes") == [[p_] for p_ in medical]
              and pages_of(job, "digest") == [[2, 3, 4, 5], [6, 9, 10, 11], [12, 13, 14, 15]] and ok0 and ok1
              and "These pages are not consecutive: pages 7-8 of the file are not in this request" in said1 and "not consecutive" not in said0
              and a.sql("SELECT count(*) FILTER (WHERE payload ? 'gaps'), count(*) FROM tasks WHERE job_id = %s "
                        "AND node_id = ANY(%s) AND kind = 'call'", job["job_id"], ["notes", "digest"]) == [(1, 15)],
              "a second step after a sort is told too when the pages of one of its calls are not neighbours, and only that call is",
              f"{job['state']} {pages_of(job, 'digest')} {said1[-300:]}")
        # The same switch deciding for the whole document: the first path whose rule any page meets takes every page.
        job, steps, outs = switch_run(sorting("document"), "doc_sample_medical_mixed")
        check(job["state"] == "done" and taken(steps["sort"]) == "medical" and pages_of(job, "notes") == [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12], [13, 14, 15, 16]]
              and all(steps[n]["state"] == "skipped" and "Sort pages took the path Medical" in steps[n]["skip_reason"] for n in ("appeal", "faxnote", "rest"))
              and told(job, "notes", 1)[0] and "not consecutive" not in told(job, "notes", 1)[1],
              "the same switch set to the whole document sends every page down one path, as a line from the step itself would",
              f"{job['state']} {steps.get('sort')}")

        # ---------------------------------------------------------------- a Filter that reads what it kept in windows
        print("a Filter that reads what it kept in windows")

        def filtering(**line: object) -> dict:
            g = sorting()
            g["nodes"] = [n for n in g["nodes"] if n["id"] in ("src", "classify", "notes", "o_notes")]
            g["edges"] = [e for e in g["edges"] if e["id"] in ("e1", "o2")] + [
                {"id": "ek", "source": "classify", "target": "notes", "data": {
                    "instruction": "filter", "consume": "pages", "rule": {"field": "category", "op": "equals", "value": "medical"}, **line}}]
            return g

        job, steps, outs = switch_run(filtering(window=5, overlap=1), "doc_sample_medical_mixed")
        check(job["state"] == "done" and pages_of(job, "notes") == [[p_] for p_ in medical]
              and (steps["notes"]["items_in"], steps["notes"]["items_kept"], steps["notes"]["tasks_total"]) == (16, 12, 12)
              and "not consecutive" not in told(job, "notes", 5)[1],
              "a Filter with no reading set makes one call per kept page, as before, whatever window is left on its line",
              str(pages_of(job, "notes")))
        probs = problems_of(a, filtering(read="windows", window=5, overlap=1))
        job, steps, outs = switch_run(filtering(read="windows", window=5, overlap=1), "doc_sample_medical_mixed")
        ok, said = told(job, "notes", 1)
        planned = [e["data"] for e in job["events"] if e["kind"] == "step_planned" and e["node_id"] == "notes"]
        check(probs == [] and job["state"] == "done" and pages_of(job, "notes") == [[2, 3, 4, 5, 6], [6, 9, 10, 11, 12], [12, 13, 14, 15]]
              and (steps["notes"]["items_in"], steps["notes"]["items_kept"], steps["notes"]["tasks_total"]) == (16, 12, 3)
              and a.steps_exact([job["job_id"]]) and has_text(outs["o_notes"])
              and planned and (planned[0]["read"], planned[0]["window"], planned[0]["overlap"], planned[0]["kept"], planned[0]["tasks"]) == ("windows", 5, 1, 12, 3),
              "a Filter that reads in windows of five with an overlap of one makes three calls over the twelve kept pages",
              f"{job['state']} {job.get('error')} {pages_of(job, 'notes')} {planned}")
        check(ok and "pages 7-8 of the file are not in this request" in said and "not consecutive" not in told(job, "notes", 0)[1],
              "a window of kept pages that are not neighbours says which pages are missing", said[-300:])
        job, steps, outs = switch_run(filtering(read="all"), "doc_sample_medical_mixed")
        ok, said = told(job, "notes")
        check(job["state"] == "done" and pages_of(job, "notes") == [medical] and steps["notes"]["items_kept"] == 12
              and steps["notes"]["tasks_total"] == 1 and ok and "pages 7-8 of the file are not in this request" in said,
              "a Filter that reads all at once makes one call over every kept page", f"{job['state']} {pages_of(job, 'notes')}")

        # ---------------------------------------------------------------- a flow drawn with the earlier gate block
        print("a flow drawn with the earlier gate block")
        old = gate_graph("not_equals")
        probs = problems_of(a, old)
        est = a.http.post("/api/estimate", json={"graph": old, "pages": 2}).json()
        check(not [p_ for p_ in probs if p_["level"] == "error"] and not any("gate" in p_["message"].lower() for p_ in probs)
              and [(x["id"], x["name"]) for x in (est.get("switches") or [{}])[0].get("exits", [])] == [("if", "If"), ("else", "Everything else")],
              "a graph with a gate is accepted: it has no problems, and its estimate lists the exits If and Everything else", f"{probs} {est.get('switches')}")
        job, steps, outs = switch_run(old)
        node = next(n for n in job["graph"]["nodes"] if n["id"] == "switch")
        check(job["state"] == "done" and node["type"] == "switch" and node["data"]["mode"] == "document"
              and node["data"]["paths"] == [{"id": "if", "name": "If", "rule": {"field": "route", "op": "not_equals", "value": "URGENT"}, "over": "any"}]
              and next(e for e in job["graph"]["edges"] if e["id"] == "e5")["data"]["exit"] == "else"
              and a.sql("SELECT graph->'nodes' @> '[{\"type\": \"switch\"}]', graph->'nodes' @> '[{\"type\": \"gate\"}]' FROM jobs WHERE job_id = %s",
                        job["job_id"]) == [(True, False)],
              "run as it is, it becomes a flow with a switch: one path named If, and Otherwise is Everything else", str(node))
        check(taken(steps["switch"]) == "else" and steps["no"]["state"] == "done" and has_text(outs["o_no"])
              and steps["yes"]["state"] == "skipped" and "Urgent? took the path Everything else" in steps["yes"]["skip_reason"]
              and outs["switches"][0]["path"] == "Everything else" and calls_of(job, "yes") == 0,
              "and it runs as it did: the rule is not met, so the step that was on Otherwise runs and the one on If does not",
              f"{steps.get('switch')} {steps['yes'].get('skip_reason')}")
        # A flow, a saved version and a published version stored with a gate, as an earlier version of the application
        # stored them: written straight into the tables, then read and run through the application.
        stored = json.dumps(gate_graph("equals"))
        a.sql("INSERT INTO flows (flow_id, name, description, graph, version, published_version) VALUES "
              "('flow_e2e_old_gate', 'Old gate flow', '', %s::jsonb, 1, 1) RETURNING 1", stored)
        a.sql("INSERT INTO flow_versions (flow_id, version, name, graph, description) VALUES ('flow_e2e_old_gate', 1, 'Old gate flow', %s::jsonb, '') "
              "RETURNING 1", stored)
        got = a.http.get("/api/flows/flow_e2e_old_gate").json()
        runnable = a.http.get("/api/flows/flow_e2e_old_gate/runnable").json()
        kinds_ = lambda g_: sorted({n["type"] for n in g_["nodes"]})  # noqa: E731
        check(kinds_(got["graph"]) == kinds_(runnable["graph"]) == ["output", "source", "step", "switch"]
              and got.get("draft_differs") is False and a.sql("SELECT graph->'nodes' @> '[{\"type\": \"gate\"}]' FROM flows WHERE flow_id = 'flow_e2e_old_gate'") == [(True,)],
              "a stored flow with a gate is read as a flow with a switch, its draft is not shown as changed, and nothing stored is rewritten",
              f"{kinds_(got['graph'])} draft_differs={got.get('draft_differs')}")
        r = a.http.post("/api/v1/flows/old-gate-flow/jobs", json={"files": {"File": "doc_sample_trade_po"}})
        if check(r.status_code == 202, "a caller starts the published flow that was stored with a gate", f"{r.status_code} {r.text[:300]}"):
            jid = r.json()["job_id"]
            a.wait_jobs([jid])
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            sws = st["progress"]["switches"]
            check(st["status"] == "done" and len(sws) == 1 and (sws[0]["switch"], sws[0]["exit"], sws[0]["path"], sws[0]["mode"]) == ("Urgent?", "if", "If", "document")
                  and [(p_["id"], p_["items"]) for p_ in sws[0]["paths"]] == [("if", 1), ("else", 0)],
                  "it runs, and its status names the path If", str(sws))
            # The same job as an earlier version of the application left it: the block is a gate, it kept only the exit
            # "otherwise" and why, and the job's own graph still holds the gate.
            a.sql("UPDATE job_steps SET node_type = 'gate', gate_exit = 'otherwise', gate_why = 'Decide: route is URGENT was not so', "
                  "switch_result = NULL WHERE job_id = %s AND node_id = 'switch' RETURNING 1", jid)
            a.sql("UPDATE jobs SET graph = %s::jsonb WHERE job_id = %s RETURNING 1", stored, jid)
            job = a.http.get(f"/api/jobs/{jid}").json()
            step = next(s_ for s_ in job["steps"] if s_["node_id"] == "switch")
            outs = a.http.get(f"/api/jobs/{jid}/outputs").json()
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            res = a.http.get(f"/api/v1/jobs/{jid}/results")
            legacy = {"mode": "document", "exit": "else", "path": "Everything else", "reason": "Decide: route is URGENT was not so",
                      "paths": [{"id": "if", "name": "If", "items": None, "pages": None}, {"id": "else", "name": "Everything else", "items": None, "pages": None}]}
            check(step["node_type"] == "switch" and taken(step) == "else" and step["switch"]["taken"]["name"] == "Everything else"
                  and why(step) == "Decide: route is URGENT was not so"
                  and next(n for n in job["graph"]["nodes"] if n["id"] == "switch")["type"] == "switch"
                  and outs["switches"] == [{"node_id": "switch", "title": "Urgent?", "state": "done", **legacy}]
                  and st["progress"]["switches"] == [{"switch": "Urgent?", "status": "done", **legacy}]
                  and res.status_code == 200 and res.json()["switches"] == st["progress"]["switches"],
                  "a finished job that kept a gate's exit is still shown: Otherwise reads as Everything else, on every screen and to a caller",
                  f"{step} {outs.get('switches')}")
        # The stored flow on the other ways in: the list a caller reads, and the command line.
        listed_ = a.http.get("/api/v1/flows")
        r = cli("load", "--flow", "flow_e2e_old_gate", "--document", "doc_sample_trade_po", "--dry-run")
        said_line = next((line for line in r.stdout.splitlines() if line.startswith("switch ")), "")
        check(listed_.status_code == 200 and any(f_["flow_id"] == "flow_e2e_old_gate" and f_["name"] == "Old gate flow" for f_ in listed_.json()["flows"])
              and r.returncode == 0 and said_line.startswith("switch Urgent?: the figures count its dearest path, ")
              and "If about $" in said_line and "Everything else about $" in said_line and not any(line.startswith("gate ") for line in r.stdout.splitlines()),
              "the stored flow with a gate is listed for callers, and `load --dry-run` reads it as a flow with a switch",
              f"{listed_.status_code} {r.stdout[-300:]} {r.stderr[-300:]}")
        a.http.post("/api/flows/flow_e2e_old_gate/unpublish")
        a.sql("DELETE FROM flows WHERE flow_id = 'flow_e2e_old_gate' RETURNING 1")

        # Folders group flows on the Flows screen. A folder can sit inside a folder, and one that holds anything
        # cannot be deleted.
        top = a.http.post("/api/folders", json={"name": "  Common   flows "})
        sub_ = a.http.post("/api/folders", json={"name": "Extraction", "parent_id": top.json().get("folder_id")})
        check(top.status_code == 200 and top.json()["name"] == "Common flows" and top.json()["parent_id"] is None
              and sub_.status_code == 200 and sub_.json()["parent_id"] == top.json()["folder_id"],
              "a folder is created, and another inside it", f"{top.text[:200]} {sub_.text[:200]}")
        top_id, sub_id = top.json()["folder_id"], sub_.json()["folder_id"]
        twice = a.http.post("/api/folders", json={"name": "common FLOWS"})
        blank = a.http.post("/api/folders", json={"name": "   "})
        lost = a.http.post("/api/folders", json={"name": "X", "parent_id": "folder_none"})
        check(twice.status_code == 409 and blank.status_code == 400 and lost.status_code == 404,
              "a second folder of one name in one place, a folder with no name and a folder in a missing folder are refused",
              f"{twice.status_code} {blank.status_code} {lost.status_code}")
        made = a.http.post("/api/flows", json={"name": "Foldered flow", "folder_id": sub_id}).json()
        copy = a.http.post(f"/api/flows/{made['flow_id']}/duplicate").json()
        listed_ = {f_["flow_id"]: f_ for f_ in a.http.get("/api/flows").json()}
        check(listed_[made["flow_id"]]["folder_id"] == sub_id and listed_[copy["flow_id"]]["folder_id"] == sub_id,
              "a flow is created in a folder, and its copy lands in the same folder", str(listed_.get(made["flow_id"])))
        full = [a.http.delete(f"/api/folders/{top_id}"), a.http.delete(f"/api/folders/{sub_id}")]
        check([r.status_code for r in full] == [409, 409] and "not empty" in full[1].json().get("detail", "")
              and len(a.http.get("/api/folders").json()) == 2 and made["flow_id"] in {f_["flow_id"] for f_ in a.http.get("/api/flows").json()},
              "a folder that holds a folder or a flow is not deleted, and nothing inside it is lost",
              " ".join(f"{r.status_code} {r.text[:80]}" for r in full))
        loop_ = a.http.put(f"/api/folders/{top_id}", json={"parent_id": sub_id})
        self_ = a.http.put(f"/api/folders/{top_id}", json={"parent_id": top_id})
        check(loop_.status_code == 409 and self_.status_code == 409, "a folder cannot be moved into itself or into a folder inside it",
              f"{loop_.status_code} {self_.status_code}")
        moved = a.http.put(f"/api/flows/{made['flow_id']}/folder", json={"folder_id": None})
        nowhere = a.http.put(f"/api/flows/{made['flow_id']}/folder", json={"folder_id": "folder_none"})
        before = a.sql("SELECT revision, updated_at FROM flows WHERE flow_id = %s", copy["flow_id"])[0]
        a.http.put(f"/api/flows/{copy['flow_id']}/folder", json={"folder_id": top_id})
        after = a.sql("SELECT revision, updated_at, folder_id FROM flows WHERE flow_id = %s", copy["flow_id"])[0]
        check(moved.status_code == 200 and moved.json()["folder_id"] is None and nowhere.status_code == 404
              and after[:2] == before and after[2] == top_id,
              "a flow is moved to the top level and to another folder, and moving it is not an edit of its draft",
              f"{moved.status_code} {nowhere.status_code} {before} {after}")
        renamed = a.http.put(f"/api/folders/{sub_id}", json={"name": "Reading", "parent_id": None})
        check(renamed.status_code == 200 and renamed.json() == {"folder_id": sub_id, "name": "Reading", "parent_id": None},
              "a folder is renamed and moved to the top level", renamed.text[:200])
        # Folders are for the screen only: a caller finds a published flow in a folder by its name as before.
        a.http.put("/api/flows/flow_sample_contract/folder", json={"folder_id": top_id})
        by_name = a.http.get("/api/v1/flows/contract-file-review")
        check(by_name.status_code == 200 and "folder_id" not in by_name.json(),
              "a published flow in a folder is found by its name, and callers are told nothing about folders", by_name.text[:200])
        a.http.put("/api/flows/flow_sample_contract/folder", json={"folder_id": None})
        for fid_ in (made["flow_id"], copy["flow_id"]):
            a.http.delete(f"/api/flows/{fid_}")
        emptied = [a.http.delete(f"/api/folders/{sub_id}"), a.http.delete(f"/api/folders/{top_id}")]
        check([r.status_code for r in emptied] == [200, 200] and a.http.get("/api/folders").json() == [],
              "a folder that has been emptied is deleted", " ".join(str(r.status_code) for r in emptied))

        # Two moves at the same moment, each putting one folder inside the other. One must be refused: if both
        # went through, the two folders would hold each other and vanish from the screen with their flows.
        import threading
        rounds_ = []
        for k_ in range(6):
            fa = a.http.post("/api/folders", json={"name": f"Ring A{k_}"}).json()["folder_id"]
            fb = a.http.post("/api/folders", json={"name": f"Ring B{k_}"}).json()["folder_id"]
            got_: dict[str, int] = {}
            go_ = threading.Barrier(2)

            def move_(which: str, into: str) -> None:
                go_.wait()
                got_[which] = Http(a.base).put(f"/api/folders/{which}", json={"parent_id": into}).status_code
            ts_ = [threading.Thread(target=move_, args=(fa, fb)), threading.Thread(target=move_, args=(fb, fa))]
            [t.start() for t in ts_]
            [t.join() for t in ts_]
            parent_ = {f_["folder_id"]: f_["parent_id"] for f_ in a.http.get("/api/folders").json()}
            rounds_.append((sorted(got_.values()), sorted([parent_[fa] is None, parent_[fb] is None])))
            for f_ in sorted((fa, fb), key=lambda x: parent_[x] is None):       # the one inside first
                a.http.delete(f"/api/folders/{f_}")
        check(all(r_ == ([200, 409], [False, True]) for r_ in rounds_) and a.http.get("/api/folders").json() == [],
              "of two moves at the same moment that would put two folders inside each other, one is refused", str(rounds_))
        dup_: dict[int, int] = {}
        go2_ = threading.Barrier(2)

        def make_(k: int) -> None:
            go2_.wait()
            dup_[k] = Http(a.base).post("/api/folders", json={"name": "Twice at once"}).status_code
        ts_ = [threading.Thread(target=make_, args=(k,)) for k in (0, 1)]
        [t.start() for t in ts_]
        [t.join() for t in ts_]
        left_ = a.http.get("/api/folders").json()
        check(sorted(dup_.values()) == [200, 409] and len(left_) == 1, "two folders of one name made at the same moment: one is refused",
              f"{dup_} {left_}")
        for f_ in left_:
            a.http.delete(f"/api/folders/{f_['folder_id']}")

        # The live event stream, which every screen's progress depends on. A listener that joins a job gets every
        # event of it exactly once and in order: those already stored, then those that follow. A listener that
        # comes back with the last id it saw gets the rest and nothing twice.
        def listen_(job_id: str, after: int, last: int | None = None, seconds: float = 180) -> list[tuple[int, str]]:
            seen_: list[tuple[int, str]] = []
            url_ = f"{a.base}/api/stream?job_id={job_id}&after={after}"
            end_ = time.time() + seconds
            with urllib.request.urlopen(url_, timeout=30) as r_:
                kind_ = ""
                for raw_ in r_:
                    line_ = raw_.decode().rstrip("\n")
                    if line_.startswith("event: "):
                        kind_ = line_[7:]
                    elif line_.startswith("data: ") and kind_ == "event":
                        ev_ = json.loads(line_[6:])
                        seen_.append((ev_["event_id"], ev_["kind"]))
                        if ev_["kind"] in ("job_done", "job_failed", "job_cancelled") or (last is not None and ev_["event_id"] >= last):
                            break
                    if time.time() > end_:
                        break
            return seen_
        st_job = a.http.post("/api/jobs", json={"graph": switch_graph(), "flow_name": "Stream", "document_id": "doc_sample_trade_po"}).json()["job_ids"][0]
        live_ = listen_(st_job, 0)
        a.wait_jobs([st_job])
        stored_ = [r[0] for r in a.sql("SELECT event_id FROM events WHERE job_id = %s ORDER BY event_id", st_job)]
        ids_ = [i for i, _ in live_]
        upto_ = [i for i in stored_ if ids_ and i <= ids_[-1]]
        check(bool(live_) and live_[-1][1] == "job_done" and ids_ == upto_ and len(set(ids_)) == len(ids_) and len(ids_) >= 6,
              "the event stream gives a job's events once each and in order, from its start to its end",
              f"got {len(ids_)}, stored {len(upto_)}, missing {sorted(set(upto_) - set(ids_))[:8]}, last {live_[-1:]}")
        mid_ = ids_[len(ids_) // 2] if ids_ else 0
        again_ = [i for i, _ in listen_(st_job, mid_, last=stored_[-1] if stored_ else 0, seconds=30)]
        # It is sent a few it already has as well (the stream starts 300 ids before the place asked for, since an
        # event can be stored behind a later one), each once and in order; the reader skips those by their id.
        check(bool(stored_) and [i for i in again_ if i > mid_] == [i for i in stored_ if i > mid_]
              and again_ == sorted(set(again_)) and all(i > mid_ - 300 for i in again_),
              "a listener that comes back with the last event it saw gets the rest of them, each once and in order",
              f"got {len(again_)}, expected at least {len([i for i in stored_ if i > mid_])}")
        fixes_2026_12_23(a, conninfo, gw_port, st_job, stored_)

        # A reply the model declines ends the job with words that say so. It is not sent again, since the same
        # request would be declined again, and it is not stored as a result.
        refuse_ = {"inputs": [], "nodes": [
            {"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": {"title": "File", "default_document": "doc_sample_trade_po"}},
            {"id": "ask", "type": "step", "position": {"x": 300, "y": 0}, "data": {
                "title": "Ask", "model": "haiku", "max_tokens": 200, "expected_output": 40, "thinking": "off",
                "system": "FAKE_REFUSE Answer briefly.", "instructions": "Do the step.", "output": {"type": "text", "fields": []}}},
            {"id": "out", "type": "output", "position": {"x": 600, "y": 0}, "data": {"title": "Answer", "format": "text"}}],
            "edges": [{"id": "e1", "source": "src", "target": "ask", "data": {"instruction": "reduce"}},
                      {"id": "e2", "source": "ask", "target": "out", "data": {}}]}
        rj = a.http.post("/api/jobs", json={"graph": refuse_, "flow_name": "Declined", "document_id": "doc_sample_trade_po"})
        rj_id = rj.json()["job_ids"][0] if rj.status_code == 200 else ""
        rj_job = a.wait_jobs([rj_id])[0] if rj_id else {}
        rj_calls = a.sql("SELECT outcome, count(*) FROM calls WHERE job_id = %s GROUP BY 1", rj_id) if rj_id else []
        rj_out = a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND state = 'done' AND node_id = 'ask'", rj_id)[0][0] if rj_id else -1
        check(rj_job.get("state") == "failed" and "The model declined this request" in str(rj_job.get("error"))
              and "Ask" in str(rj_job.get("error")) and rj_calls == [("refusal", 1)] and rj_out == 0,
              "a reply the model declines fails the job with words that say so, and is neither sent again nor kept as a result",
              f"{rj.status_code} {rj_job.get('state')} {str(rj_job.get('error'))[:200]} {rj_calls} {rj_out}")

        # A job that was submitted before the change and is still running. Its model is held back so that no call of
        # it is sent; its own graph and its gate's row are then put back as the earlier version stored them, and the
        # model is let go. The worker and the planner read the job's graph from here on: it must run as a switch.
        stored_job = json.dumps(gate_graph("not_equals"))
        a.sql("UPDATE quota SET hold_until = clock_timestamp() + interval '10 minutes' WHERE model = 'haiku' RETURNING 1")
        try:
            r = a.http.post("/api/jobs", json={"graph": gate_graph("not_equals"), "flow_name": "e2e old gate", "document_id": "doc_sample_trade_po"})
            r.raise_for_status()
            jid = r.json()["job_ids"][0]
            a.sql("UPDATE jobs SET graph = %s::jsonb WHERE job_id = %s RETURNING 1", stored_job, jid)
            a.sql("UPDATE job_steps SET node_type = 'gate' WHERE job_id = %s AND node_id = 'switch' RETURNING 1", jid)
            unsent = a.sql("SELECT (SELECT count(*) FROM calls WHERE job_id = %s), (SELECT count(*) FROM tasks WHERE job_id = %s "
                           "AND state NOT IN ('ready', 'waiting'))", jid, jid)[0]
        finally:
            a.sql("UPDATE quota SET hold_until = NULL WHERE model = 'haiku' RETURNING 1")
            a.sql("SELECT pg_notify('de_wake', 'e2e')")       # the worker sleeps until the hold it was told of would end
        a.wait_jobs([jid], 120)
        job = a.http.get(f"/api/jobs/{jid}").json()
        steps = {s_["node_id"]: s_ for s_ in job["steps"]}
        still_gate = a.sql("SELECT graph->'nodes' @> '[{\"type\": \"gate\"}]', graph->'nodes' @> '[{\"type\": \"switch\"}]' FROM jobs WHERE job_id = %s", jid)
        check(tuple(unsent) == (0, 0) and job["state"] == "done" and not job.get("error") and still_gate == [(True, False)]
              and taken(steps["switch"]) == "else" and steps["switch"]["node_type"] == "switch"
              and steps["no"]["state"] == "done" and steps["yes"]["state"] == "skipped"
              and "Urgent? took the path Everything else" in (steps["yes"]["skip_reason"] or "") and steps["join"]["state"] == "done"
              and next(n for n in job["graph"]["nodes"] if n["id"] == "switch")["type"] == "switch" and a.steps_exact([jid]),
              "a job that holds a gate in its own graph and had sent nothing runs to its end as a switch: the worker and the planner read it so",
              f"{unsent} {job['state']} {job.get('error')} {still_gate} { {k: v['state'] for k, v in steps.items()} }")
        # Every other screen and caller reads that job's graph, with the gate still stored in it.
        outs = a.http.get(f"/api/jobs/{jid}/outputs")
        chk = a.http.get(f"/api/jobs/{jid}/checks")
        others = a.http.get(f"/api/jobs/{jid}/checks/others")
        cache_ = a.http.get(f"/api/jobs/{jid}/cache")
        no_task = a.sql("SELECT task_id FROM tasks WHERE job_id = %s AND node_id = 'no' AND kind = 'call'", jid)[0][0]
        req_ = a.http.get(f"/api/jobs/{jid}/tasks/{no_task}/request")
        st = a.http.get(f"/api/v1/jobs/{jid}")
        res = a.http.get(f"/api/v1/jobs/{jid}/results")
        ok = all(x.status_code == 200 for x in (outs, chk, others, cache_, req_, st, res))
        check(ok and outs.json()["switches"][0]["path"] == "Everything else"
              and {o_["title"]: o_["skipped"] for o_ in outs.json()["outputs"]} == {"Yes out": True, "No out": False, "Join out": False}
              and {s_["node_id"] for s_ in cache_.json()["steps"]} >= {"first", "decide", "no", "join"}
              and req_.json().get("matches") is True
              and st.json()["progress"]["switches"][0]["path"] == "Everything else" and st.json()["status"] == "done"
              and res.json()["switches"] == st.json()["progress"]["switches"],
              "its results, its checks, its cache table, a request it sent and its status for a caller are all read with the gate as a switch",
              str([x.status_code for x in (outs, chk, others, cache_, req_, st, res)]) + (cache_.text[:200] if ok else ""))

        # JSON that only looks like a graph is not one. A value input named "nodes" that holds a list of valves, one of
        # type "gate", and a step's result of the same shape come back from the database exactly as they went in.
        valves = [{"id": "V-101", "type": "gate", "size": "2 in"}, {"id": "V-102", "type": "globe", "size": "1 in"}]
        with_value = switch_graph()
        with_value["inputs"] = [{"name": "nodes", "type": "json", "default": None, "description": "The valves"}]
        next(n for n in with_value["nodes"] if n["id"] == "yes")["data"]["instructions"] = "Do the step for {{nodes}}."
        r = a.http.post("/api/jobs", json={"graph": with_value, "flow_name": "e2e valves", "document_id": "doc_sample_trade_po",
                                           "values": {"nodes": valves}})
        if check(r.status_code < 300, "a run takes a JSON value input named nodes", f"{r.status_code} {r.text[:300]}"):
            jid = r.json()["job_ids"][0]
            a.wait_jobs([jid])
            a.sql("UPDATE tasks SET output_data = %s::jsonb WHERE job_id = %s AND node_id = 'yes' AND kind = 'call' RETURNING 1",
                  json.dumps({"nodes": valves}), jid)
            outs = a.http.get(f"/api/jobs/{jid}/outputs").json()
            yes_out = next(o_ for o_ in outs["outputs"] if o_["node_id"] == "o_yes")
            listed_ = a.http.get(f"/api/jobs/{jid}/tasks", params={"node_id": "yes"}).json()
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            check(st["status"] == "done" and st["values"] == {"nodes": valves}
                  and [(v_["name"], v_["value"]) for v_ in outs["values"]] == [("nodes", valves)]
                  and [it["data"] for it in yes_out["items"]] == [{"nodes": valves}]
                  and [t_["output_data"] for t_ in listed_] == [{"nodes": valves}]
                  and a.sql("SELECT input_values FROM jobs WHERE job_id = %s", jid) == [({"nodes": valves},)],
                  "a value input and a step's result that hold a list named nodes are given back untouched: nothing is added, and gate stays gate",
                  f"{st.get('values')} {outs.get('values')} {yes_out.get('items')}")

        # ---------------------------------------------------------------- the sample flow with a screening pass
        print("the screened medical summary (a sample flow with a switch and a Filter on its last path)")
        screened_id = "flow_sample_screened_summary"
        listed = [f for f in a.http.get("/api/flows").json() if f["is_sample"]]
        check(len(listed) == 7 and any(f["flow_id"] == screened_id and f["name"] == "Medical record summary, screened"
                                       and f["published_version"] == 1 for f in listed),
              "seven sample flows are installed, the screened summary among them and published",
              str([(f["flow_id"], f["published_version"]) for f in listed]))
        files = {r[0]: r[1] for r in a.sql("SELECT document_id, pages FROM documents WHERE document_id = ANY(%s)",
                                           ["doc_sample_claim_appeal", "doc_sample_claim_denial", "doc_sample_medical_mixed"])}
        check(files == {"doc_sample_claim_appeal": 2, "doc_sample_claim_denial": 2, "doc_sample_medical_mixed": 16}
              and a.sample_files(screened_id) == {"source": "doc_sample_medical_mixed"},
              "its three sample files are installed, and the mixed record is the one it names", str(files))
        r = cli("load", "--flow", screened_id, "--document", "doc_sample_medical_mixed", "--dry-run")
        said_line = next((line for line in r.stdout.splitlines() if line.startswith("switch ")), "")
        check(r.returncode == 0 and said_line.startswith("switch Appeal or denial?: the figures count its dearest path, Everything else "
                                                         "(Appeal or denial found about $0.00, Everything else about $")
              and "gate" not in r.stdout.lower().replace("gateway", ""),
              "`load --dry-run` names the switch, each of its paths with its cost, and the one the figures count", r.stdout[-400:] + r.stderr[-300:])
        screened = a.http.get(f"/api/flows/{screened_id}/runnable").json()["graph"]
        probs = problems_of(a, screened)
        est = a.http.post("/api/estimate", json={"graph": screened, "documents": {"source": "doc_sample_medical_mixed"}}).json()
        check(probs == [] and est.get("pages") == 16 and est["per_node"]["classify"]["calls"] == 16 and est["cost"] > 0
              and [(g_["counted"], g_["exits"][0]["name"], g_["exits"][0]["cost"]) for g_ in est.get("switches") or []]
              == [("else", "Appeal or denial found", 0)],
              "it has no problems, and its estimate counts the summary and nothing for the path that stops",
              f"{probs} {str(est.get('switches'))[:200]}")

        def screened_run(categories: list[str], document: str) -> tuple[dict, dict, dict]:
            """The sample flow with the answers of Classify page fixed in advance: a field that allows one value
            can only be given that value, whatever the fake gateway does. With two categories it picks between them."""
            g = json.loads(json.dumps(screened))
            fields = {f["name"]: f for f in next(n for n in g["nodes"] if n["id"] == "classify")["data"]["output"]["fields"]}
            fields["category"]["values"] = categories
            return switch_run(g, document)

        def calls_made(job: dict) -> dict[str, int]:
            """The requests the job sent to the gateway, by block and kind, from the record of calls."""
            rows = a.sql("SELECT node_id, kind, count(*) FROM calls WHERE job_id = %s GROUP BY 1, 2", job["job_id"])
            return {f"{n}:{k}": c for n, k, c in rows}

        def pages_table(outs: dict, n: int) -> list[dict]:
            """The rows of the output fed by Classify page, when it holds one row per page with the three columns."""
            o = outs.get("out_pages") or {}
            t = o.get("table") or {}
            ok = (o.get("skipped") is False and o.get("state") == "done" and o.get("format") == "table"
                  and t.get("columns") == ["page", "category", "reason"] and len(t.get("rows") or []) == n == len(o.get("items") or []))
            return t["rows"] if ok else []

        fields = [f["name"] for f in next(n for n in screened["nodes"] if n["id"] == "classify")["data"]["output"]["fields"]]
        stop_path = next(n for n in screened["nodes"] if n["id"] == "switch")["data"]["paths"][0]
        gate_rule = stop_path["rule"]
        check(fields == ["category", "reason"] and gate_rule == {"field": "category", "op": "in", "value": "claim_appeal, claim_denial"}
              and stop_path["name"] == "Appeal or denial found" and not any(n["type"] == "gate" for n in screened["nodes"])
              and [o["data"]["title"] for o in screened["nodes"] if o["type"] == "output"] == ["Summary with citations", "Page categories"],
              "its switch tests the category itself, and it has a second output for the pages as classified", f"{fields} {gate_rule}")

        # 1. A page is an appeal or a denial: the switch takes its path, where nothing is connected, and the run stops.
        job, steps, outs = screened_run(["claim_denial"], "doc_sample_claim_denial")
        said_why = "Classify page: category is one of claim_appeal, claim_denial was so for 2 of 2 results, and the rule needs at least one"
        check(job["state"] == "done" and taken(steps["switch"]) == "stop" and why(steps["switch"]) == said_why,
              "an appeal or denial page: the switch takes the path that stops and says why, and the job is done",
              f"{job['state']} {job.get('error')} {steps.get('switch')}")
        took = f"Appeal or denial? took the path Appeal or denial found ({said_why})"
        check(steps["summarize"]["state"] == "skipped" and steps["summarize"]["skip_reason"] == took
              and steps["final"]["state"] == "skipped" and steps["final"]["skip_reason"] == f"Summarize page did not run, because {took}",
              "an appeal or denial page: neither summary step runs, and each says why",
              f"{steps['summarize'].get('skip_reason')} | {steps['final'].get('skip_reason')}")
        o = outs["out_summary"]
        check(o["skipped"] is True and o["skip_reason"] == f"Final summary did not run, because {took}" and not o["items"]
              and outs["switches"] == [{"node_id": "switch", "title": "Appeal or denial?", "state": "done", "mode": "document",
                                        "exit": "stop", "path": "Appeal or denial found", "reason": said_why,
                                        "paths": [{"id": "stop", "name": "Appeal or denial found", "items": 2, "pages": [1, 2]},
                                                  {"id": "else", "name": "Everything else", "items": 0, "pages": []}]}],
              "an appeal or denial page: the output is returned as not written, with the reason", str(o)[:300])
        made = calls_made(job)
        check(set(made) <= {"classify:call", "classify:warmup"} and made.get("classify:call") == 2
              and calls_of(job, "summarize", "final", "switch") == 0 and a.steps_exact([job["job_id"]]),
              "an appeal or denial page: the only calls made are the classify calls", str(made))
        rows = pages_table(outs, 2)
        check([(r_["page"], r_["category"]) for r_ in rows] == [("1", "claim_denial"), ("2", "claim_denial")] and all(r_["reason"] for r_ in rows),
              "an appeal or denial page: the output in front of the switch is written, one row per page with its category and reason",
              str(outs.get("out_pages"))[:300])

        # 2. No appeal or denial, and some medical pages: only those pages are summarized, under their own numbers.
        job, steps, outs = screened_run(["medical", "other"], "doc_sample_medical_mixed")
        said = {r[0][0]: (r[1] or {}).get("category") for r in a.sql(
            "SELECT pages, output_data FROM tasks WHERE job_id = %s AND node_id = 'classify' AND kind = 'call'", job["job_id"])}
        medical = sorted(p for p, c in said.items() if c == "medical")
        summarized = sorted(r[0] for r in a.sql(
            "SELECT pages FROM tasks WHERE job_id = %s AND node_id = 'summarize' AND kind = 'call'", job["job_id"]))
        check(job["state"] == "done" and taken(steps["switch"]) == "else" and "0 of 16 results" in why(steps["switch"]),
              "no appeal or denial page: the switch takes Everything else", f"{job['state']} {job.get('error')} {steps.get('switch')}")
        check(len(said) == 16 and 0 < len(medical) < 16 and summarized == [[p] for p in medical]
              and steps["summarize"]["items_in"] == 16 and steps["summarize"]["items_kept"] == len(medical),
              "only the pages classified as medical reach Summarize page, one page per call, under their own page numbers",
              f"medical {medical}, summarized {summarized}")
        sent = a.http.get(f"/api/jobs/{job['job_id']}/tasks", params={"node_id": "summarize"}).json()
        sent = [t for t in sent if t.get("kind", "call") == "call"]
        req = a.http.get(f"/api/jobs/{job['job_id']}/tasks/{sent[0]['task_id']}/request").json() if sent else {}
        parts = [p for m in req.get("messages", []) for p in m["parts"]]
        attached = [p for p in parts if p["type"] == "file"]
        told = " ".join(p["text"] for p in parts if p["type"] == "text")
        check(req.get("matches") is True and bool(sent) and [p["pages"] for p in attached] == [sent[0]["pages"]]
              and len(sent[0]["pages"]) == 1 and f"is page {sent[0]['pages'][0]} of" in told,
              "a Summarize page call is sent one page, and is told its number in the file", f"{attached} {told[:200]}")
        o = outs["out_summary"]
        made = calls_made(job)
        check(not o["skipped"] and has_text(o) and sorted(o["items"][0]["pages"]) == medical and made.get("final:call") == 1
              and made.get("summarize:call") == len(medical) and made.get("classify:call") == 16 and a.steps_exact([job["job_id"]]),
              "the final summary is written from those pages only", f"{made} pages {o['items'][0]['pages'] if o['items'] else None}")
        rows = pages_table(outs, 16)
        check({int(r_["page"]): r_["category"] for r_ in rows} == said and sorted(int(r_["page"]) for r_ in rows if r_["category"] != "medical")
              == sorted(p for p in said if p not in medical),
              "the pages output lists every page with its category, so the pages left out can be seen", str(rows)[:300])

        # 3. No appeal or denial, and no medical page: the Filter keeps nothing.
        job, steps, outs = screened_run(["other"], "doc_sample_medical_mixed")
        check(job["state"] == "done" and not job.get("error") and taken(steps["switch"]) == "else",
              "no medical page: the switch takes Everything else and the job finishes as done", f"{job['state']} {job.get('error')}")
        cause = "no results matched category is medical (0 of 16)"
        check(steps["summarize"]["state"] == "skipped" and steps["summarize"]["items_kept"] == 0 and steps["summarize"]["tasks_total"] == 0
              and steps["summarize"]["skip_reason"] == "No results matched category is medical (0 of 16), so Summarize page did not run"
              and steps["final"]["state"] == "skipped" and steps["final"]["tasks_total"] == 0
              and steps["final"]["skip_reason"] == f"Summarize page did not run, because {cause}",
              "no medical page: the Filter keeps nothing, and both summary steps are marked as not run with the reason",
              f"{steps['summarize']} {steps['final']}"[:400])
        o = outs["out_summary"]
        made = calls_made(job)
        check(o["skipped"] is True and o["items"] == [] and o["skip_reason"] == f"Final summary did not run, because {cause}"
              and set(made) <= {"classify:call", "classify:warmup"}
              and made.get("classify:call") == 16 and calls_of(job, "summarize", "final", "switch") == 0 and a.steps_exact([job["job_id"]]),
              "no medical page: the summary is returned as not written with the reason, and the only calls made are the classify calls",
              f"{o} {made}"[:300])
        kinds = [(e["kind"], e["data"]) for e in a.http.get(f"/api/jobs/{job['job_id']}").json().get("events", []) if e["node_id"] == "summarize"]
        check(kinds == [("step_planned", {"tasks": 0, "kept": 0, "instruction": "filter"}),
                        ("filter_applied", {"kept": 0, "of": 16, "rule": "category is medical"}),
                        ("step_skipped", {"reason": steps["summarize"]["skip_reason"], "output": False, "switch": False, "filter": True})],
              "no medical page: the Run screen is told the Filter kept 0 of 16 and that the step did not run", str(kinds)[:300])
        check(len(pages_table(outs, 16)) == 16 and all(r_["category"] == "other" for r_ in pages_table(outs, 16)),
              "no medical page: the pages output is written, and shows why nothing was summarized", str(outs.get("out_pages"))[:200])
        res = a.http.get(f"/api/v1/jobs/{job['job_id']}/results").json()
        pub = {o_["name"]: o_ for o_ in res.get("outputs") or []}
        summary, listed_pages = pub.get("Summary with citations", {}), pub.get("Page categories", {})
        check(res.get("status") == "done" and summary.get("skipped") is True and summary.get("text") == "" and summary.get("items") == []
              and summary.get("reason") == f"Final summary did not run, because {cause}"
              and (res.get("switches") or [{}])[0].get("exit") == "else"
              and listed_pages.get("skipped") is False and len(listed_pages.get("items") or []) == 16
              and len((listed_pages.get("table") or {}).get("rows") or []) == 16,
              "no medical page: a caller receives the summary marked as not written with the reason, and the table of pages",
              str(summary)[:200])
        st = a.http.get(f"/api/v1/jobs/{job['job_id']}").json()
        by_step = {s_["step"]: s_ for s_ in st["progress"]["steps"]}
        check(st["status"] == "done" and st["error"] is None and by_step["Summarize page"]["status"] == by_step["Final summary"]["status"] == "skipped"
              and by_step["Summarize page"]["reason"] == steps["summarize"]["skip_reason"]
              and by_step["Final summary"]["reason"] == steps["final"]["skip_reason"]
              and st["progress"]["steps_done"] == st["progress"]["steps_total"],
              "no medical page: the job's status is done, with both summary steps skipped and the reason", str(by_step)[:300])

        # The sample as installed, started by name as a caller would, on each of its sample files. The fake gateway
        # knows these three files by name and gives each page its intended category, so every way a run can end is
        # seen with nothing fixed in advance: this is what a person sees when running the flow by hand.
        def by_name(file_id: str, pages: str | None = None) -> tuple[dict, dict, dict]:
            body: dict = {"files": {"Patient record": file_id}}
            if pages:
                body["pages"] = pages
            r = a.http.post("/api/v1/flows/medical-record-summary-screened/jobs", json=body)
            if r.status_code != 202:
                return {"status": f"{r.status_code} {r.text[:200]}"}, {}, {}
            jid = r.json()["job_id"]
            a.wait_jobs([jid])
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            res = a.http.get(f"/api/v1/jobs/{jid}/results").json()
            return st, res, {o_["name"]: o_ for o_ in res.get("outputs") or []}

        def categories(out: dict) -> dict[int, str]:
            return {int(r_["page"]): r_["category"] for r_ in (out.get("table") or {}).get("rows") or []}

        for file_id, cat in (("doc_sample_claim_appeal", "claim_appeal"), ("doc_sample_claim_denial", "claim_denial")):
            st, res, out = by_name(file_id)
            gates = (st.get("progress") or {}).get("switches") or [{}]
            summary = out.get("Summary with citations", {})
            check(st.get("status") == "done" and gates[0].get("switch") == "Appeal or denial?" and gates[0].get("exit") == "stop"
                  and gates[0].get("path") == "Appeal or denial found"
                  and "was so for 2 of 2 results" in (gates[0].get("reason") or "") and res.get("switches") == gates
                  and summary.get("skipped") is True and "Appeal or denial? took the path Appeal or denial found" in summary.get("reason", "")
                  and categories(out.get("Page categories", {})) == {1: cat, 2: cat} and st["progress"]["calls_done"] == 2,
                  f"by hand, {file_id}: every page is {cat}, the switch takes the path that stops, and only the table of pages is written",
                  f"{st.get('status')} {gates} {str(summary)[:160]}")

        other_pages = {1, 7, 8, 16}
        st, res, out = by_name("doc_sample_medical_mixed")
        gates = (st.get("progress") or {}).get("switches") or [{}]
        summary = out.get("Summary with citations", {})
        check(st.get("status") == "done" and gates[0].get("exit") == "else" and "was so for 0 of 16 results" in (gates[0].get("reason") or "")
              and categories(out.get("Page categories", {})) == {p: ("other" if p in other_pages else "medical") for p in range(1, 17)}
              and summary.get("skipped") is False and bool(summary.get("text"))
              and sorted(summary["items"][0]["pages"]) == [p for p in range(1, 17) if p not in other_pages]
              and st["progress"]["calls_done"] == 16 + 12 + 1,
              "by hand, the mixed record: pages 1, 7, 8 and 16 are other, the switch takes Everything else, and the 12 medical pages are summarized",
              f"{st.get('status')} {gates} {categories(out.get('Page categories', {}))}")

        # The outcome of this run was written down before the gate of this flow became a switch: the calls each step
        # made and the pages of each. It must be the same now.
        jid_mixed = st["job_id"]
        made_ = {n: sorted(r_[0] for r_ in a.sql("SELECT pages FROM tasks WHERE job_id = %s AND node_id = %s AND kind = 'call'", jid_mixed, n))
                 for n in ("classify", "summarize", "final")}
        states_ = dict(a.sql("SELECT node_id, state FROM job_steps WHERE job_id = %s", jid_mixed))
        kept_ = a.sql("SELECT items_in, items_kept, tasks_total, instruction FROM job_steps WHERE job_id = %s AND node_id = 'summarize'", jid_mixed)
        check(made_ == {"classify": [[p_] for p_ in range(1, 17)], "summarize": [[p_] for p_ in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15)],
                        "final": [[2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15]]}
              and kept_ == [(16, 12, 12, "filter")]
              and states_ == dict.fromkeys(("source", "classify", "switch", "summarize", "final", "out_summary", "out_pages"), "done")
              and a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND payload ? 'gaps'", jid_mixed) == [(0,)]
              and [o_["name"] for o_ in res["outputs"]] == ["Summary with citations", "Page categories"]
              and not any(o_["skipped"] for o_ in res["outputs"]),
              "the screened summary's outcome on the mixed record is what it was before the switch: 16, 12 and 1 calls on the same pages, "
              "the same 12 of 16 kept, both outputs written",
              f"{made_} {kept_} {states_}")

        st, res, out = by_name("doc_sample_medical_mixed", "1,7,8,16")
        gates = (st.get("progress") or {}).get("switches") or [{}]
        summary = out.get("Summary with citations", {})
        by_step = {s_["step"]: s_ for s_ in (st.get("progress") or {}).get("steps") or []}
        check(st.get("status") == "done" and gates[0].get("exit") == "else" and (st.get("files") or [{}])[0].get("selected_pages") == "1, 7-8, 16"
              and by_step.get("Summarize page", {}).get("status") == "skipped"
              and by_step["Summarize page"]["reason"] == "No results matched category is medical (0 of 4), so Summarize page did not run"
              and summary.get("skipped") is True
              and summary.get("reason") == "Final summary did not run, because no results matched category is medical (0 of 4)"
              and categories(out.get("Page categories", {})) == dict.fromkeys(sorted(other_pages), "other") and st["progress"]["calls_done"] == 4,
              "by hand, pages 1, 7, 8 and 16 of the mixed record: no medical page, so the summary is not written and says why",
              f"{st.get('status')} {gates} {by_step.get('Summarize page')} {str(summary)[:160]}")

        # ---------------------------------------------------------------- page selection on a source
        print("page selection")

        def pages_graph(pages: str | None = None, caller: bool = False, window: int = 1, overlap: int = 0) -> dict:
            """File -> Read (a Map in windows) -> Notes, on the 60-page sample contract."""
            src = {"title": "Record", "default_document": "doc_sample_contract_60"}
            if pages is not None:
                src["pages"] = pages
            if caller:
                src["pages_caller"] = True
            return {"inputs": [], "nodes": [
                {"id": "src", "type": "source", "position": {"x": 0, "y": 0}, "data": src},
                {"id": "read", "type": "step", "position": {"x": 300, "y": 0}, "data": {
                    "title": "Read", "model": "haiku", "max_tokens": 200, "expected_output": 40, "thinking": "off",
                    "system": "Answer briefly.", "instructions": "Say what the pages hold.", "stamp_pages": True,
                    "output": {"type": "text", "fields": []}}},
                {"id": "out", "type": "output", "position": {"x": 600, "y": 0}, "data": {"title": "Notes", "format": "text"}},
            ], "edges": [
                {"id": "e1", "source": "src", "target": "read", "data": {"instruction": "map", "window": window, "overlap": overlap}},
                {"id": "e2", "source": "read", "target": "out", "data": {}},
            ]}

        def pages_run(graph: dict, doc: str = "doc_sample_contract_60", **extra) -> tuple[Reply, dict, list]:
            """Starts a graph once. Returns the reply, and (when it started) the finished job and its calls' pages."""
            r = a.http.post("/api/jobs", json={"graph": graph, "flow_name": "e2e pages", "document_id": doc, **extra})
            if r.status_code != 200:
                return r, {}, []
            jid = r.json()["job_ids"][0]
            a.wait_jobs([jid])
            job = a.http.get(f"/api/jobs/{jid}").json()
            return r, job, [list(t[0]) for t in a.sql("SELECT pages FROM tasks WHERE job_id = %s AND kind = 'call' ORDER BY seq", jid)]

        def sent_calls(job: dict) -> int:
            return a.sql("SELECT count(*) FROM calls WHERE job_id = %s AND outcome = 'ok'", job["job_id"])[0][0]

        probs = problems_of(a, pages_graph("60-56"))
        check(any("runs backwards" in p["message"] and p["node_id"] == "src" and p["level"] == "error" for p in probs),
              "fixed pages written backwards are reported at the source when the flow is checked", str(probs)[:300])
        est = a.http.post("/api/estimate", json={"graph": pages_graph("2-3, 58-70"), "documents": {"src": "doc_sample_contract_60"}}).json()
        check(est.get("pages") == 5 and est.get("calls") == 5 and est["per_node"]["src"].get("file_pages") == 60,
              "the estimate counts only the selected pages of the chosen file", str(est)[:300])

        r, job, called = pages_run(pages_graph("58-70, 3, 2, 3"))
        doc = (job.get("documents") or {}).get("src") or {}
        check(job.get("state") == "done" and called == [[2], [3], [58], [59], [60]] and sent_calls(job) == 5 and job.get("pages") == 5,
              "fixed pages: only the selected pages are sent, in the file's order, once each", f"{job.get('state')} {job.get('error')} {called}")
        check(doc.get("selection") == "2-3, 58-60" and doc.get("pages") == 60
              and doc.get("notes") == ["Pages 58-70 were trimmed to 58-60: Vendor contract file.pdf has 60 pages."]
              and any(e["kind"] == "job_submitted" and e["data"].get("notes") == doc.get("notes") for e in job.get("events", [])),
              "a range past the end is trimmed, and the run says so", str(doc))
        outs = a.http.get(f"/api/jobs/{job['job_id']}/outputs").json() if job else {}
        check([it["pages"] for it in (outs.get("outputs") or [{}])[0].get("items", [])] == called
              and outs.get("inputs", [{}])[0].get("selection") == "2-3, 58-60",
              "the results carry the file's own page numbers", str(outs)[:300])
        chk = a.http.get(f"/api/jobs/{job['job_id']}/checks").json() if job else {}
        cov = (chk.get("coverage") or [{}])[0]
        check(cov.get("selected") == 5 and set(cov.get("never_cited") or []) <= {2, 3, 58, 59, 60},
              "the checks look for references among the pages that were sent only", str(cov))

        r, job, called = pages_run(pages_graph("1-4, 9-10, 20", window=3, overlap=1))
        check(job.get("state") == "done" and called == [[1, 2, 3], [3, 4, 9], [9, 10, 20]],
              "windows and overlap are built over the selected pages", f"{job.get('state')} {called}")
        if job:
            gap = a.sql("SELECT task_id FROM tasks WHERE job_id = %s AND kind = 'call' ORDER BY seq", job["job_id"])[1][0]
            req = a.http.get(f"/api/jobs/{job['job_id']}/tasks/{gap}/request").json()
            said = json.dumps(req)
            check(req.get("matches") is True and "PDF page 3 = document page 9" in said
                  and "These pages are not consecutive: pages 5-8 of the file are not in this request" in said,
                  "a window with a gap names each page by its real number and says the pages are not consecutive", said[-600:])

        before = a.sql("SELECT count(*) FROM jobs")[0][0]
        refused = [("a single page the file does not have", pages_graph("61"), {}, "Page 61 was asked for"),
                   ("a range that lies wholly past the end of the file", pages_graph("3, 65-70"), {},
                    "Pages 65-70 were asked for, and Vendor contract file.pdf has 60 pages."),
                   ("a selection that leaves no page", pages_graph("70-"), {}, "select no page"),
                   ("pages sent for a source with fixed pages", pages_graph("1-2"), {"pages": {"Record": "5"}}, "does not take pages from a run"),
                   ("pages sent for a source with nothing set", pages_graph(), {"pages": {"src": "5"}}, "the flow sends every page"),
                   ("a caller's pages written backwards", pages_graph(caller=True), {"pages": {"Record": "9-4"}}, "runs backwards")]
        for what, graph, extra, said in refused:
            r, _, _ = pages_run(graph, **extra)
            check(r.status_code == 400 and said in r.text, f"refused with the reason: {what}", f"{r.status_code} {r.text[:200]}")
        check(a.sql("SELECT count(*) FROM jobs")[0][0] == before, "a refused selection creates no job")

        r, job, called = pages_run(pages_graph("1-2", caller=True))
        check(job.get("state") == "done" and called == [[1], [2]], "the run may choose: with no pages sent, the author's pages are used", str(called))
        r, job, called = pages_run(pages_graph("1-2", caller=True), pages={"Record": "40, 7"})
        check(job.get("state") == "done" and called == [[7], [40]], "the run may choose: the pages the run sends are used", str(called))

        r, job, called = pages_run(pages_graph("2-3"), doc="doc_sample_trade_delivery_image")
        doc = (job.get("documents") or {}).get("src") or {}
        check(job.get("state") == "done" and called == [[1]] and not doc.get("selection")
              and "is an image, so the pages set for it (2-3) were not applied" in " ".join(doc.get("notes") or []),
              "an image is sent whole, and the run says the pages were not applied", f"{job.get('state')} {job.get('error')} {doc}")

        # A caller, through the public endpoint: by file id, and with an uploaded file.
        fid = a.http.post("/api/flows", json={"name": "E2E page selection", "graph": pages_graph("1-2", caller=True)}).json()["flow_id"]
        r = a.http.post(f"/api/flows/{fid}/publish")
        check(r.status_code == 200, "a flow whose source lets the run choose its pages can be published", f"{r.status_code} {r.text[:200]}")
        d = a.http.get("/api/v1/flows/e2e-page-selection").json()
        check(d.get("files") == [{"name": "Record", "page_selection": "caller", "selected_pages": "1-2"}],
              "the published flow says its file input takes pages from the caller", str(d.get("files")))
        r = a.http.post("/api/v1/flows/e2e-page-selection/jobs", json={"files": {"Record": "doc_sample_contract_60"}, "pages": {"Record": "59-65, 5"}})
        if check(r.status_code == 202 and r.json().get("notes") == ["Pages 59-65 were trimmed to 59-60: Vendor contract file.pdf has 60 pages."],
                 "a caller sends pages with a job, and the reply says what was trimmed", f"{r.status_code} {r.text[:300]}"):
            jid = r.json()["job_id"]
            a.wait_jobs([jid])
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            f0 = (st.get("files") or [{}])[0]
            check(st["status"] == "done" and (f0.get("pages"), f0.get("pages_sent"), f0.get("selected_pages")) == (60, 3, "5, 59-60")
                  and st.get("notes") == r.json()["notes"] and f0.get("notes") == st.get("notes") and st["progress"]["calls_planned"] == 3,
                  "the job's status says which pages were sent and what was trimmed", str(st)[:400])
            res = a.http.get(f"/api/v1/jobs/{jid}/results").json()
            check([it["pages"] for it in res["outputs"][0]["items"]] == [[5], [59], [60]], "the caller's results carry the file's own page numbers")
        before = a.sql("SELECT count(*) FROM jobs")[0][0]
        for what, pages, said in (("backwards", "9-4", "runs backwards"), ("a page the file does not have", "61", "Page 61 was asked for"),
                                  ("a range wholly past the end of the file", "61-70", "Pages 61-70 were asked for"),
                                  ("an unknown file input", {"Nope": "1"}, "no file input named")):
            r = a.http.post("/api/v1/flows/e2e-page-selection/jobs", json={"files": {"Record": "doc_sample_contract_60"}, "pages": pages})
            check(r.status_code == 400 and r.json().get("code") == "invalid_pages" and said in r.json().get("error", ""),
                  f"a caller's pages are refused with a reason: {what}", f"{r.status_code} {r.text[:200]}")
        check(a.sql("SELECT count(*) FROM jobs")[0][0] == before, "a caller's refused pages create no job")
        sys.path.insert(0, str(ROOT / "client"))
        from docengine_client import Engine, Refused  # noqa: E402
        from doc_engine.samples import build_document  # noqa: E402
        upload = tmp / "eight pages.pdf"
        upload.write_bytes(build_document("contract", 8, seed=7)[1])
        eng = Engine(a.base)
        sent_job = eng.submit("e2e-page-selection", {"Record": str(upload)}, pages="7-, 2")
        a.wait_jobs([sent_job["job_id"]])
        f0 = eng.status(sent_job["job_id"])["files"][0]
        check((f0["pages"], f0["pages_sent"], f0["selected_pages"]) == (8, 3, "2, 7-8"),
              "the client library sends pages with an uploaded file", str(f0))
        files_before = a.sql("SELECT count(*) FROM documents")[0][0]
        other = tmp / "five pages.pdf"
        other.write_bytes(build_document("contract", 5, seed=8)[1])
        try:
            eng.submit("e2e-page-selection", {"Record": str(other)}, pages="6")
            check(False, "an uploaded file with a page it does not have is refused")
        except Refused as e:
            check(e.code == "invalid_pages" and a.sql("SELECT count(*) FROM documents")[0][0] == files_before,
                  "an uploaded file with a page it does not have is refused, and the file is not kept", f"{e.code} {e}")
        r = cli("load", "--flow", fid, "--document", "doc_sample_contract_60", "--pages", "10-12, 50-", "--dry-run")
        check(r.returncode == 0 and "sending pages 10-12, 50-60" in r.stdout and "per job: 14 calls" in r.stdout,
              "`load --pages --dry-run` counts the selected pages", r.stdout + r.stderr[-300:])
        r = cli("load", "--flow", fid, "--document", "doc_sample_contract_60", "--pages", "61", "--dry-run")
        check(r.returncode == 1 and "Page 61 was asked for" in r.stdout, "`load` refuses a page the file does not have", r.stdout)

        # ---------------------------------------------------------------- a worker that dies mid-run
        print("a worker killed mid-run")
        main_workers = [w[0] for w in a.sql("SELECT worker_id FROM workers")]
        extra = start([PY, "-m", "doc_engine", "worker"], env, tmp / "worker.log")
        a.until(lambda: len(a.sql("SELECT worker_id FROM workers")) > len(main_workers), 30)     # it has started
        ids = a.submit("flow_sample_medical", count=2, bulk=0, confirm_saturation=True)
        extra_id = None
        for _ in range(600):      # kill it only once it is sending a call of these jobs
            row = a.sql("SELECT lease_owner FROM tasks WHERE job_id = ANY(%s) AND state = 'running' AND lease_owner <> ALL(%s) "
                        "LIMIT 1", ids, [w for w in main_workers])
            if row:
                extra_id = row[0][0]
                break
            time.sleep(0.05)
        stop(extra, hard=True)
        jobs = a.wait_jobs(ids, 300)
        recovered = a.sql("SELECT count(*) FROM events WHERE kind = 'task_recovered' AND job_id = ANY(%s)", ids)[0][0]
        check(extra_id is not None and recovered > 0, "the killed worker was sending calls, and they were returned to the queue",
              f"worker {extra_id}, calls returned {recovered}")
        check(all(j["state"] == "done" for j in jobs), "both jobs finish after a worker is killed",
              str([(j["state"], j.get("error")) for j in jobs]))
        check(a.steps_exact(ids), "no call was lost or counted twice")

        print("a call that keeps losing its worker")
        known = {w[0] for w in a.sql("SELECT worker_id FROM workers")}
        extra = start([PY, "-m", "doc_engine", "worker"], env, tmp / "worker2.log")
        new_id = None
        for _ in range(40):
            new = [w[0] for w in a.sql("SELECT worker_id FROM workers") if w[0] not in known]
            if new:
                new_id = new[0]
                break
            time.sleep(0.25)
        ids = a.submit("flow_sample_medical")
        held = 0
        for _ in range(200):      # until the new worker holds a call of this job, then lose it for the fourth time
            held = len(a.sql("UPDATE tasks SET recoveries = 3 WHERE job_id = %s AND state = 'running' AND lease_owner = %s "
                             "RETURNING 1", ids[0], new_id))
            if held:
                break
            time.sleep(0.05)
        stop(extra, hard=True)
        check(held > 0, "the second worker was holding a call when it was killed")
        job = a.wait_jobs(ids, 120)[0]
        check(job["state"] == "failed" and "returned to the queue" in (job.get("error") or ""),
              "a call lost four times fails its job with a clear message", f"{job['state']}: {job.get('error')}")

        q = {m["model"]: m for m in a.http.get("/api/quota").json()["models"]}
        used = a.sql("SELECT cap_used FROM quota WHERE model = 'sonnet'")[0][0]
        check(used is not None and abs(q["sonnet"]["out_capacity"] - used) < 1,
              "the quota panel reports the cap admission used", f"{q['sonnet']['out_capacity']} vs {used}")

        # ---------------------------------------------------------------- replies that go wrong part-way
        print("streamed replies that fail part-way")
        stop(gw)
        gw = start([PY, "-m", "fake_gateway", "--port", str(gw_port), "--speed", str(args.speed),
                    "--stream-faults", "2"] + scaled, env, tmp / "gateway-faults.log")
        wait_http(f"http://127.0.0.1:{gw_port}/")
        ids = a.submit("flow_sample_contract")
        job = a.wait_jobs(ids, 300)[0]
        retried = a.sql("SELECT count(*) FROM calls WHERE job_id = %s AND outcome = 'transient'", ids[0])[0][0]
        check(job["state"] == "done" and retried == 2 and a.steps_exact(ids),
              "a reply that breaks off or reports an error part-way is sent again, and the job finishes",
              f"state {job['state']}, error {job.get('error')}, calls sent again {retried}")

        # ---------------------------------------------------------------- a gateway far smaller than the settings say
        print("rejections (a gateway with a much smaller quota than configured)")
        stop(gw)
        gw = start([PY, "-m", "fake_gateway", "--port", str(gw_port), "--speed", str(args.speed),
                    "--bucket", "6000", "--otpm", "30000"], env, tmp / "gateway-small.log")
        wait_http(f"http://127.0.0.1:{gw_port}/")
        ids = a.submit("flow_sample_contract")
        job = a.wait_jobs(ids, 400)[0]
        check(job["state"] == "done" and job["rejections"] > 0, "a job still finishes when the gateway rejects calls",
              f"state {job['state']}, error {job.get('error')}, rejections {job['rejections']}")
        check(a.steps_exact(ids), "rejected calls were sent again, each step exactly once")
        streak = a.sql("SELECT max((data->>'hold_s')::float) FROM events WHERE kind = 'task_rejected' AND job_id = %s", ids[0])[0][0]
        check(streak is not None and streak > 1, "the pause after rejections grew beyond its first value", str(streak))

        # A sample that was deleted comes back with the `samples` command. When a flow of the person's own has been
        # published under its name since, the sample comes back unpublished: two published flows of one name could
        # be reached by neither.
        name_ = a.sql("SELECT name FROM flows WHERE flow_id = 'flow_sample_compare'")[0][0]
        a.http.delete("/api/flows/flow_sample_compare").raise_for_status()
        own_ = a.http.post("/api/flows", json={"name": name_, "graph": one_step("Answer briefly.")})
        own_id = own_.json().get("flow_id", "")
        pub_ = a.http.post(f"/api/flows/{own_id}/publish")
        back_ = cli("samples")
        row_ = a.sql("SELECT published_version, version FROM flows WHERE flow_id = 'flow_sample_compare'")
        slug_ = "-".join(name_.lower().split())
        seen_ = a.http.get(f"/api/v1/flows/{slug_}")
        check(pub_.status_code == 200 and back_.returncode == 0 and row_ == [(None, 1)] and "not published" in back_.stdout
              and seen_.status_code == 200 and seen_.json().get("flow_id") == own_id,
              "a deleted sample comes back unpublished when another published flow has taken its name",
              f"{pub_.status_code} {back_.returncode} {row_} {seen_.status_code} {back_.stdout[-300:]}")

        # The worker of the application itself: the one still beating. (Workers this check killed are listed too,
        # until they are cleared away ten minutes after their last beat.)
        own_ = [w[0] for w in a.sql("SELECT worker_id FROM workers WHERE heartbeat_at > clock_timestamp() - interval '20 seconds'")]
        stop(app_proc)
        log_ = (tmp / "app.log").read_text(errors="replace")
        listed_ = a.sql("SELECT count(*) FROM workers WHERE worker_id = ANY(%s)", own_)[0][0]
        # A clean stop ends by itself (not killed after the wait), reports no failure while shutting down, takes
        # its worker out of the list and leaves no call marked as being sent.
        check(app_proc.returncode in (0, -signal.SIGTERM)
              and not any(bad in log_ for bad in ("Application shutdown failed", "worker cleanup failed", "Traceback"))
              and len(own_) == 1 and listed_ == 0
              and a.sql("SELECT count(*) FROM tasks WHERE state = 'running'")[0][0] == 0,
              "the application stops cleanly: no error while stopping, its worker taken off the list, no call left as being sent",
              f"exit {app_proc.returncode}; its workers before {own_}, still listed {listed_}; "
              f"{[line for line in log_.splitlines() if 'Traceback' in line or 'failed' in line][-3:]}")

        # R88, R91, R101. With the application stopped: a transaction that was committed and is then run again.
        print("a commit whose answer was lost")
        os.environ.setdefault("FAKE_TOKEN", "x")
        lost_ = asyncio.run(lost_commit(cfg_path))
        check(lost_.get("jobs") == 1 and lost_.get("submitted") == 1 and "submit_error" not in lost_ and (lost_.get("tasks") or 0) >= 1,
              "a job whose commit was not heard is stored once, and the request is answered with its id", str(lost_))
        check(lost_.get("calls") == 1 and lost_.get("calls_of_job") == 1 and lost_.get("late") == 0
              and lost_.get("task") == "done" and lost_.get("job") == "done" and "record_error" not in lost_,
              "a reply whose commit was not heard is stored once: one call row, no late reply, the job done", str(lost_))
    finally:
        for p in list(procs):
            stop(p)
        if not args.keep:
            try:
                with psycopg.connect(**conninfo, autocommit=True) as c:
                    c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
            except Exception as e:  # noqa: BLE001
                print(f"could not remove the test schema: {e}")

    bad = [w for ok, w in results if not ok]
    print(f"\n{len(results) - len(bad)} of {len(results)} checks passed")
    for w in bad:
        print(f"  FAILED: {w}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
