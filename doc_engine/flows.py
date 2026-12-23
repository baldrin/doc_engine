"""The flow model: a graph of source, step and output nodes whose connections carry the instruction.

Vocabulary (kept from the brief):
  unit        one page of a source file
  item        anything a step can consume: a unit, or the output of an earlier step
  window      a group of consecutive items, defined by a size and an overlap
  step        a model call template: prompt blocks, model, limits, output contract
  instruction how a step is applied to the items arriving on its connection:
                map     one call per window of items
                reduce  one call over all the items
                filter  keep the items whose earlier output matches a rule, then one call per kept item
                        (or, by the line's "read": one call per window of the kept items, or one over all)
                fold    designed, not built
  flow        a versioned graph of steps
  switch      a block that makes no call: it tests the rules of its paths, top to bottom, on the results of
              the step before it and hands that step's data on, unchanged, by the first path whose rule is
              met, or by its last path, "Everything else"
  job         one execution of one flow against one document per source
  task        one model call within a job; what the scheduler schedules

A flow may have several sources. Each is a named input (its title) that takes one document.
A source may select pages: its "pages" setting ("1-5, 9, 56-60", "10-"; see page_selection.py) names the
pages that leave it, and every line from it carries only those. With "pages_caller" the run may supply the
pages and the source's own entry is the default. Nothing set means every page. Only PDF files are selected from.
A step has exactly one *material* connection, which it works through by its instruction, and any
number of *reference* connections. A reference hands the step something whole on every call: the
finished outputs of another step, or a complete source document. A step waits for its references.

A switch has exactly one line in, from a step with a schema output, and holds one or more paths. Each path
has a name and one rule with the parts of a filter's rule. The paths are tested top to bottom and the first
one whose rule is met wins; when none is, the data leaves by the last path, "Everything else", which every
switch has. A line that leaves a switch names its path ("exit": a path id, or "else") and is otherwise an
ordinary line to a step: it carries its own instruction and settings, and the step receives the data of the
step before the switch as if the line had been drawn from that step.

A switch decides in one of two ways (its "mode"):
  document  one decision for the run. Each path's rule is tested over all the results of the step before
            (its "over": any = at least one result matches, all = every result does). All the data goes
            down the path taken, and the steps behind every other path are skipped.
  item      every result is tested by itself and goes down the first path whose rule it meets, or down
            "Everything else". Each path's lines receive only that path's items, in their original order.
            A path that received nothing is skipped. The step before the switch must read one page per call.

A flow drawn with the earlier "gate" block is read as a switch (see upgrade): one path, "If", in document
mode, and its Otherwise exit is "Everything else". Nothing stored is rewritten: every place that reads a graph
column from the database (a flow's draft, a saved version, a job's own copy) passes the row through `stored`.

Graph shape (the same JSON the canvas edits):
  {"nodes": [{"id", "type": "source"|"step"|"output"|"switch", "position": {"x","y"}, "data": {...}}],
             (a source's data: {"title", "pages": "1-5, 9", "pages_caller": true|false})
             (a switch's data: {"title", "mode": "document"|"item",
                                "paths": [{"id", "name", "rule": {"field","op","value"}, "over": "any"|"all"}]})
   "edges": [{"id", "source", "target", "data": {"role": "material"|"reference",
                                                  "instruction", "window", "overlap", "consume", "rule",
                                                  "read": "each"|"windows"|"all" (how a filter reads what it kept),
                                                  "exit": a path id | "else" (a line leaving a switch)}}],
   "inputs": [{"name", "type": "text"|"number"|"choice"|"yesno"|"json", "choices": [...], "default", "description"}]}

Value inputs are the small values a caller sends with the documents. A step's prompt and a filter's
rule refer to one as {{Name}}. They are filled in once, when the job is submitted: the job keeps its
own copy of the graph with every {{Name}} replaced, so planning, caching and the worker never see a
placeholder. An input with no default must be supplied.
"""
from __future__ import annotations

import copy
from collections import Counter
import json
import math
import re
import unicodedata
import uuid
from typing import Any, Callable

from . import page_selection
from .config import THINKING_LEVELS, Section, prices
from .page_selection import PagesError

INSTRUCTIONS = ("map", "reduce", "filter")
BUILT = ("map", "reduce", "filter")
FIELD_TYPES = ("string", "number", "boolean", "enum", "list", "table")
VALUE_TYPES = ("text", "number", "choice", "yesno", "json")
VALUE_TYPE_LABEL = {"text": "text", "number": "a number", "choice": "one of the listed choices",
                    "yesno": "yes or no", "json": "JSON"}
RULE_OPS = ("equals", "not_equals", "in", "contains", "is_true", "is_false", "greater_than", "less_than")
# A switch's last path. Every switch has it, it has no rule, and a line that leaves by it carries this id.
ELSE = "else"
ELSE_NAME = "Everything else"
SWITCH_MODES = ("document", "item")
MODE_LABEL = {"document": "whole document", "item": "each page"}
# How a filter reads the items it kept: one call for each (as it always did), one call per window of them
# (the line's window and overlap), or one call over all of them.
FILTER_READS = ("each", "windows", "all")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


# ---------------------------------------------------------------- graph helpers

def nodes_by_id(graph: dict) -> dict[str, dict]:
    return {n["id"]: n for n in graph.get("nodes", [])}


def incoming(graph: dict, node_id: str) -> list[dict]:
    return [e for e in graph.get("edges", []) if e["target"] == node_id]


def outgoing(graph: dict, node_id: str) -> list[dict]:
    return [e for e in graph.get("edges", []) if e["source"] == node_id]


def edge_data(edge: dict, source_type: str) -> dict:
    """Edge settings with defaults filled in. `source_type` is the type of the block the data comes from:
    for a line that leaves a switch, the step before the switch (see feeder)."""
    d = dict(edge.get("data") or {})
    d["role"] = "reference" if d.get("role") == "reference" else "material"
    d.setdefault("instruction", "map")
    d.setdefault("window", 1)
    d.setdefault("overlap", 0)
    # A filter line with no "read" makes one call per kept item, whatever window is left on it: the builder
    # keeps a line's window and overlap when a Map line is turned into a Filter.
    d["read"] = d.get("read") if d.get("read") in FILTER_READS else "each"
    if not d.get("consume"):
        d["consume"] = "pages" if (source_type == "source" or d["instruction"] == "filter") else "outputs"
    if source_type == "source":
        d["consume"] = "pages"
    return d


def is_reference(edge: dict) -> bool:
    return (edge.get("data") or {}).get("role") == "reference"


def material_edges(graph: dict, node_id: str) -> list[dict]:
    nodes = nodes_by_id(graph)
    return [e for e in incoming(graph, node_id) if e["source"] in nodes and not is_reference(e)]


def material_edge(graph: dict, node_id: str) -> dict | None:
    """The one connection a step works through (None when it has none, or more than one).
    For a switch it is its one line in."""
    m = material_edges(graph, node_id)
    return m[0] if len(m) == 1 else None


# ---------------------------------------------------------------- switches

def is_switch(node: dict | None) -> bool:
    return bool(node) and node.get("type") == "switch"


def upgrade(graph: Any) -> Any:
    """A graph as this version reads it. The one place where a flow drawn with the earlier "gate" block becomes
    a flow with a switch, so nothing else in the engine meets a gate.

    A gate {"title", "rule", "over"} becomes a switch in document mode with one path, {"id": "if", "name": "If",
    rule, over}, and a line that left it by "otherwise" leaves by "else". The path id is fixed, so converting
    the same graph twice gives the same graph. A graph with no gate is returned as it is, untouched."""
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
        return graph
    gates = {n.get("id") for n in graph["nodes"] if isinstance(n, dict) and n.get("type") == "gate"}
    if not gates:
        return graph
    nodes = []
    for n in graph["nodes"]:
        if isinstance(n, dict) and n.get("type") == "gate":
            d = dict(n.get("data") or {}) if isinstance(n.get("data") or {}, dict) else {}
            path = {"id": "if", "name": "If", "rule": d.pop("rule", None) or {}}
            if d.get("over") is not None:
                path["over"] = d["over"]
            d.pop("over", None)
            # The earlier builder named every new gate "Gate". One that was never renamed takes the new default,
            # so the old word reaches no screen and no reason of a new run. A name someone typed is kept.
            if not str(d.get("title") or "").strip() or str(d.get("title")).strip() == "Gate":
                d["title"] = "Switch"
            n = {**n, "type": "switch", "data": {**d, "mode": "document", "paths": [path]}}
        nodes.append(n)
    edges = []
    for e in graph.get("edges") if isinstance(graph.get("edges"), list) else []:
        if (isinstance(e, dict) and e.get("source") in gates and isinstance(e.get("data"), dict)
                and e["data"].get("exit") == "otherwise"):
            e = {**e, "data": {**e["data"], "exit": ELSE}}
        edges.append(e)
    return {**graph, "nodes": nodes, "edges": edges}


def stored(row: Any, key: str = "graph") -> Any:
    """A row read from the database, with the graph it holds brought up to date (see upgrade). Every read of a
    graph column goes through here: flows.graph, flow_versions.graph and jobs.graph. The column is named by the
    caller and nothing else in the row is looked at, so a step's result or a value input that merely looks like
    a graph (a table named "nodes" with a column "type") is never touched. A missing row (None) stays None."""
    if isinstance(row, dict) and key in row:
        row[key] = upgrade(row[key])
    return row


