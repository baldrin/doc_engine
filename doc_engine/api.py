"""The web application: a JSON API, a live event stream, and the built frontend.

Live updates are read from the events table, not from process memory, so they are the same on
every instance behind the load balancer.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import psycopg
import uvicorn
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from . import flows, planner, prompts, public_api, samples
from .config import ROOT, Section, postgres_conninfo, public_models, token_stats
from .db import QUICKACK, DatabaseUnavailable, Db, Jsonb, PromptAckConnection, apply_schema, missing_tables, sync_models
from .documents import DocumentCache, read_body, store_document
from .gateway import TRUNCATED_STOPS

log = logging.getLogger("doc_engine.api")
STATIC = Path(__file__).resolve().parent / "static"


def _json(o: Any) -> Any:
    if hasattr(o, "isoformat"):
        return o.isoformat()
    if isinstance(o, (bytes, memoryview)):
        return None
    try:
        from decimal import Decimal
        if isinstance(o, Decimal):
            return float(o)
    except Exception:
        pass
    return str(o)


def J(data: Any, status: int = 200) -> Response:
    # Replies hold record text, names and dates of birth: a browser keeps no copy of them on disk.
    return Response(json.dumps(data, default=_json), status_code=status, media_type="application/json",
                    headers={"Cache-Control": "no-store"})


BLANK_GRAPH: dict = {"nodes": [], "edges": [], "inputs": []}       # a new flow starts empty
MAX_JSON_BYTES = 20 * 1024 * 1024      # a request that is not a file upload; a large flow is well under 1 MB


MAX_ESTIMATE_PAGES = 100_000           # the largest page count an estimate is worked out for

MAX_FOLDERS = 500
MAX_FOLDER_DEPTH = 8
MAX_FOLDER_NAME = 80


def _object(body: Any) -> dict:
    """A request body that must be a JSON object: a list, a number or a string is refused, not a server fault."""
    if not isinstance(body, dict):
        raise ValueError("The request body must be a JSON object.")
    return body


def checked_graph(graph: Any) -> dict:
    """A graph in the shape the rest of the code relies on, or ValueError. Stored graphs are read by every
    screen, so one in the wrong shape must not get in. A graph drawn with the earlier gate block is accepted
    and becomes a graph with a switch here (flows.upgrade)."""
    if not isinstance(graph, dict):
        raise ValueError("The flow's graph must be an object.")
    nodes, edges, inputs = graph.get("nodes", []), graph.get("edges", []), graph.get("inputs", [])
    if not isinstance(nodes, list) or not isinstance(edges, list) or not isinstance(inputs, list):
        raise ValueError("The flow's nodes, edges and inputs must be lists.")
    too_big = flows.size_problem(graph)
    if too_big:
        raise ValueError(too_big)
    for n in nodes:
        if not (isinstance(n, dict) and isinstance(n.get("id"), str) and isinstance(n.get("type"), str)
                and isinstance(n.get("data") or {}, dict)):
            raise ValueError("Every block of a flow needs an id, a type and settings.")
    for e in edges:
        if not (isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("id", "source", "target"))
                and isinstance(e.get("data") or {}, dict)):
            raise ValueError("Every connection of a flow needs an id, a source and a target.")
    def placed(n: dict) -> dict:
        # A position that is not two finite numbers would stop every reader that sorts or draws by it.
        pos = n.get("position")
        ok = isinstance(pos, dict) and all(isinstance(pos.get(k), (int, float)) and not isinstance(pos.get(k), bool)
                                           and math.isfinite(pos[k]) for k in ("x", "y"))
        return n if ok else {**n, "position": {"x": 0, "y": 0}}
    return flows.upgrade({**graph, "nodes": [placed(n) for n in nodes], "edges": edges, "inputs": inputs})


def _table(tasks: list[dict], fields: list[dict]) -> dict | None:
    """Rows from schema outputs: table fields are flattened, other fields repeat on each row.
    Columns follow the order of the step's schema (stored JSON does not keep key order)."""
    cols = flows.table_columns(fields)
    tables = {f.get("name") for f in fields if f.get("type") == "table"}
    rows: list[dict] = []
    for t in tasks:
        d = t["output_data"]
        if not isinstance(d, dict):
            continue
        # A table is a list of objects, every item of it. A reply may hold keys the schema does not name, and
        # a list among them with an object first and something else later must not be read as rows: that
        # raised here and made the outputs of the whole job unreadable.
        lists = {k: v for k, v in d.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)}
        # A table field that came back empty has no rows to add, and it is not a column of its own.
        d = {k: v for k, v in d.items() if not (k in tables and v == [])}
        # everything that is not a table repeats on each row; a plain list is shown joined, not dropped
        scalars = {k: (", ".join(map(str, v)) if isinstance(v, list) else v) for k, v in d.items() if k not in lists}
        page = flows_page(t["pages"])
        if t.get("input"):
            page = f"{t['input']} {page}"
        if lists:
            for v in lists.values():
                for r in v:
                    row = {"page": page, **scalars, **r}
                    # A row's own page is the model's and is more exact than the call's pages. When it holds no
                    # number (null, "unknown"), the call's pages are what can be relied on.
                    if not any(ch.isdigit() for ch in str(row.get("page") or "")):
                        row["page"] = page
                    rows.append(row)
        else:
            rows.append({"page": page, **{k: (", ".join(map(str, v)) if isinstance(v, list) else v) for k, v in d.items()}})
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return {"columns": cols, "rows": rows} if rows else None


def flows_page(pages: list[int]) -> str:
    from .documents import page_ranges
    return page_ranges(list(pages or []))


MISSING_EVENT_S = 120       # how long the hub keeps asking for an event id it passed over
STREAM_LOOK_BACK = 300      # a stream starts this many ids before the one it is asked to start after
STREAM_PAGE = 5000          # rows read at a time when a stream catches up from the database


class EventHub:
    """Fans events out to connected browsers. Polls the events table only while someone is listening."""

    def __init__(self, db: Db, cfg: Section) -> None:
        self.db = db
        self.cfg = cfg
        self.subs: set[tuple[asyncio.Queue, str | None]] = set()
        self.last_id = 0
        self.seen: deque[int] = deque(maxlen=6000)
        self.seen_set: set[int] = set()
        # Ids passed over while reading forward: {id: when it was first missed}. An id is taken before its
        # transaction commits, so an event can appear behind later ones, seconds behind when its transaction
        # also plans a large step. Each missing id is asked for again until it appears or has been missing
        # too long to be anything but an id that was never used (a transaction that was rolled back).
        self.missing: dict[int, float] = {}
        self._task: asyncio.Task | None = None
        self.worker_summary: Any = None      # set by the app: this process's worker figures, or None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="event-hub")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    def subscribe(self, job_id: str | None) -> tuple[asyncio.Queue, str | None]:
        sub = (asyncio.Queue(maxsize=5000), job_id)
        self.subs.add(sub)
        return sub

    def unsubscribe(self, sub: tuple[asyncio.Queue, str | None]) -> None:
        self.subs.discard(sub)

    def _push(self, kind: str, payload: dict, job_id: str | None = None) -> None:
        for q, want in list(self.subs):
            if kind == "event" and want is not None and want != job_id:
                continue
            try:
                q.put_nowait((kind, payload))
            except asyncio.QueueFull:
                self.subs.discard((q, want))   # a stalled browser reconnects and catches up from the database

    async def quota(self) -> dict:
        """The quota snapshot, with this process's worker figures (admission timing, peak in flight)."""
        snap = await quota_snapshot(self.db)
        snap["worker"] = self.worker_summary() if self.worker_summary else None
        return snap

    async def _loop(self) -> None:
        # Where to start is read inside the loop's own error handling: read here, one failure at start-up
        # ended this task and with it every live update of this instance.
        started = False
        last_quota = 0.0
        idle = False
        while True:
            try:
                await asyncio.sleep(0.25)
                if not started:
                    row = await self.db.fetchone("SELECT coalesce(max(event_id), 0) AS m FROM events")
                    self.last_id = row["m"]
                    started = True
                if not self.subs:
                    idle = True
                    continue
                if idle:
                    # Nobody was listening. A new viewer reads what it missed from the database itself, so
                    # start from the newest event and do not push the whole backlog through.
                    idle = False
                    row = await self.db.fetchone("SELECT coalesce(max(event_id), 0) AS m FROM events")
                    self.last_id = max(self.last_id, row["m"] - 300)
                    self.missing.clear()
                # Ids are handed out before commit, so a row can appear behind a later id. Look back a little,
                # and ask again for every id that was passed over (see self.missing).
                now = time.monotonic()
                self.missing = {i: t for i, t in self.missing.items() if now - t < MISSING_EVENT_S}
                late = await self.db.fetch(
                    "SELECT event_id, ts, kind, job_id, node_id, task_id, model, data FROM events "
                    "WHERE event_id = ANY(%s) ORDER BY event_id", (list(self.missing),)) if self.missing else []
                rows = await self.db.fetch(
                    "SELECT event_id, ts, kind, job_id, node_id, task_id, model, data FROM events "
                    "WHERE event_id > %s ORDER BY event_id LIMIT 4000", (max(0, self.last_id - 300),))
                for r in late + rows:
                    eid = r["event_id"]
                    self.missing.pop(eid, None)
                    if eid in self.seen_set:
                        continue
                    if len(self.seen) == self.seen.maxlen:
                        self.seen_set.discard(self.seen[0])
                    self.seen.append(eid)
                    self.seen_set.add(eid)
                    if eid > self.last_id:
                        if 0 < eid - self.last_id - 1 <= 2000 and len(self.missing) < 20000:
                            for gap in range(self.last_id + 1, eid):
                                if gap not in self.seen_set:
                                    self.missing.setdefault(gap, now)
                        self.last_id = eid
                    self._push("event", flows.upgrade_event(r), r["job_id"])
                if time.monotonic() - last_quota >= 1.0:
                    last_quota = time.monotonic()
                    self._push("quota", await self.quota())
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("event hub: %s", e)
                await asyncio.sleep(1)


