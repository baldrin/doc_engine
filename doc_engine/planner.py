"""Jobs and planning: turns a flow and a document into tasks, one step at a time.

Tasks for a step are created when the step before it finishes, because a filter's result is not
known in advance. A step that does not run is settled here too, with the reason in words: it is behind a
path its switch did not take, or one no page was sorted to, its Filter kept none of the results, or what it
works through did not run.

Every function here takes an open connection and runs inside the caller's transaction, with the job row
locked, so two completions of one job cannot plan the same step twice.
"""
from __future__ import annotations

import logging
from typing import Any

import psycopg

from . import flows, page_selection, prompts
from .config import Section, model_cfg
from .page_selection import PagesError
from .db import Db, Jsonb, ensure_quota

log = logging.getLogger("doc_engine.planner")

PRIORITY_RANK = {"interactive": 0, "bulk": 1}


async def emit(conn: psycopg.AsyncConnection, kind: str, *, job_id: str | None = None, node_id: str | None = None,
               task_id: int | None = None, model: str | None = None, data: dict | None = None) -> None:
    await conn.execute("INSERT INTO events (kind, job_id, node_id, task_id, model, data) VALUES (%s,%s,%s,%s,%s,%s)",
                       (kind, job_id, node_id, task_id, model, Jsonb(data or {})))


def job_documents(job: dict) -> dict[str, dict]:
    """{source node id: {document_id, name, pages}} for a job (jobs from before several sources had one)."""
    docs = job.get("documents") or {}
    if docs:
        return docs
    one = {"document_id": job["document_id"], "name": job["document_name"], "pages": job["pages"]}
    return {n["id"]: one for n in flows.sources(job["graph"])}


async def resolve_documents(db: Db, graph: dict, by_source: dict[str, str] | None = None,
                            default_id: str | None = None) -> dict[str, dict]:
    """The document for every source of a flow. `by_source` is keyed by source node id or by the
    source's name; `default_id` fills any source not named (and is all a one-source flow needs)."""
    by_source = by_source or {}
    out: dict[str, dict] = {}
    for n in flows.sources(graph):
        title = flows.node_title(n)
        doc_id = by_source.get(n["id"]) or by_source.get(title) or default_id
        if not doc_id:
            raise ValueError(f"choose a file for {title}")
        doc = await db.fetchone("SELECT document_id, name, pages, kind, page_tokens FROM documents WHERE document_id = %s",
                                (doc_id,))
        if doc is None:
            raise ValueError(f"the file chosen for {title} was not found")
        out[n["id"]] = doc
    if not out:
        raise ValueError("this flow has no source")
    return out


DOC_KEYS = ("document_id", "name", "pages", "kind", "page_tokens")
KIND_WORDS = {"image": "an image", "text": "a text file"}


def select_documents(graph: dict, documents: dict[str, dict], specs: dict[str, str] | None) -> dict[str, dict]:
    """The files of a run as the job keeps them, with each source's page selection worked out against its file.

    `specs` is {source node id: selection as text} (see flows.resolve_pages). A source with nothing set is kept
    exactly as before. One with a selection gains:
      "selection"    the pages that are sent, as ranges in the file's order ("1-5, 9")
      "selected"     how many pages that is
      "pages_asked"  the selection as it was written
      "notes"        what the run must say: a range trimmed to the file's length, or a setting not applied
    "pages" stays the number of pages in the file. A file that is not a PDF is sent whole and gains only the
    note that says so. PagesError when a selection names a single page the file does not have, or no page."""
    out: dict[str, dict] = {}
    for n in flows.sources(graph):
        d = {k: documents[n["id"]].get(k) for k in DOC_KEYS}
        spec = str((specs or {}).get(n["id"]) or "").strip()
        if spec:
            kind = d.get("kind") or "pdf"
            if kind != "pdf":
                d["pages_asked"] = spec
                d["notes"] = [f"{d['name']} is {KIND_WORDS.get(kind, 'not a PDF')}, so the pages set for it ({spec}) were "
                              f"not applied and all of it was sent. Pages are selected from PDF files only."]
            else:
                try:
                    sel = page_selection.select(spec, int(d["pages"]), d["name"])
                except PagesError as e:
                    raise PagesError(f'Pages for "{flows.node_title(n)}": {e}') from None
                d.update(selection=page_selection.page_ranges(sel["pages"]), selected=len(sel["pages"]),
                         pages_asked=spec, notes=sel["notes"])
        out[n["id"]] = d
    return out


def sent_pages(doc: dict) -> list[int]:
    """The page numbers of a job's file that leave its source: the selected pages, or every page."""
    if doc.get("selection"):
        return page_selection.select(doc["selection"], int(doc["pages"]))["pages"]
    return list(range(1, int(doc["pages"]) + 1))


def pages_apart(pages: list[int], sent: list[int] | None) -> bool:
    """True when the pages of one call are not neighbours among the pages their source sent (`sent`, in order):
    a page the source sent lies between two of them and is not in the call. A switch that sorts pages, or a
    Filter, leaves such pages, at the step behind it and at every step after that one. Without `sent` (a call
    whose pages are not all from one source) the page numbers themselves are compared."""
    if len(pages) < 2:
        return False
    at = {p: i for i, p in enumerate(sent or [])}
    if any(p not in at for p in pages):
        return not page_selection.consecutive(sorted(pages))
    return not page_selection.consecutive(sorted(at[p] for p in pages))


def sent_count(doc: dict) -> int:
    return int(doc["selected"]) if doc.get("selection") else int(doc["pages"])


def source_items(doc: dict, source_id: str) -> list[dict]:
    """What a source hands on: one item per page that is sent, each with its own page number in the file."""
    return [{"pages": [p], "task_id": None, "src": source_id} for p in sent_pages(doc)]


class CallTooLarge(ValueError):
    """A planned call would send more than its model accepts: more input than it takes in a minute, so it could
    never be admitted, or more PDF pages or tokens than one request may hold, so it would be refused."""