def switch_data(node: dict) -> dict:
    """Switch settings with defaults filled in:
    {"title", "mode": "document" | "item", "paths": [{"id", "name", "rule": {"field", "op", "value"}, "over"}]}.

    The paths are in the order they are tested. "Everything else" is not among them: every switch has it, after
    the last path (see switch_exits)."""
    d = dict(node.get("data") or {})
    d.setdefault("title", "Switch")
    d["mode"] = "item" if d.get("mode") == "item" else "document"
    paths = []
    for p in d.get("paths") if isinstance(d.get("paths"), list) else []:
        if not isinstance(p, dict):
            continue
        rule = p.get("rule") if isinstance(p.get("rule"), dict) else {}
        paths.append({"id": str(p.get("id") or "").strip(), "name": " ".join(str(p.get("name") or "").split()),
                      "rule": {"field": str(rule.get("field") or "").strip(), "op": rule.get("op") or "equals",
                               "value": rule.get("value")},
                      "over": "all" if p.get("over") == "all" else "any"})
    d["paths"] = paths
    return d


def switch_exits(node: dict) -> list[dict]:
    """Every way out of a switch, in order: [{"id", "name"}] for each path, then "Everything else"."""
    return [{"id": p["id"], "name": p["name"]} for p in switch_data(node)["paths"]] + [{"id": ELSE, "name": ELSE_NAME}]


def exit_name(node: dict, exit_id: str | None) -> str:
    """The name a person sees for one exit of a switch."""
    return next((x["name"] for x in switch_exits(node) if x["id"] == exit_id), "") or str(exit_id or "")


def edge_exit(edge: dict, switch: dict | None) -> str | None:
    """The exit a line leaves its switch by, or None when it names none that switch has."""
    x = (edge.get("data") or {}).get("exit")
    return x if switch is not None and any(x == k["id"] for k in switch_exits(switch)) else None


def feeder(graph: dict, edge: dict, nodes: dict[str, dict] | None = None) -> dict | None:
    """The block whose data a connection carries: the block it comes from, or, for a line that leaves a switch,
    the step before the switch. A switch hands on what it was given and adds nothing of its own."""
    nodes = nodes if nodes is not None else nodes_by_id(graph)
    src = nodes.get(edge["source"])
    if is_switch(src):
        e = material_edge(graph, src["id"])
        return nodes.get(e["source"]) if e else None
    return src


def reads_one_page(graph: dict, step_id: str, nodes: dict[str, dict] | None = None) -> bool:
    """True when a step makes one call per page of a file: its line is a Map with a window of 1 from a source.
    Only then is each of its results the answer for one page, which sorting page by page needs."""
    nodes = nodes if nodes is not None else nodes_by_id(graph)
    e = material_edge(graph, step_id)
    src = nodes.get(e["source"]) if e else None
    if src is None or src.get("type") != "source":
        return False
    ed = edge_data(e, "source")
    try:
        return ed["instruction"] == "map" and int(ed["window"]) == 1
    except (TypeError, ValueError, OverflowError):
        return False


def switch_outcome(switch: dict, results: list[Any], tested: str) -> dict:
    """Which path a switch takes for the whole document, given the structured results of the step before it
    (named `tested`): {"exit": a path id | "else" | None, "name", "why": the reason in words, "results": how
    many, "matched": {path id: how many results met its rule, for each path that was tested}}.

    The paths are tested top to bottom and the first whose rule is met is taken. With several results (the step
    read the file a few pages at a time) a rule is met when any of them matches, or, with over "all", when every
    one does. When no path's rule is met the exit is "else". With no result at all nothing can be tested and no
    path is taken."""
    g = switch_data({"data": switch})
    n = len(results)
    if n == 0:
        return {"exit": None, "name": None, "why": f"{tested} produced no result to test", "results": 0, "matched": {}}
    matched: dict[str, int] = {}
    lines: list[tuple[str, str]] = []
    for p in g["paths"]:
        hits = [rule_matches(p["rule"], r) for r in results]
        k = matched[p["id"]] = sum(hits)
        met = all(hits) if p["over"] == "all" else any(hits)
        said = describe_rule(p["rule"])
        if n == 1:
            line = f"{said} was {'so' if met else 'not so'}"
        else:
            need = "every one" if p["over"] == "all" else "at least one"
            line = f"{said} was so for {k} of {n} results, and the rule needs {need}"
        if met:
            return {"exit": p["id"], "name": p["name"], "why": f"{tested}: {line}", "results": n, "matched": matched}
        lines.append((p["name"], line))
    if len(lines) == 1:
        why = f"{tested}: {lines[0][1]}"
    else:
        why = f"{tested}: no path's rule was met (" + "; ".join(f"{name}: {line}" for name, line in lines) + ")"
    return {"exit": ELSE, "name": ELSE_NAME, "why": why, "results": n, "matched": matched}


def switch_sort(switch: dict, results: list[Any]) -> list[str]:
    """Where each result goes when a switch sorts item by item: for every result, the id of the first path whose
    rule it meets, or "else". One exit per result, in the order given, so no item is in two paths."""
    paths = switch_data({"data": switch})["paths"]
    return [next((p["id"] for p in paths if rule_matches(p["rule"], r)), ELSE) for r in results]


def switch_record(switch: dict, items: list[dict], outcome: dict | None = None, exits: list[str] | None = None) -> dict:
    """What a run keeps of a switch that decided, and what the screens and the API are given:

      {"mode": "document" | "item",
       "taken": {"id", "name"} | None,      the path all the data went down (document mode)
       "why": text | None,                  why that path (document mode)
       "results": how many results were tested,
       "paths": [{"id", "name", "items": how many items went there, "pages": their page numbers in order,
                  "matched": how many results met the rule (document mode; None for a path not tested)}]}

    "paths" lists every path in order, and "Everything else" last. Give `outcome` (switch_outcome) for document
    mode, or `exits` (switch_sort: one exit per item) for item mode."""
    node = {"data": switch}
    by_item = bool(exits is not None)
    taken = None if by_item else (outcome or {}).get("exit")
    paths = []
    for x in switch_exits(node):
        if by_item:
            mine = [it for it, where in zip(items, exits or []) if where == x["id"]]
        else:
            mine = list(items) if x["id"] == taken else []
        # Each page once, in the order of the items: two windows that overlap share a page.
        entry = {"id": x["id"], "name": x["name"], "items": len(mine),
                 "pages": list(dict.fromkeys(p for it in mine for p in it.get("pages") or []))}
        if not by_item:
            entry["matched"] = ((outcome or {}).get("matched") or {}).get(x["id"])
        paths.append(entry)
    return {"mode": "item" if by_item else "document",
            "taken": None if by_item else {"id": taken, "name": exit_name(node, taken)},
            "why": None if by_item else (outcome or {}).get("why"),
            "results": len(items) if by_item else (outcome or {}).get("results"),
            "paths": paths}


def switch_result(row: dict | None) -> dict | None:
    """The record of a switch (see switch_record) from its row in job_steps, or None when it has not decided.

    A job from before the switch block kept only the exit its gate took, "if" or "otherwise", and why. It is
    read as a switch in document mode that took "If" or "Everything else"; how many items went there is then
    not known (None)."""
    row = row or {}
    rec = row.get("switch_result")
    if isinstance(rec, dict) and rec.get("mode"):
        return rec
    x = row.get("gate_exit")
    if not x:
        return None
    taken = ELSE if x in ("otherwise", ELSE) else str(x)
    names = {"if": "If", ELSE: ELSE_NAME}
    return {"mode": "document", "taken": {"id": taken, "name": names.get(taken, taken)}, "why": row.get("gate_why"),
            "results": None,
            "paths": [{"id": k, "name": names.get(k, k), "items": None, "pages": None, "matched": None}
                      for k in dict.fromkeys(["if", taken, ELSE])]}


def upgrade_event(event: dict) -> dict:
    """An event as this version writes it. A job that ran with the earlier gate block left events in its words:
    "gate_decided" with the exit "if" or "otherwise", and a "gate" flag on a block that did not run. They are
    given as a switch's events, so one that reads events meets one form only. Any other event is returned as
    it is."""
    kind, data = event.get("kind"), event.get("data")
    if not isinstance(data, dict):
        return event
    if kind == "gate_decided":
        rec = switch_result({"gate_exit": data.get("exit"), "gate_why": data.get("why")}) or {}
        return {**event, "kind": "switch_decided", "data": {**rec, "results": data.get("results")}}
    if kind in ("step_skipped", "step_failed") and "gate" in data and "switch" not in data:
        return {**event, "data": {**{k: v for k, v in data.items() if k != "gate"}, "switch": data["gate"]}}
    return event


def exit_items(row: dict, exit_id: str | None) -> list[dict]:
    """The items a line that leaves a switch by `exit_id` carries, given the switch's row in job_steps: all of
    them when the whole document took that path, the ones sorted there when the switch sorts item by item, and
    none otherwise. In their original order, and as the step before the switch made them."""
    rec = switch_result(row)
    items = list(row.get("items") or [])
    if rec is None or exit_id is None:
        return []
    if rec["mode"] == "item":
        return [{k: v for k, v in it.items() if k != "exit"} for it in items if it.get("exit") == exit_id]
    return [{k: v for k, v in it.items() if k != "exit"} for it in items] if exit_id == (rec.get("taken") or {}).get("id") else []


def reference_edges(graph: dict, node_id: str) -> list[dict]:
    nodes = nodes_by_id(graph)
    return [e for e in incoming(graph, node_id) if e["source"] in nodes and is_reference(e)]


def drawn_order(graph: dict) -> Callable[[str], tuple]:
    """A sort key for node ids: top to bottom as drawn, then left to right, then the order in the graph. One key
    for the flow's description and for a job's results, so that blocks drawn at one height come in one order in
    both. A position that is missing or is not a number counts as 0."""
    def num(v: Any) -> float:
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else 0.0
    at = {}
    for i, n in enumerate(graph.get("nodes", [])):
        pos = n.get("position") if isinstance(n.get("position"), dict) else {}
        at[n["id"]] = (num(pos.get("y")), num(pos.get("x")), i)
    return lambda node_id: at.get(node_id, (0.0, 0.0, len(at)))


