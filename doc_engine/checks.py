"""Checks on a finished run that need no model and no answer key.

Everything here is worked out from what the job already keeps: which pages each call was shown, what it
answered, and how the call went. Nothing is stored and nothing about the job changes.

Three questions are answered:

1. Are the page references sound? A reference is sound when the page exists and was among the pages the call
   that wrote it was shown. A reference to a page the call never saw cannot have come from reading that page.
2. What does the result leave out? Pages of the file that no output refers to, and lines of an output that
   state something without a page reference.
3. How did the run go? Calls that had to be sent again, replies that were cut off, calls that failed.

What this cannot say: whether a statement is true. A sound reference names a page the call saw; whether the
page says what the statement says takes a reader, or a second model (not part of this module).
"""
from __future__ import annotations

import re
from typing import Any

from . import flows, planner
from .db import Db

# The same forms the Results screen turns into links: [p. 12], [pp. 12-14], [Invoice p. 2], [p. 8, p. 22].
_BRACKET = re.compile(r"\[([^\[\]]{1,200})\]")
_PAGES = re.compile(r"(^|[^A-Za-z])(?:pp?\.|pages?)\s*(\d+(?:\s*(?:,|-|–|to)\s*\d+)*)", re.I)
_LEAD = re.compile(r"^[\s,;]+(?:(?:and|to)\s+|[&–-]\s*)?", re.I)
MAX_LISTED = 60          # how many findings of one kind are listed; the counts are always complete


def page_numbers(spec: str) -> list[int]:
    """The pages a reference names: "12" -> [12], "12-14" -> [12, 13, 14], "8, 22" -> [8, 22], "3 to 5" -> [3, 4, 5]."""
    out: list[int] = []
    for part in re.split(r"\s*,\s*", spec.strip()):
        m = re.fullmatch(r"(\d+)\s*(?:-|–|to)\s*(\d+)", part.strip(), re.I)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            # A range written backwards, or an absurdly long one, is taken as its two ends.
            out += list(range(a, b + 1)) if a <= b and b - a <= 500 else [a, b]
        elif part.strip().isdigit():
            out.append(int(part.strip()))
    return out


def citations(text: str) -> list[dict]:
    """Every page reference in a text: [{"at": offset, "text": "[p. 8, p. 22]", "refs": [{"name", "pages"}]}].
    A bracket counts only when all of it is page references, as on the Results screen."""
    found: list[dict] = []
    for b in _BRACKET.finditer(text or ""):
        inner, refs, at = b.group(1), [], 0
        for m in _PAGES.finditer(inner):
            start, end = m.start() + len(m.group(1)), m.end()
            name = inner[at:start]
            name = (_LEAD.sub("", name) if refs else name.lstrip()).rstrip(" ,:\t")
            if len(name) > 60:
                refs = []
                break
            if name.lower() == "original document":
                name = ""                            # the page strip, quoted: [ORIGINAL DOCUMENT PAGE 3]
            if not name and refs:
                name = refs[-1]["name"]              # [Invoice p. 2; p. 5]: the second belongs to the same file
            refs.append({"name": name, "pages": page_numbers(m.group(2))})
            at = end
        if refs and not inner[at:].strip():
            found.append({"at": b.start(), "text": b.group(0), "refs": refs})
    return found


def _snippet(text: str, at: int, width: int = 110) -> str:
    """The words leading up to a reference, on one line."""
    start = max(0, at - width)
    lead = text[start:at].replace("\n", " ").strip()
    return ("…" if start > 0 else "") + lead


