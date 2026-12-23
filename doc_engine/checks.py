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

import hashlib
import json
import re
from typing import Any

from . import flows, planner
from .db import Db
from .gateway import TRUNCATED_STOPS

# The same forms the Results screen turns into links: [p. 12], [pp. 12-14], [Invoice p. 2], [p. 8, p. 22].
_BRACKET = re.compile(r"\[([^\[\]]{1,200})\]")
_PAGES = re.compile(r"(^|[^A-Za-z])(?:pp?\.|pages?)\s*(\d+(?:\s*(?:,|-|–|to)\s*\d+)*)", re.I)
_LEAD = re.compile(r"^[\s,;]+(?:(?:and|to)\s+|[&–-]\s*)?", re.I)
MAX_LISTED = 60          # how many findings of one kind are listed; the counts are always complete
MAX_LINE = 4000          # a line of an output is read this far; no real line is longer
BROAD = 10               # a range of more pages than this, [pp. 1-138], points at no page in particular


def page_spans(spec: str) -> list[tuple[int, int]]:
    """The parts of a reference as written: "3, 20-40" -> [(3, 3), (20, 40)]. A range written backwards is its two ends."""
    out: list[tuple[int, int]] = []
    for part in re.split(r"\s*,\s*", (spec or "").strip()):
        m = re.fullmatch(r"(\d+)\s*(?:-|–|to)\s*(\d+)", part.strip(), re.I)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out += [(a, b)] if a <= b else [(a, a), (b, b)]
        elif part.strip().isdigit():
            out.append((int(part.strip()), int(part.strip())))
    return out


def split_broad(spec: str) -> tuple[list[int], list[tuple[int, int]]]:
    """A reference as (pages named closely, broad ranges). One written range of more than BROAD pages is a broad
    range: it is one reference, and it does not count as referring to each page in it. Pages listed one by one,
    however many, and short ranges that happen to touch, are each named and each count."""
    close: list[int] = []
    broad: list[tuple[int, int]] = []
    for a, b in page_spans(spec):
        if b - a + 1 > BROAD:
            broad.append((a, b))
        else:
            close += list(range(a, b + 1))
    return close, broad


def page_numbers(spec: str) -> list[int]:
    """The pages a reference names: "12" -> [12], "12-14" -> [12, 13, 14], "8, 22" -> [8, 22], "3 to 5" -> [3, 4, 5]."""
    out: list[int] = []
    for part in re.split(r"\s*,\s*", spec.strip()):
        m = re.fullmatch(r"(\d+)\s*(?:-|–|to)\s*(\d+)", part.strip(), re.I)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            # A range written backwards, or a long one, is taken as its two ends: a reply of a few hundred
            # characters could otherwise name millions of pages and hold the whole process while they are listed.
            out += list(range(a, b + 1)) if a <= b and b - a <= 200 else [a, b]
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
            refs.append({"name": name, "pages": page_numbers(m.group(2)), "spec": m.group(2)})
            at = end
        if refs and not inner[at:].strip():
            found.append({"at": b.start(), "text": b.group(0), "refs": refs})
    return found


_LOOSE = re.compile(r"\b(?:pp?\.|pages?)\s*(\d+(?:\s*(?:,|-|–|to)\s*\d+)*)", re.I)


def loose_citations(text: str) -> list[dict]:
    """Page references written without square brackets, in the shape citations() gives: a page in round brackets
    or in running text ("(p. 22)", "see page 17"), and a table row whose last cell holds only page numbers
    ("| ... | 12, 14-15 |") in a table whose last column is headed Pages. The count of lines without a reference
    has always accepted these as references;
    here they are found so that their pages are counted and judged like every other reference. None names a
    file, so each points at the step's own file."""
    found: list[dict] = []
    at = 0
    rows = (text or "").split("\n")
    pages_column = False            # inside a table whose last column is headed as pages
    for n, raw in enumerate(rows):
        line = raw[:MAX_LINE]
        # A bare number at the end of a row is a page only in a table that says so in its header: the last
        # column of many tables is a quantity, a year or a value.
        if "|" not in line:
            pages_column = False
        elif n + 1 < len(rows) and _is_table_rule(rows[n + 1]):
            head = re.sub(r"[*_`\s]+", " ", line.rstrip().rstrip("|").rsplit("|", 1)[-1]).strip().lower()
            pages_column = bool(re.fullmatch(r"(?:source |cited )?(?:pages?|page\(s\)|pp?\.?|page (?:refs?|references?|numbers?|nos?\.?))", head))
        # What sits inside a square-bracket reference is counted by citations() already.
        rest = line
        for c in citations(line):
            rest = rest[:c["at"]] + " " * len(c["text"]) + rest[c["at"] + len(c["text"]):]
        hits = [(m.start(), m.group(0), m.group(1)) for m in _LOOSE.finditer(rest)]
        if not hits and pages_column and _ends_in_pages_cell(rest):
            cell = rest.rstrip().rstrip("|").rsplit("|", 1)[-1]
            hits = [(len(rest.rstrip().rstrip("|")) - len(cell.lstrip()), cell.strip(), cell.strip())]
        for pos, shown, spec in hits:
            pages = page_numbers(spec)
            if pages:
                found.append({"at": at + pos, "text": shown, "refs": [{"name": "", "pages": pages, "spec": spec}]})
        at += len(raw) + 1
    return found


