"""Unit tests for the gate block: one line in, an If exit and an Otherwise exit.

They need neither a database nor a gateway. The planner's own decisions run for real (when a gate is decided,
which steps are marked as not run and why); the database behind them is a small fake that keeps the rows in
memory, and a step "runs" by being handed its results.  Run:  python -m pytest -q
"""
from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

import pytest

from doc_engine import flows, planner
from doc_engine.config import ROOT, load_config

from .test_pages import _Db as _PagesDb

CFG = load_config(ROOT / "config.example.yaml")
MODELS = list(CFG.models)
URGENT = {"field": "route", "op": "equals", "value": "URGENT"}


# ------------------------------------------------------------ a flow with a gate

def _step(nid: str, title: str, schema: bool = False) -> dict:
    out = ({"type": "schema", "fields": [{"name": "route", "type": "enum", "values": ["URGENT", "ROUTINE"]},
                                         {"name": "pages_seen", "type": "number"},
                                         {"name": "rows", "type": "table", "columns": ["a"]}]}
           if schema else {"type": "text", "fields": []})
    return {"id": nid, "type": "step", "data": {"title": title, "model": "sonnet", "max_tokens": 500, "system": "s",
                                                "instructions": "i", "output": out}}


def _flow(rule: dict | None = None, over: str | None = None, decide_window: int = 50) -> dict:
    """Fax -> Decide -> gate. Urgent is on If, Routine on Otherwise, and Slip works through Decide and takes
    both of them as references: the two branches join there."""
    gate = {"title": "Urgent?", "rule": dict(URGENT if rule is None else rule), **({"over": over} if over else {})}
    return {"nodes": [
        {"id": "src", "type": "source", "data": {"title": "Fax"}},
        _step("decide", "Decide", schema=True),
        {"id": "gate", "type": "gate", "data": gate},
        _step("urgent", "Urgent note"), _step("routine", "Routine summary"), _step("slip", "Slip"),
        {"id": "o_urgent", "type": "output", "data": {"title": "Urgent"}},
        {"id": "o_routine", "type": "output", "data": {"title": "Routine"}},
        {"id": "o_slip", "type": "output", "data": {"title": "Slip"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "decide", "data": {"instruction": "map", "window": decide_window}},
        {"id": "e2", "source": "decide", "target": "gate", "data": {}},
        {"id": "e3", "source": "gate", "target": "urgent", "data": {"exit": "if", "instruction": "reduce"}},
        {"id": "e4", "source": "gate", "target": "routine", "data": {"exit": "otherwise", "instruction": "map", "window": 2,
                                                                     "consume": "both"}},
        {"id": "e5", "source": "decide", "target": "slip", "data": {"instruction": "reduce"}},
        {"id": "e6", "source": "urgent", "target": "slip", "data": {"role": "reference"}},
        {"id": "e7", "source": "routine", "target": "slip", "data": {"role": "reference"}},
        {"id": "e8", "source": "urgent", "target": "o_urgent", "data": {}},
        {"id": "e9", "source": "routine", "target": "o_routine", "data": {}},
        {"id": "e10", "source": "slip", "target": "o_slip", "data": {}},
    ]}


def _errors(graph: dict) -> list[str]:
    return [p["message"] for p in flows.validate(graph, MODELS) if p["level"] == "error"]


def _edge(graph: dict, eid: str) -> dict:
    return next(e for e in graph["edges"] if e["id"] == eid)


def _node(graph: dict, nid: str) -> dict:
    return next(n for n in graph["nodes"] if n["id"] == nid)


# ------------------------------------------------------------ the rule and the two exits

def test_a_gate_takes_if_when_the_rule_is_met_and_otherwise_when_it_is_not():
    gate = _node(_flow(), "gate")["data"]
    met = flows.gate_outcome(gate, [{"route": "URGENT"}], "Decide")
    assert (met["exit"], met["results"], met["matched"]) == ("if", 1, 1) and met["why"] == "Decide: route is URGENT was so"
    not_met = flows.gate_outcome(gate, [{"route": "ROUTINE"}], "Decide")
    assert not_met["exit"] == "otherwise" and not_met["why"] == "Decide: route is URGENT was not so"
    # a reply with no such field does not meet the rule: the rule was tested, so Otherwise is taken
    assert flows.gate_outcome(gate, [{}], "Decide")["exit"] == "otherwise"
    # the same comparisons as a filter's rule
    assert flows.gate_outcome({"rule": {"field": "pages_seen", "op": "greater_than", "value": 3}}, [{"pages_seen": 5}], "D")["exit"] == "if"
    assert flows.gate_outcome({"rule": {"field": "route", "op": "in", "value": "URGENT, STAT"}}, [{"route": "STAT"}], "D")["exit"] == "if"


def test_any_and_every_with_several_results():
    mixed = [{"route": "ROUTINE"}, {"route": "URGENT"}, {"route": "ROUTINE"}]
    gate = _node(_flow(), "gate")["data"]
    assert flows.gate_data({"data": gate})["over"] == "any"            # the default
    a = flows.gate_outcome(gate, mixed, "Decide")
    assert (a["exit"], a["matched"], a["results"]) == ("if", 1, 3) and "1 of 3 results" in a["why"] and "at least one" in a["why"]
    e = flows.gate_outcome({**gate, "over": "all"}, mixed, "Decide")
    assert e["exit"] == "otherwise" and "every one" in e["why"]
    assert flows.gate_outcome({**gate, "over": "all"}, [{"route": "URGENT"}] * 3, "Decide")["exit"] == "if"
    assert flows.gate_outcome(gate, [{"route": "ROUTINE"}] * 3, "Decide")["exit"] == "otherwise"
    # Otherwise is the exact opposite of If: whatever the results and the setting, exactly one exit is taken
    for results in ([{"route": "URGENT"}], mixed, [{"route": "ROUTINE"}] * 2, [None, {"route": "URGENT"}], [{}, None]):
        met = [isinstance(r, dict) and r.get("route") == "URGENT" for r in results]
        for over, want in (("any", any(met)), ("all", all(met))):
            out = flows.gate_outcome({**gate, "over": over}, results, "Decide")
            assert out["exit"] == ("if" if want else "otherwise"), (over, results)
            assert (out["matched"], out["results"]) == (sum(met), len(results))
    assert flows.describe_gate({**gate, "over": "all"}, "Decide") == "every result of Decide: route is URGENT"


def test_no_result_means_neither_exit():
    out = flows.gate_outcome(_node(_flow(), "gate")["data"], [], "Decide")
    assert out == {"exit": None, "why": "Decide produced no result to test", "results": 0, "matched": 0}


# ------------------------------------------------------------ validation

def test_a_flow_with_a_gate_is_valid_and_reads_as_one_tree():
    g = _flow()
    assert _errors(g) == []
    # a line that leaves a gate carries the data of the step before the gate
    assert flows.feeder(g, _edge(g, "e3"))["id"] == "decide" and flows.feeder(g, _edge(g, "e5"))["id"] == "decide"
    assert flows.edge_exit(_edge(g, "e3")) == "if" and flows.edge_exit(_edge(g, "e4")) == "otherwise"
    assert flows.edge_exit(_edge(g, "e5")) is None
    assert flows.material_edge(g, "gate")["id"] == "e2" and flows.lineage_source(g, "routine") == "src"
    order = flows.topo_order(g)
    assert order.index("decide") < order.index("gate") < order.index("urgent") < order.index("slip")
    # a test of one step behind a gate keeps the gate and what it tests
    assert {"src", "decide", "gate", "urgent"} <= {n["id"] for n in flows.prune_to(g, "urgent")["nodes"]}
    # an exit may have no line (stop or allow), and may have several
    stop = _flow()
    stop["nodes"] = [n for n in stop["nodes"] if n["id"] not in ("routine", "o_routine")]
    stop["edges"] = [e for e in stop["edges"] if "routine" not in (e["source"], e["target"])]
    assert _errors(stop) == []
    two = _flow()
    two["nodes"] += [_step("also", "Also urgent"), {"id": "o_also", "type": "output", "data": {"title": "Also"}}]
    two["edges"] += [{"id": "e11", "source": "gate", "target": "also", "data": {"exit": "if", "instruction": "reduce"}},
                     {"id": "e12", "source": "also", "target": "o_also", "data": {}}]
    assert _errors(two) == []


def test_the_line_in_must_come_from_a_step_with_a_schema_output():
    g = _flow()
    _node(g, "decide")["data"]["output"] = {"type": "text", "fields": []}
    msgs = _errors(g)
    assert any("Urgent? tests a field, so the step before it needs a schema output" in m and "Decide has a text output" in m for m in msgs)
    g = _flow()
    _edge(g, "e2")["source"] = "src"
    assert any("Urgent? must come after a step with a schema output" in m and "Fax is a file" in m for m in _errors(g))
    g = _flow()
    g["edges"] = [e for e in g["edges"] if e["id"] != "e2"]
    assert any("Urgent? has no line in" in m for m in _errors(g))
    g = _flow()
    _edge(g, "e2")["data"] = {"role": "reference"}
    assert any("The line into Urgent? is a reference" in m for m in _errors(g))


def test_a_gate_takes_exactly_one_line_in():
    g = _flow()
    g["nodes"].append(_step("other", "Other", schema=True))
    g["edges"] += [{"id": "e11", "source": "src", "target": "other", "data": {"instruction": "map"}},
                   {"id": "e12", "source": "other", "target": "gate", "data": {}}]
    assert any("Urgent? has 2 lines in. A gate takes one" in m for m in _errors(g))


def test_a_gates_rule_is_checked_as_a_filters_rule_is():
    def bad(rule: dict) -> list[str]:
        return _errors(_flow(rule))
    assert any("Urgent? needs a rule" in m for m in bad({"field": "", "op": "equals", "value": "x"}))
    assert any("Urgent? uses a field Decide does not output (nope)" in m for m in bad({**URGENT, "field": "nope"}))
    assert any("Urgent? needs a value to compare with" in m for m in bad({**URGENT, "value": ""}))
    assert any("Urgent? has a comparison the engine does not know" in m for m in bad({**URGENT, "op": "resembles"}))
    assert any("which is a table" in m for m in bad({**URGENT, "field": "rows"}))
    assert bad({"field": "route", "op": "is_true"}) == []                   # no value needed
    g = _flow()
    _node(g, "gate")["data"]["over"] = "most"
    assert any("must be any or all" in m for m in _errors(g))
    # the very same function checks a filter's rule, with the filter named in the message
    step = _node(_flow(), "decide")
    assert flows.rule_problems("The filter into X", {**URGENT, "field": "nope"}, step) == \
        ["The filter into X uses a field Decide does not output (nope)."]
    assert flows.rule_problems("G", {**URGENT, "field": "nope"}, step) == ["G uses a field Decide does not output (nope)."]
    # a rule on a line that leaves a gate (a Filter on an exit) reads the fields of the step before the gate
    g = _flow()
    _edge(g, "e3")["data"] = {"exit": "if", "instruction": "filter", "rule": {"field": "route", "op": "equals", "value": "URGENT"}}
    assert _errors(g) == []
    _edge(g, "e3")["data"]["rule"]["field"] = "nope"
    assert any("The filter into Urgent note uses a field Decide does not output (nope)" in m for m in _errors(g))


def test_what_a_gates_exits_may_lead_to():
    g = _flow()
    _edge(g, "e3")["data"] = {"instruction": "reduce"}                       # no exit named
    assert any("does not say which exit it leaves by" in m for m in _errors(g))
    g = _flow()
    g["edges"].append({"id": "e11", "source": "gate", "target": "slip", "data": {"role": "reference"}})
    assert any("Slip cannot use a gate as a reference" in m for m in _errors(g))
    g = _flow()
    g["nodes"].append({"id": "o_gate", "type": "output", "data": {"title": "Straight out"}})
    g["edges"].append({"id": "e11", "source": "gate", "target": "o_gate", "data": {"exit": "if"}})
    assert any("Straight out is fed by a gate" in m for m in _errors(g))
    g = _flow()
    g["nodes"].append({"id": "gate2", "type": "gate", "data": {"title": "Second", "rule": dict(URGENT)}})
    g["edges"].append({"id": "e11", "source": "gate", "target": "gate2", "data": {"exit": "if"}})
    assert any("Second must come after a step" in m and "another gate" in m for m in _errors(g))
    # a step on an exit that also has another input has two inputs
    g = _flow()
    g["edges"].append({"id": "e11", "source": "src", "target": "urgent", "data": {"instruction": "map"}})
    assert any("Urgent note has 2 inputs to work through" in m for m in _errors(g))


def test_a_run_only_if_connection_is_reported_as_replaced():
    g = _flow()
    g["edges"].append({"id": "old", "source": "decide", "target": "routine",
                       "data": {"role": "condition", "rule": dict(URGENT), "over": "any"}})
    assert any("\"Run only if\" connection, which the gate block has replaced" in m for m in _errors(g))
    assert not hasattr(flows, "run_condition") and not hasattr(flows, "is_condition")


def test_a_value_input_may_be_the_value_of_a_gates_rule():
    g = _flow({**URGENT, "value": "{{Send when}}"})
    g["inputs"] = [{"name": "Send when", "type": "text", "default": "URGENT"}]
    assert flows.validate(g, MODELS) == []                                   # used, so not reported as unused either
    assert ("send when", "Send when", "gate", None) in flows.value_uses(g)
    filled = flows.apply_values(g, {"Send when": "ROUTINE"})
    assert _node(filled, "gate")["data"]["rule"]["value"] == "ROUTINE" and _node(g, "gate")["data"]["rule"]["value"] == "{{Send when}}"
    g["inputs"] = []
    assert any("Urgent? uses {{Send when}}" in m for m in _errors(g))


# ------------------------------------------------------------ the estimate

def _without_gate(graph: dict) -> dict:
    """The same flow with both branches connected to the tested step directly: both always run."""
    g = copy.deepcopy(graph)
    g["nodes"] = [n for n in g["nodes"] if n["type"] != "gate"]
    g["edges"] = [e for e in g["edges"] if e["target"] != "gate"]
    for e in g["edges"]:
        if e["source"] == "gate":
            e["source"] = "decide"
            e["data"].pop("exit")
    return g


def test_the_estimate_counts_what_is_before_the_gate_and_the_dearer_branch():
    g = _flow(decide_window=1)
    _node(g, "routine")["data"]["max_tokens"] = 4000                     # the Otherwise branch is the dearer one
    est = flows.estimate(g, 12, CFG)
    both = flows.estimate(_without_gate(g), 12, CFG)
    per, per_both = est["per_node"], both["per_node"]
    # a step behind a gate is sized exactly as if it were connected to the step before the gate
    for nid in ("decide", "urgent", "routine", "slip"):
        for key in ("calls", "items_in", "input_per_call", "output_tokens", "cost"):
            assert per[nid][key] == pytest.approx(per_both[nid][key]), (nid, key)
    assert per["routine"]["cost"] > per["urgent"]["cost"] > 0
    assert both["cost"] == pytest.approx(sum(per[n]["cost"] for n in ("decide", "urgent", "routine", "slip")))
    # the total leaves the cheaper branch out, and says a gate is present
    assert est["cost"] == pytest.approx(both["cost"] - per["urgent"]["cost"])
    assert est["calls"] == both["calls"] - per["urgent"]["calls"]
    assert est["output_tokens"] == pytest.approx(both["output_tokens"] - per["urgent"]["output_tokens"])
    assert est["gates"] == [{"node_id": "gate", "title": "Urgent?", "counted": "otherwise",
                             "if": pytest.approx(per["urgent"]["cost"]), "otherwise": pytest.approx(per["routine"]["cost"])}]
    assert per["gate"]["gate"] is True and per["gate"]["counted_exit"] == "otherwise" and "cost" not in per["gate"]
    assert per["urgent"]["counted"] is False and per["o_urgent"]["counted"] is False
    assert all(per[n]["counted"] for n in ("decide", "gate", "routine", "slip", "o_routine", "o_slip"))
    assert both.get("gates") == []
    # the other way round, If is counted
    _node(g, "routine")["data"]["max_tokens"] = 10
    _node(g, "routine")["data"]["expected_output"] = 1
    _edge(g, "e4")["data"] = {"exit": "otherwise", "instruction": "reduce"}
    _node(g, "urgent")["data"]["max_tokens"] = 4000
    assert flows.estimate(g, 12, CFG)["gates"][0]["counted"] == "if"
    # an exit with no line costs nothing, and a gate in a branch of a gate is counted inside that branch
    inner = _flow(decide_window=1)
    inner["nodes"] += [_step("deep", "Deep", schema=True), {"id": "g2", "type": "gate", "data": {"title": "Second", "rule": dict(URGENT)}},
                       _step("a", "A"), _step("b", "B")]
    inner["edges"] += [{"id": "x1", "source": "gate", "target": "deep", "data": {"exit": "if", "instruction": "reduce"}},
                       {"id": "x2", "source": "deep", "target": "g2", "data": {}},
                       {"id": "x3", "source": "g2", "target": "a", "data": {"exit": "if", "instruction": "reduce"}},
                       {"id": "x4", "source": "g2", "target": "b", "data": {"exit": "otherwise", "instruction": "reduce"}}]
    _node(inner, "a")["data"]["max_tokens"] = 6000
    _node(inner, "routine")["data"].update(max_tokens=10, expected_output=1)
    _edge(inner, "e4")["data"] = {"exit": "otherwise", "instruction": "reduce"}
    e2 = flows.estimate(inner, 12, CFG)
    p2 = e2["per_node"]
    assert [x["node_id"] for x in e2["gates"]] == ["gate", "g2"] and e2["gates"][1]["counted"] == "if"
    if_side = p2["urgent"]["cost"] + p2["deep"]["cost"] + p2["a"]["cost"]
    assert e2["gates"][0] == {"node_id": "gate", "title": "Urgent?", "counted": "if", "if": pytest.approx(if_side),
                              "otherwise": pytest.approx(p2["routine"]["cost"])}
    assert e2["cost"] == pytest.approx(p2["decide"]["cost"] + if_side + p2["slip"]["cost"])
    assert p2["b"]["counted"] is False and p2["routine"]["counted"] is False and p2["a"]["counted"] is True


def test_the_estimate_of_a_gate_that_is_not_connected_yet():
    whole = flows.estimate(_flow(decide_window=1), 12, CFG)
    # a gate just added from the library, with no line in and none out: the figures of the flow are as they were
    g = _flow(decide_window=1)
    g["nodes"].append({"id": "g9", "type": "gate", "data": {"title": "New gate"}})
    est = flows.estimate(g, 12, CFG)
    assert est["cost"] == pytest.approx(whole["cost"]) and est["calls"] == whole["calls"] > 0
    assert est["per_node"]["g9"] == {"gate": True, "counted_exit": "if", "exit_cost": {"if": 0.0, "otherwise": 0.0}, "counted": True}
    assert [x["node_id"] for x in est["gates"]] == ["gate", "g9"] and est["gates"][1]["if"] == est["gates"][1]["otherwise"] == 0
    # the line in was deleted: the steps on the exits cannot be sized, and the rest of the flow still is
    g = _flow(decide_window=1)
    g["edges"] = [e for e in g["edges"] if e["id"] != "e2"]
    est = flows.estimate(g, 12, CFG)
    per = est["per_node"]
    assert per["gate"]["gate"] is True and "urgent" not in per and "routine" not in per
    assert est["cost"] == pytest.approx(per["decide"]["cost"] + per["slip"]["cost"]) and est["cost"] > 0
    # the step the gate tests is itself not connected, and so is a gate with lines out and nothing in
    g = _flow(decide_window=1)
    g["edges"] = [e for e in g["edges"] if e["id"] not in ("e1", "e5")]
    est = flows.estimate(g, 12, CFG)
    assert est["cost"] == 0 and est["calls"] == 0 and est["per_node"]["gate"]["exit_cost"] == {"if": 0.0, "otherwise": 0.0}
    # a flow that is nothing but a gate
    assert flows.estimate({"nodes": [{"id": "g", "type": "gate", "data": {}}], "edges": []}, 12, CFG)["cost"] == 0


# ------------------------------------------------------------ a run, with the planner's own decisions

class _Cursor:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = rows or []

    async def fetchall(self) -> list[dict]:
        return self.rows

    async def fetchone(self) -> dict | None:
        return self.rows[0] if self.rows else None


class _Run:
    """One job in memory. The statements the planner sends while it decides are answered from `steps` and
    `tasks`; a step that is planned "runs" at once, with the results it was given, and finishes."""

    def __init__(self, graph: dict, results: dict[str, list[Any]] | None = None) -> None:
        self.graph = graph
        self.job = {"job_id": "j", "graph": graph}
        self.results = results or {}
        self.tasks: dict[int, Any] = {}
        self.events: list[tuple[str, str, dict]] = []
        self.planned: dict[str, dict] = {}                 # step id -> what plan_target was handed
        self.steps = {n["id"]: {"node_id": n["id"], "title": flows.node_title(n), "state": "waiting", "planned": False,
                                "items": None, "skip_reason": None, "gate_exit": None, "gate_why": None}
                      for n in graph["nodes"]}

    async def execute(self, sql: str, params: tuple = ()) -> _Cursor:
        sql = " ".join(sql.split())
        if sql.startswith("SELECT node_id, state, planned, items, title, skip_reason, gate_exit, gate_why FROM job_steps"):
            return _Cursor([dict(self.steps[n]) for n in params[1] if n in self.steps])
        if sql.startswith("UPDATE job_steps SET planned = true"):
            self.steps[params[1]]["planned"] = True
        elif sql.startswith("UPDATE job_steps SET state = 'skipped', skip_reason = %s"):
            self.steps[params[2]].update(state="skipped", skip_reason=params[0], items=[])
        elif sql.startswith("UPDATE job_steps SET state = 'done', gate_exit = %s, gate_why = %s"):
            self.steps[params[5]].update(state="done", gate_exit=params[0], gate_why=params[1], items=params[3].obj)
        elif sql.startswith("INSERT INTO events"):
            self.events.append((params[0], params[2], params[5].obj))
        elif sql.startswith("SELECT output_data FROM tasks"):
            return _Cursor([{"output_data": self.tasks[t]} for t in sorted(params[0])])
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
            for data in self.results.get(nid, [{}]):
                tid = len(self.tasks) + 1
                self.tasks[tid] = data
                out.append({"pages": [1], "task_id": tid, "src": "src"})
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
        # every block is settled: the job would finish
        assert all(s["state"] in ("done", "skipped") for s in self.steps.values()), self.steps
        return self

    def state(self, nid: str) -> str:
        return self.steps[nid]["state"]

    def why(self, nid: str) -> str:
        return self.steps[nid]["skip_reason"] or ""


def test_rule_met_runs_the_if_branch_and_skips_the_other(monkeypatch):
    r = _Run(_flow(), {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    gate = r.steps["gate"]
    assert (gate["state"], gate["gate_exit"], gate["gate_why"]) == ("done", "if", "Decide: route is URGENT was so")
    assert ("gate_decided", "gate", {"exit": "if", "why": "Decide: route is URGENT was so", "results": 1, "matched": 1}) in r.events
    # the step on If receives the data of the step before the gate, unchanged, on its own line
    assert r.planned["urgent"] == {"from": "decide", "edge": "e3", "items": r.steps["decide"]["items"], "refs": {}}
    assert r.steps["gate"]["items"] == r.steps["decide"]["items"]
    # the step on Otherwise does not run, and says which exit the gate took and why
    assert "routine" not in r.planned and r.state("routine") == "skipped"
    assert r.why("routine") == "Urgent? took its If exit (Decide: route is URGENT was so)"
    # no call was made for the gate or for the branch not taken: the only tasks are those of the steps that ran
    assert len(r.tasks) == 3 and {k for k in r.planned if not k.startswith("o_")} == {"decide", "urgent", "slip"}


def test_rule_not_met_redirects_to_the_otherwise_branch(monkeypatch):
    r = _Run(_flow(), {"decide": [{"route": "ROUTINE"}]}).go(monkeypatch)
    assert r.steps["gate"]["gate_exit"] == "otherwise" and r.steps["gate"]["gate_why"] == "Decide: route is URGENT was not so"
    # Routine has its own instruction and its own "what each call receives" on its line, and still works on Decide's data
    assert r.planned["routine"]["from"] == "decide" and r.planned["routine"]["edge"] == "e4"
    assert r.planned["routine"]["items"] == r.steps["decide"]["items"]
    assert "urgent" not in r.planned and r.why("urgent") == "Urgent? took its Otherwise exit (Decide: route is URGENT was not so)"


def test_any_and_every_decide_a_run_with_several_results(monkeypatch):
    pages = [{"route": "ROUTINE"}, {"route": "URGENT"}, {"route": "ROUTINE"}]
    any_ = _Run(_flow(), {"decide": pages}).go(monkeypatch)
    assert any_.steps["gate"]["gate_exit"] == "if" and "urgent" in any_.planned and any_.state("routine") == "skipped"
    assert len(any_.planned["urgent"]["items"]) == 3                      # every result is handed on, not only the matches
    every = _Run(_flow(over="all"), {"decide": pages}).go(monkeypatch)
    assert every.steps["gate"]["gate_exit"] == "otherwise" and "routine" in every.planned and every.state("urgent") == "skipped"
    assert every.why("urgent") == ("Urgent? took its Otherwise exit (Decide: route is URGENT was so for 1 of 3 results, "
                                   "and the rule needs every one)")


def test_the_branches_join_again_by_reference(monkeypatch):
    for route, ran, skipped in (("URGENT", "urgent", "routine"), ("ROUTINE", "routine", "urgent")):
        r = _Run(_flow(), {"decide": [{"route": route}]}).go(monkeypatch)
        # Slip only references the two branches, so it runs whichever was taken: the reference to the branch that
        # ran holds its output, and the reference to the other is empty
        slip = r.planned["slip"]
        assert slip["from"] == "decide" and r.state("slip") == "done" and r.state("o_slip") == "done"
        assert slip["refs"][ran] == r.steps[ran]["items"] and len(slip["refs"][ran]) == 1
        assert slip["refs"][skipped] == []


def test_a_step_on_one_branch_that_references_the_other_runs_only_when_its_own_branch_is_taken(monkeypatch):
    # Closing works through Urgent note (the If branch) and takes Routine summary (the Otherwise branch) as a reference
    g = _flow()
    g["nodes"] += [_step("closing", "Closing"), {"id": "o_closing", "type": "output", "data": {"title": "Closing"}}]
    g["edges"] += [{"id": "c1", "source": "urgent", "target": "closing", "data": {"instruction": "reduce"}},
                   {"id": "c2", "source": "routine", "target": "closing", "data": {"role": "reference"}},
                   {"id": "c3", "source": "closing", "target": "o_closing", "data": {}}]
    assert _errors(g) == []
    took_if = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    # its own branch ran: it runs, and the reference to the other branch is empty
    assert took_if.state("closing") == "done" and took_if.planned["closing"]["from"] == "urgent"
    assert took_if.planned["closing"]["refs"] == {"routine": []} and took_if.state("o_closing") == "done"
    took_otherwise = _Run(g, {"decide": [{"route": "ROUTINE"}]}).go(monkeypatch)
    # its own branch did not run: a reference that ran does not make it run
    assert "closing" not in took_otherwise.planned and took_otherwise.state("closing") == "skipped"
    assert took_otherwise.why("closing") == ("Urgent note did not run, because Urgent? took its Otherwise exit "
                                             "(Decide: route is URGENT was not so)")
    assert took_otherwise.state("o_closing") == "skipped" and took_otherwise.state("routine") == "done"


def test_outputs_on_the_branch_not_taken_say_they_were_not_written(monkeypatch):
    r = _Run(_flow(), {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.state("o_urgent") == "done" and r.steps["o_urgent"]["items"] == r.steps["urgent"]["items"]
    assert r.state("o_routine") == "skipped" and r.steps["o_routine"]["items"] == []
    assert r.why("o_routine") == "Routine summary did not run, because Urgent? took its If exit (Decide: route is URGENT was so)"
    skipped = {nid: d for kind, nid, d in r.events if kind == "step_skipped"}
    assert set(skipped) == {"routine", "o_routine"} and skipped["o_routine"]["output"] is True and skipped["routine"]["gate"] is False
    # a step that works through a step on the branch not taken is skipped too, with the gate named as the cause
    g = _flow()
    g["nodes"].append(_step("more", "More"))
    g["edges"].append({"id": "e11", "source": "routine", "target": "more", "data": {"instruction": "reduce"}})
    r = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.why("more") == "Routine summary did not run, because Urgent? took its If exit (Decide: route is URGENT was so)"


def test_no_result_before_the_gate_runs_neither_exit(monkeypatch):
    r = _Run(_flow(), {"decide": []}).go(monkeypatch)                     # Decide finished without a single result
    gate = r.steps["gate"]
    assert (gate["state"], gate["gate_exit"], gate["skip_reason"]) == ("skipped", None, "Decide produced no result to test")
    assert ("step_skipped", "gate", {"reason": "Decide produced no result to test", "output": False, "gate": True}) in r.events
    assert not any(kind == "gate_decided" for kind, _, _ in r.events)
    # it is not sent down Otherwise: every step and output behind both exits is skipped, with the reason
    for nid in ("urgent", "routine"):
        assert nid not in r.planned and r.why(nid) == "Urgent? took neither exit, because Decide produced no result to test"
    for nid, step in (("o_urgent", "Urgent note"), ("o_routine", "Routine summary")):
        assert r.state(nid) == "skipped" and r.why(nid) == f"{step} did not run, because Decide produced no result to test"
    assert r.state("slip") == "done" and r.planned["slip"]["refs"] == {"urgent": [], "routine": []}


def test_a_gate_whose_step_did_not_run_takes_neither_exit(monkeypatch):
    g = _flow()
    # a second gate on the Otherwise branch of the first: Routine decides between A and B
    _node(g, "routine")["data"]["output"] = _node(g, "decide")["data"]["output"]
    g["nodes"] += [{"id": "g2", "type": "gate", "data": {"title": "Second", "rule": dict(URGENT)}}, _step("a", "A"), _step("b", "B")]
    g["edges"] += [{"id": "x1", "source": "routine", "target": "g2", "data": {}},
                   {"id": "x2", "source": "g2", "target": "a", "data": {"exit": "if", "instruction": "reduce"}},
                   {"id": "x3", "source": "g2", "target": "b", "data": {"exit": "otherwise", "instruction": "reduce"}}]
    assert _errors(g) == []
    first = "Urgent? took its If exit (Decide: route is URGENT was so)"
    r = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.state("g2") == "skipped" and r.why("g2") == f"Routine summary did not run, because {first}"
    for nid in ("a", "b"):
        assert nid not in r.planned and r.why(nid) == f"Second took neither exit, because Routine summary did not run, because {first}"
    # when the first gate leads to it, the second decides in its turn
    r = _Run(g, {"decide": [{"route": "ROUTINE"}], "routine": [{"route": "URGENT"}]}).go(monkeypatch)
    assert r.steps["g2"]["gate_exit"] == "if" and r.planned["a"]["from"] == "routine" and r.state("b") == "skipped"


def test_stop_or_allow_and_several_lines_from_one_exit(monkeypatch):
    g = _flow()
    g["nodes"] = [n for n in g["nodes"] if n["id"] not in ("routine", "o_routine")]
    g["edges"] = [e for e in g["edges"] if "routine" not in (e["source"], e["target"])]
    g["nodes"] += [_step("also", "Also urgent")]
    g["edges"] += [{"id": "e11", "source": "gate", "target": "also", "data": {"exit": "if", "instruction": "map", "window": 1}}]
    allow = _Run(g, {"decide": [{"route": "URGENT"}]}).go(monkeypatch)
    assert allow.planned["urgent"]["from"] == allow.planned["also"]["from"] == "decide" and allow.planned["also"]["edge"] == "e11"
    stop = _Run(g, {"decide": [{"route": "ROUTINE"}]}).go(monkeypatch)
    assert stop.steps["gate"]["gate_exit"] == "otherwise"                  # taken, with nothing on it
    assert stop.state("urgent") == stop.state("also") == stop.state("o_urgent") == "skipped"
    assert "urgent" not in stop.planned and "also" not in stop.planned and stop.state("slip") == "done"


# ------------------------------------------------------------ the planner's own plan_target behind a gate

class _Planned(_PagesDb):
    """A job in memory whose calls are planned by the real planner.plan_target (tests/test_pages.py), with the
    statements a gate, a Filter and "earlier outputs" add. A step finishes when the test hands it its results."""

    async def execute(self, sql: str, params: tuple = ()) -> Any:
        q = " ".join(sql.split())
        if q.startswith("SELECT output_data FROM tasks"):
            return _Cursor([{"output_data": t.get("output_data")} for t in self.tasks if t["task_id"] in params[0]])
        if q.startswith("SELECT task_id, output_data FROM tasks"):
            return _Cursor([{"task_id": t["task_id"], "output_data": t.get("output_data")} for t in self.tasks if t["task_id"] in params[0]])
        if q.startswith("SELECT task_id, output_tokens AS billed"):
            return _Cursor([{"task_id": t, "billed": 40, "chars": 72} for t in params[0]])
        if q.startswith("UPDATE job_steps SET state = 'done', gate_exit = %s, gate_why = %s"):
            self.steps[params[5]].update(state="done", gate_exit=params[0], gate_why=params[1], items=params[3].obj)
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


def test_lines_leaving_a_gate_are_planned_as_lines_from_the_step_before_it():
    # Decide reads the selected pages one at a time. On If, Urgent note is a Map in windows of two that receives the
    # earlier outputs and their pages. On Otherwise, Routine summary is behind a Filter.
    g = _flow(decide_window=1)
    _node(g, "src")["data"]["pages"] = "2-4, 9"
    for nid in ("decide", "urgent", "routine", "slip"):
        _node(g, nid)["data"]["model"] = "haiku"
    _edge(g, "e3")["data"] = {"exit": "if", "instruction": "map", "window": 2, "overlap": 0, "consume": "both"}
    _edge(g, "e4")["data"] = {"exit": "otherwise", "instruction": "filter", "rule": {"field": "pages_seen", "op": "greater_than", "value": 1}}
    assert _errors(g) == []
    doc = {"document_id": "doc_1", "name": "fax.pdf", "pages": 12, "kind": "pdf", "page_tokens": None}
    answers = [{"route": "ROUTINE", "pages_seen": 1}, {"route": "URGENT", "pages_seen": 2}, {"route": "ROUTINE", "pages_seen": 3},
               {"route": "ROUTINE", "pages_seen": 0}]

    run = _Planned().submit(g, doc)
    decide = run.calls("decide")
    assert [t["pages"] for t in decide] == [[2], [3], [4], [9]] and not run.calls("urgent") and not run.calls("routine")
    run.finish("decide", answers)
    assert run.steps["gate"]["gate_exit"] == "if" and "1 of 4 results" in run.steps["gate"]["gate_why"]
    # windows of two over Decide's four results, each with the ids of the calls it reads and their own pages
    urgent = run.calls("urgent")
    assert [t["pages"] for t in urgent] == [[2, 3], [4, 9]]
    assert [t["payload"]["sources"] for t in urgent] == [[decide[0]["task_id"], decide[1]["task_id"]], [decide[2]["task_id"], decide[3]["task_id"]]]
    assert all(t["payload"]["consume"] == "both" and t["payload"]["instruction"] == "map" and t["payload"]["src"] == "src" for t in urgent)
    # the very same calls as when the line is drawn from Decide itself, with no gate
    direct = _Planned().submit(_without_gate(g), doc).finish("decide", answers)
    shape = lambda ts: [(t["pages"], t["payload"]["consume"], t["payload"]["instruction"], len(t["payload"]["sources"]),  # noqa: E731
                         t["input_estimate"], t["max_tokens"]) for t in ts]
    assert shape(direct.calls("urgent")) == shape(urgent)
    # the branch not taken made no call, and the step that joins the two was planned with what there was
    assert not run.calls("routine") and run.steps["routine"]["state"] == "skipped" and run.steps["o_routine"]["state"] == "skipped"
    assert len(direct.calls("routine")) == 2
    # the step that joins the two branches waits for the one that runs, and is then planned with one empty reference
    assert not run.calls("slip")
    run.finish("urgent", [{}, {}])
    slip = run.calls("slip")
    assert len(slip) == 1 and run.steps["o_urgent"]["state"] == "done"
    refs = {r["node_id"]: r for r in slip[0]["payload"]["refs"]}
    assert set(refs) == {"urgent", "routine"} and len(refs["urgent"]["task_ids"]) == 2 and refs["routine"]["task_ids"] == []

    # the rule not met: the Filter on the Otherwise exit reads Decide's results and keeps the items that match its own rule
    other = _Planned().submit(g, doc).finish("decide", [dict(a, route="ROUTINE") for a in answers])
    assert other.steps["gate"]["gate_exit"] == "otherwise" and not other.calls("urgent")
    routine = other.calls("routine")
    assert [t["pages"] for t in routine] == [[3], [4]] and [t["payload"]["sources"] for t in routine] == [[decide[1]["task_id"]], [decide[2]["task_id"]]]
    assert all(t["payload"]["instruction"] == "filter" for t in routine)
    assert other.steps["routine"]["items_in"] == 4 and shape(routine) == shape(direct.calls("routine"))
    # a Filter on the exit that keeps nothing: the gate did lead to the step, and the step did not run. It says why,
    # naming the Filter's rule and the count, and so does the output behind it. No call is made.
    none = _Planned().submit(g, doc).finish("decide", [{"route": "ROUTINE", "pages_seen": 0}] * 4)
    routine = none.steps["routine"]
    assert none.steps["gate"]["gate_exit"] == "otherwise" and not none.calls("routine")
    assert (routine["state"], routine["items_in"], routine["items_kept"]) == ("skipped", 4, 0)
    assert routine["skip_reason"] == "No results matched pages_seen > 1 (0 of 4), so Routine summary did not run"
    assert (none.steps["o_routine"]["state"], none.steps["o_routine"]["skip_reason"]) == \
        ("skipped", "Routine summary did not run, because no results matched pages_seen > 1 (0 of 4)")
    kinds = [(kind, data) for kind, data in none.said("routine")]
    assert kinds == [("step_planned", {"tasks": 0, "kept": 0, "instruction": "filter"}),
                     ("filter_applied", {"kept": 0, "of": 4, "rule": "pages_seen > 1"}),
                     ("step_skipped", {"reason": routine["skip_reason"], "output": False, "gate": False, "filter": True})]
    # the step that joins the branches only references Routine summary, so it still runs, with that reference empty
    assert none.steps["urgent"]["state"] == "skipped" and len(none.calls("slip")) == 1
    assert {r["node_id"]: r["task_ids"] for r in none.calls("slip")[0]["payload"]["refs"]} == {"urgent": [], "routine": []}
    assert all(s["state"] in ("done", "skipped") for nid, s in none.steps.items() if nid not in ("slip", "o_slip"))


def test_a_filter_that_keeps_nothing_says_why_all_the_way_down():
    # No gate here: Fax -> Decide -> (Filter) Keep -> (Reduce) Merge -> output, and Note references Keep.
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
    for nid in ("decide", "keep", "merge", "note"):
        _node(g, nid)["data"]["model"] = "haiku"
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
    assert flows.nothing_kept_cause("Urgent? took its If exit (Decide: route is URGENT was so)", "Summarize page") is None
    assert planner.skip_reason({"state": "skipped", "title": "Summarize page", "skip_reason": said}, False, None) == \
        "Summarize page did not run, because no results matched category is medical (0 of 16)"
    # a gate whose step did not run for that reason takes neither exit, and says so
    assert planner.skip_reason({"state": "skipped", "title": "Urgent?", "skip_reason": f"Keep did not run, because {cause}"}, True, "if") == \
        f"Urgent? took neither exit, because Keep did not run, because {cause}"


class _Failing:
    """A job at the moment it fails: the rows planner.fail_behind_gates reads, and what it writes. `failed` maps
    the step a call of which failed to that call's error."""

    def __init__(self, graph: dict, states: dict[str, str], failed: dict[str, str], gate: dict | None = None) -> None:
        self.graph, self.failed = graph, failed
        self.events: list[tuple[str, str, dict]] = []
        self.steps = {n["id"]: {"node_id": n["id"], "title": flows.node_title(n), "state": states.get(n["id"], "waiting"),
                                "skip_reason": None, "gate_exit": None, "gate_why": None} for n in graph["nodes"]}
        self.steps["gate"].update(gate or {})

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
        asyncio.run(planner.fail_behind_gates(self, "j", error))
        return self

    def now(self) -> dict[str, tuple[str, str | None]]:
        return {k: (v["state"], v["skip_reason"]) for k, v in self.steps.items()}


def test_a_failed_step_before_a_gate_fails_the_gate_and_both_branches_and_each_names_the_step_that_failed():
    g = _flow()
    g["nodes"].append(_step("more", "More"))
    g["edges"].append({"id": "e11", "source": "routine", "target": "more", "data": {"instruction": "reduce"}})
    # a call of Decide failed after its retries: the gate cannot test its rule. It is not sent down Otherwise, and it
    # is not shown as not run: it and everything behind both exits failed, and each says which step failed and how
    why = "Did not run, because Decide failed: Invalid reply: not JSON"
    r = _Failing(g, {"src": "done", "decide": "running"}, {"decide": "Invalid reply: not JSON"}).go()
    now = r.now()
    assert now["gate"] == ("failed", why) and r.steps["gate"]["gate_exit"] is None
    for nid in ("urgent", "routine", "more", "o_urgent", "o_routine"):
        assert now[nid] == ("failed", why), nid
    # the step that failed, and a step that works through it without a gate, are left for the caller to mark failed
    assert now["decide"] == ("running", None) and now["slip"] == ("waiting", None) and now["o_slip"] == ("waiting", None)
    assert not any(state == "skipped" for state, _ in now.values())
    said = {nid: d for kind, nid, d in r.events if kind == "step_failed"}
    assert set(said) == {"gate", "urgent", "routine", "more", "o_urgent", "o_routine"} and len(r.events) == len(said)
    assert said["gate"] == {"reason": why, "output": False, "gate": True}
    assert said["o_urgent"] == {"reason": why, "output": True, "gate": False} and said["urgent"]["gate"] is False
    # the job failed at another step while Decide was still at work: the reason names that step, not Decide
    r = _Failing(g, {"src": "done", "decide": "running", "slip": "running"}, {"slip": "Gateway error (HTTP 503)"}).go("Slip: Gateway error (HTTP 503)")
    assert r.now()["gate"] == r.now()["urgent"] == r.now()["o_routine"] == ("failed", "Did not run, because Slip failed: Gateway error (HTTP 503)")
    # no call failed (a call too large to send is refused when it is planned): the job's own error is the cause
    r = _Failing(g, {"src": "done", "decide": "done"}, {}).go("Slip: one call would send about 2,000,000 input tokens")
    assert r.now()["gate"] == ("failed", "Did not run, because the job failed: Slip: one call would send about 2,000,000 input tokens")
    assert planner.failed_reason("Classify page", "Empty reply", "x") == "Did not run, because Classify page failed: Empty reply"
    assert planner.failed_reason("Classify page", None, "x") == "Did not run, because Classify page failed"
    # a gate that had decided is left alone: the step that failed on the exit it took is a failed step like any other
    done = {"src": "done", "decide": "done", "gate": "done", "urgent": "running", "routine": "skipped", "o_routine": "skipped",
            "more": "skipped"}
    r = _Failing(g, done, {"urgent": "Empty reply"}, {"gate_exit": "if", "gate_why": "Decide: route is URGENT was so"}).go()
    assert r.events == [] and r.now()["urgent"] == ("running", None) and r.now()["o_urgent"] == ("waiting", None)
    assert r.now()["routine"] == ("skipped", None)                           # what was settled as not run stays so
    # a second gate behind the first fails in its turn, with the same reason, and so does what is behind it
    g2 = _flow()
    _node(g2, "routine")["data"]["output"] = _node(g2, "decide")["data"]["output"]
    g2["nodes"] += [{"id": "g2", "type": "gate", "data": {"title": "Second", "rule": dict(URGENT)}}, _step("a", "A")]
    g2["edges"] += [{"id": "x1", "source": "routine", "target": "g2", "data": {}},
                    {"id": "x2", "source": "g2", "target": "a", "data": {"exit": "if", "instruction": "reduce"}}]
    now = _Failing(g2, {"src": "done", "decide": "running"}, {"decide": "Invalid reply: not JSON"}).go().now()
    assert now["g2"] == now["a"] == ("failed", why)
    # a flow with no gate is not read at all: its blocks are marked failed by the caller, as they always were
    plain = _without_gate(_flow())
    plain["nodes"].append({"id": "gate", "type": "output", "data": {"title": "Not a gate"}})     # the row _Failing updates
    r = _Failing(plain, {"src": "done", "decide": "running"}, {"decide": "x"}).go()
    assert r.events == [] and all(state != "failed" and why_ is None for state, why_ in r.now().values())


def test_a_job_that_fails_marks_its_gates_failed_and_a_cancelled_one_does_not(monkeypatch):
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

    monkeypatch.setattr(planner, "fail_behind_gates", settle)
    failed = Conn()
    asyncio.run(planner.fail_job(failed, "j1", "Decide: the gateway said no"))
    assert called == [("j1", "Decide: the gateway said no")]
    # the gates are given their reason first; then every block that did not finish is marked failed, and a block
    # that was settled as done or as not run stays so
    marks = [s for s in failed.sql if s.startswith("UPDATE job_steps SET state = %s")]
    assert len(marks) == 1 and "state NOT IN ('done', 'skipped')" in marks[0]
    asyncio.run(planner.fail_job(Conn(), "j2", "cancelled by the user", state="cancelled"))
    assert len(called) == 1                              # a cancelled job is cancelled throughout
    assert not hasattr(planner, "skip_behind_gates")     # a gate of a failed job is no longer shown as not run


def test_the_reason_a_block_does_not_run():
    done = {"state": "done", "title": "Urgent?", "gate_exit": "if", "gate_why": "Decide: route is URGENT was so"}
    assert planner.skip_reason(done, True, "if") is None
    assert planner.skip_reason(done, True, "otherwise") == "Urgent? took its If exit (Decide: route is URGENT was so)"
    assert planner.skip_reason({"state": "done", "title": "Decide"}, False, None) is None
    assert planner.skip_reason({"state": "skipped", "title": "Decide", "skip_reason": None}, False, None) == "Decide did not run"


# ------------------------------------------------------------ the sample file

def test_the_sample_flow_with_a_gate_is_valid_and_joins_both_branches():
    doc = json.loads((ROOT / "samples" / "gate" / "fax-triage.flow.json").read_text())
    g = doc["graph"]
    assert doc["name"] and _errors(g) == [] and flows.validate(g, MODELS) == []
    gate = next(n for n in g["nodes"] if n["type"] == "gate")
    on = {flows.edge_exit(e): e["target"] for e in flows.outgoing(g, gate["id"])}
    assert set(on) == {"if", "otherwise"}                                    # a step on each exit
    joins = [n["id"] for n in g["nodes"]
             if n["type"] == "step" and {e["source"] for e in flows.reference_edges(g, n["id"])} >= set(on.values())]
    assert joins == ["slip"]                                                 # and a later step that references both
    est = flows.estimate(g, 30, CFG)
    assert len(est["gates"]) == 1 and est["per_node"][on["if"]]["counted"] != est["per_node"][on["otherwise"]]["counted"]
