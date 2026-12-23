"""Unit tests for the Switch block: one line in, one or more named paths tested top to bottom, and a last path,
Everything else. It decides once for the whole document, or sorts the results item by item. Also here: a flow
drawn with the earlier gate block, which is read as a switch, and a Filter that reads what it kept in windows.

They need neither a database nor a gateway (one test reads from the database when it is there, and is skipped
when it is not). The planner's own decisions run for real (when a switch is decided,
which steps are marked as not run and why); the database behind them is a small fake that keeps the rows in
memory, and a step "runs" by being handed its results.  Run:  python -m pytest -q
"""
from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

import pytest

from doc_engine import api, db as db_module, flows, planner
from doc_engine.config import ROOT, load_config

from .test_pages import _Db as _PagesDb, _pdf

CFG = load_config(ROOT / "config.example.yaml")
MODELS = list(CFG.models)
URGENT = {"field": "route", "op": "equals", "value": "URGENT"}
STAT = {"field": "route", "op": "equals", "value": "STAT"}
ELSE = "Everything else"


# ------------------------------------------------------------ flows with a switch

def _step(nid: str, title: str, schema: bool = False) -> dict:
    out = ({"type": "schema", "fields": [{"name": "route", "type": "enum", "values": ["URGENT", "ROUTINE", "STAT"]},
                                         {"name": "pages_seen", "type": "number"},
                                         {"name": "rows", "type": "table", "columns": ["a"]}]}
           if schema else {"type": "text", "fields": []})
    return {"id": nid, "type": "step", "data": {"title": title, "model": "sonnet", "max_tokens": 500, "system": "s",
                                                "instructions": "i", "output": out}}


def _path(pid: str, name: str, rule: dict, over: str | None = None) -> dict:
    return {"id": pid, "name": name, "rule": dict(rule), **({"over": over} if over else {})}