def _snippet(text: str, at: int, width: int = 110) -> str:
    """The words leading up to a reference, on one line."""
    start = max(0, at - width)
    lead = text[start:at].replace("\n", " ").strip()
    return ("…" if start > 0 else "") + lead


_FIXED_SENTENCES = ("NO EXPLICIT CONNECTION DOCUMENTED BY PROVIDER", "THIS SUMMARY IS BUILT FOR A MEDICATION REQUEST",
                    "THEY DO NOT SUMMARISE THE DECISION OR THE APPEAL")


def _is_table_rule(row: str) -> bool:
    """A Markdown table rule: |---|:--:|. Tested without a pattern, so a long row costs no more than its length."""
    r = row.strip()
    return "--" in r and not r.strip("|:- \t")


_CELL_PAGES = re.compile(r"(?:pp?\.)?\d+(?:[,\-–]\d+)*")


def _ends_in_pages_cell(line: str) -> bool:
    """True when the last cell of a table row holds only page numbers: | ... | 12 |, | ... | pp. 3-5, 9 |."""
    if "|" not in line:
        return False
    cell = line.rstrip().rstrip("|").rsplit("|", 1)[-1]
    cell = "".join(cell.split())                     # spaces carry no meaning here, and removing them keeps the test linear
    return bool(cell) and len(cell) <= 200 and _CELL_PAGES.fullmatch(cell) is not None


# ---------------------------------------------------------------- lines that say nothing was found
# "No pages from another patient were identified." is a correct sentence with no page to point at, and "No
# fracture was found" is a claim that should point at one. Both are lines without a reference, and both are kept
# in view; they are counted apart from the other lines so the reader can tell the two kinds apart.
#
# The rule is narrow on purpose. A line is one of these only when every sentence in it has one of four shapes:
#   1. "No X was/were identified."      also is, are, has been, have been, or no such word: "No X identified."
#   2. "None identified."               also "None were found in the records."; a label may come first:
#                                       "Other patients: none identified."
#   3. "There is no X in the record."   also are, was, were; the words after X are optional
#   4. "The record does not mention X." also records, document, file, chart, submission, pages; contain, include,
#                                       show, list, report, state, identify, indicate, document, mention
# After the verb only a short phrase saying where or by whom may follow ("in the submitted records", "by the
# patient"): at most eight words, with no "and", "or", "with", "where", "when", "after" or "before" in it.
#
# A sentence that goes on to say something else has none of these shapes, and the line stays with the ordinary
# lines ("No fracture was found, but a sprain was treated", "No fracture seen on x-ray and sprain diagnosed",
# "There is no fracture - the wrist shows a sprain"). So X, the thing not found, is held short and plain:
#   - no second verb such as was, is or has, and none of the words of shape 1 (found, noted, seen ...);
#   - no "and", and a comma only in a list that has "or" in it ("No fracture, dislocation or effusion was seen");
#   - no dash between words, and no word that turns the sentence (but, however, except, which, where ...);
#   - in shapes 3 and 4, at most six words and no comma;
#   - not "no longer", "no doubt", "no question", "no need" and the like, which are not about the record.
# "No surgery was indicated" is a clinical judgement, not an absence in the record, so "indicated" is not one of
# the words. Neither has a line with a second sentence that states a finding. When unsure, the line stays with
# the ordinary lines.
_FOUND = (r"(?:identified|found|documented|noted|reported|present|recorded|seen|mentioned|listed|observed|detected|"
          r"included|provided|described|available|submitted|stated)")