async def quota_snapshot(db: Db) -> dict:
    rows = await db.fetch(
        """SELECT q.model, q.gateway_name, q.otpm, q.itpm, q.in_capacity, q.capacity_mode,
                  -- The cap admission works with. In `duration` mode it is the one the last check used, or, before
                  -- any check, the one a call of the default length would get.
                  CASE WHEN q.capacity_mode = 'duration'
                       THEN coalesce(q.cap_used, (q.bucket_measured + q.otpm / 60.0 * 0.5 * q.default_call_s) * (1 - q.safety_margin))
                       ELSE q.out_capacity END AS out_capacity,
                  greatest(0, q.out_level - extract(epoch FROM clock_timestamp() - q.updated_at) * q.otpm / 60.0) AS out_level,
                  greatest(0, extract(epoch FROM q.hold_until - clock_timestamp())) AS hold_s,
                  q.rejections, q.admissions,
                  coalesce(r.open_output, 0) AS open_output, coalesce(r.open_calls, 0) AS open_calls,
                  coalesce(c.out_60, 0) AS out_60, coalesce(c.in_60, 0) AS in_60, coalesce(c.rej_60, 0) AS rej_60,
                  coalesce(t.ready, 0) AS ready, coalesce(t.ready_interactive, 0) AS ready_interactive,
                  coalesce(t.waiting, 0) AS waiting
           FROM quota q
           LEFT JOIN (SELECT model, sum(counted_output) AS open_output, count(*) AS open_calls
                      FROM reservations WHERE released_at IS NULL GROUP BY model) r USING (model)
           LEFT JOIN (SELECT model, sum(output_tokens) FILTER (WHERE outcome <> '429') AS out_60,
                             sum(input_tokens + cache_write) FILTER (WHERE outcome <> '429') AS in_60,
                             count(*) FILTER (WHERE outcome = '429') AS rej_60
                      FROM calls WHERE done_at > now() - interval '60 seconds' GROUP BY model) c USING (model)
           LEFT JOIN (SELECT model, count(*) FILTER (WHERE state = 'ready') AS ready,
                             count(*) FILTER (WHERE state = 'ready' AND priority_rank = 0) AS ready_interactive,
                             count(*) FILTER (WHERE state = 'waiting') AS waiting
                      FROM tasks WHERE state IN ('ready', 'waiting') GROUP BY model) t USING (model)
           ORDER BY q.model""")
    jobs = await db.fetchone(
        "SELECT count(*) FILTER (WHERE state = 'running') AS running, count(*) FILTER (WHERE state = 'queued') AS queued "
        "FROM jobs WHERE state IN ('queued','running')")
    return {"models": rows, "jobs": jobs, "ts": time.time()}