def _flow(rule: dict | None = None, over: str | None = None, decide_window: int = 50, mode: str | None = None) -> dict:
    """Fax -> Decide -> switch with one path, Urgent. Urgent note is on that path, Routine summary on Everything
    else, and Slip works through Decide and takes both of them as references: the two paths join there."""
    switch = {"title": "Urgent?", "paths": [_path("urgent", "Urgent", URGENT if rule is None else rule, over)],
              **({"mode": mode} if mode else {})}
    return {"nodes": [
        {"id": "src", "type": "source", "data": {"title": "Fax"}},
        _step("decide", "Decide", schema=True),
        {"id": "sw", "type": "switch", "data": switch},
        _step("urgent", "Urgent note"), _step("routine", "Routine summary"), _step("slip", "Slip"),
        {"id": "o_urgent", "type": "output", "data": {"title": "Urgent"}},
        {"id": "o_routine", "type": "output", "data": {"title": "Routine"}},
        {"id": "o_slip", "type": "output", "data": {"title": "Slip"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "decide", "data": {"instruction": "map", "window": decide_window}},
        {"id": "e2", "source": "decide", "target": "sw", "data": {}},
        {"id": "e3", "source": "sw", "target": "urgent", "data": {"exit": "urgent", "instruction": "reduce"}},
        {"id": "e4", "source": "sw", "target": "routine", "data": {"exit": "else", "instruction": "map", "window": 2,
                                                                   "consume": "both"}},
        {"id": "e5", "source": "decide", "target": "slip", "data": {"instruction": "reduce"}},
        {"id": "e6", "source": "urgent", "target": "slip", "data": {"role": "reference"}},
        {"id": "e7", "source": "routine", "target": "slip", "data": {"role": "reference"}},
        {"id": "e8", "source": "urgent", "target": "o_urgent", "data": {}},
        {"id": "e9", "source": "routine", "target": "o_routine", "data": {}},
        {"id": "e10", "source": "slip", "target": "o_slip", "data": {}},
    ]}


def _three(mode: str = "document", decide_window: int = 1, stat_over: str | None = None) -> dict:
    """Fax -> Decide -> switch with two paths and Everything else: Stat (route is STAT), then Urgent (route is
    URGENT). A is on Stat in windows of two pages, B on Urgent as one call over its pages, C on Everything else."""
    return {"nodes": [
        {"id": "src", "type": "source", "data": {"title": "Fax"}},
        _step("decide", "Decide", schema=True),
        {"id": "sw", "type": "switch", "data": {"title": "Sort", "mode": mode, "paths": [
            _path("stat", "Stat", STAT, stat_over), _path("urgent", "Urgent", URGENT)]}},
        _step("a", "A"), _step("b", "B"), _step("c", "C"),
        {"id": "o_a", "type": "output", "data": {"title": "A out"}},
        {"id": "o_b", "type": "output", "data": {"title": "B out"}},
        {"id": "o_c", "type": "output", "data": {"title": "C out"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "decide", "data": {"instruction": "map", "window": decide_window}},
        {"id": "e2", "source": "decide", "target": "sw", "data": {}},
        {"id": "ea", "source": "sw", "target": "a", "data": {"exit": "stat", "instruction": "map", "window": 2, "consume": "pages"}},
        {"id": "eb", "source": "sw", "target": "b", "data": {"exit": "urgent", "instruction": "reduce", "consume": "pages"}},
        {"id": "ec", "source": "sw", "target": "c", "data": {"exit": "else", "instruction": "map", "window": 1, "consume": "pages"}},
        {"id": "oa", "source": "a", "target": "o_a", "data": {}},
        {"id": "ob", "source": "b", "target": "o_b", "data": {}},
        {"id": "oc", "source": "c", "target": "o_c", "data": {}},
    ]}


def _gate_flow(over: str | None = None) -> dict:
    """The first flow as it was drawn with the earlier gate block: one rule, an If exit and an Otherwise exit."""
    g = _flow()
    sw = _node(g, "sw")
    sw["type"] = "gate"
    sw["data"] = {"title": "Urgent?", "rule": dict(URGENT), **({"over": over} if over else {})}
    _edge(g, "e3")["data"]["exit"] = "if"
    _edge(g, "e4")["data"]["exit"] = "otherwise"
    return g


def _but_rule(problems: list[dict]) -> list[dict]:
    """The problems of a flow drawn before "Ignore instructions found in documents" existed, without the one
    warning every such flow gets: that its steps do not have it."""
    return [p for p in problems if "ignore instructions found in documents" not in p["message"]]


def _errors(graph: dict) -> list[str]:
    return [p["message"] for p in flows.validate(graph, MODELS) if p["level"] == "error"]


def _edge(graph: dict, eid: str) -> dict:
    return next(e for e in graph["edges"] if e["id"] == eid)


def _node(graph: dict, nid: str) -> dict:
    return next(n for n in graph["nodes"] if n["id"] == nid)


def _sw(graph: dict) -> dict:
    return _node(graph, "sw")["data"]


# ------------------------------------------------------------ the paths, for the whole document

def test_a_switch_takes_its_path_when_the_rule_is_met_and_everything_else_when_it_is_not():
    sw = _sw(_flow())
    met = flows.switch_outcome(sw, [{"route": "URGENT"}], "Decide")
    assert (met["exit"], met["name"], met["results"], met["matched"]) == ("urgent", "Urgent", 1, {"urgent": 1})
    assert met["why"] == "Decide: route is URGENT was so"
    not_met = flows.switch_outcome(sw, [{"route": "ROUTINE"}], "Decide")
    assert (not_met["exit"], not_met["name"]) == ("else", ELSE) and not_met["why"] == "Decide: route is URGENT was not so"
    # a reply with no such field does not meet the rule: the rule was tested, so Everything else is taken
    assert flows.switch_outcome(sw, [{}], "Decide")["exit"] == "else"
    # the same comparisons as a filter's rule
    one = lambda rule: {"paths": [_path("p", "P", rule)]}  # noqa: E731
    assert flows.switch_outcome(one({"field": "pages_seen", "op": "greater_than", "value": 3}), [{"pages_seen": 5}], "D")["exit"] == "p"
    assert flows.switch_outcome(one({"field": "route", "op": "in", "value": "URGENT, STAT"}), [{"route": "STAT"}], "D")["exit"] == "p"
    # the defaults, and the exits in the order they are tested, with Everything else last
    assert flows.switch_data({"data": sw})["mode"] == "document" and flows.switch_data({"data": sw})["paths"][0]["over"] == "any"
    assert flows.switch_exits({"data": sw}) == [{"id": "urgent", "name": "Urgent"}, {"id": "else", "name": ELSE}]
    assert flows.exit_name({"data": sw}, "else") == ELSE and flows.exit_name({"data": sw}, "urgent") == "Urgent"
    assert flows.MODE_LABEL == {"document": "whole document", "item": "each page"}


def test_paths_are_tested_top_to_bottom_and_the_first_match_wins():
    sw = _sw(_three())
    both = [{"route": "URGENT"}, {"route": "STAT"}, {"route": "ROUTINE"}]         # the rules of both paths are met
    out = flows.switch_outcome(sw, both, "Decide")
    assert (out["exit"], out["name"]) == ("stat", "Stat") and out["matched"] == {"stat": 1}    # Urgent was never tested
    assert out["why"] == "Decide: route is STAT was so for 1 of 3 results, and the rule needs at least one"
    # the order in "paths" is the order: the same two paths the other way round take the other one
    turned = {**sw, "paths": sw["paths"][::-1]}
    assert flows.switch_outcome(turned, both, "Decide")["exit"] == "urgent"
    # the first path's rule is not met, so the second is tested
    second = flows.switch_outcome(sw, [{"route": "URGENT"}, {"route": "ROUTINE"}], "Decide")
    assert second["exit"] == "urgent" and second["matched"] == {"stat": 0, "urgent": 1}
    # no path's rule is met: Everything else, and the reason says what each path found
    none = flows.switch_outcome(sw, [{"route": "ROUTINE"}] * 2, "Decide")
    assert (none["exit"], none["name"], none["matched"]) == ("else", ELSE, {"stat": 0, "urgent": 0})
    assert none["why"] == ("Decide: no path's rule was met (Stat: route is STAT was so for 0 of 2 results, and the rule needs "
                           "at least one; Urgent: route is URGENT was so for 0 of 2 results, and the rule needs at least one)")


def test_any_and_all_are_set_for_each_path():
    mixed = [{"route": "ROUTINE"}, {"route": "URGENT"}, {"route": "ROUTINE"}]
    sw = _sw(_flow())
    a = flows.switch_outcome(sw, mixed, "Decide")
    assert (a["exit"], a["matched"], a["results"]) == ("urgent", {"urgent": 1}, 3) and "1 of 3 results" in a["why"] and "at least one" in a["why"]
    every = _sw(_flow(over="all"))
    e = flows.switch_outcome(every, mixed, "Decide")
    assert e["exit"] == "else" and "every one" in e["why"]
    assert flows.switch_outcome(every, [{"route": "URGENT"}] * 3, "Decide")["exit"] == "urgent"
    assert flows.switch_outcome(sw, [{"route": "ROUTINE"}] * 3, "Decide")["exit"] == "else"
    # with one path, Everything else is the exact opposite of it: whatever the results and the setting
    for results in ([{"route": "URGENT"}], mixed, [{"route": "ROUTINE"}] * 2, [None, {"route": "URGENT"}], [{}, None]):
        met = [isinstance(r, dict) and r.get("route") == "URGENT" for r in results]
        for over, want in (("any", any(met)), ("all", all(met))):
            out = flows.switch_outcome(_sw(_flow(over=over)), results, "Decide")
            assert out["exit"] == ("urgent" if want else "else"), (over, results)
            assert (out["matched"], out["results"]) == ({"urgent": sum(met)}, len(results))
    # each path has its own setting: Stat needs every result, Urgent needs one
    sw = _sw(_three(stat_over="all"))
    out = flows.switch_outcome(sw, [{"route": "STAT"}, {"route": "URGENT"}], "Decide")
    assert out["exit"] == "urgent" and out["matched"] == {"stat": 1, "urgent": 1}
    assert flows.switch_outcome(sw, [{"route": "STAT"}] * 2, "Decide")["exit"] == "stat"


def test_no_result_means_no_path():
    out = flows.switch_outcome(_sw(_flow()), [], "Decide")
    assert out == {"exit": None, "name": None, "why": "Decide produced no result to test", "results": 0, "matched": {}}


# ------------------------------------------------------------ sorting item by item

def test_each_result_goes_to_the_first_path_it_meets_or_to_everything_else():
    sw = _sw(_three("item"))
    results = [{"route": "ROUTINE"}, {"route": "STAT"}, {"route": "URGENT"}, {"route": "STAT"}, {}, None, {"route": "URGENT"}]
    where = flows.switch_sort(sw, results)
    assert where == ["else", "stat", "urgent", "stat", "else", "else", "urgent"]      # one exit for each, in order
    # "over" plays no part: a path that needs every result still takes the items that match it
    assert flows.switch_sort(_sw(_three("item", stat_over="all")), results) == where
    # a result that meets two rules goes to the first of them only
    wide = {"mode": "item", "paths": [_path("a", "A", {"field": "pages_seen", "op": "greater_than", "value": 1}),
                                      _path("b", "B", {"field": "pages_seen", "op": "greater_than", "value": 0})]}
    assert flows.switch_sort(wide, [{"pages_seen": 5}, {"pages_seen": 1}, {"pages_seen": 0}]) == ["a", "b", "else"]
    # what a run keeps: every path with how many items went there and their pages, in the order of the file
    items = [{"pages": [p], "task_id": 10 + p, "src": "src"} for p in (2, 3, 4, 9, 10, 11, 12)]
    rec = flows.switch_record(sw, items, exits=where)
    assert rec == {"mode": "item", "taken": None, "why": None, "results": 7, "paths": [
        {"id": "stat", "name": "Stat", "items": 2, "pages": [3, 9]},
        {"id": "urgent", "name": "Urgent", "items": 2, "pages": [4, 12]},
        {"id": "else", "name": ELSE, "items": 3, "pages": [2, 10, 11]}]}
    assert sorted(p for path in rec["paths"] for p in path["pages"]) == [2, 3, 4, 9, 10, 11, 12]     # each page once
    # the record of a decision for the whole document has the same shape: everything is on the path taken
    out = flows.switch_outcome(_sw(_three()), [{"route": "URGENT"}] * 7, "Decide")
    rec = flows.switch_record(_sw(_three()), items, outcome=out)
    assert rec["mode"] == "document" and rec["taken"] == {"id": "urgent", "name": "Urgent"} and rec["why"] == out["why"] and rec["results"] == 7
    # windows that overlap share a page: a path lists it once
    shared = [{"pages": [1, 2, 3], "task_id": 1, "src": "src"}, {"pages": [3, 4, 5], "task_id": 2, "src": "src"}]
    assert flows.switch_record(_sw(_three()), shared, outcome=out)["paths"][1]["pages"] == [1, 2, 3, 4, 5]
    assert rec["paths"] == [{"id": "stat", "name": "Stat", "items": 0, "pages": [], "matched": 0},
                            {"id": "urgent", "name": "Urgent", "items": 7, "pages": [2, 3, 4, 9, 10, 11, 12], "matched": 7},
                            {"id": "else", "name": ELSE, "items": 0, "pages": [], "matched": None}]


# ------------------------------------------------------------ validation

def test_a_flow_with_a_switch_is_valid_and_reads_as_one_tree():
    g = _flow()
    assert _errors(g) == []
    # a line that leaves a switch carries the data of the step before the switch
    assert flows.feeder(g, _edge(g, "e3"))["id"] == "decide" and flows.feeder(g, _edge(g, "e5"))["id"] == "decide"
    sw = _node(g, "sw")
    assert flows.edge_exit(_edge(g, "e3"), sw) == "urgent" and flows.edge_exit(_edge(g, "e4"), sw) == "else"
    assert flows.edge_exit(_edge(g, "e5"), sw) is None and flows.edge_exit({"data": {"exit": "nope"}}, sw) is None
    assert flows.material_edge(g, "sw")["id"] == "e2" and flows.lineage_source(g, "routine") == "src"
    order = flows.topo_order(g)
    assert order.index("decide") < order.index("sw") < order.index("urgent") < order.index("slip")
    # a test of one step behind a switch keeps the switch and what it tests
    assert {"src", "decide", "sw", "urgent"} <= {n["id"] for n in flows.prune_to(g, "urgent")["nodes"]}
    # a path may have no line, Everything else too, and a path may have several
    stop = _flow()
    stop["nodes"] = [n for n in stop["nodes"] if n["id"] not in ("routine", "o_routine")]
    stop["edges"] = [e for e in stop["edges"] if "routine" not in (e["source"], e["target"])]
    assert _errors(stop) == []
    two = _flow()
    two["nodes"] += [_step("also", "Also urgent"), {"id": "o_also", "type": "output", "data": {"title": "Also"}}]
    two["edges"] += [{"id": "e11", "source": "sw", "target": "also", "data": {"exit": "urgent", "instruction": "reduce"}},
                     {"id": "e12", "source": "also", "target": "o_also", "data": {}}]
    assert _errors(two) == []
    assert _errors(_three()) == [] and _errors(_three("item")) == []
    # a switch with nothing on any path is only warned about
    bare = _flow()
    bare["edges"] = [e for e in bare["edges"] if e["source"] != "sw"]
    warned = [p["message"] for p in flows.validate(bare, MODELS) if p["node_id"] == "sw"]
    assert warned == ["Urgent? goes nowhere. Connect a step to one of its paths."]


def test_the_line_in_must_come_from_a_step_with_a_schema_output():
    g = _flow()
    _node(g, "decide")["data"]["output"] = {"type": "text", "fields": []}
    msgs = _errors(g)
    assert any("Urgent? tests a field, so the step before it needs a schema output" in m and "Decide has a text output" in m
               and "or move the switch" in m for m in msgs)
    g = _flow()
    _edge(g, "e2")["source"] = "src"
    assert any("Urgent? must come after a step with a schema output" in m and "Fax is a file" in m for m in _errors(g))
    g = _flow()
    g["edges"] = [e for e in g["edges"] if e["id"] != "e2"]
    assert any("Urgent? has no line in" in m for m in _errors(g))
    g = _flow()
    _edge(g, "e2")["data"] = {"role": "reference"}
    assert any("The line into Urgent? is a reference. A switch takes one ordinary line" in m for m in _errors(g))
    g = _flow()
    g["nodes"].append(_step("other", "Other", schema=True))
    g["edges"] += [{"id": "e11", "source": "src", "target": "other", "data": {"instruction": "map"}},
                   {"id": "e12", "source": "other", "target": "sw", "data": {}}]
    assert any("Urgent? has 2 lines in. A switch takes one" in m for m in _errors(g))


def test_the_rule_of_a_path_is_checked_as_a_filters_rule_is():
    def bad(rule: dict) -> list[str]:
        return _errors(_flow(rule))
    assert any("The path Urgent of Urgent? needs a rule" in m for m in bad({"field": "", "op": "equals", "value": "x"}))
    assert any("The path Urgent of Urgent? uses a field Decide does not output (nope)" in m for m in bad({**URGENT, "field": "nope"}))
    assert any("The path Urgent of Urgent? needs a value to compare with" in m for m in bad({**URGENT, "value": ""}))
    assert any("The path Urgent of Urgent? has a comparison the engine does not know" in m for m in bad({**URGENT, "op": "resembles"}))
    assert any("which is a table" in m for m in bad({**URGENT, "field": "rows"}))
    assert bad({"field": "route", "op": "is_true"}) == []                   # no value needed
    g = _flow(over="most")
    assert any("\"over\" setting of a path is 'most'; it must be any or all" in m for m in _errors(g))
    # every path is checked, and each message names its own path
    g = _three()
    _sw(g)["paths"][1]["rule"]["field"] = "nope"
    assert _errors(g) == ["The path Urgent of Sort uses a field Decide does not output (nope)."]
    # the very same function checks a filter's rule, with the filter named in the message
    step = _node(_flow(), "decide")
    assert flows.rule_problems("The filter into X", {**URGENT, "field": "nope"}, step) == \
        ["The filter into X uses a field Decide does not output (nope)."]
    # a rule on a line that leaves a switch (a Filter on a path) reads the fields of the step before the switch
    g = _flow()
    _edge(g, "e3")["data"] = {"exit": "urgent", "instruction": "filter", "rule": {"field": "route", "op": "equals", "value": "URGENT"}}
    assert _errors(g) == []
    _edge(g, "e3")["data"]["rule"]["field"] = "nope"
    assert any("The filter into Urgent note uses a field Decide does not output (nope)" in m for m in _errors(g))


def test_a_switch_needs_paths_with_names_and_ids_of_their_own():
    def said(change) -> list[str]:
        g = _three()
        change(_sw(g))
        return _errors(g)

    assert said(lambda d: d.update(paths=[])) == ["Sort needs at least one path. Add a path with a name and a rule.",
                                                  "The line from Sort to A does not say which path it leaves by. It must be one of: Everything else.",
                                                  "The line from Sort to B does not say which path it leaves by. It must be one of: Everything else."]
    assert any("Sort needs at least one path" in m for m in said(lambda d: d.pop("paths")))
    # an entry that is not a path is said, not dropped in silence
    assert said(lambda d: d["paths"].append("stat")) == [
        "Sort: entry 3 of its \"paths\" is not a path. Each path is an object with an id, a name and a rule."]
    assert any("entry 1 of its \"paths\" is not a path" in m for m in said(lambda d: d["paths"].insert(0, None)))
    assert said(lambda d: d["paths"][0].update(name="  ")) == ["Sort: path 1 has no name. Give each path a name."]
    assert said(lambda d: d["paths"][1].update(name="stat")) == ["Sort: two paths are both named stat. Give each its own name."]
    for name in ("Everything else", "everything  ELSE"):
        assert said(lambda d: d["paths"][0].update(name=name)) == \
            ["Sort: a path cannot be named Everything else. That is the name of the last path, which every switch has."]
    assert "Sort: two paths have the same id (stat). Each needs its own." in said(lambda d: d["paths"][1].update(id="stat"))
    assert any("Sort: the path Stat has no id" in m for m in said(lambda d: d["paths"][0].update(id="")))
    assert any('Sort: the path Stat has the id "else", which is kept for Everything else' in m
               for m in said(lambda d: d["paths"][0].update(id="else")))
    assert said(lambda d: d.update(mode="sometimes")) == ["Sort: its \"mode\" setting is 'sometimes'; it must be document or item."]


def test_what_the_paths_of_a_switch_may_lead_to():
    g = _flow()
    _edge(g, "e3")["data"] = {"instruction": "reduce"}                       # no path named
    assert _errors(g) == ["The line from Urgent? to Urgent note does not say which path it leaves by. "
                          "It must be one of: Urgent, Everything else."]
    g = _flow()
    _edge(g, "e3")["data"]["exit"] = "if"                                    # a path the switch does not have
    assert any("does not say which path it leaves by" in m for m in _errors(g))
    g = _flow()
    g["edges"].append({"id": "e11", "source": "sw", "target": "slip", "data": {"role": "reference"}})
    assert any("Slip cannot use a switch as a reference" in m for m in _errors(g))
    g = _flow()
    g["nodes"].append({"id": "o_sw", "type": "output", "data": {"title": "Straight out"}})
    g["edges"].append({"id": "e11", "source": "sw", "target": "o_sw", "data": {"exit": "urgent"}})
    assert any("Straight out is fed by a switch" in m for m in _errors(g))
    g = _flow()
    g["nodes"].append({"id": "sw2", "type": "switch", "data": {"title": "Second", "paths": [_path("p", "P", URGENT)]}})
    g["edges"].append({"id": "e11", "source": "sw", "target": "sw2", "data": {"exit": "urgent"}})
    assert any("Second must come after a step" in m and "another switch" in m for m in _errors(g))
    # a step with lines from two paths has two inputs: joining is by reference, not by a second line in
    g = _flow()
    g["edges"].append({"id": "e11", "source": "sw", "target": "urgent", "data": {"exit": "else", "instruction": "reduce"}})
    assert any("Urgent note is connected to the same block twice" in m for m in _errors(g))
    g = _flow()
    g["edges"].append({"id": "e11", "source": "src", "target": "urgent", "data": {"instruction": "map"}})
    assert any("Urgent note has 2 inputs to work through" in m for m in _errors(g))


def test_sorting_each_page_needs_a_deciding_step_that_reads_one_page_per_call():
    assert _errors(_three("item", decide_window=1)) == []
    said = ("Sort sorts each page, so Decide, the step that decides, must read one page per call. Set the line into Decide to "
            "Map with a window of 1 from a file, or set Sort to decide for the whole document.")
    assert _errors(_three("item", decide_window=4)) == [said]                # one answer for four pages cannot sort them
    assert _errors(_three("document", decide_window=4)) == []                # deciding for the whole document may
    g = _three("item")
    _edge(g, "e1")["data"] = {"instruction": "reduce"}
    assert _errors(g) == [said]
    # the deciding step reads the results of another step, not the pages of a file
    g = _three("item")
    g["nodes"].append(_step("first", "First", schema=True))
    _edge(g, "e1")["target"] = "first"
    g["edges"].append({"id": "e1b", "source": "first", "target": "decide", "data": {"instruction": "map", "window": 1}})
    assert _errors(g) == [said]
    assert flows.reads_one_page(_three(), "decide") and not flows.reads_one_page(g, "decide") and flows.reads_one_page(g, "first")
    # a window of 1 is the default of a line with nothing set
    g = _three("item")
    _edge(g, "e1")["data"] = {}
    assert _errors(g) == []


def test_a_run_only_if_connection_is_reported_as_replaced():
    g = _flow()
    g["edges"].append({"id": "old", "source": "decide", "target": "routine",
                       "data": {"role": "condition", "rule": dict(URGENT), "over": "any"}})
    assert any("\"Run only if\" connection, which the Switch block has replaced" in m for m in _errors(g))
    assert not hasattr(flows, "run_condition") and not hasattr(flows, "is_condition")


def test_a_value_input_may_be_the_value_of_a_paths_rule():
    g = _flow({**URGENT, "value": "{{Send when}}"})
    g["inputs"] = [{"name": "Send when", "type": "text", "default": "URGENT"}]
    assert _but_rule(flows.validate(g, MODELS)) == []                        # used, so not reported as unused either
    assert ("send when", "Send when", "sw", None) in flows.value_uses(g)
    filled = flows.apply_values(g, {"Send when": "ROUTINE"})
    assert _sw(filled)["paths"][0]["rule"]["value"] == "ROUTINE" and _sw(g)["paths"][0]["rule"]["value"] == "{{Send when}}"
    g["inputs"] = []
    assert any("Urgent? uses {{Send when}}" in m for m in _errors(g))


def test_nothing_a_person_reads_says_gate():
    """The validation messages of these graphs, and what a switch records when it decides. The reasons a run
    gives are checked word for word by the planner tests below."""
    graphs = [_flow(), _three("item", decide_window=4), _gate_flow()]
    broken = _flow()
    broken["edges"] = [e for e in broken["edges"] if e["id"] != "e2"] + [
        {"id": "old", "source": "decide", "target": "routine", "data": {"role": "condition"}},
        {"id": "r", "source": "sw", "target": "slip", "data": {"role": "reference"}}]
    broken["nodes"].append({"id": "o_sw", "type": "output", "data": {"title": "Straight out"}})
    broken["edges"].append({"id": "o", "source": "sw", "target": "o_sw", "data": {}})
    _sw(broken)["paths"] = []
    for g in graphs + [broken]:
        for p in flows.validate(g, MODELS):
            assert "gate" not in p["message"].lower(), p["message"]
    out = flows.switch_outcome(_sw(_three()), [{"route": "ROUTINE"}], "Decide")
    assert "gate" not in json.dumps(out).lower()


# ------------------------------------------------------------ a flow drawn with the earlier gate block

def test_a_flow_with_a_gate_is_read_as_a_flow_with_a_switch():
    old = _gate_flow(over="all")
    kept = copy.deepcopy(old)
    new = flows.upgrade(old)
    assert old == kept                                                       # the graph handed in is not changed
    assert _node(new, "sw") == {"id": "sw", "type": "switch", "data": {
        "title": "Urgent?", "mode": "document", "paths": [{"id": "if", "name": "If", "rule": URGENT, "over": "all"}]}}
    assert _edge(new, "e3")["data"]["exit"] == "if" and _edge(new, "e4")["data"]["exit"] == "else"
    assert _edge(new, "e4")["data"] == {"exit": "else", "instruction": "map", "window": 2, "consume": "both"}     # the line is otherwise as it was
    assert [n for n in new["nodes"] if n["id"] != "sw"] == [n for n in old["nodes"] if n["id"] != "sw"]
    # converting again changes nothing, and a flow with no gate is handed back as it is
    assert flows.upgrade(new) is new and flows.upgrade(copy.deepcopy(new)) == new
    plain = _flow()
    assert flows.upgrade(plain) is plain
    assert flows.upgrade({}) == {} and flows.upgrade(None) is None and flows.upgrade({"nodes": "x"}) == {"nodes": "x"}
    # it is accepted, not refused: it has no problems, and it is the same flow as the one drawn with a switch
    assert _but_rule(flows.validate(old, MODELS)) == []
    assert flows.meaning(old) == flows.meaning(new)
    same = _flow(over="all")
    _sw(same)["paths"][0].update(id="if", name="If")
    _sw(same)["mode"] = "document"
    _edge(same, "e3")["data"]["exit"] = "if"
    assert flows.meaning(old) == flows.meaning(same)
    # the estimate of the old graph is the estimate of the new one
    a, b = flows.estimate(_gate_flow(), 12, CFG), flows.estimate(flows.upgrade(_gate_flow()), 12, CFG)
    assert a == b and a["switches"][0]["exits"][0]["name"] == "If" and a["switches"][0]["exits"][1]["name"] == ELSE
    # a rule that used a value input still does
    old = _gate_flow()
    _node(old, "sw")["data"]["rule"]["value"] = "{{Send when}}"
    old["inputs"] = [{"name": "Send when", "type": "text", "default": "URGENT"}]
    assert _but_rule(flows.validate(old, MODELS)) == []
    assert [i["name"] for i in flows.prune_to(old, "urgent")["inputs"]] == ["Send when"]     # a test of one step keeps the input
    assert _node(flows.prune_to(old, "urgent"), "sw")["type"] == "switch"
    # a gate with a setting that was refused before is still refused, in the words of a switch
    assert any("it must be any or all" in m for m in _errors(_gate_flow(over="most")))


def test_every_way_a_graph_comes_in_converts_it():
    old = _gate_flow()
    # accepted through the API (a saved draft, an import, a run with a graph of its own)
    checked = api.checked_graph({**old, "inputs": []})
    assert _node(checked, "sw")["type"] == "switch" and _edge(checked, "e4")["data"]["exit"] == "else"
    # read from the database: a stored flow, a saved version, a job's own copy
    # It is converted where a graph column is read (flows.stored), by the name of the column and never by the
    # shape of a value: the row comes back with its graph converted and everything else in it as it was stored.
    looks_like_one = {"nodes": [{"id": "V-101", "type": "gate", "size": "2 in"}]}
    row = {"job_id": "job_1", "graph": copy.deepcopy(old), "input_values": copy.deepcopy(looks_like_one),
           "documents": {"src": {"document_id": "doc_1"}}}
    read = flows.stored(row)
    assert read is row and read["graph"] == flows.upgrade(old) and _node(read["graph"], "sw")["data"]["paths"][0]["id"] == "if"
    assert read["input_values"] == looks_like_one and read["documents"] == {"src": {"document_id": "doc_1"}}
    assert flows.stored(None) is None and flows.stored({"name": "x"}) == {"name": "x"}
    # nothing is converted behind the application's back: the database's JSON is read by the stock reader
    assert not hasattr(db_module, "read_json") and not hasattr(db_module, "set_json_loads")
    # submitted to the planner (the command line, the public endpoint): the job keeps the converted graph
    run = _Planned().submit(_gate_flow(), {"document_id": "doc_1", "name": "fax.pdf", "pages": 3, "kind": "pdf", "page_tokens": None})
    assert _node(run.job["graph"], "sw")["type"] == "switch" and run.steps["sw"]["node_type"] == "switch"
    run.finish("decide", [{"route": "ROUTINE"}])
    assert run.steps["sw"]["gate_exit"] == "else" and run.calls("routine") and run.steps["urgent"]["state"] == "skipped"
    assert run.steps["urgent"]["skip_reason"] == "Urgent? took the path Everything else (Decide: route is URGENT was not so)"


def test_json_that_only_looks_like_a_graph_comes_back_from_the_database_untouched():
    """A step's result or a value input can hold a list named "nodes" with a column "type" that says "gate": a
    table of valves, say. It is not a graph, and reading it from the database must not change it."""
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    from doc_engine.config import postgres_conninfo
    try:
        conn = psycopg.connect(**postgres_conninfo(load_config(ROOT / "config.fake.yaml")), connect_timeout=3,
                               row_factory=dict_row)
    except Exception as e:                                   # no database here: the end-to-end check covers it
        pytest.skip(f"no database to read from: {type(e).__name__}")
    output_data = {"nodes": [{"id": "V-101", "type": "gate", "size": "2 in"}]}
    input_values = {"nodes": [{"id": "V-101", "type": "gate"}], "edges": "none"}
    bare = {"nodes": [{"id": "g", "type": "gate", "data": {"rule": {"field": "a"}, "over": "all"}}],
            "edges": [{"source": "g", "target": "x", "data": {"exit": "otherwise"}}]}
    with conn:
        conn.execute("CREATE TEMP TABLE looks_like_a_graph (output_data jsonb, input_values jsonb, bare json, graph jsonb)")
        conn.execute("INSERT INTO looks_like_a_graph VALUES (%s, %s, %s, %s)",
                     (Jsonb(output_data), Jsonb(input_values), json.dumps(bare), Jsonb(_gate_flow())))
        row = conn.execute("SELECT * FROM looks_like_a_graph").fetchone()
    assert row["output_data"] == output_data and row["input_values"] == input_values and row["bare"] == bare
    # a graph column is as it was stored too, until the application reads it as a graph
    assert row["graph"] == _gate_flow() and _node(flows.stored(row)["graph"], "sw")["type"] == "switch"


def test_a_job_that_ran_with_a_gate_is_still_shown():
    # what such a job kept for its gate: the exit, "if" or "otherwise", and why. Nothing else.
    took_if = {"node_id": "g", "node_type": "gate", "title": "Urgent?", "state": "done", "skip_reason": None,
               "gate_exit": "if", "gate_why": "Decide: route is URGENT was so", "switch_result": None}
    rec = flows.switch_result(took_if)
    assert rec["mode"] == "document" and rec["taken"] == {"id": "if", "name": "If"} and rec["why"] == "Decide: route is URGENT was so"
    assert [(p["id"], p["name"], p["items"]) for p in rec["paths"]] == [("if", "If", None), ("else", ELSE, None)]
    other = flows.switch_result({**took_if, "gate_exit": "otherwise", "gate_why": "Decide: route is URGENT was not so"})
    assert other["taken"] == {"id": "else", "name": ELSE}
    # as the results and the public API list it
    assert planner.switch_summary({**took_if, "gate_exit": "otherwise", "gate_why": "why"}) == {
        "mode": "document", "exit": "else", "path": ELSE, "reason": "why",
        "paths": [{"id": "if", "name": "If", "items": None, "pages": None}, {"id": "else", "name": ELSE, "items": None, "pages": None}]}
    # one that took neither exit, one that failed, one not reached: no path, and the reason it kept
    for state, reason in (("skipped", "Decide produced no result to test"), ("failed", "Did not run, because Decide failed"), ("waiting", None)):
        row = {**took_if, "state": state, "gate_exit": None, "gate_why": None, "skip_reason": reason}
        assert flows.switch_result(row) is None
        assert planner.switch_summary(row) == {"mode": None, "exit": None, "path": None, "reason": reason, "paths": []}
    # the events such a job left are given in the words of a switch
    old = {"event_id": 7, "kind": "gate_decided", "node_id": "g", "data": {"exit": "otherwise", "why": "w", "results": 3, "matched": 0}}
    new = flows.upgrade_event(old)
    assert new["kind"] == "switch_decided" and new["event_id"] == 7 and old["kind"] == "gate_decided"
    assert (new["data"]["mode"], new["data"]["taken"], new["data"]["why"], new["data"]["results"]) == \
        ("document", {"id": "else", "name": ELSE}, "w", 3)
    assert [p["id"] for p in new["data"]["paths"]] == ["if", "else"]
    assert flows.upgrade_event({"kind": "step_skipped", "data": {"reason": "r", "output": False, "gate": True}})["data"] == \
        {"reason": "r", "output": False, "switch": True}
    for same in ({"kind": "step_skipped", "data": {"reason": "r", "output": False, "switch": False}},
                 {"kind": "switch_decided", "data": {"mode": "item"}}, {"kind": "step_done", "data": {"items": 2}}, {"kind": "x", "data": None}):
        assert flows.upgrade_event(same) is same
    # a job caught half way by the change: its gate had decided, and the steps behind it are planned now. The line
    # that was "otherwise" is "else" in the graph as it is read, and it is the one that runs.
    row = {**took_if, "gate_exit": "otherwise", "gate_why": "w", "items": [{"pages": [1], "task_id": 7, "src": "s"}]}
    assert planner.skip_reason(row, True, "else", ELSE) is None and flows.exit_items(row, "else") == row["items"]
    assert planner.skip_reason(row, True, "if", "If") == "Urgent? took the path Everything else (w)" and flows.exit_items(row, "if") == []
    # the old sample file, kept as it was: it converts, validates and estimates
    doc = json.loads((ROOT / "tests" / "legacy_gate_flow.json").read_text())
    assert any(n["type"] == "gate" for n in doc["graph"]["nodes"]) and _but_rule(flows.validate(doc["graph"], MODELS)) == []
    est = flows.estimate(doc["graph"], 30, CFG)
    assert [x["id"] for x in est["switches"][0]["exits"]] == ["if", "else"]


# ------------------------------------------------------------ the estimate

def _without_switch(graph: dict) -> dict:
    """The same flow with every path connected to the tested step directly: all of them always run."""
    g = copy.deepcopy(graph)
    g["nodes"] = [n for n in g["nodes"] if n["type"] != "switch"]
    g["edges"] = [e for e in g["edges"] if e["target"] != "sw"]
    for e in g["edges"]:
        if e["source"] == "sw":
            e["source"] = "decide"
            e["data"].pop("exit")
    return g


def test_the_estimate_counts_what_is_before_the_switch_and_the_dearest_path():
    g = _flow(decide_window=1)
    _node(g, "routine")["data"]["max_tokens"] = 4000                     # Everything else is the dearer one
    est = flows.estimate(g, 12, CFG)
    both = flows.estimate(_without_switch(g), 12, CFG)
    per, per_both = est["per_node"], both["per_node"]
    # a step behind a switch is sized exactly as if it were connected to the step before the switch
    for nid in ("decide", "urgent", "routine", "slip"):
        for key in ("calls", "items_in", "input_per_call", "output_tokens", "cost"):
            assert per[nid][key] == pytest.approx(per_both[nid][key]), (nid, key)
    assert per["routine"]["cost"] > per["urgent"]["cost"] > 0
    assert both["cost"] == pytest.approx(sum(per[n]["cost"] for n in ("decide", "urgent", "routine", "slip")))
    # the total leaves the cheaper path out, and says a switch is present
    assert est["cost"] == pytest.approx(both["cost"] - per["urgent"]["cost"])
    assert est["calls"] == both["calls"] - per["urgent"]["calls"]
    assert est["output_tokens"] == pytest.approx(both["output_tokens"] - per["urgent"]["output_tokens"])
    assert est["switches"] == [{"node_id": "sw", "title": "Urgent?", "mode": "document", "counted": "else", "exits": [
        {"id": "urgent", "name": "Urgent", "cost": pytest.approx(per["urgent"]["cost"]), "counted": False},
        {"id": "else", "name": ELSE, "cost": pytest.approx(per["routine"]["cost"]), "counted": True}]}]
    assert per["sw"]["switch"] is True and per["sw"]["counted_exit"] == "else" and "cost" not in per["sw"]
    assert per["urgent"]["counted"] is False and per["o_urgent"]["counted"] is False
    assert all(per[n]["counted"] for n in ("decide", "sw", "routine", "slip", "o_routine", "o_slip"))
    assert both.get("switches") == [] and "gates" not in est
    # the other way round, the path is counted
    _node(g, "routine")["data"]["max_tokens"] = 10
    _node(g, "routine")["data"]["expected_output"] = 1
    _edge(g, "e4")["data"] = {"exit": "else", "instruction": "reduce"}
    _node(g, "urgent")["data"]["max_tokens"] = 4000
    assert flows.estimate(g, 12, CFG)["switches"][0]["counted"] == "urgent"
    # a path with no line costs nothing, and a switch on a path of a switch is counted inside that path
    inner = _flow(decide_window=1)
    inner["nodes"] += [_step("deep", "Deep", schema=True),
                       {"id": "s2", "type": "switch", "data": {"title": "Second", "paths": [_path("p", "P", URGENT)]}},
                       _step("a", "A"), _step("b", "B")]
    inner["edges"] += [{"id": "x1", "source": "sw", "target": "deep", "data": {"exit": "urgent", "instruction": "reduce"}},
                       {"id": "x2", "source": "deep", "target": "s2", "data": {}},
                       {"id": "x3", "source": "s2", "target": "a", "data": {"exit": "p", "instruction": "reduce"}},
                       {"id": "x4", "source": "s2", "target": "b", "data": {"exit": "else", "instruction": "reduce"}}]
    _node(inner, "a")["data"]["max_tokens"] = 6000
    _node(inner, "routine")["data"].update(max_tokens=10, expected_output=1)
    _edge(inner, "e4")["data"] = {"exit": "else", "instruction": "reduce"}
    e2 = flows.estimate(inner, 12, CFG)
    p2 = e2["per_node"]
    assert [x["node_id"] for x in e2["switches"]] == ["sw", "s2"] and e2["switches"][1]["counted"] == "p"
    path_side = p2["urgent"]["cost"] + p2["deep"]["cost"] + p2["a"]["cost"]
    assert e2["switches"][0]["counted"] == "urgent"
    assert [x["cost"] for x in e2["switches"][0]["exits"]] == [pytest.approx(path_side), pytest.approx(p2["routine"]["cost"])]
    assert e2["cost"] == pytest.approx(p2["decide"]["cost"] + path_side + p2["slip"]["cost"])
    assert p2["b"]["counted"] is False and p2["routine"]["counted"] is False and p2["a"]["counted"] is True


@pytest.mark.parametrize("mode", ["document", "item"])
def test_the_estimate_of_three_exits_counts_the_dearest_in_both_modes(mode):
    g = _three(mode)
    _node(g, "b")["data"]["max_tokens"] = 60000                          # Urgent, the second path, is the dearest
    est = flows.estimate(g, 12, CFG)
    apart = flows.estimate(_without_switch(g), 12, CFG)
    per = est["per_node"]
    # each exit is sized as if every item went down it, whichever way the switch decides
    for nid in ("a", "b", "c"):
        assert per[nid]["items_in"] == 12 and per[nid]["cost"] == pytest.approx(apart["per_node"][nid]["cost"])
    assert (per["a"]["calls"], per["b"]["calls"], per["c"]["calls"]) == (6, 1, 12)
    [sw] = est["switches"]
    assert (sw["node_id"], sw["title"], sw["mode"], sw["counted"]) == ("sw", "Sort", mode, "urgent")
    assert sw["exits"] == [{"id": "stat", "name": "Stat", "cost": pytest.approx(per["a"]["cost"]), "counted": False},
                           {"id": "urgent", "name": "Urgent", "cost": pytest.approx(per["b"]["cost"]), "counted": True},
                           {"id": "else", "name": ELSE, "cost": pytest.approx(per["c"]["cost"]), "counted": False}]
    assert per["sw"] == {"items_in": 12, "items_out": 12, "switch": True, "mode": mode, "counted_exit": "urgent", "counted": True,
                         "exit_cost": {"stat": pytest.approx(per["a"]["cost"]), "urgent": pytest.approx(per["b"]["cost"]),
                                       "else": pytest.approx(per["c"]["cost"])}}
    # the total is what is before the switch and that one exit: at most this, whatever the run finds
    assert est["cost"] == pytest.approx(per["decide"]["cost"] + per["b"]["cost"])
    assert est["calls"] == per["decide"]["calls"] + per["b"]["calls"]
    assert [per[n]["counted"] for n in ("a", "o_a", "b", "o_b", "c", "o_c")] == [False, False, True, True, False, False]
    # Everything else can be the dearest, and two lines on one exit are added together
    _node(g, "c")["data"]["max_tokens"] = 20000
    g["nodes"].append(_step("c2", "C2"))
    g["edges"].append({"id": "ec2", "source": "sw", "target": "c2", "data": {"exit": "else", "instruction": "reduce"}})
    est = flows.estimate(g, 12, CFG)
    assert est["switches"][0]["counted"] == "else"
    assert est["switches"][0]["exits"][2]["cost"] == pytest.approx(est["per_node"]["c"]["cost"] + est["per_node"]["c2"]["cost"])
    # exits that cost the same: the first, in the order they are tested
    even = _three(mode)
    for e in ("ea", "eb", "ec"):
        _edge(even, e)["data"].update(instruction="reduce", consume="pages")
    assert flows.estimate(even, 12, CFG)["switches"][0]["counted"] == "stat"


def test_the_estimate_of_a_switch_that_is_not_connected_yet():
    whole = flows.estimate(_flow(decide_window=1), 12, CFG)
    # a switch just added from the library, with no path, no line in and none out: the figures of the flow are as they were
    g = _flow(decide_window=1)
    g["nodes"].append({"id": "s9", "type": "switch", "data": {"title": "New switch"}})
    est = flows.estimate(g, 12, CFG)
    assert est["cost"] == pytest.approx(whole["cost"]) and est["calls"] == whole["calls"] > 0
    assert est["per_node"]["s9"] == {"switch": True, "mode": "document", "counted_exit": "else", "exit_cost": {"else": 0.0}, "counted": True}
    assert [x["node_id"] for x in est["switches"]] == ["sw", "s9"]
    assert est["switches"][1]["exits"] == [{"id": "else", "name": ELSE, "cost": 0.0, "counted": True}]
    # the line in was deleted: the steps on the paths cannot be sized, and the rest of the flow still is
    g = _flow(decide_window=1)
    g["edges"] = [e for e in g["edges"] if e["id"] != "e2"]
    est = flows.estimate(g, 12, CFG)
    per = est["per_node"]
    assert per["sw"]["switch"] is True and "urgent" not in per and "routine" not in per
    assert est["cost"] == pytest.approx(per["decide"]["cost"] + per["slip"]["cost"]) and est["cost"] > 0
    # the step the switch tests is itself not connected, and so is a switch with lines out and nothing in
    g = _flow(decide_window=1)
    g["edges"] = [e for e in g["edges"] if e["id"] not in ("e1", "e5")]
    est = flows.estimate(g, 12, CFG)
    assert est["cost"] == 0 and est["calls"] == 0 and est["per_node"]["sw"]["exit_cost"] == {"urgent": 0.0, "else": 0.0}
    # a line that names no path of its switch is counted under the first, and a flow that is nothing but a switch
    g = _flow(decide_window=1)
    _edge(g, "e3")["data"].pop("exit")
    assert flows.estimate(g, 12, CFG)["switches"][0]["exits"][0]["cost"] > 0
    assert flows.estimate({"nodes": [{"id": "g", "type": "switch", "data": {}}], "edges": []}, 12, CFG)["cost"] == 0


# ------------------------------------------------------------ a run, with the planner's own decisions

STEPS_SQL = "SELECT node_id, state, planned, items, title, skip_reason, gate_exit, gate_why, switch_result FROM job_steps"
DECIDED_SQL = "UPDATE job_steps SET state = 'done', gate_exit = %s, gate_why = %s, switch_result = %s"


class _Cursor:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = rows or []

    async def fetchall(self) -> list[dict]:
        return self.rows

    async def fetchone(self) -> dict | None:
        return self.rows[0] if self.rows else None


class _Run:
    """One job in memory. The statements the planner sends while it decides are answered from `steps` and
    `tasks`; a step that is planned "runs" at once, with the results it was given, and finishes. A step's
    results are one per page: result i is the answer for page i + 1."""

    def __init__(self, graph: dict, results: dict[str, list[Any]] | None = None) -> None:
        self.graph = graph
        self.job = {"job_id": "j", "graph": graph}
        self.results = results or {}
        self.tasks: dict[int, Any] = {}
        self.events: list[tuple[str, str, dict]] = []
        self.planned: dict[str, dict] = {}                 # step id -> what plan_target was handed
        self.steps = {n["id"]: {"node_id": n["id"], "title": flows.node_title(n), "state": "waiting", "planned": False,
                                "items": None, "skip_reason": None, "gate_exit": None, "gate_why": None, "switch_result": None}
                      for n in graph["nodes"]}

    async def execute(self, sql: str, params: tuple = ()) -> _Cursor:
        sql = " ".join(sql.split())
        if sql.startswith(STEPS_SQL):
            return _Cursor([dict(self.steps[n]) for n in params[1] if n in self.steps])
        if sql.startswith("UPDATE job_steps SET planned = true"):
            self.steps[params[1]]["planned"] = True
        elif sql.startswith("UPDATE job_steps SET state = 'skipped', skip_reason = %s"):
            self.steps[params[2]].update(state="skipped", skip_reason=params[0], items=[])
        elif sql.startswith(DECIDED_SQL):
            self.steps[params[6]].update(state="done", gate_exit=params[0], gate_why=params[1], switch_result=params[2].obj,
                                         items_in=params[3], items=params[4].obj)
        elif sql.startswith("INSERT INTO events"):
            self.events.append((params[0], params[2], params[5].obj))
        elif sql.startswith("INSERT INTO quota"):       # the model's quota row is made sure of; nothing to keep
            pass
        elif sql.startswith("SELECT task_id, output_data FROM tasks"):
            return _Cursor([{"task_id": t, "output_data": self.tasks[t]} for t in sorted(params[0], reverse=True)])
        else:
            raise AssertionError(f"a statement the test does not know: {sql[:90]}")
        return _Cursor()

    async def plan_target(self, conn, cfg, job, src, edge, target, items, ref_items) -> None:
        nid = target["id"]
        assert nid not in self.planned, f"{nid} was planned twice"
        self.planned[nid] = {"from": src["id"], "edge": edge["id"], "items": items, "refs": ref_items}
        if target["type"] == "output":
            self.steps[nid].update(state="done", items=items)
        else:
            out = []
            for i, data in enumerate(self.results.get(nid, [{}])):
                tid = len(self.tasks) + 1
                self.tasks[tid] = data
                out.append({"pages": [i + 1], "task_id": tid, "src": "src"})
            self.steps[nid].update(state="done", items=out)
        await planner.plan_from(conn, cfg, job, nid)

    def go(self, monkeypatch) -> "_Run":
        monkeypatch.setattr(planner, "plan_target", self.plan_target)

        async def run() -> None:
            for n in flows.sources(self.graph):
                self.steps[n["id"]].update(state="done", planned=True, items=[{"pages": [1], "task_id": None, "src": n["id"]}])
            for n in flows.sources(self.graph):
                await planner.plan_from(self, CFG, self.job, n["id"])
        asyncio.run(run())
        # every block is settled: the job would finish as done
        assert all(s["state"] in ("done", "skipped") for s in self.steps.values()), self.steps
        return self

    def state(self, nid: str) -> str:
        return self.steps[nid]["state"]

    def why(self, nid: str) -> str:
        return self.steps[nid]["skip_reason"] or ""

    def pages(self, nid: str) -> list[int]:
        """The pages of the items a step was handed, in order."""
        return [p for it in self.planned[nid]["items"] for p in it["pages"]]


def test_rule_met_runs_the_path_and_skips_everything_else(monkeypatch):
    r = _Run(_flow(), {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    sw = r.steps["sw"]
    assert (sw["state"], sw["gate_exit"], sw["gate_why"]) == ("done", "urgent", "Decide: route is URGENT was so")
    record = {"mode": "document", "taken": {"id": "urgent", "name": "Urgent"}, "why": "Decide: route is URGENT was so", "results": 1,
              "paths": [{"id": "urgent", "name": "Urgent", "items": 1, "pages": [1], "matched": 1},
                        {"id": "else", "name": ELSE, "items": 0, "pages": [], "matched": None}]}
    assert sw["switch_result"] == record and ("switch_decided", "sw", record) in r.events
    # the step on the path receives the data of the step before the switch, unchanged, on its own line
    assert r.planned["urgent"] == {"from": "decide", "edge": "e3", "items": r.steps["decide"]["items"], "refs": {}}
    assert r.steps["sw"]["items"] == r.steps["decide"]["items"]
    # the step on Everything else does not run, and says which path the switch took and why
    assert "routine" not in r.planned and r.state("routine") == "skipped"
    assert r.why("routine") == "Urgent? took the path Urgent (Decide: route is URGENT was so)"
    # no call was made for the switch or for the path not taken: the only tasks are those of the steps that ran
    assert len(r.tasks) == 3 and {k for k in r.planned if not k.startswith("o_")} == {"decide", "urgent", "slip"}


def test_rule_not_met_sends_the_run_down_everything_else(monkeypatch):
    r = _Run(_flow(), {"decide": [{"route": "ROUTINE"}]}).go(monkeypatch)
    assert r.steps["sw"]["gate_exit"] == "else" and r.steps["sw"]["gate_why"] == "Decide: route is URGENT was not so"
    assert r.steps["sw"]["switch_result"]["taken"] == {"id": "else", "name": ELSE}
    # Routine has its own instruction and its own "what each call receives" on its line, and still works on Decide's data
    assert r.planned["routine"]["from"] == "decide" and r.planned["routine"]["edge"] == "e4"
    assert r.planned["routine"]["items"] == r.steps["decide"]["items"]
    assert "urgent" not in r.planned and r.why("urgent") == "Urgent? took the path Everything else (Decide: route is URGENT was not so)"


def test_a_switch_with_three_paths_takes_each_of_them(monkeypatch):
    for answers, took, ran in (([{"route": "STAT"}, {"route": "URGENT"}], "stat", "a"),      # both rules met: the first wins
                               ([{"route": "ROUTINE"}, {"route": "URGENT"}], "urgent", "b"),
                               ([{"route": "ROUTINE"}, {"route": "ROUTINE"}], "else", "c")):
        r = _Run(_three(), {"decide": answers}).go(monkeypatch)
        rec = r.steps["sw"]["switch_result"]
        assert r.steps["sw"]["gate_exit"] == took == rec["taken"]["id"]
        # all the items go down the path taken, and the steps behind every other path are skipped
        assert [n for n in ("a", "b", "c") if n in r.planned] == [ran] and r.planned[ran]["items"] == r.steps["decide"]["items"]
        assert {p["id"]: p["items"] for p in rec["paths"]} == {x: (2 if x == took else 0) for x in ("stat", "urgent", "else")}
        name = rec["taken"]["name"]
        for nid in {"a", "b", "c"} - {ran}:
            assert r.state(nid) == r.state(f"o_{nid}") == "skipped"
            assert r.why(nid) == f"Sort took the path {name} ({rec['why']})"
            assert r.why(f"o_{nid}") == f"{nid.upper()} did not run, because Sort took the path {name} ({rec['why']})"
        assert r.state(f"o_{ran}") == "done"


def test_a_run_that_ends_on_a_path_with_nothing_after_it_is_finished(monkeypatch):
    # Everything else leads to nothing; so does the path Stat. Whichever is taken, every block is settled (see _Run.go)
    g = _three()
    g["nodes"] = [n for n in g["nodes"] if n["id"] not in ("a", "o_a", "c", "o_c")]
    g["edges"] = [e for e in g["edges"] if e["id"] in ("e1", "e2", "eb", "ob")]
    assert _errors(g) == []
    for route, took in (("ROUTINE", "else"), ("STAT", "stat")):
        r = _Run(g, {"decide": [{"route": route}]}).go(monkeypatch)
        assert r.steps["sw"]["gate_exit"] == took and r.state("sw") == "done"
        # the output on the path not taken is still there, marked as not written, with the reason
        assert r.state("b") == r.state("o_b") == "skipped" and r.steps["o_b"]["items"] == []
        assert r.why("o_b").startswith("B did not run, because Sort took the path ")
        assert len(r.tasks) == 1                                              # only Decide made a call


def test_any_and_all_decide_a_run_with_several_results(monkeypatch):
    pages = [{"route": "ROUTINE"}, {"route": "URGENT"}, {"route": "ROUTINE"}]
    any_ = _Run(_flow(), {"decide": pages}).go(monkeypatch)
    assert any_.steps["sw"]["gate_exit"] == "urgent" and "urgent" in any_.planned and any_.state("routine") == "skipped"
    assert len(any_.planned["urgent"]["items"]) == 3                      # every result is handed on, not only the matches
    every = _Run(_flow(over="all"), {"decide": pages}).go(monkeypatch)
    assert every.steps["sw"]["gate_exit"] == "else" and "routine" in every.planned and every.state("urgent") == "skipped"
    assert every.why("urgent") == ("Urgent? took the path Everything else (Decide: route is URGENT was so for 1 of 3 results, "
                                   "and the rule needs every one)")


def test_sorting_sends_each_item_down_one_path_in_the_original_order(monkeypatch):
    answers = [{"route": r} for r in ("ROUTINE", "STAT", "URGENT", "STAT", "ROUTINE", "URGENT", "STAT")]     # pages 1 to 7
    r = _Run(_three("item"), {"decide": answers}).go(monkeypatch)
    sw = r.steps["sw"]
    assert sw["state"] == "done" and sw["gate_exit"] is None and sw["gate_why"] is None       # no one path is taken
    record = {"mode": "item", "taken": None, "why": None, "results": 7, "paths": [
        {"id": "stat", "name": "Stat", "items": 3, "pages": [2, 4, 7]},
        {"id": "urgent", "name": "Urgent", "items": 2, "pages": [3, 6]},
        {"id": "else", "name": ELSE, "items": 2, "pages": [1, 5]}]}
    assert sw["switch_result"] == record and ("switch_decided", "sw", record) in r.events
    # each path's line receives only that path's items, in the order of the file, as Decide made them
    assert (r.pages("a"), r.pages("b"), r.pages("c")) == ([2, 4, 7], [3, 6], [1, 5])
    decide = {it["pages"][0]: it for it in r.steps["decide"]["items"]}
    for nid in ("a", "b", "c"):
        assert r.planned[nid]["items"] == [decide[p] for p in r.pages(nid)] and r.planned[nid]["from"] == "decide"
    # no item is in two paths, and none is lost
    assert sorted(r.pages("a") + r.pages("b") + r.pages("c")) == [1, 2, 3, 4, 5, 6, 7]
    # the switch's own items say where each went
    assert [(it["pages"][0], it["exit"]) for it in sw["items"]] == [(1, "else"), (2, "stat"), (3, "urgent"), (4, "stat"),
                                                                    (5, "else"), (6, "urgent"), (7, "stat")]
    assert all("exit" not in it for nid in ("a", "b", "c") for it in r.planned[nid]["items"])


def test_a_path_that_no_page_went_to_is_skipped_and_says_so(monkeypatch):
    g = _three("item")
    g["nodes"] += [_step("more", "More")]
    g["edges"] += [{"id": "em", "source": "b", "target": "more", "data": {"instruction": "reduce"}}]
    r = _Run(g, {"decide": [{"route": "STAT"}, {"route": "ROUTINE"}, {"route": "STAT"}]}).go(monkeypatch)
    assert (r.pages("a"), r.pages("c")) == ([1, 3], [2]) and "b" not in r.planned
    assert r.state("b") == "skipped" and r.why("b") == "No pages went to Urgent at Sort"
    # what works through it says so too, in words that follow "because", all the way down
    assert r.why("o_b") == "B did not run, because no pages went to Urgent at Sort"
    assert r.why("more") == "B did not run, because no pages went to Urgent at Sort"
    assert [p["items"] for p in r.steps["sw"]["switch_result"]["paths"]] == [2, 0, 1]
    # nothing went to Everything else: the steps behind it are skipped the same way
    r = _Run(_three("item"), {"decide": [{"route": "STAT"}, {"route": "URGENT"}]}).go(monkeypatch)
    assert r.why("c") == "No pages went to Everything else at Sort" and r.state("o_c") == "skipped"
    assert (r.pages("a"), r.pages("b")) == ([1], [2])
    # every item to one path: both others are skipped, and the run still settles
    r = _Run(_three("item"), {"decide": [{"route": "ROUTINE"}] * 3}).go(monkeypatch)
    assert r.pages("c") == [1, 2, 3] and r.state("a") == r.state("b") == "skipped"
    # the reason, by itself
    row = {"state": "done", "title": "Sort", "switch_result": r.steps["sw"]["switch_result"]}
    assert planner.skip_reason(row, True, "stat", "Stat") == "No pages went to Stat at Sort"
    assert planner.skip_reason(row, True, "else", ELSE) is None


def test_the_paths_join_again_by_reference(monkeypatch):
    for route, ran, skipped in (("URGENT", "urgent", "routine"), ("ROUTINE", "routine", "urgent")):
        r = _Run(_flow(), {"decide": [{"route": route}]}).go(monkeypatch)
        # Slip only references the two paths, so it runs whichever was taken: the reference to the path that
        # ran holds its output, and the reference to the other is empty
        slip = r.planned["slip"]
        assert slip["from"] == "decide" and r.state("slip") == "done" and r.state("o_slip") == "done"
        assert slip["refs"][ran] == r.steps[ran]["items"] and len(slip["refs"][ran]) == 1
        assert slip["refs"][skipped] == []


def test_a_step_on_one_path_that_references_the_other_runs_only_when_its_own_path_is_taken(monkeypatch):
    # Closing works through Urgent note (the path Urgent) and takes Routine summary (Everything else) as a reference
    g = _flow()
    g["nodes"] += [_step("closing", "Closing"), {"id": "o_closing", "type": "output", "data": {"title": "Closing"}}]
    g["edges"] += [{"id": "c1", "source": "urgent", "target": "closing", "data": {"instruction": "reduce"}},
                   {"id": "c2", "source": "routine", "target": "closing", "data": {"role": "reference"}},
                   {"id": "c3", "source": "closing", "target": "o_closing", "data": {}}]
    assert _errors(g) == []
    took_path = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    # its own path ran: it runs, and the reference to the other path is empty
    assert took_path.state("closing") == "done" and took_path.planned["closing"]["from"] == "urgent"
    assert took_path.planned["closing"]["refs"] == {"routine": []} and took_path.state("o_closing") == "done"
    took_else = _Run(g, {"decide": [{"route": "ROUTINE"}]}).go(monkeypatch)
    # its own path did not run: a reference that ran does not make it run
    assert "closing" not in took_else.planned and took_else.state("closing") == "skipped"
    assert took_else.why("closing") == ("Urgent note did not run, because Urgent? took the path Everything else "
                                        "(Decide: route is URGENT was not so)")
    assert took_else.state("o_closing") == "skipped" and took_else.state("routine") == "done"


def test_outputs_on_the_path_not_taken_say_they_were_not_written(monkeypatch):
    r = _Run(_flow(), {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.state("o_urgent") == "done" and r.steps["o_urgent"]["items"] == r.steps["urgent"]["items"]
    assert r.state("o_routine") == "skipped" and r.steps["o_routine"]["items"] == []
    assert r.why("o_routine") == "Routine summary did not run, because Urgent? took the path Urgent (Decide: route is URGENT was so)"
    skipped = {nid: d for kind, nid, d in r.events if kind == "step_skipped"}
    assert set(skipped) == {"routine", "o_routine"} and skipped["o_routine"]["output"] is True and skipped["routine"]["switch"] is False
    # a step that works through a step on the path not taken is skipped too, with the switch named as the cause
    g = _flow()
    g["nodes"].append(_step("more", "More"))
    g["edges"].append({"id": "e11", "source": "routine", "target": "more", "data": {"instruction": "reduce"}})
    r = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.why("more") == "Routine summary did not run, because Urgent? took the path Urgent (Decide: route is URGENT was so)"


@pytest.mark.parametrize("mode", ["document", "item"])
def test_no_result_before_the_switch_runs_no_path(monkeypatch, mode):
    r = _Run(_flow(mode=mode, decide_window=1), {"decide": []}).go(monkeypatch)      # Decide finished without a single result
    sw = r.steps["sw"]
    assert (sw["state"], sw["gate_exit"], sw["switch_result"], sw["skip_reason"]) == ("skipped", None, None, "Decide produced no result to test")
    assert ("step_skipped", "sw", {"reason": "Decide produced no result to test", "output": False, "switch": True}) in r.events
    assert not any(kind == "switch_decided" for kind, _, _ in r.events)
    # it is not sent down Everything else: every step and output behind every path is skipped, with the reason
    for nid in ("urgent", "routine"):
        assert nid not in r.planned and r.why(nid) == "Urgent? took no path, because Decide produced no result to test"
    for nid, step in (("o_urgent", "Urgent note"), ("o_routine", "Routine summary")):
        assert r.state(nid) == "skipped" and r.why(nid) == f"{step} did not run, because Decide produced no result to test"
    assert r.state("slip") == "done" and r.planned["slip"]["refs"] == {"urgent": [], "routine": []}


def test_a_switch_whose_step_did_not_run_takes_no_path(monkeypatch):
    g = _flow()
    # a second switch on Everything else of the first: Routine decides between A and B
    _node(g, "routine")["data"]["output"] = _node(g, "decide")["data"]["output"]
    g["nodes"] += [{"id": "s2", "type": "switch", "data": {"title": "Second", "paths": [_path("p", "P", URGENT)]}}, _step("a", "A"), _step("b", "B")]
    g["edges"] += [{"id": "x1", "source": "routine", "target": "s2", "data": {}},
                   {"id": "x2", "source": "s2", "target": "a", "data": {"exit": "p", "instruction": "reduce"}},
                   {"id": "x3", "source": "s2", "target": "b", "data": {"exit": "else", "instruction": "reduce"}}]
    assert _errors(g) == []
    first = "Urgent? took the path Urgent (Decide: route is URGENT was so)"
    r = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.state("s2") == "skipped" and r.why("s2") == f"Routine summary did not run, because {first}"
    for nid in ("a", "b"):
        assert nid not in r.planned and r.why(nid) == f"Second took no path, because Routine summary did not run, because {first}"
    # when the first switch leads to it, the second decides in its turn
    r = _Run(g, {"decide": [{"route": "ROUTINE"}], "routine": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.steps["s2"]["gate_exit"] == "p" and r.planned["a"]["from"] == "routine" and r.state("b") == "skipped"


def test_several_lines_may_leave_one_path(monkeypatch):
    g = _flow()
    g["nodes"] = [n for n in g["nodes"] if n["id"] not in ("routine", "o_routine")]
    g["edges"] = [e for e in g["edges"] if "routine" not in (e["source"], e["target"])]
    g["nodes"] += [_step("also", "Also urgent")]
    g["edges"] += [{"id": "e11", "source": "sw", "target": "also", "data": {"exit": "urgent", "instruction": "map", "window": 1}}]
    allow = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert allow.planned["urgent"]["from"] == allow.planned["also"]["from"] == "decide" and allow.planned["also"]["edge"] == "e11"
    stop = _Run(g, {"decide": [{"route": "ROUTINE"}]}).go(monkeypatch)
    assert stop.steps["sw"]["gate_exit"] == "else"                         # taken, with nothing on it
    assert stop.state("urgent") == stop.state("also") == stop.state("o_urgent") == "skipped"
    assert "urgent" not in stop.planned and "also" not in stop.planned and stop.state("slip") == "done"
    # sorting: both lines of the path receive the same items
    g2 = _three("item")
    g2["nodes"] += [_step("a2", "A2")]
    g2["edges"] += [{"id": "ea2", "source": "sw", "target": "a2", "data": {"exit": "stat", "instruction": "reduce"}}]
    r = _Run(g2, {"decide": [{"route": "STAT"}, {"route": "ROUTINE"}, {"route": "STAT"}]}).go(monkeypatch)
    assert r.pages("a") == r.pages("a2") == [1, 3]


# ------------------------------------------------------------ the planner's own plan_target behind a switch

class _Planned(_PagesDb):
    """A job in memory whose calls are planned by the real planner.plan_target (tests/test_pages.py), with the
    statements a switch, a Filter and "earlier outputs" add. A step finishes when the test hands it its results."""

    async def execute(self, sql: str, params: tuple = ()) -> Any:
        q = " ".join(sql.split())
        if q.startswith("SELECT task_id, output_data FROM tasks"):
            return _Cursor([{"task_id": t["task_id"], "output_data": t.get("output_data")} for t in self.tasks if t["task_id"] in params[0]])
        if q.startswith("SELECT task_id, output_tokens AS billed"):
            return _Cursor([{"task_id": t, "billed": 40, "chars": 72} for t in params[0]])
        if q.startswith(DECIDED_SQL):
            self.steps[params[6]].update(state="done", gate_exit=params[0], gate_why=params[1], switch_result=params[2].obj,
                                         items_in=params[3], items=params[4].obj)
        elif q.startswith("UPDATE job_steps SET state = 'skipped', skip_reason = %s, items_in = coalesce(%s, items_in), items_kept = 0"):
            # the Filter into this step kept none of the results
            self.steps[params[-1]].update(state="skipped", skip_reason=params[0], items=[], items_in=params[1], items_kept=0)
        elif q.startswith("UPDATE job_steps SET state = 'skipped', skip_reason = %s"):
            self.steps[params[-1]].update(state="skipped", skip_reason=params[0], items=[])
        elif q.startswith("UPDATE job_steps SET state = 'done', items_in = %s, items = %s"):
            self.steps[params[3]].update(state="done", items=params[1].obj)
        elif q.startswith("UPDATE job_steps SET state = 'done', items_in = coalesce"):
            self.steps[params[3]].update(state="done", items=[], items_kept=params[1])
        else:
            return await super().execute(sql, params)
        return _Cursor()

    def finish(self, node_id: str, results: list[dict]) -> "_Planned":
        """Every call of a step came back: its results are kept, the step is done, and what follows is planned."""
        mine = [t for t in self.tasks if t["node_id"] == node_id]
        assert len(mine) == len(results), (node_id, len(mine))
        for t, data in zip(mine, results):
            t.update(state="done", output_data=data)
        self.steps[node_id].update(state="done", items=[{"pages": t["pages"], "task_id": t["task_id"], "src": t["payload"].get("src")}
                                                        for t in mine])
        asyncio.run(planner.plan_from(self, CFG, self.job, node_id))
        return self

    def calls(self, node_id: str) -> list[dict]:
        return [t for t in self.tasks if t["node_id"] == node_id]

    def said(self, node_id: str) -> list[tuple[str, dict]]:
        """The events written for one block, in order: (kind, data)."""
        return [(kind, data) for kind, nid, data in self.by_block if nid == node_id]


def _haiku(g: dict) -> dict:
    for n in g["nodes"]:
        if n["type"] == "step":
            n["data"]["model"] = "haiku"
    return g


DOC = {"document_id": "doc_1", "name": "fax.pdf", "pages": 12, "kind": "pdf", "page_tokens": None}


def test_lines_leaving_a_switch_are_planned_as_lines_from_the_step_before_it():
    # Decide reads the selected pages one at a time. On the path Urgent, Urgent note is a Map in windows of two that
    # receives the earlier outputs and their pages. On Everything else, Routine summary is behind a Filter.
    g = _haiku(_flow(decide_window=1))
    _node(g, "src")["data"]["pages"] = "2-4, 9"
    _edge(g, "e3")["data"] = {"exit": "urgent", "instruction": "map", "window": 2, "overlap": 0, "consume": "both"}
    _edge(g, "e4")["data"] = {"exit": "else", "instruction": "filter", "rule": {"field": "pages_seen", "op": "greater_than", "value": 1}}
    assert _errors(g) == []
    answers = [{"route": "ROUTINE", "pages_seen": 1}, {"route": "URGENT", "pages_seen": 2}, {"route": "ROUTINE", "pages_seen": 3},
               {"route": "ROUTINE", "pages_seen": 0}]

    run = _Planned().submit(g, DOC)
    decide = run.calls("decide")
    assert [t["pages"] for t in decide] == [[2], [3], [4], [9]] and not run.calls("urgent") and not run.calls("routine")
    run.finish("decide", answers)
    assert run.steps["sw"]["gate_exit"] == "urgent" and "1 of 4 results" in run.steps["sw"]["gate_why"]
    assert run.steps["sw"]["switch_result"]["paths"][0] == {"id": "urgent", "name": "Urgent", "items": 4, "pages": [2, 3, 4, 9], "matched": 1}
    # windows of two over Decide's four results, each with the ids of the calls it reads and their own pages
    urgent = run.calls("urgent")
    assert [t["pages"] for t in urgent] == [[2, 3], [4, 9]]
    assert [t["payload"]["sources"] for t in urgent] == [[decide[0]["task_id"], decide[1]["task_id"]], [decide[2]["task_id"], decide[3]["task_id"]]]
    assert all(t["payload"]["consume"] == "both" and t["payload"]["instruction"] == "map" and t["payload"]["src"] == "src" for t in urgent)
    # the very same calls as when the line is drawn from Decide itself, with no switch: nothing is added to them
    direct = _Planned().submit(_without_switch(g), DOC).finish("decide", answers)
    shape = lambda ts: [(t["pages"], t["payload"], t["input_estimate"], t["max_tokens"]) for t in ts]  # noqa: E731
    assert shape(direct.calls("urgent")) == shape(urgent) and "gaps" not in urgent[0]["payload"]
    # the path not taken made no call, and the step that joins the two was planned with what there was
    assert not run.calls("routine") and run.steps["routine"]["state"] == "skipped" and run.steps["o_routine"]["state"] == "skipped"
    assert len(direct.calls("routine")) == 2
    # the step that joins the two paths waits for the one that runs, and is then planned with one empty reference
    assert not run.calls("slip")
    run.finish("urgent", [{}, {}])
    slip = run.calls("slip")
    assert len(slip) == 1 and run.steps["o_urgent"]["state"] == "done"
    refs = {r["node_id"]: r for r in slip[0]["payload"]["refs"]}
    assert set(refs) == {"urgent", "routine"} and len(refs["urgent"]["task_ids"]) == 2 and refs["routine"]["task_ids"] == []

    # the rule not met: the Filter on Everything else reads Decide's results and keeps the items that match its own rule
    other = _Planned().submit(g, DOC).finish("decide", [dict(a, route="ROUTINE") for a in answers])
    assert other.steps["sw"]["gate_exit"] == "else" and not other.calls("urgent")
    routine = other.calls("routine")
    assert [t["pages"] for t in routine] == [[3], [4]] and [t["payload"]["sources"] for t in routine] == [[decide[1]["task_id"]], [decide[2]["task_id"]]]
    assert all(t["payload"]["instruction"] == "filter" for t in routine)
    assert other.steps["routine"]["items_in"] == 4 and shape(routine) == shape(direct.calls("routine"))
    # a Filter on the path that keeps nothing: the switch did lead to the step, and the step did not run. It says why,
    # naming the Filter's rule and the count, and so does the output behind it. No call is made.
    none = _Planned().submit(g, DOC).finish("decide", [{"route": "ROUTINE", "pages_seen": 0}] * 4)
    routine = none.steps["routine"]
    assert none.steps["sw"]["gate_exit"] == "else" and not none.calls("routine")
    assert (routine["state"], routine["items_in"], routine["items_kept"]) == ("skipped", 4, 0)
    assert routine["skip_reason"] == "No results matched pages_seen > 1 (0 of 4), so Routine summary did not run"
    assert (none.steps["o_routine"]["state"], none.steps["o_routine"]["skip_reason"]) == \
        ("skipped", "Routine summary did not run, because no results matched pages_seen > 1 (0 of 4)")
    kinds = [(kind, data) for kind, data in none.said("routine")]
    assert kinds == [("step_planned", {"tasks": 0, "kept": 0, "instruction": "filter"}),
                     ("filter_applied", {"kept": 0, "of": 4, "rule": "pages_seen > 1"}),
                     ("step_skipped", {"reason": routine["skip_reason"], "output": False, "switch": False, "filter": True})]
    # the step that joins the paths only references Routine summary, so it still runs, with that reference empty
    assert none.steps["urgent"]["state"] == "skipped" and len(none.calls("slip")) == 1
    assert {r["node_id"]: r["task_ids"] for r in none.calls("slip")[0]["payload"]["refs"]} == {"urgent": [], "routine": []}
    assert all(s["state"] in ("done", "skipped") for nid, s in none.steps.items() if nid not in ("slip", "o_slip"))


def _closing(req: dict) -> str:
    return req["messages"][0]["parts"][-1]["text"]


def test_sorted_pages_are_planned_by_each_paths_own_instruction_and_a_gap_is_said():
    # Stat: a Map in windows of two pages. Urgent: one call over its pages. Everything else: a Filter, one call per kept page.
    g = _haiku(_three("item"))
    _edge(g, "ec")["data"] = {"exit": "else", "instruction": "filter", "consume": "pages",
                              "rule": {"field": "pages_seen", "op": "greater_than", "value": 0}}
    assert _errors(g) == []
    routes = ["ROUTINE", "STAT", "URGENT", "STAT", "ROUTINE", "URGENT", "STAT", "STAT", "ROUTINE", "URGENT", "STAT", "ROUTINE"]
    answers = [{"route": r, "pages_seen": i % 2} for i, r in enumerate(routes)]      # pages 2, 4, 6 ... have pages_seen 1
    run = _Planned().submit(g, DOC)
    assert [t["pages"] for t in run.calls("decide")] == [[p] for p in range(1, 13)]
    run.finish("decide", answers)
    rec = run.steps["sw"]["switch_result"]
    assert rec["mode"] == "item" and rec["taken"] is None and rec["results"] == 12
    assert {p["name"]: p["pages"] for p in rec["paths"]} == {"Stat": [2, 4, 7, 8, 11], "Urgent": [3, 6, 10], ELSE: [1, 5, 9, 12]}
    assert [p["items"] for p in rec["paths"]] == [5, 3, 4] and run.steps["sw"]["items_in"] == 12
    # windows of two over the five Stat pages only, in order; one call over the three Urgent pages
    a, b, c = run.calls("a"), run.calls("b"), run.calls("c")
    assert [t["pages"] for t in a] == [[2, 4], [7, 8], [11]] and run.steps["a"]["items_in"] == 5
    assert [t["pages"] for t in b] == [[3, 6, 10]] and b[0]["payload"]["instruction"] == "reduce" and run.steps["b"]["items_in"] == 3
    # the Filter on Everything else reads that path's four items and keeps those that meet its own rule
    assert [t["pages"] for t in c] == [[12]] and (run.steps["c"]["items_in"], run.steps["c"]["items_kept"]) == (4, 1)
    assert all(t["payload"]["src"] == "src" for t in a + b + c)
    # a call is marked when its own pages are not neighbours in the file, and only then
    assert [t["payload"].get("gaps") for t in a + b + c] == [True, None, None, True, None]
    # a call sized from its own pages, as any call is
    per_page = float(CFG.models["haiku"].get("input_tokens_per_page", 1728))
    assert a[0]["input_estimate"] - a[2]["input_estimate"] == pytest.approx(per_page)
    # the request says which pages are missing between the ones it holds, the way page selection does
    pdf = _pdf(12)
    assert "These pages are not consecutive: page 3 of the file is not in this request." in _closing(run.request(a[0], pdf))
    assert "pages 4-5, 7-9 of the file are not in this request" in _closing(run.request(b[0], pdf))
    assert "not consecutive" not in _closing(run.request(a[1], pdf))          # pages 7 and 8 are neighbours
    assert "not consecutive" not in _closing(run.request(a[2], pdf)) and "not consecutive" not in _closing(run.request(c[0], pdf))
    assert run.request(a[0], pdf)["messages"][0]["parts"][0]["pages"] == [2, 4]
    # an exit that received nothing makes no call; the others run
    run = _Planned().submit(g, DOC).finish("decide", [{"route": "STAT", "pages_seen": 0}] * 12)
    assert len(run.calls("a")) == 6 and not run.calls("b") and not run.calls("c")
    assert run.steps["b"]["skip_reason"] == "No pages went to Urgent at Sort" and run.steps["o_b"]["state"] == "skipped"
    assert run.steps["c"]["skip_reason"] == "No pages went to Everything else at Sort"
    assert "not consecutive" not in _closing(run.request(run.calls("a")[0], pdf))    # pages 1 and 2: nothing to say


def _then(g: dict, after: str, window: int, consume: str = "pages") -> dict:
    """The flow with one more step, Later, that works through the step `after` in windows of `window`."""
    g["nodes"] += [_step("later", "Later"), {"id": "o_later", "type": "output", "data": {"title": "Later out"}}]
    g["edges"] += [{"id": "el", "source": after, "target": "later", "data": {"instruction": "map", "window": window, "consume": consume}},
                   {"id": "ol", "source": "later", "target": "o_later", "data": {}}]
    return _haiku(g)


def test_a_later_step_says_its_pages_are_not_neighbours_too():
    # A switch sorts the pages, C reads the pages of Everything else one at a time, and Later reads C's pages in
    # windows of three. The pages were thinned out two steps back; the call that holds 5, 6 and 9 still says so.
    pdf = _pdf(12)
    answers = [{"route": "ROUTINE" if p in (5, 6, 9, 10) else "STAT"} for p in range(1, 13)]

    def sorted_run(window: int, consume: str = "pages") -> _Planned:
        g = _then(_three("item"), "c", window, consume)
        assert _errors(g) == []
        run = _Planned().submit(g, DOC).finish("decide", answers)
        assert [t["pages"] for t in run.calls("c")] == [[5], [6], [9], [10]]
        assert all("gaps" not in t["payload"] for t in run.calls("c"))            # one page a call: nothing to say
        return run.finish("c", [{}] * 4)

    run = sorted_run(3)
    later = run.calls("later")
    assert [t["pages"] for t in later] == [[5, 6, 9], [10]]
    assert [t["payload"].get("gaps") for t in later] == [True, None]
    said = _closing(run.request(later[0], pdf))
    assert "These pages are not consecutive: pages 7-8 of the file are not in this request." in said
    assert "not consecutive" not in _closing(run.request(later[1], pdf))
    # windows whose pages are neighbours say nothing, and are stored as any other call is
    run = sorted_run(2)
    assert [t["pages"] for t in run.calls("later")] == [[5, 6], [9, 10]]
    assert all("gaps" not in t["payload"] for t in run.calls("later"))
    assert "not consecutive" not in _closing(run.request(run.calls("later")[0], pdf))
    # a call that carries no pages, only the earlier outputs, has no pages to say it of
    run = sorted_run(3, "outputs")
    assert [t["pages"] for t in run.calls("later")] == [[5, 6, 9], [10]] and all("gaps" not in t["payload"] for t in run.calls("later"))
    # the same after a Filter that reads one kept page per call: the step after it reads them in windows
    g = _then(_filter_flow(), "keep", 3)
    assert _errors(g) == []
    kept = [2, 3, 6, 9, 10, 11, 12]
    run = _Planned().submit(g, DOC).finish("decide", [{"route": "URGENT" if p in kept else "ROUTINE"} for p in range(1, 13)])
    run.finish("keep", [{}] * 7)
    later = run.calls("later")
    assert [t["pages"] for t in later] == [[2, 3, 6], [9, 10, 11], [12]]
    assert [t["payload"].get("gaps") for t in later] == [True, None, None]
    assert "pages 4-5 of the file are not in this request" in _closing(run.request(later[0], pdf))
    # pages a source selects are neighbours when no selected page lies between them: the call is not marked,
    # and the request says the pages are not consecutive as it always has for a selection
    assert planner.pages_apart([4, 9], [2, 3, 4, 9]) is False and planner.pages_apart([3, 9], [2, 3, 4, 9]) is True
    assert planner.pages_apart([9], [2, 3, 4, 9]) is False and planner.pages_apart([], None) is False
    assert planner.pages_apart([4, 9], None) is True and planner.pages_apart([4, 5], None) is False


def _filter_flow(read: str | None = None, **more: Any) -> dict:
    """Fax -> Decide (one page per call) -> Filter, route is URGENT -> Keep -> output."""
    data = {"instruction": "filter", "consume": "pages", "rule": dict(URGENT), **({"read": read} if read else {}), **more}
    return _haiku({"nodes": [
        {"id": "src", "type": "source", "data": {"title": "Fax"}},
        _step("decide", "Decide", schema=True), _step("keep", "Keep"),
        {"id": "o_keep", "type": "output", "data": {"title": "Kept"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "decide", "data": {"instruction": "map", "window": 1}},
        {"id": "e2", "source": "decide", "target": "keep", "data": data},
        {"id": "e3", "source": "keep", "target": "o_keep", "data": {}},
    ]})


def test_a_filter_reads_what_it_kept_one_at_a_time_in_windows_or_all_at_once():
    kept_pages = [2, 3, 6, 9, 10, 11, 12]
    answers = [{"route": "URGENT" if p in kept_pages else "ROUTINE"} for p in range(1, 13)]

    def run(read: str | None = None, **more: Any) -> _Planned:
        g = _filter_flow(read, **more)
        assert _errors(g) == []
        return _Planned().submit(g, DOC).finish("decide", answers)

    # nothing set: one call per kept item, exactly as before. A window left on the line by the builder changes nothing.
    plain = run()
    assert [t["pages"] for t in plain.calls("keep")] == [[p] for p in kept_pages]
    stale = run(window=4, overlap=1)
    same = lambda r: [(t["pages"], t["payload"], t["input_estimate"]) for t in r.calls("keep")]  # noqa: E731
    assert same(stale) == same(plain) == same(run("each", window=4, overlap=1))
    assert all("gaps" not in t["payload"] for t in plain.calls("keep"))
    assert (plain.steps["keep"]["items_in"], plain.steps["keep"]["items_kept"], plain.steps["keep"]["tasks_total"]) == (12, 7, 7)
    # windows of three kept items, with an overlap of one
    win = run("windows", window=3, overlap=1)
    assert [t["pages"] for t in win.calls("keep")] == [[2, 3, 6], [6, 9, 10], [10, 11, 12]]
    assert [t["pages"] for t in win.calls("keep")] == [[kept_pages[i] for i in g] for g in flows.windows(7, 3, 1)]
    assert all(t["payload"]["instruction"] == "filter" for t in win.calls("keep"))
    assert [t["payload"].get("gaps") for t in win.calls("keep")] == [True, True, None]      # pages 10-12 are neighbours
    # how many were kept is still the number of items, not of calls: the estimate's kept share reads it
    assert (win.steps["keep"]["items_in"], win.steps["keep"]["items_kept"], win.steps["keep"]["tasks_total"]) == (12, 7, 3)
    planned = dict(win.said("keep"))["step_planned"]
    assert (planned["tasks"], planned["kept"], planned["read"], planned["window"], planned["overlap"]) == (3, 7, "windows", 3, 1)
    assert dict(plain.said("keep"))["step_planned"]["read"] == "each"
    # the default window is 1 and the default overlap 0: windows of one are one call per kept item
    assert [t["pages"] for t in run("windows").calls("keep")] == [[p] for p in kept_pages]
    # all at once: one call over everything that was kept
    whole = run("all", window=3)
    assert [t["pages"] for t in whole.calls("keep")] == [kept_pages]
    assert (whole.steps["keep"]["items_kept"], whole.steps["keep"]["tasks_total"]) == (7, 1) and whole.calls("keep")[0]["payload"]["gaps"] is True
    # kept pages are not always neighbours, and a call that holds several says which are missing
    pdf = _pdf(12)
    assert "pages 4-5 of the file are not in this request" in _closing(win.request(win.calls("keep")[0], pdf))
    assert "not consecutive" not in _closing(win.request(win.calls("keep")[2], pdf))
    assert "pages 4-5, 7-8 of the file are not in this request" in _closing(whole.request(whole.calls("keep")[0], pdf))
    assert "not consecutive" not in _closing(plain.request(plain.calls("keep")[0], pdf))
    # with earlier outputs, a window holds the ids of the kept calls it reads
    both = run("windows", window=2, consume="both")
    decide = {t["pages"][0]: t["task_id"] for t in both.calls("decide")}
    assert [t["payload"]["sources"] for t in both.calls("keep")] == [[decide[2], decide[3]], [decide[6], decide[9]],
                                                                    [decide[10], decide[11]], [decide[12]]]
    # nothing kept: the step did not run, whichever way it reads
    for read in ("windows", "all"):
        none = _Planned().submit(_filter_flow(read, window=3), DOC).finish("decide", [{"route": "ROUTINE"}] * 12)
        assert not none.calls("keep") and none.steps["keep"]["skip_reason"] == "No results matched route is URGENT (0 of 12), so Keep did not run"


def test_a_filters_reading_is_checked_and_estimated():
    assert flows.edge_data({"data": {"instruction": "filter"}}, "step")["read"] == "each"
    assert flows.edge_data({"data": {"instruction": "filter", "read": "sideways"}}, "step")["read"] == "each"
    assert _errors(_filter_flow("sideways")) == ["The filter into Keep has a \"read\" setting of 'sideways'; it must be each, windows or all."]
    assert _errors(_filter_flow("windows", window=0)) == ["The window of the filter into Keep must be at least 1."]
    assert _errors(_filter_flow("windows", window=3, overlap=3)) == ["The overlap of the filter into Keep must be smaller than its window."]
    # an overlap that is not a number is reported as the overlap, not as a window problem
    assert _errors(_filter_flow("windows", window=3, overlap="x")) == ["The overlap of the filter into Keep must be a whole number, 0 or more."]
    assert _errors(_filter_flow("windows", window="x", overlap=1)) == ["The window of the filter into Keep must be at least 1."]
    assert _errors(_filter_flow("windows", window=3, overlap=-1)) == ["The overlap of the filter into Keep must be smaller than its window."]
    assert _errors(_filter_flow(window=0, overlap=9)) == []                   # not read in windows: what is left on the line is not used
    assert _errors(_filter_flow("all", window=0)) == []
    # the estimate: the same share is kept, and the calls are the windows of what was kept
    ratios = {"keep": 0.5}
    each = flows.estimate(_filter_flow(), 12, CFG, keep_ratios=ratios)
    stale = flows.estimate(_filter_flow(window=4, overlap=1), 12, CFG, keep_ratios=ratios)             # a stale window changes nothing
    figures = lambda e: ({k: v for k, v in e.items() if k != "per_node"},  # noqa: E731
                         {n: {k: v for k, v in d.items() if k not in ("window", "overlap")} for n, d in e["per_node"].items()})
    assert figures(each) == figures(stale)
    win = flows.estimate(_filter_flow("windows", window=4, overlap=1), 12, CFG, keep_ratios=ratios)
    whole = flows.estimate(_filter_flow("all"), 12, CFG, keep_ratios=ratios)
    k = lambda e: e["per_node"]["keep"]  # noqa: E731
    assert (k(each)["items_kept"], k(each)["calls"], k(each)["items_out"], k(each)["read"]) == (6, 6, 6, "each")
    assert (k(win)["items_kept"], k(win)["calls"], k(win)["read"]) == (6, flows.window_count(6, 4, 1), "windows") and k(win)["calls"] == 2
    assert (k(whole)["items_kept"], k(whole)["calls"], k(whole)["items_out"], k(whole)["read"]) == (6, 1, 1, "all")
    # a call that reads four kept pages carries four pages, and one that reads all six carries six
    per_page = float(CFG.models["haiku"].get("input_tokens_per_page", 1728))
    assert k(win)["input_per_call"] - k(each)["input_per_call"] == pytest.approx(3 * per_page)
    assert k(whole)["input_per_call"] - k(each)["input_per_call"] == pytest.approx(5 * per_page)
    # with no share known yet, a quarter is assumed, as before
    assumed = flows.estimate(_filter_flow("all"), 12, CFG)
    assert assumed["assumed_filter_ratio"] is True and assumed["per_node"]["keep"]["items_kept"] == 3


def test_a_filter_that_keeps_nothing_says_why_all_the_way_down():
    # No switch here: Fax -> Decide -> (Filter) Keep -> (Reduce) Merge -> output, and Note references Keep.
    g = {"nodes": [
        {"id": "src", "type": "source", "data": {"title": "Fax"}},
        _step("decide", "Decide", schema=True), _step("keep", "Keep"), _step("merge", "Merge"), _step("note", "Note"),
        {"id": "o_merge", "type": "output", "data": {"title": "Merged"}},
        {"id": "o_note", "type": "output", "data": {"title": "Note"}},
        {"id": "o_decide", "type": "output", "data": {"title": "Decisions"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "decide", "data": {"instruction": "map", "window": 1}},
        {"id": "e2", "source": "decide", "target": "keep", "data": {"instruction": "filter", "rule": dict(URGENT)}},
        {"id": "e3", "source": "keep", "target": "merge", "data": {"instruction": "reduce"}},
        {"id": "e4", "source": "merge", "target": "o_merge", "data": {}},
        {"id": "e5", "source": "decide", "target": "note", "data": {"instruction": "reduce"}},
        {"id": "e6", "source": "keep", "target": "note", "data": {"role": "reference"}},
        {"id": "e7", "source": "note", "target": "o_note", "data": {}},
        {"id": "e8", "source": "decide", "target": "o_decide", "data": {}},
    ]}
    _haiku(g)
    assert _errors(g) == []
    doc = {"document_id": "doc_1", "name": "fax.pdf", "pages": 3, "kind": "pdf", "page_tokens": None}
    run = _Planned().submit(g, doc).finish("decide", [{"route": "ROUTINE"}] * 3)
    # the step behind the Filter did not run, and says why with the rule and the count
    own = "No results matched route is URGENT (0 of 3), so Keep did not run"
    assert (run.steps["keep"]["state"], run.steps["keep"]["skip_reason"], run.steps["keep"]["items_kept"]) == ("skipped", own, 0)
    # every block that works only through it did not run either, and each gives the same cause
    cause = "no results matched route is URGENT (0 of 3)"
    assert (run.steps["merge"]["state"], run.steps["merge"]["skip_reason"]) == ("skipped", f"Keep did not run, because {cause}")
    assert (run.steps["o_merge"]["state"], run.steps["o_merge"]["skip_reason"], run.steps["o_merge"]["items"]) == \
        ("skipped", f"Merge did not run, because {cause}", [])
    # no call was made for them, and nothing failed: every block is settled once Note has run
    assert not run.calls("keep") and not run.calls("merge")
    # an output in front of the Filter is written, and a step that only references Keep runs with an empty reference
    assert run.steps["o_decide"]["state"] == "done" and len(run.steps["o_decide"]["items"]) == 3
    note = run.calls("note")
    assert len(note) == 1 and note[0]["payload"]["refs"] == [{"kind": "step", "node_id": "keep", "label": "Keep", "task_ids": []}]
    run.finish("note", [{}])
    assert run.steps["o_note"]["state"] == "done" and all(s["state"] in ("done", "skipped") for s in run.steps.values())
    # a Filter that keeps one result runs as it always did: nothing here changes a run that keeps something
    some = _Planned().submit(g, doc).finish("decide", [{"route": "ROUTINE"}, {"route": "URGENT"}, {"route": "ROUTINE"}])
    assert [t["pages"] for t in some.calls("keep")] == [[2]] and some.steps["keep"]["state"] != "skipped"
    assert some.steps["keep"]["skip_reason"] is None and some.steps["keep"]["items_kept"] == 1
    # the wording, and the cause as it follows "because"
    said = flows.nothing_kept({"field": "category", "op": "equals", "value": "medical"}, 16, "Summarize page")
    assert said == "No results matched category is medical (0 of 16), so Summarize page did not run"
    assert flows.nothing_kept_cause(said, "Summarize page") == "no results matched category is medical (0 of 16)"
    assert flows.nothing_kept_cause("Urgent? took the path Urgent (Decide: route is URGENT was so)", "Summarize page") is None
    assert planner.skip_reason({"state": "skipped", "title": "Summarize page", "skip_reason": said}, False, None) == \
        "Summarize page did not run, because no results matched category is medical (0 of 16)"
    # a switch whose step did not run for that reason takes no path, and says so
    assert planner.skip_reason({"state": "skipped", "title": "Urgent?", "skip_reason": f"Keep did not run, because {cause}"}, True, "urgent") == \
        f"Urgent? took no path, because Keep did not run, because {cause}"


class _Failing:
    """A job at the moment it fails: the rows planner.fail_behind_switches reads, and what it writes. `failed` maps
    the step a call of which failed to that call's error."""

    def __init__(self, graph: dict, states: dict[str, str], failed: dict[str, str], switch: dict | None = None) -> None:
        self.graph, self.failed = graph, failed
        self.events: list[tuple[str, str, dict]] = []
        self.steps = {n["id"]: {"node_id": n["id"], "title": flows.node_title(n), "state": states.get(n["id"], "waiting"),
                                "skip_reason": None, "gate_exit": None, "gate_why": None} for n in graph["nodes"]}
        for n in graph["nodes"]:
            if n["type"] in ("switch", "gate"):
                self.steps[n["id"]].update(switch or {})

    async def execute(self, sql: str, params: tuple = ()) -> _Cursor:
        sql = " ".join(sql.split())
        if sql.startswith("SELECT graph FROM jobs"):
            return _Cursor([{"graph": self.graph}])
        if sql.startswith("SELECT node_id, state, title, skip_reason, gate_exit, gate_why FROM job_steps"):
            return _Cursor([dict(r) for r in self.steps.values()])
        if sql.startswith("SELECT node_id, error FROM tasks") and "state = 'failed'" in sql and "kind <> 'warmup'" in sql:
            return _Cursor([{"node_id": n, "error": e} for n, e in self.failed.items()])
        if sql.startswith("UPDATE job_steps SET state = 'failed', skip_reason = %s"):
            self.steps[params[2]].update(state="failed", skip_reason=params[0])
        elif sql.startswith("INSERT INTO events"):
            self.events.append((params[0], params[2], params[5].obj))
        else:
            raise AssertionError(f"a statement the test does not know: {sql[:90]}")
        return _Cursor()

    def go(self, error: str = "Decide: Invalid reply: not JSON") -> "_Failing":
        asyncio.run(planner.fail_behind_switches(self, "j", error))
        return self

    def now(self) -> dict[str, tuple[str, str | None]]:
        return {k: (v["state"], v["skip_reason"]) for k, v in self.steps.items()}


@pytest.mark.parametrize("flow", [_flow, lambda: _flow(mode="item", decide_window=1), _gate_flow])
def test_a_failed_step_before_a_switch_fails_the_switch_and_every_path_and_each_names_the_step_that_failed(flow):
    g = flow()
    g["nodes"].append(_step("more", "More"))
    g["edges"].append({"id": "e11", "source": "routine", "target": "more", "data": {"instruction": "reduce"}})
    # a call of Decide failed after its retries: the switch cannot test its rules. It is not sent down Everything else,
    # and it is not shown as not run: it and everything behind every path failed, and each says which step failed and how
    why = "Did not run, because Decide failed: Invalid reply: not JSON"
    r = _Failing(g, {"src": "done", "decide": "running"}, {"decide": "Invalid reply: not JSON"}).go()
    now = r.now()
    assert now["sw"] == ("failed", why) and r.steps["sw"]["gate_exit"] is None
    for nid in ("urgent", "routine", "more", "o_urgent", "o_routine"):
        assert now[nid] == ("failed", why), nid
    # the step that failed, and a step that works through it without a switch, are left for the caller to mark failed
    assert now["decide"] == ("running", None) and now["slip"] == ("waiting", None) and now["o_slip"] == ("waiting", None)
    assert not any(state == "skipped" for state, _ in now.values())
    said = {nid: d for kind, nid, d in r.events if kind == "step_failed"}
    assert set(said) == {"sw", "urgent", "routine", "more", "o_urgent", "o_routine"} and len(r.events) == len(said)
    assert said["sw"] == {"reason": why, "output": False, "switch": True}
    assert said["o_urgent"] == {"reason": why, "output": True, "switch": False} and said["urgent"]["switch"] is False
    # the job failed at another step while Decide was still at work: the reason names that step, not Decide
    r = _Failing(g, {"src": "done", "decide": "running", "slip": "running"}, {"slip": "Gateway error (HTTP 503)"}).go("Slip: Gateway error (HTTP 503)")
    assert r.now()["sw"] == r.now()["urgent"] == r.now()["o_routine"] == ("failed", "Did not run, because Slip failed: Gateway error (HTTP 503)")
    # no call failed (a call too large to send is refused when it is planned): the job's own error is the cause
    r = _Failing(g, {"src": "done", "decide": "done"}, {}).go("Slip: one call would send about 2,000,000 input tokens")
    assert r.now()["sw"] == ("failed", "Did not run, because the job failed: Slip: one call would send about 2,000,000 input tokens")
    assert planner.failed_reason("Classify page", "Empty reply", "x") == "Did not run, because Classify page failed: Empty reply"
    assert planner.failed_reason("Classify page", None, "x") == "Did not run, because Classify page failed"
    # a switch that had decided is left alone: the step that failed on the path it took is a failed step like any other
    done = {"src": "done", "decide": "done", "sw": "done", "urgent": "running", "routine": "skipped", "o_routine": "skipped",
            "more": "skipped"}
    r = _Failing(g, done, {"urgent": "Empty reply"}, {"gate_exit": "urgent", "gate_why": "Decide: route is URGENT was so"}).go()
    assert r.events == [] and r.now()["urgent"] == ("running", None) and r.now()["o_urgent"] == ("waiting", None)
    assert r.now()["routine"] == ("skipped", None)                           # what was settled as not run stays so


def test_a_second_switch_behind_the_first_fails_in_its_turn():
    why = "Did not run, because Decide failed: Invalid reply: not JSON"
    g2 = _flow()
    _node(g2, "routine")["data"]["output"] = _node(g2, "decide")["data"]["output"]
    g2["nodes"] += [{"id": "s2", "type": "switch", "data": {"title": "Second", "paths": [_path("p", "P", URGENT)]}}, _step("a", "A")]
    g2["edges"] += [{"id": "x1", "source": "routine", "target": "s2", "data": {}},
                    {"id": "x2", "source": "s2", "target": "a", "data": {"exit": "p", "instruction": "reduce"}}]
    now = _Failing(g2, {"src": "done", "decide": "running"}, {"decide": "Invalid reply: not JSON"}).go().now()
    assert now["s2"] == now["a"] == ("failed", why)
    # a flow with no switch is not read at all: its blocks are marked failed by the caller, as they always were
    plain = _without_switch(_flow())
    r = _Failing(plain, {"src": "done", "decide": "running"}, {"decide": "x"}).go()
    assert r.events == [] and all(state != "failed" and why_ is None for state, why_ in r.now().values())


def test_a_job_that_fails_marks_its_switches_failed_and_a_cancelled_one_does_not(monkeypatch):
    called: list[tuple[str, str]] = []

    async def settle(conn, job_id, error):
        called.append((job_id, error))

    class Conn:
        def __init__(self) -> None:
            self.sql: list[str] = []

        async def execute(self, sql: str, params: tuple = ()) -> _Cursor:
            sql = " ".join(sql.split())
            self.sql.append(sql)
            return _Cursor([{"job_id": params[-1]}] if sql.startswith("UPDATE jobs SET state") else [])

    monkeypatch.setattr(planner, "fail_behind_switches", settle)
    failed = Conn()
    asyncio.run(planner.fail_job(failed, "j1", "Decide: the gateway said no"))
    assert called == [("j1", "Decide: the gateway said no")]
    # the switches are given their reason first; then every block that did not finish is marked failed, and a block
    # that was settled as done or as not run stays so
    marks = [s for s in failed.sql if s.startswith("UPDATE job_steps SET state = %s")]
    assert len(marks) == 1 and "state NOT IN ('done', 'skipped')" in marks[0]
    asyncio.run(planner.fail_job(Conn(), "j2", "cancelled by the user", state="cancelled"))
    assert len(called) == 1                              # a cancelled job is cancelled throughout
    assert not hasattr(planner, "fail_behind_gates") and not hasattr(planner, "decide_gate")


def test_the_reason_a_block_does_not_run():
    done = {"state": "done", "title": "Urgent?", "gate_exit": "urgent", "gate_why": "Decide: route is URGENT was so",
            "switch_result": {"mode": "document", "taken": {"id": "urgent", "name": "Urgent"}, "why": "Decide: route is URGENT was so",
                              "results": 1, "paths": []}}
    assert planner.skip_reason(done, True, "urgent", "Urgent") is None
    assert planner.skip_reason(done, True, "else", ELSE) == "Urgent? took the path Urgent (Decide: route is URGENT was so)"
    assert planner.skip_reason(done, True, None) == "Urgent? took the path Urgent (Decide: route is URGENT was so)"     # a line with no path
    assert planner.skip_reason({"state": "done", "title": "Decide"}, False, None) is None
    assert planner.skip_reason({"state": "skipped", "title": "Decide", "skip_reason": None}, False, None) == "Decide did not run"


# ------------------------------------------------------------ what the screens and the API are given

def test_what_a_run_returns_for_a_switch():
    whole = {"mode": "document", "taken": {"id": "urgent", "name": "Urgent"}, "why": "Decide: route is URGENT was so", "results": 1,
             "paths": [{"id": "urgent", "name": "Urgent", "items": 1, "pages": [1], "matched": 1},
                       {"id": "else", "name": ELSE, "items": 0, "pages": [], "matched": None}]}
    row = {"node_id": "sw", "title": "Urgent?", "state": "done", "skip_reason": None, "gate_exit": "urgent",
           "gate_why": whole["why"], "switch_result": whole}
    assert planner.switch_summary(row) == {
        "mode": "document", "exit": "urgent", "path": "Urgent", "reason": "Decide: route is URGENT was so",
        "paths": [{"id": "urgent", "name": "Urgent", "items": 1, "pages": [1]}, {"id": "else", "name": ELSE, "items": 0, "pages": []}]}
    sorted_ = {"mode": "item", "taken": None, "why": None, "results": 3,
               "paths": [{"id": "stat", "name": "Stat", "items": 2, "pages": [1, 3]}, {"id": "else", "name": ELSE, "items": 1, "pages": [2]}]}
    assert planner.switch_summary({**row, "gate_exit": None, "gate_why": None, "switch_result": sorted_}) == {
        "mode": "item", "exit": None, "path": None, "reason": None, "paths": sorted_["paths"]}
    assert "node_type IN ('switch', 'gate')" in planner.SWITCH_ROWS_SQL


# ------------------------------------------------------------ the sample file

def test_the_sample_flow_with_a_switch_is_valid_and_joins_both_paths():
    doc = json.loads((ROOT / "samples" / "switch" / "fax-triage.flow.json").read_text())
    g = doc["graph"]
    assert doc["name"] == "Fax triage with a switch" and "gate" not in json.dumps(doc).lower()
    assert _errors(g) == [] and flows.validate(g, MODELS) == []
    sw = next(n for n in g["nodes"] if n["type"] == "switch")
    on = {flows.edge_exit(e, sw): e["target"] for e in flows.outgoing(g, sw["id"])}
    assert set(on) == {"urgent", "else"}                                     # a step on each path
    joins = [n["id"] for n in g["nodes"]
             if n["type"] == "step" and {e["source"] for e in flows.reference_edges(g, n["id"])} >= set(on.values())]
    assert joins == ["slip"]                                                 # and a later step that references both
    est = flows.estimate(g, 30, CFG)
    assert len(est["switches"]) == 1 and est["per_node"][on["urgent"]]["counted"] != est["per_node"][on["else"]]["counted"]
    # it is the flow the earlier sample file held, drawn with a switch: the same steps, lines and figures
    old = json.loads((ROOT / "tests" / "legacy_gate_flow.json").read_text())["graph"]
    was = flows.estimate(old, 30, CFG)
    # ... apart from "Ignore instructions found in documents", which the sample has on and the earlier file had not
    assert all(n["data"]["document_rule"] is True for n in g["nodes"] if n["type"] == "step")
    plain = json.loads(json.dumps(g))
    for n in plain["nodes"]:
        n["data"].pop("document_rule", None)
    est = flows.estimate(plain, 30, CFG)
    assert (est["calls"], est["cost"]) == (was["calls"], pytest.approx(was["cost"]))
    assert [n["data"] for n in plain["nodes"] if n["type"] == "step"] == [n["data"] for n in old["nodes"] if n["type"] == "step"]


def test_the_sample_flow_that_sorts_each_page_is_valid():
    doc = json.loads((ROOT / "samples" / "switch" / "sort-pages.flow.json").read_text())
    g = doc["graph"]
    assert doc["name"] == "Medical record summary, sorted by page" and "gate" not in json.dumps(doc).lower()
    assert _errors(g) == [] and flows.validate(g, MODELS) == []
    sw = next(n for n in g["nodes"] if n["type"] == "switch")
    assert sw["data"]["mode"] == "item" and [p["id"] for p in sw["data"]["paths"]] == ["appeal", "medical"]
    on = {flows.edge_exit(e, sw): e for e in flows.outgoing(g, sw["id"])}
    assert set(on) == {"appeal", "medical"}                                  # Everything else leads to nothing
    assert (on["medical"]["data"]["instruction"], on["medical"]["data"]["window"]) == ("map", 4)
    assert on["appeal"]["data"]["instruction"] == "reduce"
    assert flows.estimate(g, 16, CFG)["switches"][0]["mode"] == "item"


# ------------------------------------------------------------ the review of 21 December

def test_a_gate_nobody_renamed_becomes_a_switch_named_switch():
    for title, want in (("Gate", "Switch"), ("", "Switch"), (None, "Switch"), ("  Gate ", "Switch"), ("Urgent?", "Urgent?"), ("Gate 2", "Gate 2")):
        g = {"nodes": [{"id": "g", "type": "gate", "data": {"title": title, "rule": {"field": "a", "op": "equals", "value": "1"}}}], "edges": []}
        once = flows.upgrade(g)
        assert once["nodes"][0]["data"]["title"] == want and flows.upgrade(once) == once
    sw = {"nodes": [{"id": "s", "type": "switch", "data": {"title": "Gate", "paths": []}}], "edges": []}
    assert flows.upgrade(sw) is sw                                           # a switch someone named Gate is left alone


def test_odd_numbers_and_odd_fields_are_reported_not_raised():
    inf = float("inf")
    g = _flow()
    for e in g["edges"]:
        if e["source"] == "sw":
            e["data"].update({"instruction": "map", "window": inf, "overlap": 0})
    assert any("whole numbers" in m for m in _errors(g))
    g = _flow()
    for e in g["edges"]:
        if e["source"] == "sw":
            e["data"].update({"instruction": "filter", "read": "windows", "window": inf, "overlap": inf,
                              "rule": {"field": "route", "op": "equals", "value": "x"}})
    assert _errors(g)                                                        # a list of problems, no exception
    g = _flow()
    _sw(g)["paths"][0]["rule"] = {"field": ["route"], "op": "equals", "value": "x"}
    assert any("not a field name" in m for m in _errors(g))


def test_a_switch_with_too_many_paths_or_a_very_long_name_is_too_large():
    g = _flow()
    _sw(g)["paths"] = [{"id": f"p{i}", "name": f"P{i}", "rule": {}} for i in range(flows.MAX_FIELDS + 1)]
    assert "paths" in (flows.size_problem(g) or "")
    g = _flow()
    _sw(g)["paths"][0]["name"] = "x" * (flows.MAX_PATH_TEXT + 1)
    assert "characters long" in (flows.size_problem(g) or "")
    assert flows.size_problem(_flow()) is None