_BE = r"(?:was|were|is|are|has\s+been|have\s+been|had\s+been)"
_WHERE = r"(?:\s+(?:anywhere\s+)?(?:in|within|on|among|across|for|during|at|by|from|throughout)\s+(?P<w>[^,;:]{1,60}))?"
_SUBJECT = r"(?P<x>[^.;:!?]{1,120}?)"
_ABSENT = [re.compile(p, re.I) for p in (
    rf"no\s+{_SUBJECT}\s+(?:{_BE}\s+)?{_FOUND}{_WHERE}",
    rf"(?:[^.;:!?]{{1,60}}:\s+)?none(?:\s+{_BE})?\s+{_FOUND}{_WHERE}",
    rf"there\s+(?:is|are|was|were)\s+no\s+{_SUBJECT}{_WHERE}",
    rf"(?:the|this|these)\s+(?:records?|documents?|file|chart|submission|pages)(?:\s+(?:reviewed|provided|submitted))?\s+"
    rf"(?:does|do|did)\s+not\s+(?:contain|include|mention|document|show|list|report|state|identify|indicate)\s+{_SUBJECT}",
)]
_SHORT_SUBJECT = (2, 3)          # the shapes, counted from 0, whose X has no verb after it to end it
# A word that turns the sentence towards something that was found.
_TURN = re.compile(r"\b(?:but|however|except|although|though|until|while|whereas|other\s+than|apart\s+from|aside\s+from|"
                   r"besides|only|yet|despite|unless|because|since|which|who|whom|whose|that|where|when)\b", re.I)
# A dash between words starts a second statement. A hyphen inside a word (x-ray, follow-up) does not.
_DASH = re.compile(r"\s-+\s|[–—]")
# A second verb inside X or inside the phrase after the verb: the sentence says more than that nothing was found.
_VERB = re.compile(r"\b(?:was|were|is|are|be|been|has|have|had|does|do|did|will|would|can|could|should|may|might)\b", re.I)
_FOUND_WORD = re.compile(rf"\b{_FOUND}\b", re.I)
# Words that join a second statement to the phrase after the verb.
_WHERE_JOIN = re.compile(r"\b(?:and|or|nor|with|after|before|then|so)\b", re.I)
# "No longer present", "There is no doubt ...": the word after "no" shows the sentence is not about the record.
_NOT_A_THING = re.compile(r"(?:longer|doubt|question|need|reason|way|sooner|matter|wonder)\b", re.I)
_AND = re.compile(r"\band\b", re.I)
_OR = re.compile(r"\b(?:or|nor)\b", re.I)


def _plain_subject(x: str, short: bool) -> bool:
    """True when X, the thing a sentence says was not found, is short and plain enough to be only that."""
    if _VERB.search(x) or _FOUND_WORD.search(x) or _AND.search(x) or _NOT_A_THING.match(x.strip()):
        return False
    if "," in x and (short or not _OR.search(x)):
        return False
    return not short or len(x.split()) <= 6


def _plain_where(w: str) -> bool:
    """True when the phrase after the verb only says where or by whom."""
    return len(w.split()) <= 8 and not _VERB.search(w) and not _WHERE_JOIN.search(w)


def _absent_sentence(s: str) -> bool:
    if _TURN.search(s) or _DASH.search(s):
        return False
    for n, p in enumerate(_ABSENT):
        m = p.fullmatch(s)
        if m is None:
            continue
        g = m.groupdict()
        if (g.get("x") is None or _plain_subject(g["x"], n in _SHORT_SUBJECT)) and (g.get("w") is None or _plain_where(g["w"])):
            return True
    return False


def says_nothing_found(line: str) -> bool:
    """True when a line only says that something was not found: "No pages from another patient were identified.",
    "None identified in the submitted records.", "There is no biopsy report in the record." See the rule above."""
    body = re.sub(r"^[-*•\d.)\s|]+", "", (line or "").strip()[:MAX_LINE])
    body = re.sub(r"[*_`]+", "", body).strip().rstrip("|").strip()
    if not body or len(body) > 400:
        return False
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]
    for s in sentences:
        s = s.rstrip(".!").strip()
        if not s or not _absent_sentence(s):
            return False
    return bool(sentences)


