"""What one call was sent, rebuilt from what the job keeps.

Requests are not stored: each holds its pages, so storing them would keep every file many times over. Everything a
request is made from is stored: the job's own copy of the flow, the pages the call covers, and the earlier
outputs it was handed. So the request is put together again here, the same way the worker does it
(worker.Worker._call), and its size in bytes is compared with the size recorded when the call was sent. Equal
sizes say the two are the same request; a difference is reported, never hidden.

Read-only. Nothing here is used when a job runs.
"""
from __future__ import annotations

from typing import Any

from . import flows, planner, prompts
from .config import Section
from .db import Db
from .documents import DocumentCache, page_ranges


async def request_of(cfg: Section, db: Db, docs: DocumentCache, job_id: str, task_id: int) -> dict | None:
    """The request of one task for showing, or None when the task is not in the job."""
    task = await db.fetchone(
        "SELECT task_id, job_id, node_id, kind, model, pages, payload, max_tokens, state FROM tasks "
        "WHERE task_id = %s AND job_id = %s", (task_id, job_id))
    if task is None:
        return None
    job = flows.stored(await db.fetchone(
        "SELECT job_id, graph, document_id, document_name, pages, documents FROM jobs WHERE job_id = %s", (job_id,)))
    if job is None:
        return None
    nodes = flows.nodes_by_id(job["graph"])
    node = nodes.get(task["node_id"])
    if node is None:
        raise ValueError("This call's step is no longer in the job's flow.")
    documents = planner.job_documents(job)
    multi = flows.multi_source(job["graph"])
    title = lambda nid: flows.node_title(nodes.get(nid))  # noqa: E731
    step = flows.step_data(node)
    model = task["model"]
    payload = task.get("payload") or {}
    # The files attached to the request, in the order their blocks appear in it.
    attached: list[dict] = []

    if task["kind"] == "warmup":
        params = prompts.warmup_request(cfg, step=step, model=model, multi=multi)
    else:
        # From here to build_request this follows worker.Worker._call line for line.
        consume = payload.get("consume", "pages")
        pages = list(task.get("pages") or [])
        src_id = payload.get("src") or flows.lineage_source(job["graph"], task["node_id"])
        doc = documents.get(src_id) or next(iter(documents.values()))
        as_pdf = str(cfg.worker.get("send_images_as", "image")).lower() == "pdf"
        stamp = bool(step.get("stamp_pages"))
        material = (await docs.material(doc["document_id"], pages, as_pdf, stamp)
                    if consume in ("pages", "both") and pages else None)
        sources: list[dict] = []
        if consume in ("outputs", "both") and payload.get("sources"):
            rows = await db.fetch(
                "SELECT task_id, pages, output_text, output_data FROM tasks WHERE task_id = ANY(%s) ORDER BY seq",
                (payload["sources"],))
            sources = [dict(r, input_name=title(src_id) if multi else None) for r in rows]
        refs: list[dict] = []
        for r in payload.get("refs") or []:
            if r["kind"] == "source":
                all_pages = list(r.get("page_list") or range(1, int(r["pages"]) + 1))
                whole = await docs.material(r["document_id"], all_pages, as_pdf, stamp)
                refs.append({**r, "material": whole})
                if whole["kind"] != "text":
                    attached.append({"file_id": r["document_id"], "name": r.get("name"), "pages": all_pages,
                                     "stamped": bool(whole.get("stamped"))})
            else:
                rows = await db.fetch(
                    "SELECT task_id, pages, output_text, output_data, payload->>'src' AS src FROM tasks "
                    "WHERE task_id = ANY(%s) ORDER BY seq", (r.get("task_ids") or [],)) if r.get("task_ids") else []
                refs.append({**r, "items": [dict(x, input_name=title(x["src"]) if multi and x["src"] else None)
                                            for x in rows]})
        if material is not None and material["kind"] != "text":
            attached.append({"file_id": doc["document_id"], "name": doc["name"], "pages": pages,
                             "stamped": bool(material.get("stamped"))})
        params = prompts.build_request(cfg, step=step, model=model, doc_name=doc["name"],
                                       pages=pages, pdf=None, material=material, sources=sources, refs=refs,
                                       input_name=title(src_id) if multi else None,
                                       instruction=payload.get("instruction"), max_tokens=task["max_tokens"],
                                       selected=bool(doc.get("selection")) or bool(payload.get("gaps")))

    rebuilt = prompts.request_bytes(params)
    # A request above this size is refused by the worker before it is sent (worker.Worker._call), though its size
    # is recorded. It must not be reported as sent.
    refused = rebuilt > float(cfg.gateway.get("max_request_mb", 16)) * 1024 * 1024
    call = await db.fetchone(
        "SELECT request_bytes, outcome, sent_at FROM calls WHERE task_id = %s AND request_bytes IS NOT NULL "
        "ORDER BY (outcome = 'ok') DESC, call_id DESC LIMIT 1", (task_id,))
    sent = int(call["request_bytes"]) if call and call["request_bytes"] is not None else None

    return {
        "task_id": task["task_id"], "kind": task["kind"], "step": flows.node_title(node),
        "settings": {k: v for k, v in params.items() if k not in ("system", "messages")},
        "system": [_text_part(b) for b in _blocks(params.get("system"))],
        "messages": [{"role": m.get("role"), "parts": _parts(m.get("content"), attached)} for m in params.get("messages") or []],
        "bytes_rebuilt": rebuilt, "bytes_sent": sent,
        # None: nothing was recorded to compare with (the call has not been sent yet).
        "matches": None if sent is None or refused else sent == rebuilt,
        "refused_as_too_large": refused,
        "sent_at": call["sent_at"] if call and not refused else None,
    }


def _blocks(content: Any) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in (content or []) if isinstance(b, dict)]


def _text_part(block: dict) -> dict:
    return {"type": "text", "text": block.get("text") or "", "cached": bool(block.get("cache_control"))}


def _parts(content: Any, attached: list[dict]) -> list[dict]:
    """The blocks of a message for showing. A file is named, with its pages, not copied."""
    out: list[dict] = []
    files = list(attached)
    for b in _blocks(content):
        if b.get("type") == "text":
            out.append(_text_part(b))
            continue
        data = ((b.get("source") or {}).get("data")) or ""
        about = files.pop(0) if files else {}
        pages = about.get("pages") or []
        out.append({"type": "file", "form": "image" if b.get("type") == "image" else "pdf",
                    "title": b.get("title"), "file_id": about.get("file_id"), "name": about.get("name"),
                    "pages": pages, "page_ranges": page_ranges(pages) if pages else "",
                    "stamped": bool(about.get("stamped")), "bytes": len(data) * 3 // 4})
    return out