async def runnable(db: Db, flow_id: str) -> dict | None:
    """What runs when a flow is started without a graph of its own: the published version, or the latest
    saved version when none is published, or the draft when no version has been saved.
    Returns {flow_id, name, version (None for the draft), published, graph}."""
    flow = flows.stored(await db.fetchone(
        "SELECT flow_id, name, graph, version, published_version FROM flows WHERE flow_id = %s", (flow_id,)))
    if flow is None:
        return None
    v = flow["published_version"] or flow["version"]
    row = flows.stored(await db.fetchone("SELECT name, graph FROM flow_versions WHERE flow_id = %s AND version = %s",
                                         (flow_id, v))) if v else None
    if row is None:
        return {"flow_id": flow_id, "name": flow["name"], "version": None, "published": False, "graph": flow["graph"]}
    return {"flow_id": flow_id, "name": row["name"], "version": v, "published": bool(flow["published_version"]),
            "graph": row["graph"]}


async def submit_job(db: Db, cfg: Section, *, graph: dict, flow_id: str | None, flow_name: str,
                     flow_version: int | None, documents: dict[str, dict], priority: str = "interactive",
                     label: str = "", values: dict | None = None, values_resolved: bool = False,
                     pages: Any = None) -> str:
    """`documents` maps every source node id of the flow to {document_id, name, pages}.
    `values` holds the flow's value inputs by name; an input left out takes its default.
    `pages` is the page selection the run supplies, for the sources whose author lets a run choose:
    {source node id or input name: "1-5, 9"}, or the selection alone for a flow with one source."""
    # A flow drawn with the earlier gate block runs as a flow with a switch. The job keeps the converted graph.
    graph = flows.upgrade(graph)
    problems = [p for p in flows.validate(graph, list(cfg.models), int(cfg.worker.get("max_value_chars", 20000))) if p["level"] == "error"]
    if problems:
        raise ValueError("this flow cannot run yet: " + "; ".join(p["message"] for p in problems))
    # Filled in once, here. The job's copy of the graph holds the values, so nothing later sees a placeholder.
    # A caller that has already checked the values says so: checking twice would read a JSON value that is
    # itself a piece of text as JSON a second time.
    if not values_resolved:
        values = flows.resolve_values(graph, values, int(cfg.worker.get("max_value_chars", 20000)))
    graph = flows.apply_values(graph, values)
    if priority not in PRIORITY_RANK:
        raise ValueError("priority must be interactive or bulk")
    nodes = flows.nodes_by_id(graph)
    srcs = flows.sources(graph)
    for n in srcs:
        if n["id"] not in documents:
            raise ValueError(f"choose a file for {flows.node_title(n)}")
    # Which pages leave each source: the flow's own entry, or the run's where the flow lets a run choose. Only
    # these pages are planned, sent and counted. A source with nothing set sends every page, as it always did.
    documents = select_documents(graph, documents, flows.resolve_pages(graph, pages))
    # A source used as a reference is attached whole to every call of the step that uses it.
    limit = int(cfg.worker.get("max_reference_pages", 100))
    for e in graph.get("edges", []):
        if flows.is_reference(e) and nodes[e["source"]]["type"] == "source" and sent_count(documents[e["source"]]) > limit:
            d = documents[e["source"]]
            if d.get("selection"):
                raise ValueError(
                    f"{sent_count(d)} pages of {d['name']} are selected, and they are attached to every call of "
                    f"{flows.node_title(nodes[e['target']])}; the limit is {limit} pages. "
                    f"Select fewer pages, or summarize them in a step first and use that step as the reference.")
            raise ValueError(
                f"{d['name']} has {d['pages']} pages and is attached whole to every call of "
                f"{flows.node_title(nodes[e['target']])}; the limit is {limit} pages. "
                f"Summarize it in a step first and use that step as the reference.")
    job_id = flows.new_id("job")
    first = documents[srcs[0]["id"]]
    names = ", ".join(d["name"] for d in documents.values())
    total_pages = sum(sent_count(d) for d in documents.values())      # the pages that are sent
    notes = [note for d in documents.values() for note in d.get("notes") or []]

    runs = 0

    async def go(conn: psycopg.AsyncConnection) -> None:
        nonlocal runs
        runs += 1
        # The files are held until the job is in: a file being removed at this moment is either still there for
        # the whole of this transaction, or already gone and the run is refused.
        ids = sorted({d["document_id"] for d in documents.values()})
        cur = await conn.execute("SELECT document_id FROM documents WHERE document_id = ANY(%s) FOR KEY SHARE", (ids,))
        if len(await cur.fetchall()) < len(ids):
            raise ValueError("a file chosen for this run was removed")
        cur = await conn.execute(
            """INSERT INTO jobs (job_id, flow_id, flow_name, flow_version, graph, document_id, document_name, pages,
                                 documents, input_values, priority, priority_rank, label)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (job_id) DO NOTHING RETURNING *""",
            (job_id, flow_id, flow_name, flow_version, Jsonb(graph), first["document_id"], names, total_pages,
             Jsonb(documents), Jsonb(values), priority, PRIORITY_RANK[priority], label))
        job = await cur.fetchone()
        if job is None:
            # The job is already stored. This transaction is run again when the connection is lost (Db.run), and
            # that can happen after the database committed it and before this process heard so: the job is in,
            # whole, and this run has nothing to add. On the first run it would be another job's id, which is
            # refused as it always was.
            if runs == 1:
                raise RuntimeError(f"job id {job_id} is already in use")
            return
        for n in nodes.values():
            d = n.get("data") or {}
            ins = model = None
            if n["type"] == "step":
                e = flows.material_edge(graph, n["id"])
                ins = flows.edge_data(e, flows.feeder(graph, e, nodes)["type"])["instruction"]
                model = flows.step_data(n)["model"]
            is_src = n["type"] == "source"
            await conn.execute(
                "INSERT INTO job_steps (job_id, node_id, node_type, title, instruction, model, state, items_in, planned) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (job_id, n["id"], n["type"], flows.node_title(n), ins, model,
                 "done" if is_src else "waiting", sent_count(documents[n["id"]]) if is_src else None, is_src))
        await emit(conn, "job_submitted", job_id=job_id,
                   data={"flow": flow_name, "document": names, "pages": total_pages,
                         "priority": priority, "label": label,
                         "documents": {k: {"name": v["name"], "pages": v["pages"],
                                           **({"selection": v["selection"]} if v.get("selection") else {})}
                                       for k, v in documents.items()},
                         **({"notes": notes} if notes else {})})
        for n in srcs:                       # every source is ready before anything is planned
            items = source_items(documents[n["id"]], n["id"])
            await conn.execute(
                "UPDATE job_steps SET items = %s, finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s",
                (Jsonb(items), job_id, n["id"]))
            await emit(conn, "step_done", job_id=job_id, node_id=n["id"], data={"items": len(items), "source": True})
        for n in srcs:
            await plan_from(conn, cfg, job, n["id"])
        await conn.execute("SELECT pg_notify('de_wake', 'submit')")

    await db.tx(go)
    return job_id