def unreferenced_lines(text: str) -> tuple[list[str], list[str]]:
    """Lines of an output that say something and carry no page reference, in two lists: the ordinary ones, and
    those that only say nothing was found (see says_nothing_found). Headings, table rules, labels and short
    lines are in neither: they state nothing that a page could back."""
    out: list[str] = []
    absent: list[str] = []
    rows = (text or "").split("\n")
    for n, raw in enumerate(rows):
        line = raw.strip()[:MAX_LINE]
        # The header row of a table: the line above its rule.
        if "|" in line and n + 1 < len(rows) and _is_table_rule(rows[n + 1]):
            continue
        if len(line) < 40 or line.startswith("#") or not line.strip(" \t|:-–_*="):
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
        if _ends_in_pages_cell(line) or body.upper().startswith("NOT DOCUMENTED"):
            continue
        if not re.search(r"[a-z]{3,}", body) or body.rstrip(":").isupper():
            continue
        # A label or a line that introduces what follows ("Attestations, quoted from the records:"), a line set
        # wholly in bold, and a statement that something is not in the record.
        if line.endswith(":") or re.fullmatch(r"\*\*[^*]+\*\*:?", line) or re.search(r"NOT DOCUMENTED\.?\**$", line):
            continue
        # Sentences a flow tells the model to write word for word: they state nothing found on a page.
        if any(p in line.upper() for p in _FIXED_SENTENCES):
            continue
        (absent if says_nothing_found(line) else out).append(line[:220])
    return out, absent


def uncited_lines(text: str) -> list[str]:
    """Lines of an output that state something and carry no page reference, without those that only say nothing
    was found."""
    return unreferenced_lines(text)[0]


def nothing_found_lines(text: str) -> list[str]:
    """Lines of an output that only say nothing was found, and carry no page reference."""
    return unreferenced_lines(text)[1]


def _data_pages(data: Any) -> list[tuple[str, int, str]]:
    """(field, page, file name) for every value in a structured reply that sits in a field called page or pages.
    The name is the one written before "p." ("Invoice p. 2"), or "" when none is written."""
    found: list[tuple[str, int, str]] = []

    def walk(v: Any, key: str = "") -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, str(k))
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif key.lower() in ("page", "pages") and v is not None and not isinstance(v, bool):
            if isinstance(v, (int, float)):
                pages = [(int(v), "")]
            else:
                # "12", "9-10", "p. 6", "Invoice p. 2": the numbers after "p." when it is written, else a value
                # that is nothing but numbers. A range counts as every page in it. A digit in a file's name
                # ("Form 2 p. 5") is not a page.
                text = str(v).strip()[:300]
                marked, at = [], 0
                for m in _PAGES.finditer(text):
                    name = text[at:m.start() + len(m.group(1))]
                    name = (_LEAD.sub("", name) if marked else name.lstrip()).rstrip(" ,:\t")
                    if not name and marked:
                        name = marked[-1][1]             # "Invoice p. 2; p. 5": the second belongs to the same file
                    marked.append((m.group(2), name if len(name) <= 60 else ""))
                    at = m.end()
                specs = marked or ([(text, "")] if re.fullmatch(r"[\d\s,\-–]+|\d+\s+to\s+\d+", text) else [])
                pages = [(p, name) for spec, name in specs for a, b in page_spans(spec)
                         for p in (range(a, b + 1) if b - a < 200 else (a, b))]
            for n, name in pages[:60]:
                found.append((key, int(n), "" if name.lower() == "original document" else name))

    walk(data)
    return found