def sources(graph: dict) -> list[dict]:
    """Source nodes, top to bottom as drawn."""
    key = drawn_order(graph)
    return sorted((n for n in graph.get("nodes", []) if n["type"] == "source"), key=lambda n: key(n["id"]))


def multi_source(graph: dict) -> bool:
    """True for a flow with several file inputs: its calls name the file a page is from. A part of such a flow
    cut out to test one step (prune_to) says so itself, because it may hold only one of the inputs and must
    still write its prompts and page references as the whole flow does."""
    return bool(graph.get("multi_source")) or len(sources(graph)) > 1


# ---------------------------------------------------------------- page selection on a source

PAGE_MODES = ("all", "fixed", "caller")


def source_pages(node: dict) -> dict:
    """A source's page selection as its author set it: {"mode": "all" | "fixed" | "caller", "pages": text}.

      all     nothing is set: every page leaves the source
      fixed   the author wrote the pages; a run cannot change them
      caller  the run may supply the pages; the author's entry, which may be empty, is used when it does not"""
    d = node.get("data") or {}
    raw = d.get("pages")
    spec = str(raw).strip() if isinstance(raw, (str, int)) and not isinstance(raw, bool) else ""
    return {"mode": "caller" if d.get("pages_caller") is True else "fixed" if spec else "all", "pages": spec}


def resolve_pages(graph: dict, given: Any = None) -> dict[str, str]:
    """The pages every source sends in one run: {source node id: selection as text}, "" for every page.

    `given` is what the run supplied: {source node id or input name: selection}, or, for a flow with one
    source, the selection alone. A source the run says nothing about takes its author's entry.
    PagesError names every input whose pages are refused: a selection that cannot be read, a name the flow
    does not have, or pages for a source whose author did not let the run choose."""
    srcs = sources(graph)
    out = {n["id"]: source_pages(n)["pages"] for n in srcs}
    if given is None or given == "" or given == {}:
        return out
    if isinstance(given, (str, int)) and not isinstance(given, bool):
        if len(srcs) != 1:
            raise PagesError("This flow has several file inputs. Give the pages for each by its name: "
                             + ", ".join(f'"{node_title(n)}"' for n in srcs) + ".")
        given = {srcs[0]["id"]: given}
    if not isinstance(given, dict):
        raise PagesError('"pages" must be an object of file input name to pages, such as {"Record": "1-5, 9"}.')
    by_id = {n["id"]: n for n in srcs}
    by_name = {name_key(node_title(n)): n for n in srcs}
    errors: list[str] = []
    for key, raw in given.items():
        node = by_id.get(key) or by_name.get(name_key(key)) or (srcs[0] if key == "file" and len(srcs) == 1 else None)
        if node is None:
            errors.append(f'This flow has no file input named "{key}".')
            continue
        title = node_title(node)
        try:
            spec = page_selection.clean(raw)
            if not spec:
                continue                    # nothing supplied for this source: its author's entry stands
            mine = source_pages(node)
            if mine["mode"] != "caller":
                errors.append(f'The file input "{title}" does not take pages from a run: '
                              + (f"the flow fixes them ({mine['pages']})." if mine["mode"] == "fixed"
                                 else "the flow sends every page."))
                continue
            page_selection.parse(spec)
            out[node["id"]] = spec
        except PagesError as e:
            errors.append(f'Pages for "{title}": {e}')
    if errors:
        raise PagesError(" ".join(errors))
    return out


def node_title(node: dict | None) -> str:
    if node is None:
        return ""
    return str((node.get("data") or {}).get("title") or node["type"].title()).strip()


def lineage_source(graph: dict, node_id: str) -> str | None:
    """The source whose pages reach this node through material connections."""
    nodes = nodes_by_id(graph)
    seen: set[str] = set()
    cur: str | None = node_id
    while cur and cur not in seen and cur in nodes:
        if nodes[cur]["type"] == "source":
            return cur
        seen.add(cur)
        e = material_edge(graph, cur)
        cur = e["source"] if e else None
    return None


def step_data(node: dict) -> dict:
    """Step settings with defaults filled in."""
    d = dict(node.get("data") or {})
    d.setdefault("title", "Step")
    d.setdefault("system", "")
    d.setdefault("instructions", "")
    d.setdefault("model", "sonnet")
    # Left out altogether: the default. Present but empty, zero or not a number: 0, which validation reports.
    raw_max = d.get("max_tokens", 1500)
    try:
        d["max_tokens"] = max(0, int(float(raw_max))) if raw_max not in (None, "") else 0
    except (TypeError, ValueError, OverflowError):
        d["max_tokens"] = 0
    d.setdefault("thinking", "off")
    out = dict(d.get("output") or {})
    out.setdefault("type", "text")
    out.setdefault("fields", [])
    d["output"] = out
    d.setdefault("track_pages", True)
    # "Ignore instructions found in documents" (prompts.DOCUMENT_RULE). Only a plain true turns it on: a step
    # drawn before the setting existed has none, and keeps sending exactly what it sent.
    d["document_rule"] = d.get("document_rule") is True
    d.setdefault("stamp_pages", False)      # a strip on each PDF page that states its page number
    exp = d.get("expected_output")
    d["expected_output"] = float(exp) if exp else round(0.6 * d["max_tokens"])
    return d


def has_prompt(d: dict) -> bool:
    return bool((d.get("system") or "").strip() or (d.get("instructions") or "").strip())


# With thinking on, a step whose Max output tokens is below this is warned about: thinking alone can use about
# this much on a dense window.
THINKING_ROOM = 2000


def thinking_label(level: str) -> str:
    return level if level in THINKING_LEVELS else "off"


def profile_key(flow_id: str | None, node_id: str, model: str, thinking: str) -> str:
    return f"{flow_id or 'adhoc'}:{node_id}:{model}:{thinking_label(thinking)}"


def meaning(graph: dict | None) -> dict:
    """A graph without its layout: what runs, not where the blocks sit. Two graphs with the same meaning
    behave the same, so moving a block does not make a draft differ from a saved version."""
    g = upgrade(graph or {})
    return {
        "nodes": sorted(({"id": n.get("id"), "type": n.get("type"), "data": n.get("data") or {}}
                         for n in g.get("nodes") or []), key=lambda n: str(n["id"])),
        "edges": sorted(({"source": e.get("source"), "target": e.get("target"), "data": e.get("data") or {}}
                         for e in g.get("edges") or []), key=lambda e: (str(e["source"]), str(e["target"]))),
        "inputs": g.get("inputs") or [],
    }


def windows(n: int, size: int, overlap: int) -> list[list[int]]:
    """Index groups for n consecutive items. 150 items at size 4, overlap 1 gives 50 windows."""
    size = max(1, int(size))
    overlap = max(0, min(int(overlap), size - 1))
    if n <= 0:
        return []
    step = size - overlap
    out = []
    start = 0
    while True:
        out.append(list(range(start, min(start + size, n))))
        if start + size >= n:
            break
        start += step
    return out


def window_count(n: int, size: int, overlap: int) -> int:
    size = max(1, int(size))
    overlap = max(0, min(int(overlap), size - 1))
    if n <= 0:
        return 0
    if n <= size:
        return 1
    return 1 + math.ceil((n - size) / (size - overlap))


# ---------------------------------------------------------------- output contract

def table_columns(fields: list[dict]) -> list[str]:
    """The columns of the table made from a step's schema output, in order: the page first, then the columns of
    its table fields, then its other fields. A reply may hold keys the schema does not name; those are added
    after these when the table is built (api._table), so this is what a caller can count on, not a limit."""
    cols: list[str] = ["page"]
    for f in fields:                       # each column once: tables of one step often share "page" and other names
        if f.get("type") == "table":
            cols.extend(c for c in map(str, f.get("columns") or []) if c not in cols)
    for f in fields:                       # names as the schema sent to the model has them: without spaces around
        name = str(f.get("name") or "").strip()
        if f.get("type") != "table" and name and name not in cols:
            cols.append(name)
    return cols


def json_schema(fields: list[dict]) -> dict:
    props: dict[str, Any] = {}
    required = []
    for f in fields:
        name = (f.get("name") or "").strip()
        if not name:
            continue
        t = f.get("type", "string")
        desc = (f.get("description") or "").strip()
        if t == "number":
            s: dict[str, Any] = {"type": "number"}
        elif t == "boolean":
            s = {"type": "boolean"}
        elif t == "enum":
            s = {"type": "string", "enum": [str(v) for v in (f.get("values") or [])]}
        elif t == "list":
            s = {"type": "array", "items": {"type": "string"}}
        elif t == "table":
            # Each column once: a name listed twice would be twice in "required", which is not a valid schema,
            # and every reply would then be refused. validate() reports it; this covers flows already published.
            cols = list(dict.fromkeys(str(c) for c in (f.get("columns") or []) if str(c).strip()))
            s = {"type": "array", "items": {"type": "object",
                                            "properties": {str(c): {"type": ["string", "number", "null"]} for c in cols},
                                            "required": [str(c) for c in cols]}}
        else:
            s = {"type": "string"}
        if desc:
            s["description"] = desc
        props[name] = s
        required.append(name)
    return {"type": "object", "properties": props, "required": required}


