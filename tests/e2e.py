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

    def steps_exact(self, ids: list[str]) -> bool:
        """Every step of every job finished exactly its planned number of tasks."""
        rows = self.sql("SELECT count(*) FROM job_steps WHERE job_id = ANY(%s) AND tasks_done <> tasks_total", ids)
        return rows[0][0] == 0


def gate_graph(op: str = "equals", starve: bool = False) -> dict:
    """A small flow with a gate whose exit is known in advance, whatever the fake gateway answers.

    Decide can only answer URGENT (its field allows one value), so the rule "route equals URGENT" is always met
    and "route not_equals URGENT" never is. With `starve`, a filter before Decide keeps nothing, so Decide
    does not run and the gate has nothing to test. Yes is on If, No on Otherwise, and Join references both."""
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
        {"id": "gate", "type": "gate", "position": {"x": 900, "y": 200},
         "data": {"title": "Urgent?", "rule": {"field": "route", "op": op, "value": "URGENT"}, "over": "any"}},
        step("yes", "Yes", 60, 1200), step("no", "No", 340, 1200), step("join", "Join", 520, 1200),
        out("o_yes", "Yes out", 60), out("o_no", "No out", 340), out("o_join", "Join out", 520),
    ], "edges": [
        {"id": "e1", "source": "src", "target": "first", "data": {"instruction": "map", "window": 1, "overlap": 0}},
        {"id": "e2", "source": "first", "target": "decide", "data": into_decide},
        {"id": "e3", "source": "decide", "target": "gate", "data": {}},
        {"id": "e4", "source": "gate", "target": "yes", "data": {"exit": "if", "instruction": "reduce"}},
        {"id": "e5", "source": "gate", "target": "no", "data": {"exit": "otherwise", "instruction": "reduce"}},
        {"id": "e6", "source": "first", "target": "join", "data": {"instruction": "reduce"}},
        {"id": "e7", "source": "yes", "target": "join", "data": {"role": "reference"}},
        {"id": "e8", "source": "no", "target": "join", "data": {"role": "reference"}},
        {"id": "e9", "source": "yes", "target": "o_yes", "data": {}},
        {"id": "e10", "source": "no", "target": "o_no", "data": {}},
        {"id": "e11", "source": "join", "target": "o_join", "data": {}},
    ]}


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
        probs = a.http.post("/api/validate", json={"graph": g}).json()["problems"]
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
        for fid, name in sorted(flows_.items()):
            ids = a.submit(fid)
            job = a.wait_jobs(ids)[0]
            outs = a.http.get(f"/api/jobs/{ids[0]}/outputs").json()
            blocks = outs.get("outputs", []) if isinstance(outs, dict) else outs
            # an output counts only when it holds something: text, or rows of a table
            n_out = sum(1 for o in blocks if any((it.get("text") or it.get("data")) for it in o.get("items", [])))
            # A sample with a gate may stop there (the fake gateway's answers decide): its outputs are then all
            # returned as not written, each with the reason, and that is a complete run too.
            stopped = bool(blocks) and bool(outs.get("gates")) and all(o.get("skipped") and o.get("skip_reason") for o in blocks)
            check(job["state"] == "done" and job["rejections"] == 0 and a.steps_exact(ids) and (n_out > 0 or stopped),
                  f"{name}: done, no rejections, every step complete, " + ("stopped at its gate with the reason" if stopped else "has outputs"),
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
            check(r.status_code == 200 and c.get("totals", {}).get("calls", 0) > 0
                  and refs.get("unsound_count") == (refs.get("in_text", 0) - refs.get("in_text_sound", 0)) + (refs.get("in_data", 0) - refs.get("in_data_sound", 0)),
                  f"{name}: the checks on the run are worked out", f"status {r.status_code}, {str(c)[:200]}")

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
        time.sleep(1.0)
        a.http.post(f"/api/jobs/{ids[0]}/cancel").raise_for_status()
        job = a.wait_jobs(ids, 30)[0]
        time.sleep(1.5)
        left = a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND state IN ('waiting','ready','running','lost')", ids[0])[0][0]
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
            check(early.status_code == 409 or early_state == "done",
                  "results asked for early answer 409 until the job is done", f"{early.status_code}, job then {early_state}")
        before = a.sql("SELECT count(*) FROM jobs")[0][0]
        r = a.http.post(f"/api/v1/flows/{slug}/jobs", json={"files": {"Purchase order": "doc_sample_trade_po"}})
        check(400 <= r.status_code < 500 and a.sql("SELECT count(*) FROM jobs")[0][0] == before,
              "a request missing files is refused and creates no job", f"{r.status_code}")
        a.http.post("/api/flows/flow_sample_compare/unpublish").raise_for_status()
        check(a.http.get("/api/v1/flows/compare-two-medication-lists").status_code == 404,
              "a flow that is not published answers 404")

        # ---------------------------------------------------------------- a gate
        print("a gate")

        def gate_run(graph: dict, document: str = "doc_sample_trade_po") -> tuple[dict, dict, dict]:
            """Runs a graph once. Returns the job, its steps by block id, and its outputs by block id."""
            r = a.http.post("/api/jobs", json={"graph": graph, "flow_name": "e2e gate", "document_id": document})
            r.raise_for_status()
            jid = r.json()["job_ids"][0]
            a.wait_jobs([jid])
            job = a.http.get(f"/api/jobs/{jid}").json()
            outs = a.http.get(f"/api/jobs/{jid}/outputs").json()
            return job, {s["node_id"]: s for s in job["steps"]}, {o["node_id"]: o for o in outs["outputs"]} | {"gates": outs["gates"]}

        def has_text(o: dict) -> bool:
            return any(it.get("text") or it.get("data") for it in o.get("items", []))

        def calls_of(job: dict, *nodes: str) -> int:
            return a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND node_id = ANY(%s)", job["job_id"], list(nodes))[0][0]

        probs = a.http.post("/api/validate", json={"graph": gate_graph()}).json()["problems"]
        check(not [p for p in probs if p["level"] == "error"], "a flow with a gate has no problems", str(probs)[:300])
        bad = gate_graph()
        next(n for n in bad["nodes"] if n["id"] == "decide")["data"]["output"] = {"type": "text", "fields": []}
        probs = a.http.post("/api/validate", json={"graph": bad}).json()["problems"]
        check(any("needs a schema output" in p["message"] and p["node_id"] == "gate" for p in probs),
              "a gate after a step with a text output is reported at the gate", str(probs)[:300])
        est = a.http.post("/api/estimate", json={"graph": gate_graph(), "pages": 2}).json()
        per = est.get("per_node", {})
        check(len(est.get("gates") or []) == 1 and est["calls"] == sum(per[n]["calls"] for n in ("first", "decide", "join")) + 1
              and {per["yes"]["counted"], per["no"]["counted"]} == {True, False},
              "the estimate says a gate is present and counts one of its two branches", str(est)[:300])

        job, steps, outs = gate_run(gate_graph("equals"))
        check(job["state"] == "done" and steps["gate"]["state"] == "done" and steps["gate"]["gate_exit"] == "if"
              and "route is URGENT was so" in (steps["gate"]["gate_why"] or ""),
              "rule met: the gate takes If and says why", f"{job['state']} {job.get('error')} {steps.get('gate')}")
        check(steps["yes"]["state"] == "done" and has_text(outs["o_yes"]) and steps["no"]["state"] == "skipped"
              and "took its If exit" in (steps["no"]["skip_reason"] or ""),
              "rule met: the step on If runs, and the step on Otherwise is marked as not run with the reason", str(steps.get("no")))
        check(calls_of(job, "gate", "no") == 0 and calls_of(job, "yes") == 1 and a.steps_exact([job["job_id"]]),
              "the gate and the branch not taken made no call", f"{calls_of(job, 'gate', 'no')} calls")
        check(outs["o_no"]["skipped"] is True and "took its If exit" in (outs["o_no"]["skip_reason"] or "") and not outs["o_no"]["items"]
              and outs["gates"] == [{"node_id": "gate", "title": "Urgent?", "state": "done", "exit": "if", "reason": steps["gate"]["gate_why"]}],
              "the output on the branch not taken is listed as not written, with the reason", str(outs.get("o_no"))[:300])
        check(steps["join"]["state"] == "done" and has_text(outs["o_join"]),
              "a later step that references both branches still runs", str(steps.get("join")))
        sent = a.http.get(f"/api/jobs/{job['job_id']}/tasks", params={"node_id": "join"}).json()
        req = a.http.get(f"/api/jobs/{job['job_id']}/tasks/{sent[0]['task_id']}/request").json() if sent else {}
        check(req.get("matches") is True and "(this step produced no output)" in json.dumps(req),
              "the reference to the branch not taken is sent empty, and says so", str(req)[:200])
        # What the step on If was sent is what it would be sent connected to Decide directly: Decide's one output.
        direct = gate_graph("equals")
        direct["nodes"] = [n for n in direct["nodes"] if n["id"] != "gate"]
        direct["edges"] = [e for e in direct["edges"] if e["target"] != "gate" and e["id"] != "e5"]
        next(e for e in direct["edges"] if e["id"] == "e4").update(source="decide", data={"instruction": "reduce"})
        direct["nodes"] = [n for n in direct["nodes"] if n["id"] not in ("no", "o_no")]
        direct["edges"] = [e for e in direct["edges"] if "no" not in (e["source"], e["target"]) and "o_no" != e["target"]]
        job_d, steps_d, _ = gate_run(direct)
        shape = "SELECT payload->>'consume', payload->>'instruction', jsonb_array_length(payload->'sources'), pages FROM tasks WHERE job_id = %s AND node_id = 'yes'"
        check(job_d["state"] == "done" and a.sql(shape, job["job_id"]) == a.sql(shape, job_d["job_id"]),
              "a step on an exit is sent the same as when it is connected to the step before the gate",
              f"{a.sql(shape, job['job_id'])} vs {a.sql(shape, job_d['job_id'])}")

        job, steps, outs = gate_run(gate_graph("not_equals"))
        check(job["state"] == "done" and steps["gate"]["gate_exit"] == "otherwise" and steps["no"]["state"] == "done"
              and has_text(outs["o_no"]) and steps["yes"]["state"] == "skipped" and outs["o_yes"]["skipped"] is True
              and "took its Otherwise exit" in (outs["o_yes"]["skip_reason"] or "") and calls_of(job, "yes") == 0
              and has_text(outs["o_join"]),
              "rule not met: the gate takes Otherwise, and only that branch runs", f"{job['state']} {steps.get('gate')}")

        job, steps, outs = gate_run(gate_graph("equals", starve=True))
        kept_none = "no results matched kind is NEVER (0 of 2)"
        check(job["state"] == "done" and not job.get("error") and steps["decide"]["state"] == "skipped"
              and steps["decide"]["tasks_total"] == 0 and steps["decide"]["items_in"] == 2 and steps["decide"]["items_kept"] == 0
              and steps["decide"]["skip_reason"] == "No results matched kind is NEVER (0 of 2), so Decide did not run",
              "a Filter that keeps nothing: the step behind it did not run and says why, and the job is done",
              f"{job['state']} {job.get('error')} {steps.get('decide')}")
        check(steps["gate"]["state"] == "skipped" and steps["gate"]["gate_exit"] is None
              and steps["gate"]["skip_reason"] == f"Decide did not run, because {kept_none}",
              "no result before the gate: it takes neither exit", f"{job['state']} {job.get('error')} {steps.get('gate')}")
        st = a.http.get(f"/api/v1/jobs/{job['job_id']}")
        by_step = {s_["step"]: s_ for s_ in st.json()["progress"]["steps"]} if st.status_code == 200 else {}
        check(st.status_code == 200 and st.json()["status"] == "done" and by_step.get("Decide", {}).get("status") == "skipped"
              and by_step["Decide"].get("reason") == steps["decide"]["skip_reason"] and by_step["Decide"]["calls_planned"] == 0
              and st.json()["progress"]["steps_done"] == st.json()["progress"]["steps_total"],
              "a Filter that keeps nothing: the job's status lists the step as skipped, with the reason", str(by_step.get("Decide")))
        check(all(steps[n]["state"] == "skipped" and "took neither exit" in (steps[n]["skip_reason"] or "") for n in ("yes", "no"))
              and outs["o_yes"]["skipped"] and outs["o_no"]["skipped"] and calls_of(job, "yes", "no", "gate") == 0
              and steps["join"]["state"] == "done" and has_text(outs["o_join"]) and outs["gates"][0]["exit"] is None,
              "no result before the gate: both branches are marked as not run, and the rest of the flow still runs",
              str({n: steps[n]["state"] for n in ("yes", "no", "join")}))

        # The step before the gate fails. Decide is put on a model that is held back, so its call waits; the call
        # is then marked failed and the job is failed with the planner's own function, as the worker does it.
        held = gate_graph("equals")
        next(n for n in held["nodes"] if n["id"] == "decide")["data"]["model"] = "opus"
        a.sql("UPDATE quota SET hold_until = clock_timestamp() + interval '10 minutes' WHERE model = 'opus' RETURNING 1")
        try:
            r = a.http.post("/api/jobs", json={"graph": held, "flow_name": "e2e gate", "document_id": "doc_sample_trade_po"})
            r.raise_for_status()
            jid = r.json()["job_ids"][0]
            waiting = 0
            for _ in range(240):
                waiting = a.sql("SELECT count(*) FROM tasks WHERE job_id = %s AND node_id = 'decide' AND kind = 'call' "
                                "AND state = 'ready'", jid)[0][0]
                if waiting:
                    break
                time.sleep(0.25)
            if check(waiting == 1, "the call of the step before the gate waits for its model", str(waiting)):
                asyncio.run(fail_step(conninfo, jid, "decide", "Decide"))
        finally:
            a.sql("UPDATE quota SET hold_until = NULL WHERE model = 'opus' RETURNING 1")
        job = a.wait_jobs([jid], 30)[0]
        job = a.http.get(f"/api/jobs/{jid}").json()
        steps = {s_["node_id"]: s_ for s_ in job["steps"]}
        traced = "Did not run, because Decide failed: failed by the check"
        check(job["state"] == "failed" and steps["decide"]["state"] == "failed" and not steps["decide"]["skip_reason"]
              and steps["gate"]["state"] == "failed" and steps["gate"]["gate_exit"] is None and steps["gate"]["skip_reason"] == traced,
              "the step before the gate failed: the job fails, and the gate is failed and names the step that failed",
              f"{job['state']} {steps.get('decide', {}).get('state')} {steps.get('gate')}")
        check(all(steps[n]["state"] == "failed" and steps[n]["skip_reason"] == traced for n in ("yes", "no", "o_yes", "o_no"))
              and steps["join"]["state"] == "failed" and not steps["join"]["skip_reason"]
              and not any(s_["state"] == "skipped" for s_ in steps.values()) and calls_of(job, "yes", "no", "gate") == 0,
              "the step before the gate failed: both branches and their outputs are failed with that reason, not skipped",
              str({n: (steps[n]["state"], steps[n]["skip_reason"]) for n in ("yes", "no", "o_yes", "o_no", "join")}))
        said = [e["data"] for e in job.get("events", []) if e["kind"] == "step_failed"]
        check(len(said) == 5 and all(d["reason"] == traced for d in said) and sum(d["gate"] for d in said) == 1
              and not any(e["kind"] == "step_skipped" for e in job.get("events", [])),
              "the step before the gate failed: the Run screen is told, block by block", str(said)[:300])
        st = a.http.get(f"/api/v1/jobs/{jid}").json()
        by_step = {s_["step"]: s_ for s_ in st["progress"]["steps"]}
        check(st["status"] == "failed" and st["error"] == "Decide: failed by the check"
              and st["progress"]["gates"] == [{"gate": "Urgent?", "status": "failed", "exit": None, "reason": traced}]
              and all(by_step[n]["status"] == "failed" and by_step[n]["reason"] == traced for n in ("Yes", "No"))
              and by_step["Decide"]["status"] == "failed" and by_step["Decide"]["reason"] is None
              and a.http.get(f"/api/v1/jobs/{jid}/results").status_code == 409,
              "the step before the gate failed: the job's status says the gate and its branches failed, and why",
              str(st.get("progress"))[:400])
        outs = a.http.get(f"/api/jobs/{jid}/outputs").json()
        o_no = next(o for o in outs["outputs"] if o["node_id"] == "o_no")
        check(outs["gates"] == [{"node_id": "gate", "title": "Urgent?", "state": "failed", "exit": None, "reason": traced}]
              and o_no["state"] == "failed" and o_no["skip_reason"] == traced and o_no["skipped"] is False,
              "the step before the gate failed: the Results screen is given the same reason", str(outs.get("gates")))

        # The sample file, imported, published and run as a caller would.
        sample = json.loads((ROOT / "samples" / "gate" / "fax-triage.flow.json").read_text())
        fid = a.http.post("/api/flows", json=sample).json()["flow_id"]
        r = a.http.post(f"/api/flows/{fid}/publish")
        check(r.status_code == 200, "the sample flow with a gate can be imported and published", f"{r.status_code} {r.text[:300]}")
        r = a.http.post("/api/v1/flows/fax-triage-with-a-gate/jobs", json={"files": {"Fax": "doc_sample_pa_record"}})
        if check(r.status_code == 202, "a caller starts the flow with a gate", f"{r.status_code} {r.text[:300]}"):
            jid = r.json()["job_id"]
            a.wait_jobs([jid])
            st = a.http.get(f"/api/v1/jobs/{jid}").json()
            gates = st["progress"].get("gates") or []
            took = gates[0].get("exit") if gates else None
            check(st["status"] == "done" and len(gates) == 1 and gates[0]["gate"] == "Any page urgent?" and gates[0]["status"] == "done"
                  and took in ("if", "otherwise") and "Check each page: urgency is URGENT" in (gates[0].get("reason") or ""),
                  "the job's status names the gate, the exit it took and why", str(st.get("progress"))[:400])
            not_run = "Routine summary" if took == "if" else "Urgent note"
            by_step = {s["step"]: s for s in st["progress"]["steps"]}
            check(by_step.get(not_run, {}).get("status") == "skipped" and "Any page urgent? took its" in (by_step[not_run].get("reason") or "")
                  and st["progress"]["steps_done"] == st["progress"]["steps_total"],
                  "the job's status lists the step on the other exit as skipped, with the reason", str(by_step.get(not_run)))
            res = a.http.get(f"/api/v1/jobs/{jid}/results").json()
            by_out = {o["name"]: o for o in res.get("outputs", [])}
            check(len(by_out) == 3 and by_out[not_run]["skipped"] is True and "Any page urgent? took its" in by_out[not_run].get("reason", "")
                  and not by_out["Routing slip"]["skipped"] and by_out["Routing slip"]["text"] and res.get("gates") == gates,
                  "the results hold every output: the branch not taken as not written, and the slip that joins both",
                  str({k: (v.get("skipped"), v.get("reason")) for k, v in by_out.items()}))

        # ---------------------------------------------------------------- the sample flow with a screening pass
        print("the screened medical summary (a sample flow with a gate and a Filter on its exit)")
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
        screened = a.http.get(f"/api/flows/{screened_id}/runnable").json()["graph"]
        probs = a.http.post("/api/validate", json={"graph": screened}).json()["problems"]
        est = a.http.post("/api/estimate", json={"graph": screened, "documents": {"source": "doc_sample_medical_mixed"}}).json()
        check(probs == [] and est.get("pages") == 16 and est["per_node"]["classify"]["calls"] == 16 and est["cost"] > 0
              and [(g_["counted"], g_["if"]) for g_ in est.get("gates") or []] == [("otherwise", 0)],
              "it has no problems, and its estimate counts the summary and nothing for the exit that stops",
              f"{probs} {str(est.get('gates'))[:200]}")

        def screened_run(categories: list[str], document: str) -> tuple[dict, dict, dict]:
            """The sample flow with the answers of Classify page fixed in advance: a field that allows one value
            can only be given that value, whatever the fake gateway does. With two categories it picks between them."""
            g = json.loads(json.dumps(screened))
            fields = {f["name"]: f for f in next(n for n in g["nodes"] if n["id"] == "classify")["data"]["output"]["fields"]}
            fields["category"]["values"] = categories
            return gate_run(g, document)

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
        gate_rule = next(n for n in screened["nodes"] if n["id"] == "gate")["data"]["rule"]
        check(fields == ["category", "reason"] and gate_rule == {"field": "category", "op": "in", "value": "claim_appeal, claim_denial"}
              and [o["data"]["title"] for o in screened["nodes"] if o["type"] == "output"] == ["Summary with citations", "Page categories"],
              "its gate tests the category itself, and it has a second output for the pages as classified", f"{fields} {gate_rule}")

        # 1. A page is an appeal or a denial: the gate takes If, where nothing is connected, and the run stops.
        job, steps, outs = screened_run(["claim_denial"], "doc_sample_claim_denial")
        why = "Classify page: category is one of claim_appeal, claim_denial was so for 2 of 2 results, and the rule needs at least one"
        check(job["state"] == "done" and steps["gate"]["gate_exit"] == "if" and steps["gate"]["gate_why"] == why,
              "an appeal or denial page: the gate takes If and says why", f"{job['state']} {job.get('error')} {steps.get('gate')}")
        took = f"Appeal or denial? took its If exit ({why})"
        check(steps["summarize"]["state"] == "skipped" and steps["summarize"]["skip_reason"] == took
              and steps["final"]["state"] == "skipped" and steps["final"]["skip_reason"] == f"Summarize page did not run, because {took}",
              "an appeal or denial page: neither summary step runs, and each says why",
              f"{steps['summarize'].get('skip_reason')} | {steps['final'].get('skip_reason')}")
        o = outs["out_summary"]
        check(o["skipped"] is True and o["skip_reason"] == f"Final summary did not run, because {took}" and not o["items"]
              and outs["gates"] == [{"node_id": "gate", "title": "Appeal or denial?", "state": "done", "exit": "if", "reason": why}],
              "an appeal or denial page: the output is returned as not written, with the reason", str(o)[:300])
        made = calls_made(job)
        check(set(made) <= {"classify:call", "classify:warmup"} and made.get("classify:call") == 2
              and calls_of(job, "summarize", "final", "gate") == 0 and a.steps_exact([job["job_id"]]),
              "an appeal or denial page: the only calls made are the classify calls", str(made))
        rows = pages_table(outs, 2)
        check([(r_["page"], r_["category"]) for r_ in rows] == [("1", "claim_denial"), ("2", "claim_denial")] and all(r_["reason"] for r_ in rows),
              "an appeal or denial page: the output in front of the gate is written, one row per page with its category and reason",
              str(outs.get("out_pages"))[:300])

        # 2. No appeal or denial, and some medical pages: only those pages are summarized, under their own numbers.
        job, steps, outs = screened_run(["medical", "other"], "doc_sample_medical_mixed")
        said = {r[0][0]: (r[1] or {}).get("category") for r in a.sql(
            "SELECT pages, output_data FROM tasks WHERE job_id = %s AND node_id = 'classify' AND kind = 'call'", job["job_id"])}
        medical = sorted(p for p, c in said.items() if c == "medical")
        summarized = sorted(r[0] for r in a.sql(
            "SELECT pages FROM tasks WHERE job_id = %s AND node_id = 'summarize' AND kind = 'call'", job["job_id"]))
        check(job["state"] == "done" and steps["gate"]["gate_exit"] == "otherwise" and "0 of 16 results" in (steps["gate"]["gate_why"] or ""),
              "no appeal or denial page: the gate takes Otherwise", f"{job['state']} {job.get('error')} {steps.get('gate')}")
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
        check(job["state"] == "done" and not job.get("error") and steps["gate"]["gate_exit"] == "otherwise",
              "no medical page: the gate takes Otherwise and the job finishes as done", f"{job['state']} {job.get('error')}")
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
              and made.get("classify:call") == 16 and calls_of(job, "summarize", "final", "gate") == 0 and a.steps_exact([job["job_id"]]),
              "no medical page: the summary is returned as not written with the reason, and the only calls made are the classify calls",
              f"{o} {made}"[:300])
        kinds = [(e["kind"], e["data"]) for e in a.http.get(f"/api/jobs/{job['job_id']}").json().get("events", []) if e["node_id"] == "summarize"]
        check(kinds == [("step_planned", {"tasks": 0, "kept": 0, "instruction": "filter"}),
                        ("filter_applied", {"kept": 0, "of": 16, "rule": "category is medical"}),
                        ("step_skipped", {"reason": steps["summarize"]["skip_reason"], "output": False, "gate": False, "filter": True})],
              "no medical page: the Run screen is told the Filter kept 0 of 16 and that the step did not run", str(kinds)[:300])
        check(len(pages_table(outs, 16)) == 16 and all(r_["category"] == "other" for r_ in pages_table(outs, 16)),
              "no medical page: the pages output is written, and shows why nothing was summarized", str(outs.get("out_pages"))[:200])
        res = a.http.get(f"/api/v1/jobs/{job['job_id']}/results").json()
        pub = {o_["name"]: o_ for o_ in res.get("outputs") or []}
        summary, listed_pages = pub.get("Summary with citations", {}), pub.get("Page categories", {})
        check(res.get("status") == "done" and summary.get("skipped") is True and summary.get("text") == "" and summary.get("items") == []
              and summary.get("reason") == f"Final summary did not run, because {cause}"
              and (res.get("gates") or [{}])[0].get("exit") == "otherwise"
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
            gates = (st.get("progress") or {}).get("gates") or [{}]
            summary = out.get("Summary with citations", {})
            check(st.get("status") == "done" and gates[0].get("gate") == "Appeal or denial?" and gates[0].get("exit") == "if"
                  and "was so for 2 of 2 results" in (gates[0].get("reason") or "") and res.get("gates") == gates
                  and summary.get("skipped") is True and "Appeal or denial? took its If exit" in summary.get("reason", "")
                  and categories(out.get("Page categories", {})) == {1: cat, 2: cat} and st["progress"]["calls_done"] == 2,
                  f"by hand, {file_id}: every page is {cat}, the gate takes If, and only the table of pages is written",
                  f"{st.get('status')} {gates} {str(summary)[:160]}")

        other_pages = {1, 7, 8, 16}
        st, res, out = by_name("doc_sample_medical_mixed")
        gates = (st.get("progress") or {}).get("gates") or [{}]
        summary = out.get("Summary with citations", {})
        check(st.get("status") == "done" and gates[0].get("exit") == "otherwise" and "was so for 0 of 16 results" in (gates[0].get("reason") or "")
              and categories(out.get("Page categories", {})) == {p: ("other" if p in other_pages else "medical") for p in range(1, 17)}
              and summary.get("skipped") is False and bool(summary.get("text"))
              and sorted(summary["items"][0]["pages"]) == [p for p in range(1, 17) if p not in other_pages]
              and st["progress"]["calls_done"] == 16 + 12 + 1,
              "by hand, the mixed record: pages 1, 7, 8 and 16 are other, the gate takes Otherwise, and the 12 medical pages are summarized",
              f"{st.get('status')} {gates} {categories(out.get('Page categories', {}))}")

        st, res, out = by_name("doc_sample_medical_mixed", "1,7,8,16")
        gates = (st.get("progress") or {}).get("gates") or [{}]
        summary = out.get("Summary with citations", {})
        by_step = {s_["step"]: s_ for s_ in (st.get("progress") or {}).get("steps") or []}
        check(st.get("status") == "done" and gates[0].get("exit") == "otherwise" and (st.get("files") or [{}])[0].get("selected_pages") == "1, 7-8, 16"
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

        probs = a.http.post("/api/validate", json={"graph": pages_graph("60-56")}).json()["problems"]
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
        time.sleep(3)
        ids = a.submit("flow_sample_medical", count=2, bulk=0, confirm_saturation=True)
        extra_id = None
        for _ in range(200):      # kill it only once it is sending a call of these jobs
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

        stop(app_proc)
        check(app_proc.returncode is not None, "the application stops cleanly")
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