async def plan_from(conn: psycopg.AsyncConnection, cfg: Section, job: dict, node_id: str) -> None:
    """A node has finished. Plan every node after it that now has all it needs."""
    graph = job["graph"]
    nodes = flows.nodes_by_id(graph)
    seen: set[str] = set()
    # What comes after it by a connection: what works through it, what references it, and a switch that tests it.
    for target in [e["target"] for e in flows.outgoing(graph, node_id)]:
        if target in nodes and target not in seen:
            seen.add(target)
            await try_plan(conn, cfg, job, nodes[target])


async def try_plan(conn: psycopg.AsyncConnection, cfg: Section, job: dict, target: dict) -> None:
    """Plans `target` once: when the node it works through and every node it references are done.
    A switch is decided here, and a step behind a path that was not taken, or that no item was sorted to, is
    marked as not run."""
    graph = job["graph"]
    job_id = job["job_id"]
    edge = flows.material_edge(graph, target["id"])
    if edge is None:
        return
    needed = [edge["source"]] + [r["source"] for r in flows.reference_edges(graph, target["id"])]
    cur = await conn.execute(
        "SELECT node_id, state, planned, items, title, skip_reason, gate_exit, gate_why, switch_result FROM job_steps "
        "WHERE job_id = %s AND node_id = ANY(%s)", (job_id, needed + [target["id"]]))
    rows = {r["node_id"]: r for r in await cur.fetchall()}
    mine = rows.get(target["id"])
    # A step that did not run is finished too: what comes after it is settled, not left waiting.
    if mine is None or mine["planned"] or any(rows.get(n, {}).get("state") not in ("done", "skipped") for n in needed):
        return
    await conn.execute("UPDATE job_steps SET planned = true WHERE job_id = %s AND node_id = %s", (job_id, target["id"]))
    nodes = flows.nodes_by_id(graph)
    src_row = rows[edge["source"]]
    before = nodes[edge["source"]]
    after_switch = flows.is_switch(before)
    exit_ = flows.edge_exit(edge, before) if after_switch else None
    why = skip_reason(src_row, after_switch, exit_, flows.exit_name(before, exit_) if after_switch else "")
    if why is not None:
        await conn.execute(
            "UPDATE job_steps SET state = 'skipped', skip_reason = %s, items = '[]'::jsonb, started_at = clock_timestamp(), "
            "finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s", (why, job_id, target["id"]))
        await emit(conn, "step_skipped", job_id=job_id, node_id=target["id"],
                   data={"reason": why, "output": target["type"] == "output", "switch": target["type"] == "switch"})
        await plan_from(conn, cfg, job, target["id"])
        return
    if target["type"] == "switch":
        await decide_switch(conn, cfg, job, target, src_row, list(src_row["items"] or []))
        return
    refs = {n: list(rows[n]["items"] or []) for n in needed[1:]}
    if after_switch:
        # A line that leaves a switch is an ordinary line from the step before the switch. It carries that step's
        # items, unchanged: all of them when the whole document took its path, or the ones sorted to its path.
        # Sorted items need not be neighbours in the file, and a call that holds several of them says so
        # (plan_target, "gaps").
        await plan_target(conn, cfg, job, flows.feeder(graph, edge, nodes), edge, target,
                          flows.exit_items(src_row, exit_), refs)
        return
    await plan_target(conn, cfg, job, before, edge, target, list(src_row["items"] or []), refs)


def skip_reason(before: dict, is_switch: bool, exit_: str | None, exit_name: str = "") -> str | None:
    """Why a block does not run, given the row of the block it works through, or None when it runs.

    It does not run when what it works through did not run; when it is behind a path its switch did not take;
    when its switch sorts item by item and nothing went to its path; or when its switch took no path at all. A
    reference that did not run does not stop a step: the step is handed an empty reference and says so.
    `exit_` is the exit the connection leaves a switch by, and `exit_name` the name of that path."""

    def because(row: dict) -> str:
        """Why a step before this one did not run, traced to the switch, or the Filter, that started it."""
        r = row.get("skip_reason") or ""
        kept = flows.nothing_kept_cause(r, row.get("title") or "")
        if kept is not None:
            return kept
        if r.startswith(NO_PAGES):
            return "n" + r[1:]
        return r.split(", because ", 1)[1] if ", because " in r else r

    if before["state"] == "skipped" and is_switch:
        return f"{before['title']} took no path, because {before.get('skip_reason') or 'its rules could not be tested'}"
    if before["state"] == "skipped":
        return f"{before['title']} did not run" + (f", because {because(before)}" if because(before) else "")
    if is_switch:
        rec = flows.switch_result(before) or {}
        if rec.get("mode") == "item":
            went = next((p.get("items") for p in rec.get("paths") or [] if p.get("id") == exit_), 0)
            if exit_ is None or not went:
                return f"{NO_PAGES}{exit_name or 'this path'} at {before['title']}"
        elif exit_ is None or exit_ != (rec.get("taken") or {}).get("id"):
            took = (rec.get("taken") or {}).get("name") or "another path"
            return f"{before['title']} took the path {took} ({rec.get('why') or 'its rules decided'})"
    return None


# The switches of a job, as its status and its results list them. 'gate' is what a job from before the switch
# block called the block.
SWITCH_ROWS_SQL = ("SELECT node_id, title, state, skip_reason, gate_exit, gate_why, switch_result FROM job_steps "
                   "WHERE job_id = %s AND node_type IN ('switch', 'gate')")