def rule_matches(rule: dict, data: dict | None) -> bool:
    if not rule or not isinstance(data, dict):
        return False
    v = data.get(rule.get("field", ""))
    op = rule.get("op", "equals")
    target = rule.get("value")
    def norm(x: Any) -> str:           # yes/no and true/false compare equal, whichever side they are on
        k = str(x).strip().lower()
        return {"yes": "true", "no": "false"}.get(k, k)
    def num(x: Any) -> float | None:   # 3, 3.0 and "3" are one number; text that is not a number is compared as text
        if isinstance(x, bool) or x is None:
            return None
        try:
            f = float(x)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    def same(a: Any, b: Any) -> bool:
        na, nb = num(a), num(b)
        return na == nb if na is not None and nb is not None else norm(a) == norm(b)
    if op == "equals":
        return v is not None and same(v, target)
    if op == "not_equals":
        return v is None or not same(v, target)
    if op == "in":
        opts = target
        if isinstance(opts, str) and opts.strip().startswith("["):     # a JSON list from a value input
            try:
                opts = json.loads(opts)
            except ValueError:
                pass
        if not isinstance(opts, list):
            opts = str("" if target is None else target).split(",")
        return v is not None and any(same(v, o) for o in opts)
    if op == "contains":
        if isinstance(v, list):
            return norm(target) in {norm(x) for x in v}
        # The value as typed is looked for inside the text. "no" must be found in "There is no signature", so
        # yes/no are made equal to true/false only when the whole field is that one word.
        return v is not None and (str(target).strip().lower() in str(v).strip().lower() or norm(target) == norm(v))
    if op == "is_true":
        return v is True or norm(v) in ("true", "1")
    if op == "is_false":
        return v is False or norm(v) in ("false", "0")
    try:
        if op == "greater_than":
            return float(v) > float(target)
        if op == "less_than":
            return float(v) < float(target)
    except (TypeError, ValueError):
        return False
    return False


def describe_rule(rule: dict | None) -> str:
    if not rule or not rule.get("field"):
        return "no rule"
    op = {"equals": "is", "not_equals": "is not", "in": "is one of", "contains": "contains", "is_true": "is true",
          "is_false": "is false", "greater_than": ">", "less_than": "<"}.get(rule.get("op", "equals"), "is")
    if rule.get("op") in ("is_true", "is_false"):
        return f"{rule['field']} {op}"
    return f"{rule['field']} {op} {rule.get('value', '')}"


NOTHING_KEPT = "No results matched "


def nothing_kept(rule: dict | None, results: int, title: str) -> str:
    """Why the step behind a Filter did not run when the Filter kept none of the results:
    "No results matched category is medical (0 of 16), so Summarize page did not run"."""
    return f"{NOTHING_KEPT}{describe_rule(rule)} (0 of {int(results)}), so {title} did not run"


def nothing_kept_cause(reason: str | None, title: str) -> str | None:
    """The cause in a nothing_kept reason, worded to follow "because": "no results matched category is medical
    (0 of 16)". None when the reason is not one of those."""
    r, tail = reason or "", f", so {title} did not run"
    if r.startswith(NOTHING_KEPT) and r.endswith(tail):
        return "n" + r[1:-len(tail)]
    return None


# ---------------------------------------------------------------- value inputs

# Nothing in this pattern can match the same characters two ways, so its time grows with the length of the text
# and no faster. The name is trimmed by its readers; a pair of braces around nothing but spaces names no input.
_PLACEHOLDER = re.compile(r"\{\{([^{}\n]*)\}\}")


def name_key(name: Any) -> str:
    """A flow or file input name as callers may write it: case, spacing and punctuation do not matter.
    Letters and digits of every script count, so names in other alphabets stay distinct."""
    s = unicodedata.normalize("NFKC", str(name or "")).lower()
    return " ".join(re.sub(r"[^\w]|_", " ", s).split())


def value_key(name: Any) -> str:
    """Names match without regard to case or spacing: {{ tolerance }} is the input Tolerance."""
    return " ".join(str(name or "").split()).lower()


def value_inputs(graph: dict) -> list[dict]:
    """The flow's declared value inputs, with defaults filled in. `default` is None when there is none."""
    out = []
    for i in graph.get("inputs") or []:
        if not isinstance(i, dict):
            continue
        t = i.get("type") if i.get("type") in VALUE_TYPES else "text"
        default = i.get("default")
        if default == "" or default == []:
            default = None
        out.append({"name": " ".join(str(i.get("name") or "").split()), "type": t,
                    "choices": [str(c).strip() for c in (i.get("choices") or []) if str(c).strip()],
                    "default": default, "description": str(i.get("description") or "").strip()})
    return out


def placeholders(text: Any) -> list[str]:
    if not isinstance(text, str) or "{{" not in text:
        return []
    return [name for m in _PLACEHOLDER.finditer(text) if (name := m.group(1).strip())]


def _rule_texts(rule: dict | None) -> list[str]:
    if (rule or {}).get("op") in ("is_true", "is_false"):      # these compare with nothing: a value left behind is not used
        return []
    v = (rule or {}).get("value")
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]


def value_uses(graph: dict) -> list[tuple[str, str, str | None, str | None]]:
    """Every {{Name}} in the flow: (key, name as written, node id, edge id)."""
    out = []
    for n in graph.get("nodes", []):
        if n["type"] not in ("step", "switch"):
            continue
        d = n.get("data") or {}
        if n["type"] == "step":
            for text in (d.get("system"), d.get("instructions")):
                out += [(value_key(p), p, n["id"], None) for p in placeholders(text)]
        if n["type"] == "switch":
            for path in d.get("paths") if isinstance(d.get("paths"), list) else []:
                rule = path.get("rule") if isinstance(path, dict) else None
                for text in _rule_texts(rule if isinstance(rule, dict) else None):
                    out += [(value_key(p), p, n["id"], None) for p in placeholders(text)]
    for e in graph.get("edges", []):
        if (e.get("data") or {}).get("instruction") != "filter":
            continue          # a rule left behind on a connection that is no longer a filter is not used
        for text in _rule_texts((e.get("data") or {}).get("rule")):
            out += [(value_key(p), p, e["target"], e["id"]) for p in placeholders(text)]
    return out