async def check_job(db: Db, job_id: str) -> dict | None:
    job = flows.stored(await db.fetchone(
        "SELECT job_id, state, graph, document_id, document_name, pages, documents, flow_id, flow_name, flow_version, "
        "label, submitted_at FROM jobs WHERE job_id = %s", (job_id,)))
    if job is None:
        return None
    graph = job["graph"]
    nodes = flows.nodes_by_id(graph)
    documents = planner.job_documents(job)
    sources = {n["id"]: n for n in flows.sources(graph)}
    # Steps whose output a reader sees: those connected to an output block.
    shown = {e["source"] for e in graph.get("edges", []) if nodes.get(e["target"], {}).get("type") == "output"}
    tasks = await db.fetch(
        "SELECT task_id, node_id, state, pages, payload, output_text, output_data, output_tokens, attempts, rejections, "
        "stop_reason, error "
        "FROM tasks WHERE job_id = %s AND kind = 'call' ORDER BY seq", (job_id,))
    calls = await db.fetch(
        "SELECT node_id, outcome, count(*) AS n, count(*) FILTER (WHERE truncated) AS cut FROM calls "
        "WHERE job_id = %s AND kind = 'call' GROUP BY node_id, outcome", (job_id,))

    sends = {r["task_id"]: int(r["n"]) for r in await db.fetch(
        "SELECT task_id, count(*) AS n FROM calls WHERE job_id = %s AND kind = 'call' GROUP BY task_id", (job_id,))}

    # ---------------------------------------------------------------- page references
    refs_total = refs_ok = data_total = data_ok = 0
    bad: list[dict] = []
    broad_refs: list[dict] = []
    broad_total = 0
    cited: dict[str, set[int]] = {sid: set() for sid in sources}       # source id -> pages some shown output refers to
    no_ref: list[dict] = []
    no_ref_total = 0
    absent: list[dict] = []                              # lines that only say nothing was found, counted apart
    absent_total = 0
    # What each step referred to, whether or not a reader sees its output: node id -> sound references, output
    # tokens, and the pages referred to per source. Two runs of one file are compared on this (compare_jobs).
    per_step: dict[str, dict] = {}
    reached: dict[Any, dict[Any, set[int]]] = {}        # task id -> {source id: pages that reached that call}
    by_name: dict[str, str] = {}                          # an input's name or its file's name, lower case -> source id
    for sid, src_node in sources.items():
        for nm in (flows.node_title(src_node), (documents.get(sid) or {}).get("name")):
            if nm:
                by_name.setdefault(str(nm).lower(), sid)
    for t in tasks:
        if t["state"] != "done":
            continue
        node = nodes.get(t["node_id"])
        if node is None:
            continue
        mine = per_step.setdefault(t["node_id"], {"references": 0, "output_tokens": 0, "calls": 0, "pages": {}})
        mine["calls"] += 1
        mine["output_tokens"] += int(t.get("output_tokens") or 0)
        title = flows.node_title(node)
        payload = t.get("payload") or {}
        own_src = payload.get("src") or (flows.lineage_source(graph, t["node_id"]) if sources else None)
        # What reached this call, by source: its own pages; the pages behind every earlier output it was given,
        # as material or as a reference; and every page of a file handed to it whole. A call may cite any of it.
        reach: dict[Any, set[int]] = {own_src: set(t.get("pages") or [])}
        for tid in list(payload.get("sources") or []) + [x for r in payload.get("refs") or [] if r.get("kind") != "source"
                                                         for x in r.get("task_ids") or []]:
            for sid, pp in reached.get(tid, {}).items():
                reach.setdefault(sid, set()).update(pp)
        # Files handed over as a reference, by input name and by file name: the source and the pages attached
        # (every page, or the pages the source selects).
        whole: dict[str, tuple[Any, set[int]]] = {}
        for r in payload.get("refs") or []:
            if r.get("kind") == "source":
                sid, n_pages = r.get("node_id") or r.get("source_id"), int(r.get("pages") or 0)
                attached = set(r.get("page_list") or range(1, n_pages + 1))
                reach.setdefault(sid, set()).update(attached)
                for nm in (r.get("label"), r.get("name")):
                    if nm:
                        whole[str(nm).lower()] = (sid, attached)
        reached[t["task_id"]] = reach
        seen = reach.get(own_src) or set()
        shown_to = flows_ranges(seen)

        def judge(name: str, page: int) -> tuple[bool, str, Any]:
            """(sound, why not, the source the page belongs to) for one cited page."""
            if name and name in whole:
                last = int((documents.get(whole[name][0]) or {}).get("pages") or 0)
                return (page in whole[name][1],
                        "this call was not shown that page" if last and 1 <= page <= last else "the file has no such page",
                        whole[name][0])
            if name and len(sources) > 1:
                sid = by_name.get(name)
                if sid is None:
                    return False, "no file of this run has that name", None
            else:
                sid = own_src
            last = int((documents.get(sid) or {}).get("pages") or (job["pages"] if len(sources) <= 1 else 0) or 0)
            ok = page in reach.get(sid, ())
            return ok, ("the file has no such page" if page < 1 or (last and page > last) else "this call was not shown that page"), sid

        text, data = t.get("output_text") or "", t.get("output_data")
        if data is None and text.strip():
            for c in citations(text) + loose_citations(text):
                for r in c["refs"]:
                    name = r["name"].lower()
                    close, broad = split_broad(r["spec"])
                    # A broad range is one reference. It is sound when both its ends are; it is listed, and it
                    # does not count as a reference to each page inside it.
                    for a, b in broad:
                        refs_total += 1
                        broad_total += 1
                        ends = [judge(name, a), judge(name, b)]
                        if all(e[0] for e in ends):
                            refs_ok += 1
                            mine["references"] += 1
                        elif len(bad) < MAX_LISTED:
                            why = next(e[1] for e in ends if not e[0])
                            bad.append({"step": title, "task_id": t["task_id"], "reference": c["text"], "page": a if not ends[0][0] else b,
                                        "why": why, "shown_pages": shown_to, "before": _snippet(text, c["at"])})
                        if len(broad_refs) < MAX_LISTED:
                            broad_refs.append({"step": title, "task_id": t["task_id"], "reference": c["text"],
                                               "pages": f"{a}-{b}", "count": b - a + 1, "before": _snippet(text, c["at"])})
                    for page in close:
                        refs_total += 1
                        ok, why, src = judge(name, page)
                        if ok:
                            refs_ok += 1
                            mine["references"] += 1
                            if src in cited:
                                mine["pages"].setdefault(src, set()).add(page)
                            if t["node_id"] in shown and src in cited:
                                cited[src].add(page)
                        elif len(bad) < MAX_LISTED:
                            bad.append({"step": title, "task_id": t["task_id"], "reference": c["text"], "page": page,
                                        "why": why, "shown_pages": shown_to, "before": _snippet(text, c["at"])})
            if t["node_id"] in shown and flows.step_data(node).get("track_pages", True):
                lines, nothing = unreferenced_lines(text)
                no_ref_total += len(lines)
                absent_total += len(nothing)
                for line in lines:
                    if len(no_ref) < MAX_LISTED:
                        no_ref.append({"step": title, "task_id": t["task_id"], "line": line})
                for line in nothing:
                    if len(absent) < MAX_LISTED:
                        absent.append({"step": title, "task_id": t["task_id"], "line": line})
        elif data is not None:
            for field, page, name in _data_pages(data):
                # Judged as a reference in a text reply is: a name points at that file, also one handed over
                # whole as a reference, and a bare number at the step's own file.
                data_total += 1
                ok, why, src = judge(name.lower(), page)
                if ok:
                    data_ok += 1
                    mine["references"] += 1
                    if src in cited:
                        mine["pages"].setdefault(src, set()).add(page)
                    if t["node_id"] in shown and src in cited:
                        cited[src].add(page)
                elif len(bad) < MAX_LISTED:
                    bad.append({"step": title, "task_id": t["task_id"],
                                "reference": f"{field}: {name + ' ' if name else ''}{page}", "page": page,
                                "why": why, "shown_pages": shown_to, "before": ""})

    never = []
    for sid, pages in cited.items():
        doc = documents.get(sid) or {}
        total = int(doc.get("pages") or 0)
        # Only the pages that were sent can be referred to: a page its source did not select is not "missing".
        sent = planner.sent_pages(doc) if doc.get("selection") else list(range(1, total + 1))
        missing = [p for p in sent if p not in pages]
        never.append({"input": flows.node_title(sources[sid]), "file": doc.get("name"), "file_id": doc.get("document_id"),
                      "pages": total, "never_cited": missing, "never_cited_ranges": flows_ranges(missing),
                      **({"selection": doc["selection"], "selected": len(sent)} if doc.get("selection") else {})})

    # ---------------------------------------------------------------- how the run went
    by_node: dict[str, dict] = {}
    for t in tasks:
        h = by_node.setdefault(t["node_id"], {"calls": 0, "done": 0, "failed": 0, "sent_again": 0, "rejections": 0,
                                               "cut_off": 0, "invalid_replies": 0})
        # A call is counted when it was sent: a task cancelled before its turn came was never a call. "Sent
        # again" is counted from the sends themselves; tasks.attempts also counts the failure that ended a call.
        n = sends.get(t["task_id"], 0)
        h["calls"] += n > 0 or t["state"] in ("done", "failed", "running")
        h["done"] += t["state"] == "done"
        h["failed"] += t["state"] == "failed"
        h["sent_again"] += n > 1
        h["rejections"] += t.get("rejections") or 0
        h["cut_off"] += t.get("stop_reason") in TRUNCATED_STOPS
    for c in calls:
        if c["node_id"] in by_node and c["outcome"] == "invalid":
            by_node[c["node_id"]]["invalid_replies"] += int(c["n"])
    health = [{"step": flows.node_title(nodes[nid]), **h} for nid in flows.topo_order(graph) if (h := by_node.get(nid)) and nid in nodes]

    steps = [{"node_id": nid, "step": flows.node_title(nodes[nid]), "shown": nid in shown,
              "references": m["references"], "output_tokens": m["output_tokens"], "calls": m["calls"],
              "pages": {(documents.get(sid) or {}).get("document_id") or sid: sorted(pp) for sid, pp in m["pages"].items()}}
             for nid in flows.topo_order(graph) if (m := per_step.get(nid)) and nid in nodes]

    return {
        "job_id": job_id, "state": job["state"],
        "flow_id": job.get("flow_id"), "flow_name": job.get("flow_name"), "flow_version": job.get("flow_version"),
        "label": job.get("label") or "", "submitted_at": job.get("submitted_at"),
        "graph_key": hashlib.sha256(json.dumps(flows.meaning(graph), sort_keys=True, default=str).encode()).hexdigest(),
        "steps": steps,
        "references": {"in_text": refs_total, "in_text_sound": refs_ok, "in_data": data_total, "in_data_sound": data_ok,
                       "unsound": bad, "unsound_count": (refs_total - refs_ok) + (data_total - data_ok),
                       "broad": broad_refs, "broad_count": broad_total, "broad_over": BROAD},
        "coverage": never,
        # Two counts, and nothing is hidden: lines that state something without a reference, and lines that only
        # say nothing was found. The second kind is not in the first.
        "lines_without_reference": {"count": no_ref_total, "lines": no_ref},
        "lines_nothing_found": {"count": absent_total, "lines": absent},
        "health": health,
        "totals": {"calls": sum(h["calls"] for h in by_node.values()), "sent_again": sum(h["sent_again"] for h in by_node.values()),
                   "cut_off": sum(h["cut_off"] for h in by_node.values()), "failed": sum(h["failed"] for h in by_node.values()),
                   "invalid_replies": sum(h["invalid_replies"] for h in by_node.values()),
                   "rejections": sum(h["rejections"] for h in by_node.values())},
    }