def create_app(cfg: Section) -> FastAPI:
    db = Db(cfg)
    hub = EventHub(db, cfg)
    docs = DocumentCache(db, max_docs=4, max_windows=200)
    state: dict[str, Any] = {"worker": None}
    hub.worker_summary = lambda: state["worker"].summary() if state["worker"] else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if await missing_tables(db):
            log.info("tables missing: applying the schema")
        await apply_schema(db)            # idempotent; also installs the current admission functions
        await sync_models(db, cfg)
        # Only on a database that has never held anything. Someone who deleted every flow meant it; the sample
        # files cannot be removed, so their presence shows the samples were installed before.
        fresh = await db.fetchone("SELECT (SELECT count(*) FROM flows) AS flows, (SELECT count(*) FROM documents) AS files")
        if fresh["flows"] == 0 and fresh["files"] == 0:
            log.info("empty database: creating the sample flows and files")
            await samples.install_samples(db, cfg)
        hub.start()
        if cfg.worker.get("enabled", True):
            from .worker import Worker
            state["worker"] = Worker(cfg, db)
            await state["worker"].start()
        yield
        if state["worker"]:
            await state["worker"].stop()
        await hub.stop()
        await db.close()

    app = FastAPI(title="Document Engine", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def body_limit(request: Request, call_next: Any) -> Response:
        # File uploads have their own limit and are read in pieces. Everything else is JSON and small.
        # Which is which is decided by the address alone: what a request says about its own type proves nothing.
        declared = request.headers.get("content-length", "")
        path = request.url.path
        if "\x00" in path or "%00" in str(request.url.query):
            return J({"error": "The address holds a character that cannot be used.", "code": "invalid_request"}, 400)
        # A server that accepts this machine only is also asked for by this machine's names only. Without this,
        # a web page elsewhere can point a name of its own at 127.0.0.1 and read the engine through the browser.
        names = getattr(app.state, "local_names", None)
        if names:
            asked = request.headers.get("host", "").strip().lower()
            asked = asked[:asked.index("]") + 1] if asked.startswith("[") and "]" in asked else asked.rsplit(":", 1)[0] if asked.count(":") == 1 else asked
            if asked not in names:
                return J({"error": "This server accepts requests for this machine only.", "code": "forbidden"}, 403)
        # The screens' own routes change things on a plain POST, and a page on another site can make a browser
        # send one (a form needs no permission to post). A browser says where a request comes from in
        # Sec-Fetch-Site: one from another site, or from another application under the same parent domain, is
        # refused. A request without the header is not from a browser's page (a script, the command line) and
        # carries no signed-in session a page could borrow. /api/v1 is for callers and is left alone.
        if (request.method in ("POST", "PUT", "PATCH", "DELETE") and path.startswith("/api/") and not path.startswith("/api/v1/")
                and request.headers.get("sec-fetch-site", "same-origin").strip().lower() not in ("same-origin", "none")):
            return J({"error": "This request came from another site and was refused.", "code": "forbidden"}, 403)
        upload = path in ("/api/documents", "/api/v1/files") or (path.startswith("/api/v1/flows/") and path.endswith("/jobs"))
        if not upload:
            if declared.isdigit() and int(declared) > MAX_JSON_BYTES:
                return J({"error": "The request is too large.", "code": "request_too_large"}, 413)
            # A body sent in pieces states no size, so its size cannot be checked before it is read.
            if request.headers.get("transfer-encoding") and request.method in ("POST", "PUT", "PATCH"):
                return J({"error": "Send the request with a Content-Length.", "code": "length_required"}, 411)
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def value_error(_: Request, e: ValueError) -> Response:
        return J({"error": str(e)}, 400)

    @app.exception_handler(psycopg.DataError)
    async def data_error(_: Request, e: psycopg.DataError) -> Response:
        # Postgres stores no NUL character, in text or in JSON. One inside a request body (a value, a label, a
        # name) is the sender's to remove: it is refused with a reason, not answered as a server error. The
        # database's own message is not passed on or logged, because it can quote the text around the character.
        if "NUL" in str(e) or getattr(e, "sqlstate", None) == "22P05":
            return J({"error": "The request holds a NUL character (\\u0000), which cannot be stored. Remove it and send the request again.",
                      "code": "invalid_request"}, 400)
        log.error("a database data error: %s", type(e).__name__)
        return J({"error": "The request could not be stored.", "code": "server_error"}, 500)

    def nudge() -> None:
        if state["worker"]:
            state["worker"].nudge()

    # ------------------------------------------------------------ config

    @app.get("/api/health")
    async def health() -> Response:
        """ok only when the database answers and at least one worker process is alive: without a worker,
        jobs are accepted and never processed."""
        row = await db.fetchone(
            "SELECT count(*) AS n FROM workers WHERE heartbeat_at > clock_timestamp() - make_interval(secs => %s)",
            (float(cfg.ledger.get("dead_worker_after_s", 30)),))
        if row["n"] == 0:
            return J({"ok": False, "workers": 0, "problem": "no worker is running, so no job is being processed"}, 503)
        return J({"ok": True, "workers": row["n"]})

    @app.get("/api/config")
    async def config() -> Response:
        return J({"models": public_models(cfg), "saturating_jobs": int(cfg.server.get("saturating_jobs", 4)),
                  "thinking_levels": ["off", "low", "medium", "high"], "rule_ops": list(flows.RULE_OPS),
                  "field_types": list(flows.FIELD_TYPES), "gateway": cfg.gateway.base_url,
                  "capacity_mode": cfg.ledger.get("capacity_mode", "fixed"),
                  "safety_margin": float(cfg.ledger.get("safety_margin_fraction", 0.05))})

    # ------------------------------------------------------------ flows

    async def flow_row(flow_id: str) -> dict:
        row = flows.stored(await db.fetchone("SELECT * FROM flows WHERE flow_id = %s", (flow_id,)))
        if row is None:
            raise HTTPException(404, "flow not found")
        # Whether the draft has changed since the latest saved version.
        row["draft_differs"] = False
        if row["version"]:
            v = flows.stored(await db.fetchone(
                "SELECT name, graph, description FROM flow_versions WHERE flow_id = %s AND version = %s", (flow_id, row["version"])))
            row["draft_differs"] = (v is None or v["name"] != row["name"]
                                    or (v["description"] is not None and v["description"] != (row["description"] or ""))
                                    or flows.meaning(v["graph"]) != flows.meaning(row["graph"]))
        return row

    @app.get("/api/flows")
    async def list_flows() -> Response:
        rows = await db.fetch(
            """SELECT f.flow_id, f.name, f.description, f.version, f.published_version, f.is_sample, f.updated_at, f.folder_id,
                      jsonb_array_length(f.graph->'nodes') AS nodes,
                      (SELECT count(*) FROM jobs j WHERE j.flow_id = f.flow_id) AS runs,
                      (SELECT max(submitted_at) FROM jobs j WHERE j.flow_id = f.flow_id) AS last_run
               FROM flows f ORDER BY f.is_sample DESC, f.updated_at DESC""")
        return J(rows)

    @app.post("/api/flows")
    async def create_flow(request: Request) -> Response:
        body = _object(await request.json())
        fid = flows.new_id("flow")
        folder = await folder_ref(body.get("folder_id"))
        try:
            await db.execute("INSERT INTO flows (flow_id, name, description, graph, folder_id) VALUES (%s,%s,%s,%s,%s)",
                             (fid, str(body.get("name") or "Untitled flow"), str(body.get("description") or ""),
                              Jsonb(checked_graph(body.get("graph") or BLANK_GRAPH)), folder))
        except (psycopg.errors.ForeignKeyViolation, psycopg.errors.RestrictViolation):
            raise HTTPException(404, "That folder does not exist. It may have been deleted.") from None
        return J(await flow_row(fid))

    @app.get("/api/flows/{flow_id}")
    async def get_flow(flow_id: str) -> Response:
        row = await flow_row(flow_id)
        row["versions"] = await db.fetch("SELECT version, name, created_at FROM flow_versions WHERE flow_id = %s ORDER BY version DESC", (flow_id,))
        return J(row)

    @app.get("/api/flows/{flow_id}/runnable")
    async def get_runnable(flow_id: str) -> Response:
        """What Activity and `load` run for this flow: the published version, else the latest saved one, else the draft."""
        run = await planner.runnable(db, flow_id)
        if run is None:
            raise HTTPException(404, "flow not found")
        return J(run)

    @app.put("/api/flows/{flow_id}")
    async def save_flow(flow_id: str, request: Request) -> Response:
        body = await request.json()
        row = await flow_row(flow_id)
        if not isinstance(body, dict):
            raise HTTPException(400, "The request body must be a JSON object.")
        graph = checked_graph(body["graph"]) if body.get("graph") is not None else row["graph"]
        # A screen that never finished loading holds an empty canvas. It must not replace a draft that has blocks.
        # A screen that has loaded the flow says so by naming the save it follows; deleting every block there is
        # the user's own doing and is saved.
        loaded = isinstance(body.get("revision"), int) and not isinstance(body.get("revision"), bool)
        if not (graph.get("nodes") or []) and (row["graph"].get("nodes") or []) and not body.get("clear") and not loaded:
            raise HTTPException(409, "This save holds an empty flow and the stored draft is not empty, so nothing was saved. Reload the page.")
        # The screen says which save of the draft it started from. If the draft has been saved since, by another
        # tab or another person, this save would undo that work, so it is refused.
        seen = body.get("revision")
        sql = "UPDATE flows SET name = %s, description = %s, graph = %s, updated_at = now(), revision = revision + 1 WHERE flow_id = %s"
        params: list = [str(body.get("name") or row["name"]), str(body.get("description", row["description"]) or ""), Jsonb(graph), flow_id]
        if isinstance(seen, int) and not isinstance(seen, bool):
            sql += " AND revision = %s"
            params.append(seen)
        done = await db.fetchone(sql + " RETURNING flow_id", params)
        if done is None:
            return J({"error": "This flow was changed somewhere else after this page loaded it. Nothing was saved from here. "
                               "Reload the page to see the current flow.", "code": "changed_elsewhere"}, 409)
        return J(await flow_row(flow_id))

    @app.delete("/api/flows/{flow_id}")
    async def delete_flow(flow_id: str) -> Response:
        await db.execute("DELETE FROM flows WHERE flow_id = %s", (flow_id,))
        return J({"ok": True})

    @app.post("/api/flows/{flow_id}/duplicate")
    async def duplicate_flow(flow_id: str) -> Response:
        row = await flow_row(flow_id)
        fid = flows.new_id("flow")
        await db.execute("INSERT INTO flows (flow_id, name, description, graph, folder_id) VALUES (%s,%s,%s,%s,%s)",
                         (fid, row["name"] + " (copy)", row["description"], Jsonb(row["graph"]), row.get("folder_id")))
        return J(await flow_row(fid))

    # ------------------------------------------------------------ folders
    # Folders group flows on the Flows screen only. Nothing else reads them: a job, a published flow and the
    # public API are the same whatever folder a flow is in.

    NO_FOLDER = "That folder does not exist. It may have been deleted."
    # A folder that holds something is not deleted, and a flow or folder is not put in one that has gone. The
    # tables' own rule refuses both; Postgres 18 reports the first as a restrict violation.
    FOLDER_RULE = (psycopg.errors.ForeignKeyViolation, psycopg.errors.RestrictViolation)

    async def folder_ref(value: Any) -> str | None:
        """The folder a request names, or None for the top level. A folder that does not exist is refused."""
        if value is None or value == "":
            return None
        if not isinstance(value, str) or not await db.fetchone("SELECT 1 FROM flow_folders WHERE folder_id = %s", (value,)):
            raise HTTPException(404, NO_FOLDER)
        return value

    async def folder_tx(fn: Any) -> Any:
        """Runs a change to the folders in one transaction that holds the lock all such changes share, so that
        two at the same moment cannot each pass a check the other is about to make untrue (two moves that put
        each folder inside the other, two folders of one name)."""
        async def go(conn: Any) -> Any:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('doc_engine.flow_folders'))")
            return await fn(conn)
        try:
            return await db.tx(go)
        except FOLDER_RULE:
            raise HTTPException(404, NO_FOLDER) from None

    def folder_name(value: Any) -> str:
        name = " ".join(str(value).split()) if isinstance(value, str) else ""
        if not name:
            raise ValueError("Give the folder a name.")
        if len(name) > MAX_FOLDER_NAME:
            raise ValueError(f"A folder name can be at most {MAX_FOLDER_NAME} characters.")
        return name

    async def folder_place(conn: Any, name: str, parent: str | None, moving: str | None = None) -> None:
        """Refuses a folder named `name` inside `parent`: a second folder of that name there, a place too many
        folders deep, a folder too many, or (for a folder that is being moved) a place inside the folder itself."""
        cur = await conn.execute("SELECT folder_id, name, parent_id FROM flow_folders")
        rows = {r["folder_id"]: r for r in await cur.fetchall()}
        if parent is not None and parent not in rows:
            raise HTTPException(404, NO_FOLDER)
        if moving is None and len(rows) >= MAX_FOLDERS:
            raise HTTPException(409, f"There can be at most {MAX_FOLDERS} folders.")
        if any(r["parent_id"] == parent and fid != moving and r["name"].casefold() == name.casefold() for fid, r in rows.items()):
            raise HTTPException(409, f'A folder named "{name}" is already here. Give this one another name.')
        above, at = 0, parent
        while at is not None and above <= len(rows):
            if at == moving:
                raise HTTPException(409, "A folder cannot be moved into itself or into a folder inside it.")
            above, at = above + 1, (rows.get(at) or {}).get("parent_id")

        def below(fid: str, seen: frozenset = frozenset()) -> int:   # how many levels of folders sit inside this one
            seen = seen | {fid}                  # folders already in a ring are not walked round for ever
            return 1 + max((below(k, seen) for k, r in rows.items() if r["parent_id"] == fid and k not in seen), default=0)
        if above + (below(moving) if moving else 1) > MAX_FOLDER_DEPTH:
            raise HTTPException(409, f"Folders can be at most {MAX_FOLDER_DEPTH} deep.")

    @app.get("/api/folders")
    async def list_folders() -> Response:
        return J(await db.fetch("SELECT folder_id, name, parent_id FROM flow_folders ORDER BY lower(name), folder_id"))

    @app.post("/api/folders")
    async def create_folder(request: Request) -> Response:
        body = _object(await request.json())
        name, parent = folder_name(body.get("name")), await folder_ref(body.get("parent_id"))
        fid = flows.new_id("folder")

        async def go(conn: Any) -> None:
            await folder_place(conn, name, parent)
            await conn.execute("INSERT INTO flow_folders (folder_id, name, parent_id) VALUES (%s,%s,%s)", (fid, name, parent))
        await folder_tx(go)
        return J({"folder_id": fid, "name": name, "parent_id": parent})

    @app.put("/api/folders/{folder_id}")
    async def change_folder(folder_id: str, request: Request) -> Response:
        """Renames a folder ("name"), moves it ("parent_id", null for the top level), or both."""
        body = _object(await request.json())
        new_name = folder_name(body["name"]) if "name" in body else None
        new_parent = await folder_ref(body["parent_id"]) if "parent_id" in body else None

        async def go(conn: Any) -> dict:
            # Read under the lock: the name and the place this request does not change are the ones the folder
            # has now, not the ones it had when the request arrived.
            cur = await conn.execute("SELECT folder_id, name, parent_id FROM flow_folders WHERE folder_id = %s", (folder_id,))
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(404, NO_FOLDER)
            name = new_name if "name" in body else row["name"]
            parent = new_parent if "parent_id" in body else row["parent_id"]
            await folder_place(conn, name, parent, moving=folder_id)
            await conn.execute("UPDATE flow_folders SET name = %s, parent_id = %s WHERE folder_id = %s", (name, parent, folder_id))
            return {"folder_id": folder_id, "name": name, "parent_id": parent}
        return J(await folder_tx(go))

    @app.delete("/api/folders/{folder_id}")
    async def delete_folder(folder_id: str) -> Response:
        # A folder must be empty before it is deleted, so that deleting one never deletes a flow. The count is
        # for the message; the tables' own rule (ON DELETE RESTRICT) is what holds if something arrives meanwhile.
        inside = await db.fetchone(
            "SELECT (SELECT count(*) FROM flows WHERE folder_id = %s) AS flows, "
            "(SELECT count(*) FROM flow_folders WHERE parent_id = %s) AS folders", (folder_id, folder_id))
        refusal = "This folder is not empty. Move or delete what is inside it first."
        if inside["flows"] or inside["folders"]:
            raise HTTPException(409, refusal)
        try:
            await db.execute("DELETE FROM flow_folders WHERE folder_id = %s", (folder_id,))
        except FOLDER_RULE:
            raise HTTPException(409, refusal) from None
        return J({"ok": True})

    @app.put("/api/flows/{flow_id}/folder")
    async def move_flow(flow_id: str, request: Request) -> Response:
        """Puts a flow in a folder, or at the top level with "folder_id": null. The draft is not touched, so this
        does not count as an edit and does not disturb a builder that has the flow open."""
        body = _object(await request.json())
        folder = await folder_ref(body.get("folder_id"))
        try:
            done = await db.fetchone("UPDATE flows SET folder_id = %s WHERE flow_id = %s RETURNING flow_id", (folder, flow_id))
        except FOLDER_RULE:                      # the folder was deleted between the check and the write
            raise HTTPException(404, NO_FOLDER) from None
        if done is None:
            raise HTTPException(404, "flow not found")
        return J({"flow_id": flow_id, "folder_id": folder})

    @app.post("/api/flows/{flow_id}/discard")
    async def discard_draft(flow_id: str, request: Request) -> Response:
        """Puts the draft back to the latest saved version: its name, its description and its graph."""
        row = await flow_row(flow_id)
        try:
            body = await request.json()
        except Exception:
            body = {}
        v = flows.stored(await db.fetchone(
            "SELECT name, graph, description FROM flow_versions WHERE flow_id = %s AND version = %s",
            (flow_id, row["version"]))) if row["version"] else None
        if v is None:
            return J({"error": "This flow has no saved version to go back to."}, 400)
        sql = ("UPDATE flows SET name = %s, description = %s, graph = %s, updated_at = now(), revision = revision + 1 "
               "WHERE flow_id = %s")
        params: list = [v["name"], v["description"] if v["description"] is not None else row["description"],
                        Jsonb(v["graph"]), flow_id]
        seen = body.get("revision") if isinstance(body, dict) else None
        if isinstance(seen, int) and not isinstance(seen, bool):
            sql += " AND revision = %s"
            params.append(seen)
        if await db.fetchone(sql + " RETURNING flow_id", params) is None:
            return J({"error": "This flow was changed somewhere else after this page loaded it. Reload the page to see "
                               "the current flow.", "code": "changed_elsewhere"}, 409)
        return J(await flow_row(flow_id))

    @app.post("/api/flows/{flow_id}/versions")
    async def save_version(flow_id: str) -> Response:
        row = await flow_row(flow_id)
        problems = [p for p in flows.validate(row["graph"], list(cfg.models), int(cfg.worker.get("max_value_chars", 20000))) if p["level"] == "error"]
        if problems:
            return J({"error": "Fix the problems before saving a version.", "problems": problems}, 400)
        if await _same_as_latest(row):
            return J({**row, "unchanged": True})
        await _new_version(row, publish=False)
        return J(await flow_row(flow_id))

    @app.post("/api/flows/{flow_id}/publish")
    async def publish(flow_id: str) -> Response:
        row = await flow_row(flow_id)
        problems = [p for p in flows.validate(row["graph"], list(cfg.models), int(cfg.worker.get("max_value_chars", 20000))) if p["level"] == "error"]
        if problems:
            return J({"error": "Fix the problems before publishing.", "problems": problems}, 400)
        # Callers run a published flow by its name, so two published flows cannot share one.
        others = await db.fetch(
            """SELECT v.name FROM flows f JOIN flow_versions v ON v.flow_id = f.flow_id AND v.version = f.published_version
               WHERE f.published_version IS NOT NULL AND f.flow_id <> %s""", (flow_id,))
        if any(public_api.flow_key(o["name"]) == public_api.flow_key(row["name"]) for o in others):
            raise ValueError(f'Another published flow is already named "{row["name"]}". Callers run a flow by its name, '
                             f'so rename this one before publishing.')
        if not public_api.flow_key(row["name"]):
            raise ValueError("Give the flow a name before publishing. Callers run it by that name.")
        if await _same_as_latest(row):
            # Nothing changed since the latest version: publish that one, do not make another. Under the same
            # lock and the same second look at the names as a new version is, or two flows of one name published
            # at the same moment would both get through.
            unchanged = row["published_version"] == row["version"]

            async def write(conn: Any) -> None:
                await _one_name(conn, flow_id, row["name"])
                await conn.execute("UPDATE flows SET published_version = version, updated_at = now() WHERE flow_id = %s", (flow_id,))
            await db.tx(write)
            return J({**await flow_row(flow_id), "unchanged": unchanged})
        await _new_version(row, publish=True)
        return J(await flow_row(flow_id))

    async def _one_name(conn: Any, flow_id: str, name: str) -> None:
        """One publish at a time, and the name is looked at again inside the lock: two flows of one name
        published at the same moment would both have passed the check made before."""
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('de_publish', 0))")
        cur = await conn.execute(
            """SELECT v.name FROM flows f JOIN flow_versions v ON v.flow_id = f.flow_id AND v.version = f.published_version
               WHERE f.published_version IS NOT NULL AND f.flow_id <> %s""", (flow_id,))
        if any(public_api.flow_key(o["name"]) == public_api.flow_key(name) for o in await cur.fetchall()):
            raise ValueError(f'Another published flow is already named "{name}". Callers run a flow by its '
                             f'name, so rename this one before publishing.')

    async def _new_version(row: dict, publish: bool) -> None:
        """Saves the draft that was read as the flow's next version, in one transaction with the flow's row
        locked. Two requests at once (a double click) make one version each in turn or, when the second finds
        the first has already saved the same draft, one version between them. The version row and the flow's
        version number can never be left apart."""
        flow_id = row["flow_id"]

        async def write(conn: Any) -> None:
            if publish:
                await _one_name(conn, flow_id, row["name"])
            cur = await conn.execute("SELECT version FROM flows WHERE flow_id = %s FOR UPDATE", (flow_id,))
            now = await cur.fetchone()
            if now is None:
                raise HTTPException(404, "flow not found")
            cur = await conn.execute("SELECT coalesce(max(version), 0) AS v FROM flow_versions WHERE flow_id = %s", (flow_id,))
            top = (await cur.fetchone())["v"]
            if top > (row["version"] or 0):
                # Another request saved a version since this one read the flow. If it saved this same draft,
                # that version is the one asked for; otherwise this draft becomes the version after it.
                cur = await conn.execute("SELECT name, graph, description FROM flow_versions WHERE flow_id = %s AND version = %s",
                                         (flow_id, top))
                last = flows.stored(await cur.fetchone())
                if (last and last["name"] == row["name"] and (last["description"] or "") == (row["description"] or "")
                        and flows.meaning(last["graph"]) == flows.meaning(row["graph"])):
                    await conn.execute(
                        "UPDATE flows SET version = %s, published_version = CASE WHEN %s THEN %s ELSE published_version END, "
                        "updated_at = now() WHERE flow_id = %s", (top, publish, top, flow_id))
                    return
            v = top + 1
            await conn.execute("INSERT INTO flow_versions (flow_id, version, name, graph, description) VALUES (%s,%s,%s,%s,%s)",
                               (flow_id, v, row["name"], Jsonb(row["graph"]), row["description"]))
            await conn.execute(
                "UPDATE flows SET version = %s, published_version = CASE WHEN %s THEN %s ELSE published_version END, "
                "updated_at = now() WHERE flow_id = %s", (v, publish, v, flow_id))
        await db.tx(write)

    async def _same_as_latest(row: dict) -> bool:
        """True when the draft says the same as the latest saved version, under the same name."""
        if not row["version"]:
            return False
        latest = flows.stored(await db.fetchone(
            "SELECT name, graph, description FROM flow_versions WHERE flow_id = %s AND version = %s", (row["flow_id"], row["version"])))
        return (bool(latest) and latest["name"] == row["name"]
                and (latest["description"] is None or latest["description"] == (row["description"] or ""))
                and flows.meaning(latest["graph"]) == flows.meaning(row["graph"]))

    @app.post("/api/flows/{flow_id}/unpublish")
    async def unpublish(flow_id: str) -> Response:
        """Stops callers from starting new jobs on this flow. Jobs already started carry on."""
        await flow_row(flow_id)
        await db.execute("UPDATE flows SET published_version = NULL, updated_at = now() WHERE flow_id = %s", (flow_id,))
        return J(await flow_row(flow_id))

    @app.post("/api/validate")
    async def validate(request: Request) -> Response:
        body = _object(await request.json())
        # Shape first, so a body that is JSON but not a flow is refused with a reason and not a server error.
        # A graph drawn with the earlier gate block is checked as a switch.
        raw = body.get("graph") or {}
        try:
            graph = checked_graph(raw)
        except ValueError as e:
            # A flow that is too large is a problem to show in the list, as it always was, not a refused request.
            if isinstance(raw, dict) and all(isinstance(raw.get(k, []), list) for k in ("nodes", "edges", "inputs")) \
                    and flows.size_problem(raw) == str(e):
                return J({"problems": [flows.problem(str(e))], "cacheable": {}})
            raise
        # Which steps have a static prompt long enough to be cached, by the rule the planner uses.
        cacheable: dict[str, bool] = {}
        try:
            multi = flows.multi_source(graph)
            for n in graph.get("nodes") or []:
                if n.get("type") == "step":
                    step = flows.step_data(n)
                    if step["model"] in cfg.models:
                        cacheable[n["id"]] = prompts.is_cacheable(cfg, step["model"], prompts.system_text(step, multi))
        except Exception:
            cacheable = {}
        return J({"problems": flows.validate(graph, list(cfg.models), int(cfg.worker.get("max_value_chars", 20000))), "cacheable": cacheable})

    @app.post("/api/estimate")
    async def estimate(request: Request) -> Response:
        body = _object(await request.json())
        graph = checked_graph(body.get("graph") or {})       # size and shape first: everything below walks the graph
        flow_id = body.get("flow_id")
        if flow_id is not None and not isinstance(flow_id, str):
            raise ValueError("flow_id must be text.")
        if not isinstance(body.get("documents") or {}, dict):
            raise ValueError("documents must be an object: {source id: file id}.")
        if body.get("only_node") is not None and not isinstance(body.get("only_node"), str):
            raise ValueError("only_node must be the id of a step.")
        # "pages" is one page count for every source, or {source node id: pages}.
        pages = body.get("pages") or 150
        def page_count(v: Any) -> int:
            # A page selection is worked out page by page, so a count with no limit could use all the memory.
            try:
                n = int(v)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("A page count must be a whole number.")
            if not 0 <= n <= MAX_ESTIMATE_PAGES:
                raise ValueError(f"A page count must be between 0 and {MAX_ESTIMATE_PAGES:,}.")
            return n
        pages = {k: page_count(v) for k, v in pages.items()} if isinstance(pages, dict) else page_count(pages)
        # "documents": {source node id: document id}. Images and text files carry their own tokens per page.
        chosen = {k: v for k, v in (body.get("documents") or {}).items() if v and isinstance(v, str)}
        page_tokens: dict[str, float] = {}
        kinds: dict[str, str] = {}             # a file that is not a PDF has no pages selected from it
        if chosen:
            rows = {r["document_id"]: r for r in await db.fetch(
                "SELECT document_id, pages, page_tokens, kind FROM documents WHERE document_id = ANY(%s)", (list(chosen.values()),))}
            if not isinstance(pages, dict):
                pages = {}
            for node_id, doc_id in chosen.items():
                if doc_id in rows:
                    pages[node_id] = rows[doc_id]["pages"]
                    kinds[node_id] = rows[doc_id]["kind"] or "pdf"
                    if rows[doc_id]["page_tokens"]:
                        page_tokens[node_id] = float(rows[doc_id]["page_tokens"])
        # "selections": {source node id: pages} for the sources whose pages the run is about to supply. A source
        # not named counts the pages of its own entry.
        selections = {str(k): str(v) for k, v in (body.get("selections") or {}).items() if isinstance(v, (str, int))} \
            if isinstance(body.get("selections"), dict) else {}
        if body.get("only_node"):
            try:
                graph = flows.prune_to(graph, body["only_node"])
            except ValueError:
                pass
        profs = {r["profile_key"]: r for r in await db.fetch(
            "SELECT * FROM profiles WHERE profile_key LIKE %s", (f"{flow_id or 'adhoc'}:%",))}
        ratios = await planner.keep_ratios(db, flow_id)
        try:
            return J(flows.estimate(graph, pages, cfg, flow_id, profs, ratios, page_tokens, kinds, selections))
        except Exception as e:   # an estimate must never break editing
            return J({"calls": 0, "output_tokens": 0, "cost": 0, "per_node": {},
                      "pages": sum(int(v or 0) for v in pages.values()) if isinstance(pages, dict) else pages, "error": str(e)})

    # ------------------------------------------------------------ documents

    @app.get("/api/documents")
    async def list_documents(all: bool = False) -> Response:
        # Files that callers of the public endpoint sent are listed only when asked for (the Files screen).
        # jobs: how many runs used the file; active: how many of those are still queued or running.
        return J(await db.fetch(
            """SELECT d.document_id, d.name, d.pages, d.size_bytes, d.is_sample, d.created_at, d.kind, d.via_api,
                      coalesce(u.jobs, 0) AS jobs, coalesce(u.active, 0) AS active
               FROM documents d
               LEFT JOIN (SELECT e.value->>'document_id' AS document_id, count(DISTINCT j.job_id) AS jobs,
                                 count(DISTINCT j.job_id) FILTER (WHERE j.state IN ('queued','running')) AS active
                          FROM jobs j, jsonb_each(j.documents) e GROUP BY 1) u USING (document_id)
               WHERE %s OR NOT d.via_api
               ORDER BY d.is_sample DESC, d.created_at DESC""", (all,)))

    @app.post("/api/documents")
    async def upload(request: Request, name: str = "document.pdf") -> Response:
        """The body is the file itself: a PDF, an image or a text file. The kind is read from the content."""
        data = await read_body(request, name)        # stops reading at 200 MB
        if not data:
            raise ValueError("the upload was empty")
        return J(await store_document(db, name, data, cfg=cfg))

    @app.delete("/api/documents/{document_id}")
    async def delete_document(document_id: str) -> Response:
        """Removes an uploaded file. Past runs keep their results; their page views of this file stop working."""
        row = await db.fetchone("SELECT name, is_sample FROM documents WHERE document_id = %s", (document_id,))
        if not row:
            raise HTTPException(404, "file not found")
        if row["is_sample"]:
            raise ValueError("sample files cannot be removed")
        # The check and the removal are one transaction with the file's row locked. A run being submitted holds
        # the row too (planner.submit_job), so either its job is seen here or it finds the file gone.
        async def remove(conn: Any) -> int:
            await conn.execute("SELECT 1 FROM documents WHERE document_id = %s FOR UPDATE", (document_id,))
            cur = await conn.execute(
                """SELECT count(*) AS n FROM jobs j WHERE j.state IN ('queued','running')
                   AND EXISTS (SELECT 1 FROM jsonb_each(j.documents) e WHERE e.value->>'document_id' = %s)""", (document_id,))
            n = int((await cur.fetchone())["n"])
            if not n:
                await conn.execute("DELETE FROM documents WHERE document_id = %s AND NOT is_sample", (document_id,))
            return n
        busy = {"n": 0}

        async def go(conn: Any) -> None:
            busy["n"] = await remove(conn)
        await db.tx(go)
        if busy["n"]:
            raise ValueError(f"{row['name']} is in use by {busy['n']} run{'' if busy['n'] == 1 else 's'} that "
                             f"{'has' if busy['n'] == 1 else 'have'} not finished. Remove it when they are done.")
        docs.forget(document_id)
        return J({"ok": True})

    @app.get("/api/documents/{document_id}/pages/{page}")
    async def page_pdf(document_id: str, page: int) -> Response:
        """One page as a person sees it: a one-page PDF, the image, or that page of a text file."""
        if page < 1:
            raise HTTPException(404, "page not found")
        try:
            data, media_type = await docs.page_view(document_id, page)
        except (KeyError, IndexError):
            raise HTTPException(404, "page not found")
        # A page of a file may be a page of a medical record: a browser must not keep a copy on disk, where it
        # would outlast the file's removal and a sign-out.
        return Response(data, media_type=media_type, headers={"Cache-Control": "no-store",
                                                              "X-Content-Type-Options": "nosniff"})

    # ------------------------------------------------------------ jobs

    @app.post("/api/jobs")
    async def submit(request: Request) -> Response:
        body = _object(await request.json())
        # With a graph (the builder's test run): that graph runs, labelled with a version only when it is
        # exactly that saved version. Without one (Activity): the published version runs, or the latest saved
        # version when the flow is not published, or the draft when no version has been saved.
        flow = flows.stored(await db.fetchone("SELECT * FROM flows WHERE flow_id = %s", (body.get("flow_id"),))) if body.get("flow_id") else None
        graph = body.get("graph")
        flow_name = flow["name"] if flow else body.get("flow_name") or "Unsaved flow"
        flow_version = None
        if graph and flow and flow["version"]:
            latest = flows.stored(await db.fetchone("SELECT graph FROM flow_versions WHERE flow_id = %s AND version = %s",
                                                    (flow["flow_id"], flow["version"])))
            if latest and flows.meaning(latest["graph"]) == flows.meaning(graph):
                flow_version = flow["version"]
        elif not graph and flow:
            run = await planner.runnable(db, flow["flow_id"])
            graph, flow_name, flow_version = run["graph"], run["name"], run["version"]
        if not graph:
            raise ValueError("choose a flow")
        graph = checked_graph(graph)         # size and shape first: everything below walks the graph
        if body.get("only_node"):
            graph = flows.prune_to(graph, body["only_node"])
            flow_version = None              # part of a flow is not that version of it
        # One document per source: {"documents": {source id or name: document id}}, or "document_id" for all.
        documents = await planner.resolve_documents(db, graph, body.get("documents"), body.get("document_id"))
        # Value inputs: {"values": {input name: value}}. Checked here so a bad value creates no job at all.
        values = flows.resolve_values(graph, body.get("values"), int(cfg.worker.get("max_value_chars", 20000)))
        # Pages: {"pages": {source id or name: "1-5, 9"}} for the sources whose author lets a run choose. Checked
        # here, against the flow and against each file's length, so a refused selection creates no job at all.
        planner.select_documents(graph, documents, flows.resolve_pages(graph, body.get("pages")))
        try:
            n_int = int(body.get("count", 1))
            n_bulk = int(body.get("bulk_count", 0))
        except (TypeError, ValueError, OverflowError):
            raise ValueError("count and bulk_count must be whole numbers.")
        if body.get("priority") == "bulk":
            n_int, n_bulk = 0, max(1, n_int)
        total = n_int + n_bulk
        if n_int < 0 or n_bulk < 0 or total < 1 or total > planner.MAX_JOBS_PER_SUBMIT:
            raise ValueError(f"submit between 1 and {planner.MAX_JOBS_PER_SUBMIT} jobs at a time")
        if total >= int(cfg.server.get("saturating_jobs", 4)) and not body.get("confirm_saturation"):
            return J({"error": "confirmation_required",
                      "message": f"{total} jobs at once can saturate the endpoint and slow other applications in the "
                                 f"workspace. Confirm to start."}, 409)
        ids = []
        for i in range(total):
            pr = "interactive" if i < n_int else "bulk"
            label = (str(body["label"]) if body.get("label") else None) or ("Test run" if body.get("graph") else pr.title() if total == 1
                                          else f"{pr.title()} {i + 1 if pr == 'interactive' else i - n_int + 1}")
            ids.append(await planner.submit_job(
                db, cfg, graph=graph, flow_id=flow["flow_id"] if flow else None,
                flow_name=flow_name, flow_version=flow_version, documents=documents, priority=pr, label=label,
                values=values, values_resolved=True, pages=body.get("pages")))
        nudge()
        return J({"job_ids": ids})

    JOB_LIST_SQL = """
        SELECT j.job_id, j.flow_id, j.flow_name, j.flow_version, j.document_id, j.document_name, j.pages, j.documents, j.input_values, j.priority,
               j.state, j.label, j.error, j.submitted_at, j.started_at, j.finished_at,
               extract(epoch FROM coalesce(j.finished_at, clock_timestamp()) - j.submitted_at) AS wall_s,
               coalesce(s.tasks_total, 0) AS tasks_total, coalesce(s.tasks_done, 0) AS tasks_done,
               coalesce(c.calls, 0) AS calls, coalesce(c.rejections, 0) AS rejections,
               coalesce(c.output_tokens, 0) AS output_tokens, coalesce(c.in_flight, 0) AS in_flight
        FROM jobs j
        LEFT JOIN LATERAL (SELECT sum(tasks_total) AS tasks_total, sum(tasks_done) AS tasks_done
                           FROM job_steps WHERE job_id = j.job_id) s ON true
        LEFT JOIN LATERAL (SELECT count(*) AS calls, count(*) FILTER (WHERE outcome = '429') AS rejections,
                                  sum(output_tokens) AS output_tokens,
                                  (SELECT count(*) FROM tasks t WHERE t.job_id = j.job_id AND t.state = 'running') AS in_flight
                           FROM calls WHERE job_id = j.job_id) c ON true
    """

    @app.get("/api/jobs")
    async def list_jobs(limit: int = 60) -> Response:
        jobs = await db.fetch(JOB_LIST_SQL + " ORDER BY j.submitted_at DESC, j.job_id LIMIT %s", (max(0, min(limit, 300)),))
        costs = await _job_costs([j["job_id"] for j in jobs])
        for j in jobs:
            j["cost"] = costs.get(j["job_id"], 0.0)       # so far, for a job that is still running
        return J(jobs)

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, events: bool = True) -> Response:
        job = await db.fetchone(JOB_LIST_SQL + " WHERE j.job_id = %s", (job_id,))
        if job is None:
            raise HTTPException(404, "job not found")
        g = flows.stored(await db.fetchone("SELECT graph FROM jobs WHERE job_id = %s", (job_id,)))
        job["graph"] = g["graph"]
        job["steps"] = [switch_step(s) for s in await db.fetch(
            "SELECT node_id, node_type, title, instruction, model, state, items_in, items_kept, tasks_total, tasks_done, "
            "started_at, finished_at, skip_reason, gate_exit, gate_why, switch_result FROM job_steps WHERE job_id = %s",
            (job_id,))]
        job["cost"] = await _job_cost(job_id)
        if events:
            # A job from before the switch block wrote its events in the gate's words: they are given as a switch's.
            job["events"] = [flows.upgrade_event(e) for e in await db.fetch(
                "SELECT event_id, ts, kind, job_id, node_id, task_id, model, data FROM events WHERE job_id = %s "
                "ORDER BY event_id LIMIT 30000", (job_id,))]
        return J(job)

    def switch_step(row: dict) -> dict:
        """A row of job_steps as the Run and Results screens are given it. A switch carries "switch": what it
        decided (flows.switch_record: mode, the path taken and why, and every path with how many items went
        there and their pages), or null while it has not decided. A step of a job from before the switch block
        is given the same way: its type is "switch" and its exit "otherwise" is "else"."""
        row = dict(row)
        is_switch = row.get("node_type") in ("switch", "gate")
        rec = flows.switch_result(row) if is_switch else None
        for k in ("gate_exit", "gate_why", "switch_result"):
            row.pop(k, None)
        if is_switch:
            row["node_type"] = "switch"
            row["switch"] = rec
        return row

    async def _job_cost(job_id: str) -> float:
        return (await _job_costs([job_id])).get(job_id, 0.0)

    async def _job_costs(job_ids: list[str]) -> dict[str, float]:
        """What each job's calls cost at the configured prices. A job with no calls is absent."""
        if not job_ids:
            return {}
        rows = await db.fetch(
            # A call's stored cost is used as it is. Calls from before costs were stored are priced now.
            "SELECT job_id, model, coalesce(sum(cost), 0) AS stored, "
            "coalesce(sum(input_tokens) FILTER (WHERE cost IS NULL),0) AS i, "
            "coalesce(sum(output_tokens) FILTER (WHERE cost IS NULL),0) AS o, "
            "coalesce(sum(cache_read) FILTER (WHERE cost IS NULL),0) AS r, "
            "coalesce(sum(cache_write) FILTER (WHERE cost IS NULL),0) AS w FROM calls "
            "WHERE job_id = ANY(%s) GROUP BY job_id, model", (job_ids,))
        costs: dict[str, float] = {}
        for r in rows:
            costs[r["job_id"]] = costs.get(r["job_id"], 0.0) + float(r["stored"])
            if r["model"] in cfg.models:
                p = cfg.models[r["model"]].pricing
                costs[r["job_id"]] = costs.get(r["job_id"], 0.0) + (
                    r["i"] * p.input + r["o"] * p.output + r["r"] * p.cache_read + r["w"] * p.cache_write) / 1e6
        return costs

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel(job_id: str) -> Response:
        job = await db.fetchone("SELECT state FROM jobs WHERE job_id = %s", (job_id,))
        if job is None:
            raise HTTPException(404, "job not found")
        if job["state"] not in ("queued", "running"):
            return J({"ok": True, "cancelled": False, "state": job["state"]})     # it had ended already
        await planner.cancel_job(db, job_id)
        return J({"ok": True, "cancelled": True})

    @app.get("/api/jobs/{job_id}/outputs")
    async def outputs(job_id: str) -> Response:
        data = await job_outputs(job_id)
        if data is None:
            raise HTTPException(404, "job not found")
        return J(data)

    async def job_outputs(job_id: str) -> dict | None:
        job = flows.stored(await db.fetchone(
            "SELECT graph, document_id, document_name, pages, documents, input_values, state FROM jobs WHERE job_id = %s", (job_id,)))
        if job is None:
            return None
        nodes = flows.nodes_by_id(job["graph"])
        documents = planner.job_documents(job)
        multi = len(documents) > 1
        label = {nid: flows.node_title(nodes.get(nid)) for nid in documents}      # input names
        out = []
        steps = await db.fetch("SELECT node_id, title, state, items, skip_reason FROM job_steps WHERE job_id = %s AND node_type = 'output'", (job_id,))
        order = flows.drawn_order(job["graph"])
        steps.sort(key=lambda r: order(r["node_id"]))
        for st in steps:
            node = nodes.get(st["node_id"], {})
            inc = flows.incoming(job["graph"], st["node_id"])
            feeder = nodes.get(inc[0]["source"]) if inc else None
            fields = flows.step_data(feeder)["output"]["fields"] if feeder and feeder["type"] == "step" else []
            ids = [it["task_id"] for it in (st["items"] or []) if it.get("task_id")]
            tasks = await db.fetch(
                "SELECT task_id, pages, output_text, output_data, stop_reason, output_tokens, payload->>'src' AS src "
                "FROM tasks WHERE task_id = ANY(%s) ORDER BY seq", (ids,)) if ids else []
            for t in tasks:
                t["input"] = label.get(t["src"]) if multi else None
            entry: dict[str, Any] = {"node_id": st["node_id"], "title": st["title"], "state": st["state"],
                                     # An output whose step did not run is still listed, with the reason: a switch
                                     # took another path, or a Filter kept nothing. In a job that failed before a
                                     # switch could decide, "skip_reason" names the step that failed.
                                     "skipped": st["state"] == "skipped", "skip_reason": st.get("skip_reason"),
                                     "format": (node.get("data") or {}).get("format", "text"),
                                     "items": [{"pages": t["pages"], "text": t["output_text"], "data": t["output_data"],
                                                "input": t["input"],
                                                "truncated": t["stop_reason"] in TRUNCATED_STOPS} for t in tasks]}
            entry["table"] = _table(tasks, fields)
            out.append(entry)
        # "inputs": the documents of this job by input name, in the order the sources are drawn.
        inputs = [{"node_id": n["id"], "input": label[n["id"]], **documents[n["id"]]}
                  for n in flows.sources(job["graph"]) if n["id"] in documents]
        # "switches": each switch of the flow and what it decided (planner.switch_summary). "exit" and "path" are
        # None for one that sorts item by item, that took no path (state "skipped"), that was not reached, or
        # that could not decide because the job failed (state "failed": the reason then names the step that failed).
        order = {nid: i for i, nid in enumerate(flows.topo_order(job["graph"]))}
        switches = await db.fetch(planner.SWITCH_ROWS_SQL, (job_id,))
        switches.sort(key=lambda r: order.get(r["node_id"], 0))
        return {"document_id": job["document_id"], "document_name": job["document_name"], "state": job["state"],
                "multi": multi, "inputs": inputs, "outputs": out,
                "switches": [{"node_id": g["node_id"], "title": g["title"], "state": g["state"],
                              **planner.switch_summary(g)} for g in switches],
                "values": [{"name": k, "value": v, "text": flows.render_value(v)}
                           for k, v in (job["input_values"] or {}).items()]}

    @app.get("/api/jobs/{job_id}/tasks")
    async def job_tasks(job_id: str, node_id: str, limit: int = 200) -> Response:
        return J(await db.fetch(
            "SELECT task_id, kind, seq, state, pages, output_text, output_data, output_tokens, stop_reason, error, "
            # How long the call itself took: its last good send, without the waits before it (queue, pauses
            # after a rejection, earlier attempts). A call with no good send shows no time.
            "attempts, rejections, (SELECT extract(epoch FROM c.done_at - c.sent_at) FROM calls c WHERE c.task_id = tasks.task_id "
            "AND c.outcome = 'ok' ORDER BY c.call_id DESC LIMIT 1) AS duration_s FROM tasks "
            "WHERE job_id = %s AND node_id = %s AND kind = 'call' ORDER BY seq LIMIT %s", (job_id, node_id, max(0, min(limit, 1000)))))

    @app.get("/api/jobs/{job_id}/checks")
    async def job_checks(job_id: str) -> Response:
        """Checks on a run that need no model: are the page references sound, which pages nothing refers to,
        and how the run went. Worked out when asked for; nothing is stored. See checks.py."""
        from . import checks
        out = await checks.check_job(db, job_id)
        if out is None:
            raise HTTPException(404, "job not found")
        return J(out)

    @app.get("/api/jobs/{job_id}/cache")
    async def job_cache(job_id: str) -> Response:
        """How well the job used prompt caching, step by step, with each step's warm-up apart from its ordinary
        calls. Counted from the record of calls when asked for; nothing is stored. See cache_use.py."""
        from . import cache_use
        out = await cache_use.job_cache(db, cfg, job_id)
        if out is None:
            raise HTTPException(404, "job not found")
        return J(out)

    @app.get("/api/jobs/{job_id}/checks/others")
    async def job_checks_others(job_id: str) -> Response:
        """Finished runs of a file this run read: what it can be compared with."""
        from . import checks
        out = await checks.other_runs(db, job_id)
        if out is None:
            raise HTTPException(404, "job not found")
        return J(out)

    @app.get("/api/jobs/{job_id}/checks/compare")
    async def job_checks_compare(job_id: str, other: str) -> Response:
        """This run beside another run of the same file: the pages one refers to and the other does not, in the
        outputs and step by step. Worked out when asked for; nothing is stored. See checks.compare_jobs."""
        from . import checks
        try:
            out = await checks.compare_jobs(db, job_id, other)
        except ValueError as e:
            raise HTTPException(409, str(e))
        if out is None:
            raise HTTPException(404, "job not found")
        return J(out)

    @app.get("/api/jobs/{job_id}/tasks/{task_id}/request")
    async def task_request(job_id: str, task_id: int) -> Response:
        """What this call was sent, rebuilt from what the job keeps, with a check against the size recorded
        when it was sent. See sent.py."""
        from pypdf.errors import PyPdfError
        from . import sent
        try:
            out = await sent.request_of(cfg, db, docs, job_id, task_id)
        except DatabaseUnavailable:
            raise                        # an outage is an outage: not "can no longer be rebuilt"
        except (KeyError, IndexError, ValueError, RuntimeError, PyPdfError) as e:
            # A file removed since the run, or a job from before a change in how jobs are stored.
            return J({"error": f"This request can no longer be rebuilt: {e}"}, 409)
        if out is None:
            raise HTTPException(404, "call not found")
        return J(out)

    @app.get("/api/flows/{flow_id}/last-outputs")
    async def last_outputs(flow_id: str, node_id: str) -> Response:
        job = await db.fetchone(
            "SELECT j.job_id FROM jobs j JOIN job_steps s USING (job_id) WHERE j.flow_id = %s AND s.node_id = %s "
            "AND s.tasks_done > 0 ORDER BY j.submitted_at DESC LIMIT 1", (flow_id, node_id))
        if job is None:
            return J({"job_id": None, "tasks": []})
        rows = await db.fetch(
            "SELECT task_id, pages, output_text, output_data, output_tokens, stop_reason FROM tasks "
            "WHERE job_id = %s AND node_id = %s AND kind = 'call' AND state = 'done' ORDER BY seq LIMIT 60",
            (job["job_id"], node_id))
        total = await db.fetchone("SELECT count(*) AS n FROM tasks WHERE job_id = %s AND node_id = %s AND kind = 'call' "
                                  "AND state = 'done'", (job["job_id"], node_id))
        return J({"job_id": job["job_id"], "tasks": rows, "total": int(total["n"])})

    # ------------------------------------------------------------ live

    @app.get("/api/diag")
    async def diag(reset: bool = False) -> Response:
        """Where time goes in this process: for finding out why a deployment is slower than another.
        ?reset=true clears the worker's measurements, so the next run is measured alone."""
        import platform
        out: dict[str, Any] = {"python": platform.python_version(), "cpu_count": os.cpu_count()}
        for name, path in (("cpu_limit", "/sys/fs/cgroup/cpu.max"), ("memory_limit", "/sys/fs/cgroup/memory.max")):
            try:
                out[name] = Path(path).read_text().strip()
            except OSError:
                out[name] = None
        try:
            out["load_average"] = [round(x, 2) for x in os.getloadavg()]
        except OSError:
            out["load_average"] = None
        async def timed(c: Any, sql: str, n: int = 10) -> float:
            t0 = time.monotonic()
            for _ in range(n):
                await (await c.execute(sql)).fetchone()
            return round((time.monotonic() - t0) / n * 1000, 1)

        async with db.conn() as c:
            out["database_ms"] = {"read_round_trip": await timed(c, "SELECT 1", 20)}
            out["database_pool"] = {"size": db.pool_size, "open": len(db._open), "free": len(db._free)}
            cur = await c.execute("SELECT name, setting FROM pg_settings WHERE name IN ('synchronous_commit', "
                                  "'jit', 'max_connections', 'server_version', 'tcp_nodelay')")
            out["database_settings"] = {r["name"]: r["setting"] for r in await cur.fetchall()}
        # Does the time of a round trip depend on the size of the reply? A jump of about 40 or 200 ms at some
        # sizes, and none with prompt acknowledgement, means replies are stalling in the network layer.
        sizes = [100, 600, 1100, 1200, 1300, 1400, 1500, 1700, 2000, 2600, 3200, 4500, 7000, 12000]
        sweep: dict[str, dict] = {}
        for label, cls in (("plain", psycopg.AsyncConnection), ("prompt_ack", PromptAckConnection)):
            c2 = await cls.connect(**postgres_conninfo(cfg), autocommit=True, row_factory=dict_row, connect_timeout=15)
            try:
                sweep[label] = {str(n): await timed(c2, f"SELECT repeat('x', {n}) AS r", 6) for n in sizes}
            finally:
                await c2.close()
        out["round_trip_ms_by_reply_bytes"] = sweep
        out["prompt_ack"] = {"enabled": db.prompt_ack, "supported_here": QUICKACK is not None}
        # The app's own sign-in token: how long the SDK takes to hand it over, and how often the engine asks.
        out["sign_in_token"] = {"gateway_uses_it": str(cfg.gateway.get("token_source", "env")).lower() == "databricks_oauth",
                                **token_stats()}
        if out["sign_in_token"]["gateway_uses_it"] or str(cfg.postgres.get("password_source", "env")).lower() == "databricks_oauth":
            try:
                from . import config as _c
                if _c._workspace is not None:
                    times = []
                    for _ in range(3):
                        t0 = time.monotonic()
                        _c._workspace.config.oauth_token()
                        times.append(round((time.monotonic() - t0) * 1000, 1))
                    out["sign_in_token"]["sdk_lookup_ms_three_times"] = times
            except Exception as e:
                out["sign_in_token"]["sdk_lookup_error"] = f"{type(e).__name__}: {str(e)[:200]}"
        w = state["worker"]
        out["worker"] = w.summary() if w else None       # as measured so far; ?reset=true clears it after this
        if w and reset:
            w.reset_measures()
        return J(out)

    @app.get("/api/quota")
    async def quota() -> Response:
        snap = await quota_snapshot(db)
        snap["worker"] = state["worker"].summary() if state["worker"] else None
        return J(snap)

    @app.get("/api/stream")
    async def stream(request: Request, job_id: str | None = None, after: int = 0) -> StreamingResponse:
        sub = hub.subscribe(job_id)

        async def gen():
            def frame(kind: str, payload: Any) -> bytes:
                # An event carries its id, so a browser that reconnects by itself says where it had got to
                # (Last-Event-ID) and is not sent everything since the page was opened.
                mark = f"id: {payload['event_id']}\n" if kind == "event" and payload.get("event_id") is not None else ""
                return f"{mark}event: {kind}\ndata: {json.dumps(payload, default=_json)}\n\n".encode()
            try:
                yield b"retry: 1500\n\n"
                sent: set[int] = set()
                start = after
                resumed = request.headers.get("last-event-id", "").strip()
                if resumed.isdigit():
                    start = max(start, int(resumed))
                if job_id and start >= 0:
                    # From a little before the place asked for: an event with a lower id can have been committed
                    # after the reader last looked, and the reader skips what it already has. Read in pages until
                    # there is no more, so a job with a very long history is caught up on in full.
                    cursor = max(0, start - STREAM_LOOK_BACK)
                    while True:
                        page = await db.fetch(
                            "SELECT event_id, ts, kind, job_id, node_id, task_id, model, data FROM events "
                            "WHERE job_id = %s AND event_id > %s ORDER BY event_id LIMIT %s", (job_id, cursor, STREAM_PAGE))
                        for r in page:
                            sent.add(r["event_id"])
                            yield frame("event", flows.upgrade_event(r))
                        if len(page) < STREAM_PAGE:
                            break
                        cursor = page[-1]["event_id"]
                yield frame("quota", await hub.quota())
                last = time.monotonic()
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        kind, payload = await asyncio.wait_for(sub[0].get(), timeout=10)
                    except asyncio.TimeoutError:
                        yield b": keepalive\n\n"
                        continue
                    if kind == "event" and payload["event_id"] in sent:
                        continue
                    yield frame(kind, payload)
                    if sub not in hub.subs:       # dropped for being slow
                        break
                    last = time.monotonic()
                _ = last
            finally:
                hub.unsubscribe(sub)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------ public endpoint

    public_api.register(app, db, cfg, nudge, job_outputs, docs.page_view)

    # ------------------------------------------------------------ frontend

    @app.get("/{path:path}")
    async def spa(path: str) -> Response:
        if path.startswith("api/"):
            raise HTTPException(404)
        f = (STATIC / path).resolve()
        if path and f.is_file() and STATIC.resolve() in f.parents:
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in str(f) else {}
            return FileResponse(f, headers=headers)
        index = STATIC / "index.html"
        if index.exists():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return JSONResponse({"error": "the frontend has not been built. See README: Frontend."}, status_code=503)

    return app