def uncited_lines(text: str) -> list[str]:
    """Lines of an output that say something and carry no page reference. Headings, table rules, labels and
    short lines are left out: they state nothing that a page could back."""
    out = []
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if len(line) < 40 or line.startswith("#") or re.fullmatch(r"[\s|:\-–_*=]+", line):
            continue
        if citations(line):
            continue
        # A page named in round brackets or in running text, "(p. 22)" or "(page 17)", is a reference too, though
        # the screens do not turn it into a link.
        if re.search(r"\b(?:pp?\.|pages?)\s*\d", line, re.I):
            continue
        body = re.sub(r"^[-*•\d.)\s|]+", "", line)
        # A table row whose reference sits in a Pages column written as bare numbers, a header row, or a line that
        # says nothing was found.
        if re.search(r"\|\s*(?:pp?\.\s*)?\d[\d,\s\-–]*\s*\|?\s*$", line) or body.upper().startswith("NOT DOCUMENTED"):
            continue
        if not re.search(r"[a-z]{3,}", body) or body.rstrip(":").isupper():
            continue
        out.append(line[:220])
    return out


def _data_pages(data: Any) -> list[tuple[str, int]]:
    """(field, page) for every value in a structured reply that sits in a field called page or pages."""
    found: list[tuple[str, int]] = []

    def walk(v: Any, key: str = "") -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, str(k))
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif key.lower() in ("page", "pages") and v is not None:
            for n in re.findall(r"\d+", str(v))[:40]:
                found.append((key, int(n)))

    walk(data)
    return found