async def other_runs(db: Db, job_id: str) -> list[dict] | None:
    """Finished runs that read a file this run read: the runs it can be compared with, newest first."""
    job = flows.stored(await db.fetchone(
        "SELECT job_id, flow_id, graph, document_id, document_name, pages, documents FROM jobs WHERE job_id = %s", (job_id,)))
    if job is None:
        return None
    ids = sorted({d.get("document_id") for d in planner.job_documents(job).values() if d.get("document_id")})
    rows = await db.fetch(
        "SELECT job_id, flow_id, flow_name, flow_version, label, state, document_name, pages, submitted_at FROM jobs j "
        "WHERE job_id <> %s AND state IN ('done', 'failed') AND (document_id = ANY(%s) OR EXISTS "
        "(SELECT 1 FROM jsonb_each(j.documents) d WHERE d.value->>'document_id' = ANY(%s))) "
        "ORDER BY submitted_at DESC LIMIT 50", (job_id, ids, ids))
    return [dict(r, same_flow=bool(job.get("flow_id")) and r["flow_id"] == job.get("flow_id")) for r in rows]


def _headline(c: dict) -> dict:
    r, t = c["references"], c["totals"]
    return {"job_id": c["job_id"], "state": c["state"], "flow_name": c.get("flow_name"), "flow_version": c.get("flow_version"),
            "label": c.get("label"), "submitted_at": c.get("submitted_at"),
            "references": r["in_text"] + r["in_data"], "references_sound": r["in_text_sound"] + r["in_data_sound"],
            "pages": sum(x["pages"] for x in c["coverage"]),
            "pages_never_cited": sum(len(x["never_cited"]) for x in c["coverage"]),
            "lines_without_reference": c["lines_without_reference"]["count"],
            "lines_nothing_found": c["lines_nothing_found"]["count"],
            "broad_references": r.get("broad_count", 0),
            "output_tokens": sum(s["output_tokens"] for s in c["steps"]),
            "calls": t["calls"], "sent_again": t["sent_again"], "cut_off": t["cut_off"], "failed": t["failed"]}