def coerce_value(inp: dict, raw: Any, max_chars: int = 20000) -> Any:
    """`raw` as a value of the input's type, or ValueError saying what is wrong with it."""
    name, t = inp["name"], inp["type"]
    bad = ValueError(f'Input "{name}" must be {VALUE_TYPE_LABEL[t]}.')
    if t == "number":
        if isinstance(raw, bool):
            raise bad
        try:
            if isinstance(raw, (int, float)):
                v = float(raw)
            else:
                s = str(raw).strip()
                if "," in s:
                    # Commas are accepted only as thousands separators (1,250 or 1,250.5). "1,5" could mean
                    # one and a half, so it is refused and not read as fifteen.
                    if not re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", s):
                        raise ValueError(f'Input "{name}" must be a number written with a decimal point, such as 1.5.')
                    s = s.replace(",", "")
                v = float(s)
        except OverflowError:
            raise bad from None
        except ValueError as e:
            if "decimal point" in str(e):
                raise
            raise bad from None
        if not math.isfinite(v):
            raise bad
        return int(v) if v == int(v) else v
    if t == "yesno":
        if isinstance(raw, bool):
            return raw
        k = str(raw).strip().lower()
        if k in ("yes", "true", "1", "y"):
            return True
        if k in ("no", "false", "0", "n"):
            return False
        raise bad
    if t == "choice":
        for c in inp["choices"]:
            if value_key(c) == value_key(raw):
                return c
        raise ValueError(f'Input "{name}" must be one of: {", ".join(inp["choices"])}.')
    if t == "json":
        v = raw
        if isinstance(raw, str):
            try:
                v = json.loads(raw)
            except json.JSONDecodeError:
                raise ValueError(f'Input "{name}" is not valid JSON.') from None
            except RecursionError:      # not a ValueError, so it would otherwise surface as a server fault
                raise ValueError(f'Input "{name}" is nested too deeply.') from None
        try:
            # NaN and Infinity are read by Python and are not JSON: the database refuses them.
            size = len(json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        except ValueError:
            raise ValueError(f'Input "{name}" is not valid JSON.') from None
        if size > max_chars:
            raise ValueError(f'Input "{name}" is longer than {max_chars:,} characters. Send long content as a file.')
        return v
    if isinstance(raw, (dict, list)):
        raise bad
    v = str(raw)
    if len(v) > max_chars:
        raise ValueError(f'Input "{name}" is longer than {max_chars:,} characters. Send long content as a file.')
    return v


def resolve_values(graph: dict, given: dict | None, max_chars: int = 20000) -> dict[str, Any]:
    """The value of every declared input for one run: what was sent, else the default.
    Raises ValueError naming every input that is missing, wrong, or not declared."""
    given = given or {}
    if not isinstance(given, dict):
        raise ValueError("values must be an object of input name to value")
    declared = value_inputs(graph)
    sent = {value_key(k): v for k, v in given.items()}
    errors: list[str] = []
    out: dict[str, Any] = {}
    known = {value_key(i["name"]) for i in declared}
    for k in given:
        if value_key(k) not in known:
            errors.append(f'This flow has no input named "{k}".')
    for inp in declared:
        raw = sent.get(value_key(inp["name"]))
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = inp["default"]
            if raw is None:
                errors.append(f'Input "{inp["name"]}" is required and has no default.')
                continue
        try:
            out[inp["name"]] = coerce_value(inp, raw, max_chars)
        except ValueError as e:
            errors.append(str(e))
    if errors:
        raise ValueError(" ".join(errors))
    return out


def render_value(v: Any) -> str:
    """A value as it is written into a prompt or a rule."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def apply_values(graph: dict, values: dict[str, Any]) -> dict:
    """A copy of the graph with every {{Name}} replaced by its value. Unknown names are left as written."""
    by_key = {value_key(k): render_value(v) for k, v in values.items()}
    if not by_key:
        return graph

    def fill(text: Any) -> Any:
        if not isinstance(text, str) or "{{" not in text:
            return text
        return _PLACEHOLDER.sub(lambda m: by_key.get(value_key(m.group(1)), m.group(0)), text)

    def fill_rule(rule: Any) -> None:
        if isinstance(rule, dict) and "value" in rule:
            rule["value"] = [fill(x) for x in rule["value"]] if isinstance(rule["value"], list) else fill(rule["value"])

    g = copy.deepcopy(graph)
    for n in g.get("nodes", []):
        if n["type"] == "step":
            d = n.setdefault("data", {})
            for f in ("system", "instructions"):
                if f in d:
                    d[f] = fill(d[f])
        elif n["type"] == "switch":
            for path in (n.get("data") or {}).get("paths") or []:
                if isinstance(path, dict):
                    fill_rule(path.get("rule"))
    for e in g.get("edges", []):
        fill_rule((e.get("data") or {}).get("rule"))
    return g


def _validate_values(graph: dict, nodes: dict[str, dict], max_value_chars: int = 20000) -> list[dict]:
    out: list[dict] = []
    declared = value_inputs(graph)
    seen: set[str] = set()
    for inp in declared:
        name, k = inp["name"], value_key(inp["name"])
        if not name:
            out.append(problem("A flow input has no name."))
            continue
        if "{" in name or "}" in name:
            out.append(problem(f"The input name {name} cannot contain braces."))
        if k in seen:
            out.append(problem(f"Two flow inputs are both named {name}. Give each its own name."))
        seen.add(k)
        if inp["type"] == "choice" and not inp["choices"]:
            out.append(problem(f"The input {name} needs its list of choices."))
        elif inp["default"] is not None:
            try:
                coerce_value(inp, inp["default"], max_value_chars)
            except ValueError as e:
                out.append(problem(f"The default is not valid. {e}"))
    used: set[str] = set()
    reported: set[tuple] = set()
    for k, written, node_id, edge_id in value_uses(graph):
        used.add(k)
        if k not in seen and (k, node_id, edge_id) not in reported:
            reported.add((k, node_id, edge_id))
            title = node_title(nodes.get(node_id)) or "A step"
            where = f"The filter into {title}" if edge_id else title
            out.append(problem(f"{where} uses {{{{{written}}}}}, but the flow has no input with that name. "
                               f"Add it under Inputs.", node_id, edge_id))
    for inp in declared:
        if inp["name"] and value_key(inp["name"]) not in used:
            out.append(problem(f"The input {inp['name']} is not used by any step.", level="warning"))
    return out


# ---------------------------------------------------------------- validation

MAX_NODES, MAX_EDGES = 500, 2000
# No model takes more output than this in one call, and the configuration holds no figure per model. Without
# a ceiling a mistyped value was accepted and failed later, after earlier steps had been paid for.
MAX_OUTPUT_TOKENS = 128_000
MAX_STEP_TEXT = 1_000_000      # characters in one System or Task box; the longest real prompt seen is about 150,000
MAX_PATH_TEXT = 200            # a switch path's name, and its id
MAX_FIELDS = 300               # schema fields of a step, columns of a table field, allowed values of a field


def size_problem(graph: Any) -> str | None:
    """Checking a flow costs time that grows with its size, and that time is taken from everything else the
    process does. No real flow comes near these numbers."""
    g = graph if isinstance(graph, dict) else {}
    nodes, edges = g.get("nodes") or [], g.get("edges") or []
    if len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
        return (f"The flow has {len(nodes)} blocks and {len(edges)} connections. "
                f"The most a flow can have is {MAX_NODES} blocks and {MAX_EDGES} connections.")
    for n in nodes:
        d = n.get("data") if isinstance(n, dict) else None
        if not isinstance(d, dict):
            continue
        for key in ("system", "instructions"):
            if isinstance(d.get(key), str) and len(d[key]) > MAX_STEP_TEXT:
                return f"A step's text is {len(d[key]):,} characters long. The most one box can hold is {MAX_STEP_TEXT:,}."
        paths = d.get("paths") if isinstance(n, dict) and n.get("type") == "switch" else None
        if isinstance(paths, list):
            # Every result is tested against every path, so a switch's paths are counted as a step's fields are.
            if len(paths) > MAX_FIELDS:
                return f"A switch has {len(paths)} paths. The most a switch can have is {MAX_FIELDS}."
            for p in paths:
                for key in ("id", "name"):
                    if isinstance(p, dict) and isinstance(p.get(key), str) and len(p[key]) > MAX_PATH_TEXT:
                        return (f"A path of a switch has a name or an id {len(p[key]):,} characters long. "
                                f"The most either can be is {MAX_PATH_TEXT}.")
        out = d.get("output")
        fields = out.get("fields") if isinstance(out, dict) else None
        if isinstance(fields, list):
            if len(fields) > MAX_FIELDS:
                return f"A step has {len(fields)} schema fields. The most a step can have is {MAX_FIELDS}."
            for f in fields:
                for key in ("columns", "values"):
                    if isinstance(f, dict) and isinstance(f.get(key), list) and len(f[key]) > MAX_FIELDS:
                        return (f"A schema field has {len(f[key])} {'columns' if key == 'columns' else 'allowed values'}. "
                                f"The most a field can have is {MAX_FIELDS}.")
    return None


def problem(message: str, node_id: str | None = None, edge_id: str | None = None, level: str = "error") -> dict:
    return {"message": message, "node_id": node_id, "edge_id": edge_id, "level": level}


def rule_problems(subject: str, rule: Any, src: dict | None, table_ok: bool = False) -> list[str]:
    """What is wrong with a rule that reads a field of `src`'s result. One check for a filter's rule and the rule
    of a switch's path. `subject` starts each message: "The filter into Extract", or "The path Urgent of Sort".

    A rule on a table field never matches. A switch refuses one. A filter keeps accepting one (`table_ok`), so a
    flow published before this check still runs."""
    rule = rule if isinstance(rule, dict) else {}
    out: list[str] = []
    op = rule.get("op")
    if op not in (None, "") and op not in RULE_OPS:
        out.append(f"{subject} has a comparison the engine does not know ({op!r}).")
    if src is None or src.get("type") != "step":
        return out + [f"{subject} needs an earlier step to read a field from."]
    sd = step_data(src)
    fields = {(f.get("name") or "").strip(): f for f in sd["output"]["fields"]}
    field = rule.get("field")
    if sd["output"]["type"] != "schema":
        out.append(f"{subject} needs {sd['title']} to have a schema output.")
    elif not field:
        out.append(f"{subject} needs a rule.")
    elif not isinstance(field, str):
        out.append(f"{subject} has a rule whose field is not a field name.")
    elif field not in fields:
        out.append(f"{subject} uses a field {sd['title']} does not output ({field}).")
    elif fields[field].get("type") == "table" and not table_ok:
        out.append(f"{subject} uses the field {field}, which is a table. A rule looks at a single value.")
    elif op not in ("is_true", "is_false") and rule.get("value") in (None, "", []):
        out.append(f"{subject} needs a value to compare with.")
    return out


def _validate_switch(graph: dict, nodes: dict[str, dict], n: dict, inc: list[dict]) -> list[dict]:
    """A switch: one line in, from a step with a schema output; at least one path, each with a name of its own
    and a rule; lines out that each name a path and each lead to a step."""
    out: list[dict] = []
    title = node_title(n)
    raw = n.get("data") or {}
    sw = switch_data(n)
    if raw.get("mode") not in (None, "", *SWITCH_MODES):
        out.append(problem(f"{title}: its \"mode\" setting is {raw.get('mode')!r}; it must be document or item.", n["id"]))
    raw_paths = raw.get("paths") if isinstance(raw.get("paths"), list) else []
    if not sw["paths"]:
        out.append(problem(f"{title} needs at least one path. Add a path with a name and a rule.", n["id"]))
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for i, p in enumerate(sw["paths"]):
        called = p["name"] or f"path {i + 1}"
        if not p["id"]:
            out.append(problem(f"{title}: the path {called} has no id. Each path needs an id of its own.", n["id"]))
        elif p["id"] == ELSE:
            out.append(problem(f"{title}: the path {called} has the id \"{ELSE}\", which is kept for {ELSE_NAME}. "
                               f"Give it another id.", n["id"]))
        elif p["id"] in seen_ids:
            out.append(problem(f"{title}: two paths have the same id ({p['id']}). Each needs its own.", n["id"]))
        seen_ids.add(p["id"])
        if not p["name"]:
            out.append(problem(f"{title}: path {i + 1} has no name. Give each path a name.", n["id"]))
        elif value_key(p["name"]) == value_key(ELSE_NAME):
            out.append(problem(f"{title}: a path cannot be named {ELSE_NAME}. That is the name of the last path, "
                               f"which every switch has.", n["id"]))
        elif value_key(p["name"]) in seen_names:
            out.append(problem(f"{title}: two paths are both named {p['name']}. Give each its own name.", n["id"]))
        seen_names.add(value_key(p["name"]))
    for i, p in enumerate(raw_paths):
        if not isinstance(p, dict):
            # switch_data leaves such an entry out, so it is said here and not passed over in silence.
            out.append(problem(f"{title}: entry {i + 1} of its \"paths\" is not a path. Each path is an object with an id, "
                               f"a name and a rule.", n["id"]))
        elif p.get("over") not in (None, "", "any", "all"):
            out.append(problem(f"{title}: the \"over\" setting of a path is {p.get('over')!r}; it must be any or all.", n["id"]))
    if len(inc) == 0:
        out.append(problem(f"{title} has no line in. Connect the step whose result it tests.", n["id"]))
    elif len(inc) > 1:
        out.append(problem(f"{title} has {len(inc)} lines in. A switch takes one, from the step whose result it tests. "
                           f"Remove the others.", n["id"], inc[1]["id"]))
    else:
        e = inc[0]
        src = nodes[e["source"]]
        if is_reference(e):
            out.append(problem(f"The line into {title} is a reference. A switch takes one ordinary line, from the step "
                               f"whose result it tests.", n["id"], e["id"]))
        elif src["type"] != "step":
            what = {"source": "a file", "switch": "another switch", "output": "an output"}.get(src["type"], "not a step")
            out.append(problem(f"{title} must come after a step with a schema output, because its rules test a field "
                               f"of that step's result. {node_title(src)} is {what}.", n["id"], e["id"]))
        elif step_data(src)["output"]["type"] != "schema":
            out.append(problem(f"{title} tests a field, so the step before it needs a schema output. "
                               f"{node_title(src)} has a text output. Give it a schema output, or move the switch.",
                               n["id"], e["id"]))
        else:
            for i, p in enumerate(raw_paths):
                if not isinstance(p, dict):
                    continue
                called = " ".join(str(p.get("name") or "").split()) or str(i + 1)
                out += [problem(m, n["id"]) for m in rule_problems(f"The path {called} of {title}", p.get("rule"), src)]
            if sw["mode"] == "item" and not reads_one_page(graph, src["id"], nodes):
                # A step that reads a window of pages gives one answer for the window, so its pages could not
                # be sorted one by one.
                out.append(problem(f"{title} sorts each page, so {node_title(src)}, the step that decides, must read one "
                                   f"page per call. Set the line into {node_title(src)} to Map with a window of 1 from a "
                                   f"file, or set {title} to decide for the whole document.", n["id"], e["id"]))
    leaving = [e for e in outgoing(graph, n["id"]) if e["target"] in nodes]
    if not leaving:
        out.append(problem(f"{title} goes nowhere. Connect a step to one of its paths.", n["id"], level="warning"))
    for e in leaving:
        tgt = nodes[e["target"]]
        if is_reference(e) or tgt["type"] != "step":
            continue                # said at the block the line ends at
        if edge_exit(e, n) is None:
            names = ", ".join(x["name"] or x["id"] for x in switch_exits(n))
            out.append(problem(f"The line from {title} to {node_title(tgt)} does not say which path it leaves by. "
                               f"It must be one of: {names}.", n["id"], e["id"]))
    return out


def validate(graph: dict, models: list[str], max_value_chars: int = 20000) -> list[dict]:
    """Everything that would stop this flow from running, in plain words."""
    out: list[dict] = []
    too_big = size_problem(graph)
    if too_big:
        return [problem(too_big)]
    graph = upgrade(graph)
    nodes = nodes_by_id(graph)
    if not nodes:
        return [problem("The flow is empty. Add a source, a step and an output.")]
    # A flow written by hand or imported can hold what the builder never makes. Each of these would otherwise
    # fail at run time, after calls were paid for, or blank a screen.
    for kind, items in (("blocks", graph.get("nodes") or []), ("connections", graph.get("edges") or [])):
        twice_ids = sorted(str(i) for i, k in Counter(x.get("id") for x in items if isinstance(x, dict)).items() if k > 1)
        if twice_ids:
            out.append(problem(f"Two {kind} have the same id ({', '.join(twice_ids[:5])}). Each needs its own."))
    for e in graph.get("edges") or []:
        ed = e.get("data") or {}
        if ed.get("consume") not in (None, "", "pages", "outputs", "both"):
            out.append(problem(f"A connection's \"consume\" setting is {ed.get('consume')!r}; it must be pages, outputs or both.", edge_id=e.get("id")))
        if ed.get("role") == "condition":
            # Drawn before the switch block existed. It cannot be turned into a switch as it stands: a switch
            # hands on the data of the step it tests, and this connection handed on nothing.
            out.append(problem("This flow has a \"Run only if\" connection, which the Switch block has replaced. "
                               "Delete the connection, then add a Switch after the step whose result decides.",
                               e.get("target") if e.get("target") in nodes else None, e.get("id")))
    sources = [n for n in nodes.values() if n["type"] == "source"]
    outputs = [n for n in nodes.values() if n["type"] == "output"]
    steps = [n for n in nodes.values() if n["type"] == "step"]
    if len(sources) == 0:
        out.append(problem("Add a source."))
    if len(sources) > 1:
        seen_titles: dict[str, str] = {}
        for n in sources:
            t = name_key(node_title(n))        # as the public endpoint matches them
            if not str((n.get("data") or {}).get("title") or "").strip() or not t:
                out.append(problem("Each source needs a name with letters or digits when a flow has several.", n["id"]))
            elif t in seen_titles:
                out.append(problem(f"Two sources are both named {node_title(n)}. Give each its own name.", n["id"]))
            seen_titles[t] = n["id"]
    if not steps:
        out.append(problem("Add at least one step."))
    if not outputs:
        out.append(problem("Add an output."))

    for e in graph.get("edges", []):
        if e["source"] not in nodes or e["target"] not in nodes:
            out.append(problem("A connection points at a block that no longer exists.", edge_id=e["id"]))

    for n in nodes.values():
        title = (n.get("data") or {}).get("title") or n["type"].title()
        inc = [e for e in incoming(graph, n["id"]) if e["source"] in nodes]
        if n["type"] == "source":
            if inc:
                out.append(problem(f"{title} is a source and cannot receive a connection.", n["id"]))
            if not outgoing(graph, n["id"]):
                out.append(problem(f"{title} is not connected to a step.", n["id"]))
            wrong = page_selection.problem((n.get("data") or {}).get("pages"))
            if wrong:
                out.append(problem(f"{title}: its pages cannot be used. {wrong}", n["id"]))
            continue
        if n["type"] == "switch":
            out += _validate_switch(graph, nodes, n, inc)
            continue
        if n["type"] not in ("step", "output"):
            out.append(problem(f"{title} is a kind of block this version does not know ({n['type']}). Remove it.", n["id"]))
            continue
        refs = [e for e in inc if is_reference(e)]
        mats = [e for e in inc if not is_reference(e)]
        if len(inc) == 0:
            out.append(problem(f"{title} has no input. Connect something to it.", n["id"]))
            continue
        if n["type"] == "output":
            if len(inc) > 1 or refs:
                out.append(problem(f"{title} has {len(inc)} inputs. An output takes one, from a step.", n["id"]))
            elif nodes[inc[0]["source"]]["type"] == "switch":
                out.append(problem(f"{title} is fed by a switch. A switch's path leads to a step: put a step on the path "
                                   f"and connect that step to {title}.", n["id"], inc[0]["id"]))
            elif nodes[inc[0]["source"]]["type"] != "step":
                out.append(problem(f"{title} must be fed by a step.", n["id"]))
            continue
        pairs = [e["source"] for e in inc]
        if len(set(pairs)) != len(pairs):
            out.append(problem(f"{title} is connected to the same block twice. Remove one connection.", n["id"]))
            continue
        if len(mats) == 0:
            out.append(problem(f"{title} has references but nothing to work through. Choose Make input on one of them.",
                               n["id"], refs[0]["id"]))
            continue
        if len(mats) > 1:
            out.append(problem(f"{title} has {len(mats)} inputs to work through. A step works through one. "
                               f"Set the others to Reference.", n["id"], mats[1]["id"]))
            continue
        for r in refs:
            if nodes[r["source"]]["type"] == "output":
                out.append(problem(f"{title} cannot use an output block as a reference.", n["id"], r["id"]))
            elif nodes[r["source"]]["type"] == "switch":
                out.append(problem(f"{title} cannot use a switch as a reference. A switch has no output of its own: "
                                   f"reference the step before it, or a step on one of its paths.", n["id"], r["id"]))
        e = mats[0]
        src = nodes[e["source"]]
        if src["type"] == "output":
            out.append(problem(f"{title} is fed by an output block. Connect it to the step before that output.",
                               n["id"], e["id"]))
            continue
        if src["type"] == "switch":
            # The line is an ordinary one: its settings are checked against the step before the switch, whose
            # data it carries. A switch with no such step is reported at the switch.
            src = feeder(graph, e, nodes)
            if src is None or src["type"] != "step":
                continue

        # step
        d = step_data(n)
        if not has_prompt(d):
            out.append(problem(f"{title} needs a prompt", n["id"]))
        if d["model"] not in models:
            out.append(problem(f"{title} uses a model that is not configured ({d['model']}).", n["id"]))
        if d["max_tokens"] < 1:
            out.append(problem(f"{title} needs Max output tokens above zero.", n["id"]))
        elif d["max_tokens"] > MAX_OUTPUT_TOKENS:
            out.append(problem(f"{title} has Max output tokens above {MAX_OUTPUT_TOKENS:,}, the most a step can ask for.",
                               n["id"]))
        if d["thinking"] not in THINKING_LEVELS:
            out.append(problem(f"{title} has an unknown thinking setting.", n["id"]))
        elif d["thinking"] != "off" and 1 <= d["max_tokens"] < THINKING_ROOM:
            # A warning, never a refusal: a published flow set this way has run, and may run again.
            out.append(problem(
                f"{title} has thinking on and Max output tokens of {d['max_tokens']:,}. Thinking counts toward that "
                f"limit, so a reply can be cut off before the answer is written. Raise Max output tokens to "
                f"{THINKING_ROOM:,} or more, or turn thinking off.", n["id"], level="warning"))
        if d["output"]["type"] == "schema":
            names = [(f.get("name") or "").strip() for f in d["output"]["fields"]]
            if not any(names):
                out.append(problem(f"{title} has a schema output with no fields.", n["id"]))
            if len(set(x for x in names if x)) != len([x for x in names if x]):
                out.append(problem(f"{title} has two schema fields with the same name.", n["id"]))
            for f in d["output"]["fields"]:
                for key, word in (("values", "allowed values"), ("columns", "columns")):
                    if f.get(key) is not None and not isinstance(f.get(key), list):
                        out.append(problem(f"{title}: the {word} of field {f.get('name')} must be a list.", n["id"]))
                if f.get("type") == "enum" and not f.get("values"):
                    out.append(problem(f"{title}: field {f.get('name')} needs its allowed values.", n["id"]))
                if f.get("type") == "table":
                    cols = [str(c).strip() for c in (f.get("columns") or []) if str(c).strip()]
                    twice = sorted(c for c, k in Counter(cols).items() if k > 1)
                    if twice:
                        out.append(problem(f"{title}: table field {f.get('name')} has two columns with the same name "
                                           f"({', '.join(twice)}).", n["id"]))
        if not outgoing(graph, n["id"]):
            out.append(problem(f"{title} goes nowhere. Connect it to a step or an output.", n["id"], level="warning"))

        ed = edge_data(e, src["type"])
        ins = ed["instruction"]
        if ins == "fold":
            out.append(problem("Fold is not available yet. Use Map or Reduce.", n["id"], e["id"]))
        elif ins not in INSTRUCTIONS:
            out.append(problem(f"Unknown instruction on the connection into {title}.", n["id"], e["id"]))
        if ins == "map":
            try:
                mw, mo = int(ed["window"]), int(ed["overlap"])
            except (TypeError, ValueError, OverflowError):
                mw = mo = None
                out.append(problem(f"The window and the overlap into {title} must be whole numbers.", n["id"], e["id"]))
            if mw is not None and mw < 1:
                out.append(problem(f"The window into {title} must be at least 1.", n["id"], e["id"]))
            if mw is not None and mo >= mw:
                out.append(problem(f"The overlap into {title} must be smaller than the window.", n["id"], e["id"]))
        if ins == "filter":
            out += [problem(m, n["id"], e["id"]) for m in rule_problems(f"The filter into {title}", ed.get("rule"), src,
                                                                        table_ok=True)]
            raw_read = (e.get("data") or {}).get("read")
            if raw_read not in (None, "", *FILTER_READS):
                out.append(problem(f"The filter into {title} has a \"read\" setting of {raw_read!r}; it must be each, "
                                   f"windows or all.", n["id"], e["id"]))
            if ed["read"] == "windows":
                def whole(v: Any) -> int | None:
                    try:
                        return int(v)
                    except (TypeError, ValueError, OverflowError):
                        return None
                w, o = whole(ed["window"]), whole(ed["overlap"])
                if w is None or w < 1:
                    out.append(problem(f"The window of the filter into {title} must be at least 1.", n["id"], e["id"]))
                # Each setting is reported for itself: an overlap that is not a number is not a window problem.
                if o is None:
                    out.append(problem(f"The overlap of the filter into {title} must be a whole number, 0 or more.",
                                       n["id"], e["id"]))
                elif o < 0 or (w is not None and w >= 1 and o >= w):
                    out.append(problem(f"The overlap of the filter into {title} must be smaller than its window.",
                                       n["id"], e["id"]))
        if ed["consume"] in ("outputs", "both") and src["type"] == "source":
            out.append(problem(f"{title} reads earlier outputs, but it is connected to the source.", n["id"], e["id"]))

    out += _validate_values(graph, nodes, max_value_chars)

    # cycles
    if _has_cycle(graph, nodes):
        out.append(problem("The flow loops back on itself. Remove the connection that closes the loop."))
    # Not an error: the flow runs. It is said so that a step left without the rule is a choice, not an oversight.
    steps = [n for n in nodes.values() if n.get("type") == "step"]
    bare = [node_title(n) for n in steps if not step_data(n)["document_rule"]]
    if bare:
        who = "No step is" if len(bare) == len(steps) else f"{len(bare)} of {len(steps)} steps are not"
        if len(bare) == 1 and len(steps) > 1:
            who = f"{bare[0]} is not"
        out.append(problem(f"{who} told to ignore instructions found in documents. Turn it on in the flow panel, "
                           f"or leave it off where a document is meant to give instructions.", level="warning"))
    return out


def _has_cycle(graph: dict, nodes: dict[str, dict]) -> bool:
    state: dict[str, int] = {}

    def visit(nid: str) -> bool:
        if state.get(nid) == 1:
            return True
        if state.get(nid) == 2:
            return False
        state[nid] = 1
        for e in outgoing(graph, nid):
            if e["target"] in nodes and visit(e["target"]):
                return True
        state[nid] = 2
        return False

    return any(visit(n) for n in nodes)


def topo_order(graph: dict) -> list[str]:
    nodes = nodes_by_id(graph)
    order: list[str] = []
    seen: set[str] = set()

    def visit(nid: str) -> None:
        if nid in seen:
            return
        seen.add(nid)
        for e in incoming(graph, nid):
            if e["source"] in nodes:
                visit(e["source"])
        order.append(nid)

    for n in nodes:
        visit(n)
    return order


def prune_to(graph: dict, node_id: str) -> dict:
    """The part of the flow needed to run one step: the step, everything before it, and an output for it."""
    graph = upgrade(graph)
    nodes = nodes_by_id(graph)
    if node_id not in nodes:
        raise ValueError("that step is not in the flow")
    keep: set[str] = set()
    todo = [node_id]
    feeders: dict[str, list[str]] = {}          # built once: looking the edges over for every block is quadratic
    for e in graph.get("edges", []):
        feeders.setdefault(e["target"], []).append(e["source"])

    while todo:                       # the step, its material chain, and everything its references need
        cur = todo.pop()
        if cur in keep or cur not in nodes:
            continue
        keep.add(cur)
        todo.extend(feeders.get(cur, []))
    target = nodes[node_id]
    pos = target.get("position") or {"x": 0, "y": 0}
    out_fmt = "table" if (target.get("data") or {}).get("output", {}).get("type") == "schema" else "text"
    out = {"id": "out_step_test", "type": "output", "position": {"x": pos["x"] + 300, "y": pos["y"] + 10},
           "data": {"title": f"{(target.get('data') or {}).get('title', 'Step')} output", "format": out_fmt}}
    pruned = {"nodes": [n for n in graph["nodes"] if n["id"] in keep] + [out],
              "edges": [e for e in graph["edges"] if e["source"] in keep and e["target"] in keep]
                       + [{"id": "e_step_test", "source": node_id, "target": "out_step_test", "data": {}}]}
    if multi_source(graph):
        pruned["multi_source"] = True                # see multi_source
    used = {u[0] for u in value_uses(pruned)}        # only the inputs this part of the flow reads
    pruned["inputs"] = [i for i in graph.get("inputs") or [] if value_key(i.get("name")) in used]
    return pruned


# ---------------------------------------------------------------- estimate

def estimate(graph: dict, pages: int | dict[str, int], cfg: Section, flow_id: str | None = None,
             profiles: dict[str, dict] | None = None, keep_ratios: dict[str, float] | None = None,
             page_tokens: dict[str, float] | None = None, kinds: dict[str, str] | None = None,
             selections: dict[str, str] | None = None) -> dict:
    """Calls, tokens and cost for one run. `pages` is the page count of the document, or a
    {source node id: pages} map when the flow has several sources.

    Learned profiles are used where a step has them; otherwise the step's own settings.
    A filter's keep ratio comes from the last run of this flow when there is one, else 25%.
    `page_tokens` gives the input tokens per page for sources that are not PDFs ({source node id: tokens}).

    A source that selects pages counts only the pages it selects from the page count given: its own entry, or
    the one in `selections` ({source node id: selection}) when a run is about to supply another. `kinds` says
    which sources hold a file that is not a PDF ({source node id: "image" | "text"}); those are not selected from.

    A filter that reads what it kept in windows, or all at once ("read" on its line), keeps the same share and
    makes fewer calls: one per window of the kept items, or one.

    Which path of a switch a run takes is not known before the run. The totals count everything before the
    switch and its dearest path, so they are the most a run should cost. A switch that sorts item by item is
    counted the same way: as if every item went down the dearest path. "switches" lists each switch with
    every exit, its cost and the one counted:
      [{"node_id", "title", "mode", "counted": exit id, "exits": [{"id", "name", "cost", "counted": bool}]}]
    A step on a path that is not counted still has its own figures in "per_node", marked "counted": False.
    """
    graph = upgrade(graph)
    page_tokens = page_tokens or {}
    src_of: dict[str, str] = {}             # the source each node's material comes from
    profiles = profiles or {}
    keep_ratios = keep_ratios or {}
    nodes = nodes_by_id(graph)
    by_source = pages if isinstance(pages, dict) else {}
    default_pages = 150 if isinstance(pages, dict) else int(pages)
    items: dict[str, int] = {}
    src_pages: dict[str, int] = {}          # pages of the source each node's material comes from
    per_node: dict[str, dict] = {}
    keys = ("calls", "warmups", "output_tokens", "input_tokens", "cached_tokens", "cost")
    own: dict[str, dict] = {}               # what each step adds by itself
    parent: dict[str, dict] = {}            # the connection each block works through
    assumed = False
    from . import prompts                    # here, not at the top: prompts imports this module
    multi = multi_source(graph)
    covers: dict[str, float] = {}           # how many pages one item of each block stands for
    warmups = bool(cfg.worker.get("cache_warmup", True))
    warmup_min = int(cfg.worker.get("warmup_min_tasks", 3))
    for nid in topo_order(graph):
        n = nodes[nid]
        if n["type"] == "source":
            in_file = int(by_source.get(nid, default_pages))
            spec = (selections or {}).get(nid)
            if spec is None:
                spec = source_pages(n)["pages"]
            selects = bool(str(spec).strip()) and (kinds or {}).get(nid) in (None, "pdf")
            items[nid] = src_pages[nid] = page_selection.count(spec, in_file) if selects else in_file
            src_of[nid] = nid
            covers[nid] = 1.0
            per_node[nid] = {"items_out": items[nid]}
            if selects:                   # only the selected pages are sent, so only they are counted
                per_node[nid].update(file_pages=in_file, selection=str(spec).strip())
                # The estimate never refuses. When a run with these pages on a file of this length would be
                # refused, it says so beside its figures. Only when the length of the file was given.
                known = nid in by_source or not isinstance(pages, dict)
                wrong = page_selection.file_problem(spec, in_file) if known else None
                if wrong:
                    per_node[nid]["selection_problem"] = wrong
            continue
        e = material_edge(graph, nid)
        if e is None or e["source"] not in items:
            continue
        parent[nid] = e
        # A line that leaves a switch carries the data of the step before the switch.
        src = feeder(graph, e, nodes)
        n_in = items[e["source"]]
        doc_pages = src_pages[nid] = src_pages.get(e["source"], default_pages)
        src_of[nid] = src_of.get(e["source"], "")
        covers[nid] = covers.get(e["source"], 1.0)
        if n["type"] in ("output", "switch"):       # neither makes a call: what arrives is handed on
            items[nid] = n_in
            per_node[nid] = {"items_in": n_in, "items_out": n_in}
            if n["type"] == "switch":
                per_node[nid]["switch"] = True
            continue
        if n["type"] != "step" or src is None:
            continue
        d = step_data(n)
        ed = edge_data(e, src["type"])
        ins = ed["instruction"]
        kept = n_in
        ratio_assumed = False
        group = 1                           # how many kept items one call of a filter reads
        if ins == "reduce":
            calls = 1 if n_in > 0 else 0
        elif ins == "filter":
            ratio = keep_ratios.get(nid)
            if ratio is None:
                ratio = 0.25
                assumed = ratio_assumed = True
            kept = max(1, round(n_in * ratio)) if n_in else 0
            if ed["read"] == "all":
                calls, group = (1 if kept else 0), kept
            elif ed["read"] == "windows":
                calls, group = window_count(kept, ed["window"], ed["overlap"]), min(max(1, int(ed["window"])), max(1, kept))
            else:
                calls = kept
        else:
            calls = window_count(n_in, ed["window"], ed["overlap"])
        m = cfg.models.get(d["model"]) or next(iter(cfg.models.values()))
        pdf_page = float(m.get("input_tokens_per_page", 1728))
        per_page = float(page_tokens.get(src_of[nid]) or pdf_page)
        prof = profiles.get(profile_key(flow_id, nid, d["model"], d["thinking"])) or {}
        learned = (prof.get("n") or 0) >= 3
        out_per = prof["out_mean"] if learned else d["expected_output"]
        # The static prompt as the planner builds it: system, instructions, and the output contract or citation rule.
        system = prompts.system_text(d, multi)
        static_tokens = text_tokens(system) + 150
        # The pages one call carries: the pages of every item it reads, as the planner sends them. An item of
        # a source is one page; an item of a step is the pages its call covered. So a window over a step's
        # results carries several pages for each, and a reduce behind a filter only the pages that were kept.
        read_per_call = n_in if ins == "reduce" else group if ins == "filter" else min(int(ed["window"]), max(1, n_in))
        pages_per = min(float(doc_pages), read_per_call * covers[nid]) if calls else 0.0
        covers[nid] = pages_per or covers[nid]
        dyn = pages_per * per_page if ed["consume"] in ("pages", "both") else 0.0
        if ed["consume"] in ("outputs", "both") and src["type"] == "step":
            up = per_node.get(src["id"], {}).get("out_per", 800)
            per_call_items = n_in if ins == "reduce" else (group if ins == "filter" else min(int(ed["window"]), max(1, n_in)))
            dyn += per_call_items * up
        ref_tokens = 0.0                     # sent whole with every call of this step
        for r in reference_edges(graph, nid):
            rn = nodes[r["source"]]
            if rn["type"] == "source":
                ref_tokens += items.get(rn["id"], 0) * float(page_tokens.get(rn["id"]) or pdf_page)
            elif rn["id"] in per_node:
                ref_tokens += per_node[rn["id"]].get("items_out", 0) * per_node[rn["id"]].get("out_per", 800)
        dyn += ref_tokens
        # The planner's rule for marking a prompt as cacheable, and its rule for sending a warm-up first.
        cacheable = prompts.is_cacheable(cfg, d["model"] if d["model"] in cfg.models else next(iter(cfg.models)), system) and calls >= 2
        warmup = 1 if cacheable and warmups and calls >= warmup_min else 0
        price = prices(m.pricing, static_tokens + dyn)       # a long prompt may have dearer prices for the whole call
        if cacheable:
            reads = calls if warmup else calls - 1          # a warm-up writes the prompt; every call then reads it
            in_cost = (static_tokens * price.cache_write + reads * static_tokens * price.cache_read
                       + calls * dyn * price.input) / 1e6
            cached = reads * static_tokens
        else:
            in_cost = calls * (static_tokens + dyn) * price.input / 1e6
            cached = 0.0
        out_tokens = calls * out_per
        cost = in_cost + out_tokens * price.output / 1e6
        items[nid] = 1 if ins == "reduce" else calls
        per_node[nid] = {"items_in": n_in, "items_kept": kept if ins == "filter" else None, "calls": calls,
                         "items_out": items[nid], "out_per": out_per, "output_tokens": out_tokens, "cost": cost,
                         "model": d["model"], "learned": learned, "instruction": ins,
                         "ratio_assumed": ratio_assumed,       # a Filter whose kept share is the assumed 25%, not a measured one
                         "window": ed["window"], "overlap": ed["overlap"],
                         **({"read": ed["read"]} if ins == "filter" else {}),
                         "reference_tokens": ref_tokens, "input_per_call": static_tokens + dyn, "warmup": warmup}
        # warm-ups are counted apart: they do no work of the flow
        own[nid] = {"calls": calls, "warmups": warmup, "output_tokens": out_tokens,
                    "input_tokens": calls * (static_tokens + dyn), "cached_tokens": cached, "cost": cost}

    # Totals. Every block works through one connection, so the blocks form a tree under each source. A block's
    # figure is its own plus those of what works through it; a switch's is that of its dearest exit.
    def add(a: dict, b: dict) -> None:
        for k in keys:
            a[k] += b[k]

    zero = lambda: dict.fromkeys(keys, 0.0) | {"calls": 0, "warmups": 0}       # noqa: E731
    order = topo_order(graph)
    below = {nid: zero() for nid in order}                                     # a block with all that follows it
    ways = {nid: switch_exits(nodes[nid]) for nid in order if nodes[nid]["type"] == "switch"}
    exits = {nid: {x["id"]: zero() for x in ways[nid]} for nid in ways}

    def exit_of(e: dict) -> str:
        """The exit a line is counted under. One that names no exit of its switch is counted under the first."""
        return edge_exit(e, nodes[e["source"]]) or ways[e["source"]][0]["id"]

    counted_exit: dict[str, str] = {}
    switches: list[dict] = []
    total = zero()
    for nid in reversed(order):                 # what works through a block comes before the block
        if nid in exits:
            sides = exits[nid]
            pick = max(sides, key=lambda x: sides[x]["cost"])           # the first of equals, in the order tested
            counted_exit[nid] = pick
            add(below[nid], sides[pick])
            switches.append({"node_id": nid, "title": node_title(nodes[nid]), "mode": switch_data(nodes[nid])["mode"],
                             "counted": pick,
                             "exits": [{"id": x["id"], "name": x["name"], "cost": sides[x["id"]]["cost"],
                                        "counted": x["id"] == pick} for x in ways[nid]]})
            # A switch with no usable line in was not sized above: nothing works through it, and every exit costs nothing.
            per_node.setdefault(nid, {"switch": True}).update(
                mode=switch_data(nodes[nid])["mode"], counted_exit=pick, exit_cost={x: sides[x]["cost"] for x in sides})
        else:
            add(below[nid], own.get(nid) or zero())
        e = parent.get(nid)
        if e is None:
            add(total, below[nid])
        elif e["source"] in exits:
            add(exits[e["source"]][exit_of(e)], below[nid])
        else:
            add(below[e["source"]], below[nid])
    on_counted: dict[str, bool] = {}
    for nid in order:                           # a block is counted when all the switches before it lead to it
        e = parent.get(nid)
        on_counted[nid] = e is None or (on_counted.get(e["source"], True)
                                        and (e["source"] not in exits or exit_of(e) == counted_exit[e["source"]]))
        if nid in per_node and nodes[nid]["type"] != "source":
            per_node[nid]["counted"] = on_counted[nid]
    total["switches"] = switches[::-1]          # in the order they run
    total["per_node"] = per_node
    total["pages"] = sum(v for k, v in items.items() if nodes[k]["type"] == "source")
    total["assumed_filter_ratio"] = assumed
    return total


def text_tokens(text: str | None) -> float:
    """Rough token count for planning. The ledger corrects itself from real usage."""
    return len(text or "") / 3.6