def serve(cfg: Section) -> int:
    port = int(os.environ.get("DATABRICKS_APP_PORT") or os.environ.get("PORT") or cfg.server.get("port", 8000))
    # With no setting, only this machine can connect. A hosted app and a container are reached from outside
    # themselves, so they listen on every interface.
    hosted = bool(os.environ.get("DATABRICKS_APP_PORT"))
    boxed = hosted or os.path.exists("/.dockerenv")
    host = os.environ.get("DOC_ENGINE_HOST") or cfg.server.get("host") or ("0.0.0.0" if boxed else "127.0.0.1")
    print(f"Document Engine on http://{'localhost' if host in ('0.0.0.0', '::') else host}:{port}")
    if host in ("0.0.0.0", "::") and not hosted:
        print("  Listening on every network interface. There is no sign-in, so anyone who can reach this "
              "machine on port " + str(port) + " can read the files and results." +
              ("\n  In a container, publish the port to this computer only: docker run -p 127.0.0.1:"
               f"{port}:{port} ..." if boxed else "\n  Set server.host to 127.0.0.1 to accept this machine only."))
    # Open event streams (a browser on Activity or a Run screen) never end by themselves: without a limit,
    # Ctrl+C would wait for them for ever.
    application = create_app(cfg)
    if host in ("127.0.0.1", "localhost", "::1"):
        application.state.local_names = {"localhost", "127.0.0.1", "[::1]", "::1"}
    uvicorn.run(application, host=host, port=port, log_level="warning", timeout_graceful_shutdown=3)
    return 0