async def check_job(db: Db, job_id: str) -> dict | None:
    job = await db.fetchone(
        "SELECT job_id, state, graph, document_id, document_name, pages, documents FROM jobs WHERE job_id = %s", (job_id,))
    if job is None:
        return None
    graph = job["graph"]
    nodes = flows.nodes_by_id(graph)
    documents = planner.job_documents(job)
    sources = {n["id"]: n for n in flows.sources(graph)}
    # Steps whose output a reader sees: those connected to an output block.
    shown = {e["source"] for e in graph.get("edges", []) if nodes.get(e["target"], {}).get("type") == "output"}
    tasks = await db.fetch(
        "SELECT task_id, node_id, state, pages, payload, output_text, output_data, attempts, rejections, stop_reason, error "
        "FROM tasks WHERE job_id = %s AND kind = 'call' ORDER BY seq", (job_id,))
    calls = await db.fetch(
        "SELECT node_id, outcome, count(*) AS n, count(*) FILTER (WHERE truncated) AS cut FROM calls "
        "WHERE job_id = %s AND kind = 'call' GROUP BY node_id, outcome", (job_id,))

    # ---------------------------------------------------------------- page references
    refs_total = refs_ok = data_total = data_ok = 0
    bad: list[dict] = []
    cited: dict[str, set[int]] = {sid: set() for sid in sources}       # source id -> pages some shown output refers to
    no_ref: list[dict] = []
    no_ref_total = 0
    for t in tasks:
        if t["state"] != "done":
            continue
        node = nodes.get(t["node_id"])
        if node is None:
            continue
        title = flows.node_title(node)
        payload = t.get("payload") or {}
        own_src = payload.get("src") or (flows.lineage_source(graph, t["node_id"]) if sources else None)
        seen = set(t.get("pages") or [])
        # Files handed to the step whole: any of their pages may be cited, by the name of their input.
        whole = {str(r.get("label") or "").lower(): (r.get("node_id") or r.get("source_id"), int(r.get("pages") or 0))
                 for r in payload.get("refs") or [] if r.get("kind") == "source"}
        own_names = {flows.node_title(sources[own_src]).lower(), str((documents.get(own_src) or {}).get("name") or "").lower()} \
            if own_src in sources else set()
        text, data = t.get("output_text") or "", t.get("output_data")
        if data is None and text.strip():
            for c in citations(text):
                for r in c["refs"]:
                    name = r["name"].lower()
                    for page in r["pages"]:
                        refs_total += 1
                        if name and name in whole:
                            ok, why, src = 1 <= page <= whole[name][1], "the file has no such page", whole[name][0]
                        elif name and len(sources) > 1 and name not in own_names:
                            ok, why, src = False, "no file of this run has that name", None
                        else:
                            ok, src = page in seen, own_src
                            last = (documents.get(own_src) or {}).get("pages") or job["pages"] or 0
                            why = "the file has no such page" if page < 1 or page > last else "this call was not shown that page"
                        if ok:
                            refs_ok += 1
                            if t["node_id"] in shown and src in cited:
                                cited[src].add(page)
                        elif len(bad) < MAX_LISTED:
                            bad.append({"step": title, "task_id": t["task_id"], "reference": c["text"], "page": page,
                                        "why": why, "shown_pages": flows_ranges(seen), "before": _snippet(text, c["at"])})
            if t["node_id"] in shown and flows.step_data(node).get("track_pages", True):
                lines = uncited_lines(text)
                no_ref_total += len(lines)
                for line in lines:
                    if len(no_ref) < MAX_LISTED:
                        no_ref.append({"step": title, "task_id": t["task_id"], "line": line})
        elif data is not None:
            for field, page in _data_pages(data):
                data_total += 1
                if page in seen:
                    data_ok += 1
                    if t["node_id"] in shown and own_src in cited:
                        cited[own_src].add(page)
                elif len(bad) < MAX_LISTED:
                    bad.append({"step": title, "task_id": t["task_id"], "reference": f"{field}: {page}", "page": page,
                                "why": "this call was not shown that page", "shown_pages": flows_ranges(seen), "before": ""})

    never = []
    for sid, pages in cited.items():
        doc = documents.get(sid) or {}
        total = int(doc.get("pages") or 0)
        missing = [p for p in range(1, total + 1) if p not in pages]
        never.append({"input": flows.node_title(sources[sid]), "file": doc.get("name"), "file_id": doc.get("document_id"),
                      "pages": total, "never_cited": missing, "never_cited_ranges": flows_ranges(missing)})

    # ---------------------------------------------------------------- how the run went
    by_node: dict[str, dict] = {}
    for t in tasks:
        h = by_node.setdefault(t["node_id"], {"calls": 0, "done": 0, "failed": 0, "sent_again": 0, "rejections": 0,
                                               "cut_off": 0, "invalid_replies": 0})
        h["calls"] += 1
        h["done"] += t["state"] == "done"
        h["failed"] += t["state"] == "failed"
        h["sent_again"] += (t.get("attempts") or 0) > 0
        h["rejections"] += t.get("rejections") or 0
        h["cut_off"] += t.get("stop_reason") == "max_tokens"
    for c in calls:
        if c["node_id"] in by_node and c["outcome"] == "invalid":
            by_node[c["node_id"]]["invalid_replies"] += int(c["n"])
    health = [{"step": flows.node_title(nodes[nid]), **h} for nid in flows.topo_order(graph) if (h := by_node.get(nid)) and nid in nodes]

    return {
        "job_id": job_id, "state": job["state"],
        "references": {"in_text": refs_total, "in_text_sound": refs_ok, "in_data": data_total, "in_data_sound": data_ok,
                       "unsound": bad, "unsound_count": (refs_total - refs_ok) + (data_total - data_ok)},
        "coverage": never,
        "lines_without_reference": {"count": no_ref_total, "lines": no_ref},
        "health": health,
        "totals": {"calls": sum(h["calls"] for h in by_node.values()), "sent_again": sum(h["sent_again"] for h in by_node.values()),
                   "cut_off": sum(h["cut_off"] for h in by_node.values()), "failed": sum(h["failed"] for h in by_node.values()),
                   "invalid_replies": sum(h["invalid_replies"] for h in by_node.values()),
                   "rejections": sum(h["rejections"] for h in by_node.values())},
    }


def flows_ranges(pages: Any) -> str:
    """Pages as ranges: [1, 2, 3, 7] -> "1-3, 7"."""
    from .documents import page_ranges
    return page_ranges(sorted(set(int(p) for p in pages))) if pages else ""
