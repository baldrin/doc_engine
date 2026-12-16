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
    for over in ("any", "all"):
        for results in ([{"route": "URGENT"}], mixed, [{"route": "ROUTINE"}] * 2, [None, {"route": "URGENT"}]):
            assert flows.gate_outcome({**gate, "over": over}, results, "Decide")["exit"] in flows.GATE_EXITS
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