def switch_summary(row: dict) -> dict:
    """What a switch decided, from its row in job_steps, as the results and the public API give it:

      {"mode": "document" | "item" | None,   None until it has decided
       "exit": id of the path taken | None,  "else" for Everything else; None when it sorts item by item
       "path": name of the path taken | None,
       "reason": why that path, or why the switch did not run,
       "paths": [{"id", "name", "items", "pages"}]}   every path and what went down it; [] until it has decided"""
    rec = flows.switch_result(row)
    taken = (rec or {}).get("taken") or {}
    return {"mode": (rec or {}).get("mode"), "exit": taken.get("id"), "path": taken.get("name"),
            "reason": (rec or {}).get("why") or row.get("skip_reason"),
            "paths": [{k: p.get(k) for k in ("id", "name", "items", "pages")} for p in (rec or {}).get("paths") or []]}


# How the reason starts for a step behind a path that no page was sorted to: "No pages went to Appeals at Sort".
NO_PAGES = "No pages went to "


async def decide_switch(conn: psycopg.AsyncConnection, cfg: Section, job: dict, switch: dict, tested: dict,
                        items: list[dict]) -> None:
    """The step before a switch has finished: test the paths' rules on its results. No call is made.

    Deciding for the whole document, one path is taken and all the items go down it. Sorting item by item, each
    item is given the first path whose rule its own result meets, or "Everything else": the switch's items then
    carry their "exit", and a line that leaves by a path is handed the items with that exit (flows.exit_items).

    With no result to test, no path is taken: the switch is marked as not run, and so is every step behind
    every path. It is not sent down Everything else, which would say the rules were tested and not met."""
    job_id, nid = job["job_id"], switch["id"]
    data = switch.get("data") or {}
    ids = [it["task_id"] for it in items if it.get("task_id")]
    by_task: dict[int, Any] = {}
    if ids:
        cur = await conn.execute("SELECT task_id, output_data FROM tasks WHERE task_id = ANY(%s)", (ids,))
        by_task = {r["task_id"]: r["output_data"] for r in await cur.fetchall()}
    tested_items = [it for it in items if it.get("task_id") in by_task]      # every item, in the step's own order
    results = [by_task[it["task_id"]] for it in tested_items]
    out = flows.switch_outcome(data, results, tested["title"])
    if out["exit"] is None:
        await conn.execute(
            "UPDATE job_steps SET state = 'skipped', skip_reason = %s, items_in = 0, items = '[]'::jsonb, "
            "started_at = clock_timestamp(), finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s",
            (out["why"], job_id, nid))
        await emit(conn, "step_skipped", job_id=job_id, node_id=nid, data={"reason": out["why"], "output": False, "switch": True})
        await plan_from(conn, cfg, job, nid)
        return
    if flows.switch_data(switch)["mode"] == "item":
        where = flows.switch_sort(data, results)
        record = flows.switch_record(data, tested_items, exits=where)
        kept = [{**it, "exit": x} for it, x in zip(tested_items, where)]
        taken = why = None
    else:
        record = flows.switch_record(data, items, outcome=out)
        kept, taken, why = items, out["exit"], out["why"]
    # gate_exit and gate_why are the columns the earlier gate block wrote: the path taken and why, when one
    # path is taken for the whole document. switch_result holds the full record for both modes.
    await conn.execute(
        "UPDATE job_steps SET state = 'done', gate_exit = %s, gate_why = %s, switch_result = %s, items_in = %s, items = %s, "
        "started_at = clock_timestamp(), finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s",
        (taken, why, Jsonb(record), len(items), Jsonb(kept), job_id, nid))
    await emit(conn, "switch_decided", job_id=job_id, node_id=nid, data=record)
    await plan_from(conn, cfg, job, nid)


# What a later step is sent of an earlier call is its text (or its data, when it has no text): see
# prompts.items_text. The length is taken in the database so the texts themselves are not fetched.
_FORWARDED_SQL = (
    "SELECT task_id, output_tokens AS billed, "
    "CASE WHEN output_text ~ '[^[:space:]]' THEN char_length(output_text) "
    "ELSE coalesce(char_length(output_data::text), 0) END AS chars "
    "FROM tasks WHERE task_id = ANY(%s)")


def forwarded_tokens(chars: int | None, billed: int | None) -> float:
    """Input tokens an earlier call's output costs the step that reads it.

    The billed output of a call includes its thinking, which is never passed on, so sizing by it can refuse
    (CallTooLarge) or hold back a call whose real input fits. The text is sized instead. The billed figure
    stays as a ceiling: the text was part of it, so the text cannot be more."""
    est = int(chars or 0) / 3.6      # as flows.text_tokens counts
    if billed and billed > 0:
        est = min(est, float(billed))
    return est