async def compare_jobs(db: Db, a_id: str, b_id: str) -> dict | None:
    """Two runs of the same file, side by side: which pages one refers to and the other does not, in the outputs
    a reader sees and step by step. A page a step refers to in one run only shows where the two runs parted:
    in the steps that read the pages, or in the steps that write from what was read.

    Raises ValueError when the two runs share no file. None when either run is not there."""
    a, b = await check_job(db, a_id), await check_job(db, b_id)
    if a is None or b is None:
        return None
    files_a = {x["file_id"]: x for x in a["coverage"] if x.get("file_id")}
    files_b = {x["file_id"]: x for x in b["coverage"] if x.get("file_id")}
    common = [f for f in files_a if f in files_b]
    if not common:
        raise ValueError("These two runs did not read the same file.")

    def only(x: set[int], y: set[int]) -> dict:
        d = sorted(x - y)
        return {"count": len(d), "ranges": flows_ranges(d)}

    files = []
    for f in common:
        xa, xb = files_a[f], files_b[f]
        every = set(range(1, int(xa["pages"]) + 1))

        def sent_in(x: dict) -> set[int]:
            """The pages a run sent: a run whose source selected pages could refer to those only."""
            return set(planner.sent_pages({"selection": x["selection"], "pages": x["pages"]})) if x.get("selection") else every
        ca, cb = sent_in(xa) - set(xa["never_cited"]), sent_in(xb) - set(xb["never_cited"])
        # Only a page that was sent to at least one of the two runs can be a page neither refers to.
        sent = sent_in(xa) | sent_in(xb)
        neither = sorted(sent - ca - cb)
        files.append({"file": xa.get("file") or xa.get("input"), "file_id": f, "pages": xa["pages"],
                      # How many pages the two runs were sent between them: all of them when neither selected pages.
                      "pages_sent": len(sent),
                      "both": len(ca & cb), "only_a": only(ca, cb), "only_b": only(cb, ca),
                      "neither": {"count": len(neither), "ranges": flows_ranges(neither)}})

    # Steps are matched by their id in the flow, then by title (two versions of a flow, or two flows).
    sa, sb = {s["node_id"]: s for s in a["steps"]}, {s["node_id"]: s for s in b["steps"]}
    by_title_b = {s["step"]: s for s in b["steps"]}
    used: set[str] = set()
    steps = []
    for s in a["steps"]:
        o = sb.get(s["node_id"]) or by_title_b.get(s["step"])
        if o is not None and o["node_id"] in used:
            o = None
        if o is not None:
            used.add(o["node_id"])
        steps.append((s, o))
    steps += [(None, o) for o in b["steps"] if o["node_id"] not in used]
    out_steps = []
    for s, o in steps:
        pa = {(f, p) for f in common for p in ((s or {}).get("pages") or {}).get(f, [])}
        pb = {(f, p) for f in common for p in ((o or {}).get("pages") or {}).get(f, [])}
        diff = []
        for f in common:
            x, y = {p for g, p in pa if g == f}, {p for g, p in pb if g == f}
            if x != y:
                diff.append({"file": files_a[f].get("file") or files_a[f].get("input"), "only_a": only(x, y), "only_b": only(y, x)})
        side = lambda v, n: None if v is None else {"references": v["references"], "output_tokens": v["output_tokens"],  # noqa: E731
                                                    "calls": v["calls"], "pages": n}
        out_steps.append({"step": (s or o)["step"], "shown": bool((s or o)["shown"]), "a": side(s, len(pa)), "b": side(o, len(pb)),
                          "only_a": len(pa - pb), "only_b": len(pb - pa), "differences": diff})

    return {"a": _headline(a), "b": _headline(b),
            "same_flow": bool(a.get("flow_id")) and a.get("flow_id") == b.get("flow_id"),
            # The same steps and settings, whatever the two runs are labelled: two runs of an unsaved draft carry
            # no version number at all, and that says nothing about whether the draft changed in between.
            "same_version": a.get("graph_key") == b.get("graph_key"),
            "several_files": len(common) > 1, "files": files, "steps": out_steps}


def flows_ranges(pages: Any) -> str:
    """Pages as ranges: [1, 2, 3, 7] -> "1-3, 7"."""
    from .documents import page_ranges
    return page_ranges(sorted(set(int(p) for p in pages))) if pages else ""