async def plan_target(conn: psycopg.AsyncConnection, cfg: Section, job: dict, src: dict, edge: dict, target: dict,
                      items: list[dict], ref_items: dict[str, list[dict]]) -> None:
    """A call that carries pages which are not neighbours among the pages its source sent is marked ("gaps" in
    its payload), and is then told which pages of the file lie between them and are not in the request. It is
    decided for each call from its own pages, so it holds wherever the pages were thinned out: at the step behind
    a switch that sorts or behind a Filter, and at every step after that one."""
    job_id = job["job_id"]
    nid = target["id"]
    if target["type"] == "output":
        await conn.execute(
            "UPDATE job_steps SET state = 'done', items_in = %s, items = %s, started_at = clock_timestamp(), "
            "finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s",
            (len(items), Jsonb(items), job_id, nid))
        await emit(conn, "step_done", job_id=job_id, node_id=nid, data={"items": len(items), "output": True})
        return
    if target["type"] != "step":
        return

    graph = job["graph"]
    nodes = flows.nodes_by_id(graph)
    documents = job_documents(job)
    multi = flows.multi_source(graph)
    step = flows.step_data(target)
    ed = flows.edge_data(edge, src["type"])
    ins = ed["instruction"]
    kept = None
    n_in = len(items)
    if ins == "filter":
        ids = [it["task_id"] for it in items if it.get("task_id")]
        data_by_task: dict[int, Any] = {}
        if ids:
            cur = await conn.execute("SELECT task_id, output_data FROM tasks WHERE task_id = ANY(%s)", (ids,))
            data_by_task = {r["task_id"]: r["output_data"] for r in await cur.fetchall()}
        items = [it for it in items if flows.rule_matches(ed.get("rule") or {}, data_by_task.get(it.get("task_id")))]
        kept = len(items)
        # What was kept is read one item per call, in windows of the kept items, or all in one call. Kept items
        # are not always neighbours, so a call that holds several is told (see "gaps" below).
        if ed["read"] == "all":
            groups = [list(range(len(items)))] if items else []
        elif ed["read"] == "windows":
            groups = flows.windows(len(items), ed["window"], ed["overlap"])
        else:
            groups = [[i] for i in range(len(items))]
    elif ins == "reduce":
        groups = [list(range(len(items)))] if items else []
    else:
        groups = flows.windows(len(items), ed["window"], ed["overlap"])

    if not groups and ins == "filter":
        # The Filter kept none of the results. The step is not done with nothing: it did not run, and it says
        # why, as a step behind a path its switch did not take does. Everything that works only through it is then
        # marked the same way (try_plan), and an output behind it is returned as not written with the reason.
        # No call is made and the job still finishes as done.
        why = flows.nothing_kept(ed.get("rule"), n_in, flows.node_title(target))
        await conn.execute(
            "UPDATE job_steps SET state = 'skipped', skip_reason = %s, items_in = coalesce(%s, items_in), items_kept = 0, "
            "instruction = %s, items = '[]'::jsonb, started_at = clock_timestamp(), finished_at = clock_timestamp() "
            "WHERE job_id = %s AND node_id = %s", (why, n_in, ins, job_id, nid))
        await emit(conn, "step_planned", job_id=job_id, node_id=nid, data={"tasks": 0, "kept": 0, "instruction": ins})
        await emit(conn, "filter_applied", job_id=job_id, node_id=nid,
                   data={"kept": 0, "of": n_in, "rule": flows.describe_rule(ed.get("rule"))})
        await emit(conn, "step_skipped", job_id=job_id, node_id=nid,
                   data={"reason": why, "output": False, "switch": False, "filter": True})
        await plan_from(conn, cfg, job, nid)
        return
    if not groups:
        await conn.execute(
            "UPDATE job_steps SET state = 'done', items_in = coalesce(%s, items_in), items_kept = %s, items = '[]'::jsonb, "
            "started_at = clock_timestamp(), finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s",
            (n_in, kept, job_id, nid))
        await emit(conn, "step_planned", job_id=job_id, node_id=nid,
                   data={"tasks": 0, "kept": kept, "instruction": ins})
        await emit(conn, "step_done", job_id=job_id, node_id=nid, data={"items": 0})
        await plan_from(conn, cfg, job, nid)
        return

    model = step["model"]
    mcfg = model_cfg(cfg, model)
    await ensure_quota(conn, cfg, model)
    system = prompts.system_text(step, multi)
    static_tokens = flows.text_tokens(system)
    cacheable = prompts.is_cacheable(cfg, model, system)
    surely_cached = cacheable and static_tokens >= float(mcfg.get("cache_min_tokens", 1024))
    per_page = float(mcfg.get("input_tokens_per_page", 1728))
    pkey = flows.profile_key(job.get("flow_id"), nid, model, step["thinking"])
    n = len(groups)

    # Warm-up: one small call writes the static prompt to the cache; the step's calls wait for it.
    gate_id = None
    w = cfg.worker
    h = prompts.prefix_hash(model, system) if cacheable else None
    shared_gate = False
    found_warm = False                       # the entry was warm already, so no warm-up was needed
    if (w.get("cache_warmup", True) and cacheable and n >= int(w.get("warmup_min_tasks", 3))):
        # One transaction at a time per model and static prompt (see warm_lock), so jobs submitted together agree
        # on one warm-up, and a warm-up cannot finish between being chosen here and the calls below being stored.
        await warm_lock(conn, model, h)
        cur = await conn.execute(
            "SELECT 1 FROM cache_warm WHERE model = %s AND prefix_hash = %s "
            "AND warmed_at > clock_timestamp() - make_interval(secs => %s)", (model, h, float(w.get("warmup_ttl_s", 240))))
        warm = found_warm = await cur.fetchone() is not None
        if not warm:
            # Another job's warm-up for the same prompt may be on its way. Wait for that one; do not send a second.
            # Only one that is already sent, or that sits ahead of this job in the queue: this job must not wait
            # behind work it would otherwise go ahead of.
            cur = await conn.execute(
                "SELECT task_id FROM tasks WHERE kind = 'warmup' AND state IN ('ready', 'running') AND model = %s "
                "AND payload->>'prefix_hash' = %s "
                "AND (state = 'running' OR (priority_rank, job_submitted_at) <= (%s, %s)) "
                "ORDER BY (state = 'running') DESC, priority_rank, job_submitted_at, task_id LIMIT 1",
                (model, h, job["priority_rank"], job["submitted_at"]))
            other = await cur.fetchone()
            if other is not None:
                gate_id, shared_gate = other["task_id"], True
                # A warm-up that is already sent is shared whatever its place in the queue. If it comes back
                # (a rejection, a gateway error, a lost worker) it must not queue behind work this job goes
                # ahead of, so it takes this job's place when that is the earlier one.
                await conn.execute(
                    "UPDATE tasks SET priority_rank = %s, job_submitted_at = %s WHERE task_id = %s "
                    "AND (priority_rank, job_submitted_at) > (%s, %s)",
                    (job["priority_rank"], job["submitted_at"], gate_id, job["priority_rank"], job["submitted_at"]))
        if not warm and gate_id is None:
            seq = await _take_seq(conn, job_id, 1)
            cur = await conn.execute(
                """INSERT INTO tasks (job_id, node_id, kind, seq, state, model, priority_rank, job_submitted_at,
                                      max_tokens, expected_output, input_estimate, payload)
                   VALUES (%s,%s,'warmup',%s,'ready',%s,%s,%s,%s,1,%s,%s) RETURNING task_id""",
                (job_id, nid, seq, model, job["priority_rank"], job["submitted_at"],
                 max(1, int(w.get("warmup_max_tokens", 1))), static_tokens, Jsonb({"prefix_hash": h})))
            gate_id = (await cur.fetchone())["task_id"]

    upstream_tokens: dict[int, int] = {}
    if ed["consume"] in ("outputs", "both"):
        ids = [it["task_id"] for it in items if it.get("task_id")]
        if ids:
            cur = await conn.execute(_FORWARDED_SQL, (ids,))
            upstream_tokens = {r["task_id"]: forwarded_tokens(r["chars"], r["billed"]) for r in await cur.fetchall()}

    # References: sent whole with every call of this step.
    refs: list[dict] = []
    ref_tokens = 0.0
    ref_pdf_pages = 0                            # PDF pages attached to every call as a reference
    for r in flows.reference_edges(graph, nid):
        rn = nodes[r["source"]]
        if rn["type"] == "source":
            d = documents[rn["id"]]
            refs.append({"kind": "source", "node_id": rn["id"], "label": flows.node_title(rn),
                         "document_id": d["document_id"], "name": d["name"], "pages": d["pages"],
                         # A source that selects pages is attached as those pages only, under their own numbers.
                         **({"page_list": sent_pages(d)} if d.get("selection") else {})})
            ref_tokens += sent_count(d) * float(d.get("page_tokens") or per_page)
            ref_pdf_pages += sent_count(d) if (d.get("kind") or "pdf") == "pdf" else 0
        else:
            ids = [it["task_id"] for it in ref_items.get(rn["id"], []) if it.get("task_id")]
            refs.append({"kind": "step", "node_id": rn["id"], "label": flows.node_title(rn), "task_ids": ids})
            if ids:
                cur = await conn.execute(_FORWARDED_SQL, (ids,))
                ref_tokens += sum(forwarded_tokens(r["chars"], r["billed"]) for r in await cur.fetchall())

    seq0 = await _take_seq(conn, job_id, n)
    stream = n <= 2
    rows = []
    most_pdf_pages = 0                           # the most PDF pages of its own material that one call carries
    carries_pages = ed["consume"] in ("pages", "both")
    sent_by_src: dict[str, list[int]] = {}       # the pages each source sent: every page, or the ones it selects
    for i, g in enumerate(groups):
        members = [items[j] for j in g]
        pages = sorted({p for it in members for p in it.get("pages", [])})
        sources = [it["task_id"] for it in members if it.get("task_id")]
        srcs = {it.get("src") for it in members if it.get("src")}
        src_id = next(iter(srcs)) if len(srcs) == 1 else None
        if src_id in documents and src_id not in sent_by_src:
            sent_by_src[src_id] = sent_pages(documents[src_id])
        gaps = carries_pages and pages_apart(pages, sent_by_src.get(src_id))
        if carries_pages and ((documents.get(src_id) or {}).get("kind") or "pdf") == "pdf":
            most_pdf_pages = max(most_pdf_pages, len(pages))
        # A static prompt that is read from the cache costs no input. That is counted on only when the prompt is
        # surely long enough for the model to cache: one a little short is still marked (prompts.is_cacheable
        # leans that way, the count being rough), but the model may not cache it, and then every call sends it.
        est = 150.0 + (0.0 if surely_cached else static_tokens) + ref_tokens
        if ed["consume"] in ("pages", "both"):      # a PDF page costs the model's figure; images and text carry their own
            est += len(pages) * float((documents.get(src_id) or {}).get("page_tokens") or per_page)
        if ed["consume"] in ("outputs", "both"):
            est += sum(upstream_tokens.get(s, 800) for s in sources)
        rows.append((job_id, nid, seq0 + i, "waiting" if gate_id else "ready", model, job["priority_rank"],
                     job["submitted_at"], gate_id, pages,
                     Jsonb({"consume": ed["consume"], "sources": sources, "instruction": ins, "stream": stream,
                            "prefix_hash": h, "src": src_id, "refs": refs,
                            # Only where it applies, so every other call is stored exactly as it always was.
                            **({"gaps": True} if gaps else {})}),
                     step["max_tokens"], step["expected_output"], est, pkey))
    # A call above the model's input limit per minute would be rejected every time it was sent. Refuse it here.
    itpm = float(mcfg.get("itpm") or 0)
    biggest = max((r[12] for r in rows), default=0.0)
    if itpm and biggest > itpm:
        raise CallTooLarge(
            f"{flows.node_title(target)}: one call would send about {round(biggest):,} input tokens, and "
            f"{mcfg.get('label', model)} accepts {round(itpm):,} per minute. Use a smaller window, attach less as a "
            f"reference, or summarize the input in an earlier step.")
    # What one request may hold, where the settings say (models.<name>.max_pages_per_request and context_tokens;
    # neither is checked when it is not set). The gateway would refuse such a call, and by then the steps before
    # this one are paid for.
    page_limit = int(mcfg.get("max_pages_per_request") or 0)
    if page_limit and most_pdf_pages + ref_pdf_pages > page_limit:
        raise CallTooLarge(
            f"{flows.node_title(target)}: one call would send {most_pdf_pages + ref_pdf_pages:,} PDF pages"
            f"{f', {ref_pdf_pages:,} of them attached as a reference' if ref_pdf_pages else ''}, and "
            f"{mcfg.get('label', model)} accepts {page_limit:,} in one request. Use a smaller window, or summarize "
            f"the reference in a step first and use that step as the reference.")
    context = float(mcfg.get("context_tokens") or 0)
    whole = biggest + (0.0 if not surely_cached else static_tokens) + float(step["max_tokens"])
    if context and whole > context:
        raise CallTooLarge(
            f"{flows.node_title(target)}: one call would hold about {round(whole):,} tokens (what it sends plus its "
            f"max output tokens of {int(step['max_tokens']):,}), and {mcfg.get('label', model)} holds {round(context):,}. "
            f"Use a smaller window, attach less as a reference, or summarize the input in an earlier step.")
    async with conn.cursor() as cur:
        await cur.executemany(
            """INSERT INTO tasks (job_id, node_id, seq, state, model, priority_rank, job_submitted_at, gate_task_id,
                                  pages, payload, max_tokens, expected_output, input_estimate, profile_key)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", rows)
    await conn.execute(
        "UPDATE job_steps SET items_in = coalesce(%s, items_in), items_kept = %s, tasks_total = %s, instruction = %s "
        "WHERE job_id = %s AND node_id = %s", (n_in, kept, n, ins, job_id, nid))
    if ins == "filter":
        await emit(conn, "filter_applied", job_id=job_id, node_id=nid,
                   data={"kept": kept, "rule": flows.describe_rule(ed.get("rule"))})
    await emit(conn, "step_planned", job_id=job_id, node_id=nid, model=model,
               data={"tasks": n, "kept": kept, "instruction": ins, "warmup": gate_id is not None and not shared_gate,
                     "shared_warmup": shared_gate,
                     # Why a step has no warm-up of its own, for the cache table of the Results screen
                     # (cache_use.py): its prompt is too short to cache, or the entry was warm already.
                     "cacheable": cacheable, "found_warm": found_warm,
                     "window": ed["window"], "overlap": ed["overlap"], "references": [r["label"] for r in refs],
                     **({"read": ed["read"]} if ins == "filter" else {})})


async def warm_lock(conn: psycopg.AsyncConnection, model: str, prefix_hash: str | None) -> None:
    """Held to the end of the transaction. Taken by a planner before it chooses a warm-up to wait for, and by
    anything that ends a warm-up and releases the calls waiting for it. Without it a warm-up could finish in the
    moment between a planner choosing it and storing its waiting calls, and those calls would wait for ever."""
    if prefix_hash:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"de_warm:{model}:{prefix_hash}",))


async def _take_seq(conn: psycopg.AsyncConnection, job_id: str, n: int) -> int:
    cur = await conn.execute("UPDATE jobs SET next_seq = next_seq + %s WHERE job_id = %s RETURNING next_seq", (n, job_id))
    return (await cur.fetchone())["next_seq"] - n


async def release_gated(conn: psycopg.AsyncConnection, cfg: Section, task: dict) -> None:
    """Tasks that were waiting for this one (a warm-up, or the first of a first wave) become ready."""
    first_wave = int(cfg.worker.get("first_wave_size", 0) or 0)
    if task["kind"] == "warmup" and first_wave > 0:
        cur = await conn.execute(
            "SELECT task_id FROM tasks WHERE gate_task_id = %s AND state = 'waiting' "
            # Locked, so a call cancelled in this moment is not among them: it would be set ready again, or
            # the rest would be left waiting behind a call that never runs.
            "ORDER BY priority_rank, job_submitted_at, seq, task_id FOR UPDATE", (task["task_id"],))   # the queue's own order
        ids = [r["task_id"] for r in await cur.fetchall()]
        wave, rest = ids[:first_wave], ids[first_wave:]
        if wave:
            await conn.execute("UPDATE tasks SET state = 'ready', gate_task_id = NULL WHERE task_id = ANY(%s)", (wave,))
        if rest:
            await conn.execute("UPDATE tasks SET gate_task_id = %s WHERE task_id = ANY(%s)", (wave[0], rest))
        return
    # No result is read here on purpose: the statement is sent along with the next ones (see Db.tx).
    await conn.execute(
        "UPDATE tasks SET state = 'ready', gate_task_id = NULL WHERE gate_task_id = %s AND state = 'waiting'",
        (task["task_id"],))


async def after_task_done(conn: psycopg.AsyncConnection, cfg: Section, job: dict, task: dict) -> None:
    """Called with the job row locked, after `task` was marked done."""
    job_id = job["job_id"]
    await release_gated(conn, cfg, task)
    if task["kind"] != "call":
        return
    nid = task["node_id"]
    cur = await conn.execute(
        "UPDATE job_steps SET tasks_done = tasks_done + 1 WHERE job_id = %s AND node_id = %s RETURNING tasks_done, tasks_total",
        (job_id, nid))
    st = await cur.fetchone()
    cur = await conn.execute(
        "SELECT count(*) AS open FROM tasks WHERE job_id = %s AND node_id = %s AND kind = 'call' AND state <> 'done'",
        (job_id, nid))
    if (await cur.fetchone())["open"] > 0:
        return
    cur = await conn.execute(
        "SELECT task_id, pages, payload->>'src' AS src FROM tasks WHERE job_id = %s AND node_id = %s AND kind = 'call' "
        "ORDER BY seq", (job_id, nid))
    items = [{"pages": list(r["pages"]), "task_id": r["task_id"], "src": r["src"]} for r in await cur.fetchall()]
    await conn.execute(
        "UPDATE job_steps SET state = 'done', items = %s, finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s",
        (Jsonb(items), job_id, nid))
    await emit(conn, "step_done", job_id=job_id, node_id=nid, data={"items": len(items), "tasks": st["tasks_total"]})
    try:
        await plan_from(conn, cfg, job, nid)
    except CallTooLarge as e:
        await fail_job(conn, job_id, str(e))
        return
    await finish_job_if_done(conn, job_id)


async def finish_job_if_done(conn: psycopg.AsyncConnection, job_id: str) -> bool:
    cur = await conn.execute("SELECT count(*) AS open FROM job_steps WHERE job_id = %s AND state NOT IN ('done', 'skipped')", (job_id,))
    if (await cur.fetchone())["open"] > 0:
        return False
    cur = await conn.execute(
        "UPDATE jobs SET state = 'done', finished_at = clock_timestamp() WHERE job_id = %s AND state IN ('queued','running') "
        "RETURNING extract(epoch FROM finished_at - submitted_at) AS wall_s", (job_id,))
    row = await cur.fetchone()
    if row is None:
        return False
    cur = await conn.execute(
        "SELECT count(*) AS calls, count(*) FILTER (WHERE outcome = '429') AS rejections FROM calls WHERE job_id = %s", (job_id,))
    c = await cur.fetchone()
    await emit(conn, "job_done", job_id=job_id,
               data={"wall_s": float(row["wall_s"]), "calls": c["calls"], "rejections": c["rejections"]})
    return True


async def fail_job(conn: psycopg.AsyncConnection, job_id: str, error: str, state: str = "failed") -> None:
    """Stops a job. Calls already in flight finish and are discarded."""
    cur = await conn.execute(
        "UPDATE jobs SET state = %s, error = %s, finished_at = clock_timestamp() WHERE job_id = %s "
        "AND state IN ('queued','running') RETURNING job_id", (state, error, job_id))
    if await cur.fetchone() is None:
        return
    cur = await conn.execute(
        "SELECT DISTINCT model, payload->>'prefix_hash' AS h FROM tasks WHERE job_id = %s AND kind = 'warmup' "
        "AND state IN ('ready', 'running') ORDER BY 1, 2", (job_id,))
    for r in await cur.fetchall():
        await warm_lock(conn, r["model"], r["h"])
    await conn.execute("UPDATE tasks SET state = 'cancelled' WHERE job_id = %s AND state IN ('waiting','ready')", (job_id,))
    # Calls of other jobs that were waiting for a warm-up of this job run without it.
    await conn.execute(
        "UPDATE tasks SET state = 'ready', gate_task_id = NULL WHERE state = 'waiting' AND job_id <> %s AND gate_task_id IN "
        "(SELECT task_id FROM tasks WHERE job_id = %s AND state = 'cancelled')", (job_id, job_id))
    if state != "cancelled":
        await fail_behind_switches(conn, job_id, error)
    await conn.execute(
        "UPDATE job_steps SET state = %s, finished_at = clock_timestamp() WHERE job_id = %s AND state NOT IN ('done', 'skipped')",
        ("cancelled" if state == "cancelled" else "failed", job_id))
    await emit(conn, "job_cancelled" if state == "cancelled" else "job_failed", job_id=job_id, data={"error": error})


async def fail_behind_switches(conn: psycopg.AsyncConnection, job_id: str, error: str) -> None:
    """A job is failing. A switch that has not decided cannot test its rules any more: the step before it failed,
    or did not finish because the job failed. The switch and every block behind all its paths are marked failed,
    like every other block that did not finish in a failed job, and each is given a reason that names the step
    that really failed and its error, so a person can trace it upstream:
    "Did not run, because Classify page failed: Invalid reply: ...". The switch is not sent down Everything
    else, and it is not shown as having taken no path: nothing was decided. Every other block that did not
    finish is marked failed by the caller, with no reason of its own."""
    cur = await conn.execute("SELECT graph FROM jobs WHERE job_id = %s", (job_id,))
    job = flows.stored(await cur.fetchone())
    graph = (job or {}).get("graph") or {}
    nodes = flows.nodes_by_id(graph) if graph.get("nodes") else {}
    if not any(flows.is_switch(n) for n in nodes.values()):
        return
    cur = await conn.execute(
        "SELECT node_id, state, title, skip_reason, gate_exit, gate_why FROM job_steps WHERE job_id = %s", (job_id,))
    rows = {r["node_id"]: dict(r) for r in await cur.fetchall()}
    # The step a call of which failed, and that call's error. A job can also fail with no failed call (a call
    # that would be too large to send is refused when it is planned): the job's own error is then the cause.
    cur = await conn.execute(
        "SELECT node_id, error FROM tasks WHERE job_id = %s AND state = 'failed' AND kind <> 'warmup' "
        "ORDER BY finished_at, task_id LIMIT 1", (job_id,))
    bad = await cur.fetchone()
    why = failed_reason(rows.get(bad["node_id"], {}).get("title") if bad else None, (bad or {}).get("error"), error)
    settled = ("done", "skipped")
    behind: set[str] = set()
    for nid in flows.topo_order(graph):
        row, edge = rows.get(nid), flows.material_edge(graph, nid)
        if row is None or edge is None or row["state"] in settled or edge["source"] not in rows:
            continue
        # A switch that is not settled has not decided, whatever stopped it: the step before it failed, was still
        # at work, or had finished in the very transaction that failed the job.
        if not flows.is_switch(nodes[nid]) and edge["source"] not in behind:
            continue
        behind.add(nid)
        await conn.execute(
            "UPDATE job_steps SET state = 'failed', skip_reason = %s, items = '[]'::jsonb, planned = true, "
            "finished_at = clock_timestamp() WHERE job_id = %s AND node_id = %s", (why, job_id, nid))
        await emit(conn, "step_failed", job_id=job_id, node_id=nid,
                   data={"reason": why, "output": nodes[nid]["type"] == "output", "switch": nodes[nid]["type"] == "switch"})


def failed_reason(step: str | None, step_error: str | None, job_error: str) -> str:
    """Why a block did not run in a job that failed, naming the step that really failed."""
    if step:
        return f"Did not run, because {step} failed" + (f": {step_error}" if step_error else "")
    return f"Did not run, because the job failed: {job_error}"


MAX_JOBS_PER_SUBMIT = 50      # one request from the screen, or one `load` command


async def keep_ratios(db: Db, flow_id: str | None) -> dict[str, float]:
    """For each filter-fed step of a flow, the share of items kept in its latest run. Used by the estimate."""
    if not flow_id:
        return {}
    rows = await db.fetch(
        """SELECT DISTINCT ON (s.node_id) s.node_id, s.items_in, s.items_kept FROM job_steps s
           JOIN jobs j USING (job_id) WHERE j.flow_id = %s AND s.items_kept IS NOT NULL AND s.items_in > 0
           ORDER BY s.node_id, j.submitted_at DESC""", (flow_id,))
    return {r["node_id"]: r["items_kept"] / r["items_in"] for r in rows}


async def cancel_job(db: Db, job_id: str) -> None:
    async def go(conn: psycopg.AsyncConnection) -> None:
        await conn.execute("SELECT 1 FROM jobs WHERE job_id = %s FOR UPDATE", (job_id,))
        await fail_job(conn, job_id, "cancelled by the user", state="cancelled")
    await db.tx(go)
