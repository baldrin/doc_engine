"""Unit tests for the sample flow "Medical record summary, screened" and the sample files it runs on.

They need neither a database nor a gateway. The planner's own decisions and its own plan_target run for real
(tests/test_switch.py, tests/test_pages.py): the switch, the Filter on its last path, and the calls each step
is given. The Classify page step "answers" by being handed its results, one per page.
Run:  python -m pytest -q
"""
from __future__ import annotations

from typing import Any

import pytest

import json
import random

from doc_engine import documents, flows, planner, samples, screened_summary_flow as screened
from fake_gateway import server as fake
from doc_engine.config import ROOT, load_config

from .test_switch import _Cursor, _Planned

CFG = load_config(ROOT / "config.example.yaml")
MODELS = list(CFG.models)
PAGES = samples.MIXED_PAGES
DOC = {"document_id": "doc_1", "name": "record.pdf", "pages": PAGES, "kind": "pdf", "page_tokens": None}
STEPS = ("classify", "summarize", "final")


def _answers(categories: dict[int, str], pages: int = PAGES) -> list[dict]:
    """One Classify page result per page: `categories` names the pages that are not medical."""
    out = []
    for p in range(1, pages + 1):
        cat = categories.get(p, "medical")
        out.append({"category": cat, "reason": f"page {p} is {cat}"})
    return out


class _Job(_Planned):
    """A job of this flow in memory. Summarize page has a prompt long enough to cache, so the planner gives it
    a warm-up: the statements a warm-up adds are answered here, and a warm-up is kept apart from the calls
    (`tasks` holds the calls only)."""

    def __init__(self) -> None:
        super().__init__()
        self.warm: list[dict] = []

    async def execute(self, sql: str, params: tuple = ()) -> Any:
        q = " ".join(sql.split())
        if q.startswith("SELECT pg_advisory_xact_lock") or q.startswith("SELECT 1 FROM cache_warm"):
            return _Cursor()
        if q.startswith("SELECT task_id FROM tasks WHERE kind = 'warmup'"):
            return _Cursor()                                   # no other job is warming this prompt
        if q.startswith("INSERT INTO tasks (job_id, node_id, kind, seq, state, model") and "'warmup'" in q:
            self.warm.append({"task_id": 9000 + len(self.warm), "node_id": params[1], "model": params[3], "payload": params[-1].obj})
            return _Cursor([self.warm[-1]])
        return await super().execute(sql, params)

    def warmups(self) -> list[dict]:
        return self.warm


def _run(categories: dict[int, str]) -> _Job:
    run = _Job().submit(screened.flow(), DOC)
    assert [t["pages"] for t in run.calls("classify")] == [[p] for p in range(1, PAGES + 1)]     # one page per call
    assert not run.calls("summarize") and not run.calls("final")                                 # nothing before the switch decides
    return run.finish("classify", _answers(categories))


# ------------------------------------------------------------ the flow as installed

def test_the_screened_flow_is_the_seventh_sample_and_has_no_problems():
    ids = [f[0] for f in samples.SAMPLE_FLOWS]
    names = [f[1] for f in samples.SAMPLE_FLOWS]
    assert len(ids) == len(set(ids)) == len(set(names)) == 7
    assert (ids[-1], names[-1]) == (screened.FLOW_ID, screened.FLOW_NAME) == ("flow_sample_screened_summary", "Medical record summary, screened")
    assert samples.SAMPLE_FLOWS[-1][2] == screened.FLOW_DESCRIPTION
    g = samples.SAMPLE_FLOWS[-1][3]()
    assert flows.validate(g, MODELS) == []                                   # no error and no warning
    nodes = flows.nodes_by_id(g)
    assert [n["data"]["title"] for n in g["nodes"]] == ["Patient record", "Classify page", "Appeal or denial?", "Summarize page",
                                                        "Final summary", "Summary with citations", "Page categories"]
    assert nodes["source"]["data"]["default_document"] == "doc_sample_medical_mixed" in samples.SHORT_DOCS
    # a run may choose the pages of the record; nothing written sends every page
    assert flows.source_pages(nodes["source"]) == {"mode": "caller", "pages": ""}
    assert flows.resolve_pages(g) == {"source": ""} and flows.resolve_pages(g, "1, 7-8, 16") == {"source": "1, 7-8, 16"}
    # Classify page: Haiku, one page per call, and a schema with the two fields
    classify = flows.step_data(nodes["classify"])
    e1 = flows.edge_data(next(e for e in g["edges"] if e["id"] == "e1"), "source")
    assert classify["model"] == "haiku" and (e1["instruction"], e1["window"], e1["overlap"]) == ("map", 1, 0)
    fields = {f["name"]: f for f in classify["output"]["fields"]}
    assert list(fields) == ["category", "reason"]
    assert fields["category"]["values"] == ["medical", "claim_appeal", "claim_denial", "other"] and fields["reason"]["type"] == "string"
    assert "is_appeal_or_denial" not in json.dumps(g) and "is_appeal_or_denial" not in screened.SCREEN_SYSTEM
    # the switch: one decision for the whole document, and one path, taken when any page is an appeal or a denial.
    # Nothing is on that path, and one line leaves by Everything else. It reads the category, as the Filter does.
    assert "gate" not in json.dumps(g).lower().replace("gateway", "")
    sw = flows.switch_data(nodes["switch"])
    assert sw["mode"] == "document" and len(sw["paths"]) == 1
    path = sw["paths"][0]
    assert (path["id"], path["name"], path["over"]) == ("stop", "Appeal or denial found", "any")
    assert path["rule"] == {"field": "category", "op": "in", "value": "claim_appeal, claim_denial"}
    assert flows.describe_rule(path["rule"]) == "category is one of claim_appeal, claim_denial"
    assert [c for c in screened.CATEGORIES if flows.rule_matches(path["rule"], {"category": c})] == ["claim_appeal", "claim_denial"]
    assert path["rule"]["field"] == flows.outgoing(g, "switch")[0]["data"]["rule"]["field"] == "category"
    leaving = flows.outgoing(g, "switch")
    assert [(flows.edge_exit(e, nodes["switch"]), e["target"]) for e in leaving] == [("else", "summarize")]
    # that line is a Filter on the category, and each call receives the kept page itself
    line = flows.edge_data(leaving[0], flows.feeder(g, leaving[0])["type"])
    assert flows.feeder(g, leaving[0])["id"] == "classify"
    assert (line["instruction"], line["consume"]) == ("filter", "pages")
    assert line["rule"] == {"field": "category", "op": "equals", "value": "medical"}
    # the summarizing steps: the models and limits of "Medical record summary", then a Reduce
    med = flows.nodes_by_id(samples.medical_flow())
    assert flows.step_data(nodes["summarize"])["model"] == flows.step_data(med["summarize"])["model"] == "sonnet"
    final, med_final = flows.step_data(nodes["final"]), flows.step_data(med["final"])
    for key in ("model", "max_tokens", "expected_output", "thinking", "instructions", "output", "track_pages"):
        assert final[key] == med_final[key], key
    assert next(e for e in g["edges"] if e["id"] == "e4")["data"] == {"instruction": "reduce"}
    assert nodes["out_summary"]["data"] == med["out_summary"]["data"]
    # the second output: a table of every page, fed by Classify page itself, in front of the switch
    assert nodes["out_pages"]["data"] == {"title": "Page categories", "format": "table"}
    assert [(e["source"], flows.is_reference(e)) for e in flows.incoming(g, "out_pages")] == [("classify", False)]
    assert sorted(e["target"] for e in flows.outgoing(g, "classify")) == ["out_pages", "switch"]


def test_the_prompts_are_those_of_the_medical_summary_for_one_page_per_call():
    page, window = screened.PAGE_SUMMARIZE_SYSTEM, samples.SUMMARIZE_SYSTEM
    assert page != window and "ONE page" in page and "group" not in page and "four pages" not in page
    # everything the window prompt says about what to capture and how to write is kept word for word
    for part in ("What to capture", "What to leave out", "Notes on each page type", "Handling uncertainty", "How to write"):
        assert part in page
    kept = [line for line in window.splitlines() if line.strip()]
    assert sum(line in page for line in kept) >= len(kept) - 14          # the lines that speak of a group of pages
    assert samples.QUALITY_CHECKLIST.split("Example of the expected style")[1] in page
    assert "say plainly when it starts or ends part of the way through" in page
    final = screened.PAGE_FINAL_SYSTEM
    assert "overlap" not in final and "the page numbers can have gaps" in final
    assert samples.FINAL_SYSTEM.split("\n\n", 1)[1] == final.split("\n\n", 1)[1]        # headings and the citation rule
    assert "Every finding must cite the document pages it comes from" in final
    # a change to the prompt these are built from is noticed, not lost
    with pytest.raises(ValueError, match="no longer holds"):
        screened._adapt("some other prompt", [("A typical group of four pages", "A typical page")])
    # the classifier is told what each category is, and which way to lean
    s = screened.SCREEN_SYSTEM
    for cat in screened.CATEGORIES:
        assert f"\n{cat}\n" in s
    assert "When you are unsure whether a page is medical or other, choose medical" in s
    assert "Notice of Adverse Benefit Determination" in s and "Explanation of Benefits" in s and "reconsider" in s
    assert "A progress note that says" in s and "medical" in s.split("A progress note that says")[1][:120]


def test_the_estimate_counts_the_summary_and_nothing_for_the_exit_that_stops():
    est = flows.estimate(screened.flow(), PAGES, CFG)
    per = est["per_node"]
    assert est["cost"] > 0 and per["classify"]["calls"] == PAGES and per["final"]["calls"] == 1
    assert est["switches"] == [{"node_id": "switch", "title": "Appeal or denial?", "mode": "document", "counted": "else", "exits": [
        {"id": "stop", "name": "Appeal or denial found", "cost": 0.0, "counted": False},
        {"id": "else", "name": "Everything else", "cost": pytest.approx(per["summarize"]["cost"] + per["final"]["cost"]), "counted": True}]}]
    assert all(per[n]["counted"] for n in ("classify", "switch", "summarize", "final", "out_summary", "out_pages"))
    assert per["summarize"]["instruction"] == "filter" and 0 < per["summarize"]["calls"] <= PAGES


# ------------------------------------------------------------ the three ways a run ends

def test_one_appeal_or_denial_page_stops_the_whole_document():
    for cat in ("claim_denial", "claim_appeal"):
        run = _run({1: "other", 5: cat})
        sw = run.steps["switch"]
        why = "Classify page: category is one of claim_appeal, claim_denial was so for 1 of 16 results, and the rule needs at least one"
        assert (sw["state"], sw["gate_exit"], sw["gate_why"]) == ("done", "stop", why)
        assert sw["switch_result"]["taken"] == {"id": "stop", "name": "Appeal or denial found"}
        assert [(p["name"], p["items"]) for p in sw["switch_result"]["paths"]] == [("Appeal or denial found", 16), ("Everything else", 0)]
        # nothing is on that path, so nothing else runs: every block behind the switch says why
        took = f"Appeal or denial? took the path Appeal or denial found ({why})"
        assert (run.steps["summarize"]["state"], run.steps["summarize"]["skip_reason"]) == ("skipped", took)
        behind = f"Summarize page did not run, because {took}"
        assert (run.steps["final"]["state"], run.steps["final"]["skip_reason"]) == ("skipped", behind)
        # the output is still there, marked as not written, with the reason
        out = run.steps["out_summary"]
        assert (out["state"], out["items"]) == ("skipped", []) and out["skip_reason"].endswith(took)
        assert out["skip_reason"] == f"Final summary did not run, because {took}"
        _pages_output_is_written(run, {1: "other", 5: cat})                  # in front of the switch: written all the same
        # the only calls of the run are the classify calls: no summary call, and no warm-up for one
        assert len(run.tasks) == PAGES and {t["node_id"] for t in run.tasks} == {"classify"} and not run.warmups()
        assert all(s["state"] in ("done", "skipped") for s in run.steps.values())            # the job would finish
    # a document that is nothing but the notice: two pages, both the denial
    two = _Job().submit(screened.flow(), {**DOC, "pages": 2}).finish("classify", _answers({1: "claim_denial", 2: "claim_denial"}, 2))
    assert two.steps["switch"]["gate_exit"] == "stop" and "2 of 2 results" in two.steps["switch"]["gate_why"] and len(two.tasks) == 2


def test_only_the_medical_pages_are_summarized_under_their_own_page_numbers():
    other = dict.fromkeys(samples.MIXED_OTHER, "other")                     # pages 1, 7, 8 and 16 of the sample record
    medical = [p for p in range(1, PAGES + 1) if p not in other]
    run = _run(other)
    sw = run.steps["switch"]
    assert sw["gate_exit"] == "else" and sw["switch_result"]["taken"]["name"] == "Everything else"
    assert sw["gate_why"] == "Classify page: category is one of claim_appeal, claim_denial was so for 0 of 16 results, and the rule needs at least one"
    _pages_output_is_written(run, other)
    # one call per kept page, each sent that page alone, under the number it has in the file
    classify = {t["pages"][0]: t["task_id"] for t in run.calls("classify")}
    calls = run.calls("summarize")
    assert [t["pages"] for t in calls] == [[p] for p in medical] == [[2], [3], [4], [5], [6], [9], [10], [11], [12], [13], [14], [15]]
    assert [t["payload"]["sources"] for t in calls] == [[classify[p]] for p in medical]
    assert all(t["payload"]["instruction"] == "filter" and t["payload"]["consume"] == "pages" and t["payload"]["src"] == "source"
               for t in calls)
    assert run.steps["summarize"]["items_in"] == PAGES and run.steps["summarize"]["tasks_total"] == len(medical)
    # the pages that were dropped are in no call after the classifier
    assert not {p for t in run.tasks if t["node_id"] != "classify" for p in t["pages"]} & set(other)
    assert len(run.warmups()) == 1 and run.warmups()[0]["node_id"] == "summarize"          # the one warm-up of the run
    # the notes are combined in one call that carries every kept page number, and the summary is written
    assert not run.calls("final")
    run.finish("summarize", [{}] * len(medical))
    final = run.calls("final")
    assert len(final) == 1 and final[0]["pages"] == medical and final[0]["payload"]["instruction"] == "reduce"
    assert final[0]["payload"]["consume"] == "outputs" and final[0]["payload"]["sources"] == [t["task_id"] for t in calls]
    run.finish("final", [{}])
    out = run.steps["out_summary"]
    assert out["state"] == "done" and len(out["items"]) == 1 and out["items"][0]["pages"] == medical
    assert len(run.tasks) == PAGES + len(medical) + 1                       # classify, summarize, final: 29 calls
    # a single medical page among the others is enough for a summary
    one = _run({p: "other" for p in range(1, PAGES + 1) if p != 11})
    assert [t["pages"] for t in one.calls("summarize")] == [[11]] and not one.warmups()


def test_no_medical_page_means_no_summary_call_and_each_block_says_why():
    run = _run({p: "other" for p in range(1, PAGES + 1)})
    assert run.steps["switch"]["gate_exit"] == "else"                       # the rule was tested and not met
    # the switch did lead to Summarize page, and its Filter kept none of the 16 results: it did not run, and says so
    s = run.steps["summarize"]
    own = "No results matched category is medical (0 of 16), so Summarize page did not run"
    assert (s["state"], s["items"], s["items_in"], s["items_kept"], s["skip_reason"]) == ("skipped", [], PAGES, 0, own)
    # what works through it did not run either, and the summary is returned as not written, each with the cause
    cause = "no results matched category is medical (0 of 16)"
    assert (run.steps["final"]["state"], run.steps["final"]["skip_reason"]) == ("skipped", f"Summarize page did not run, because {cause}")
    out = run.steps["out_summary"]
    assert (out["state"], out["items"], out["skip_reason"]) == ("skipped", [], f"Final summary did not run, because {cause}")
    # the only calls are the classify calls, and nothing failed: the job would finish as done
    assert len(run.tasks) == PAGES and {t["node_id"] for t in run.tasks} == {"classify"} and not run.warmups()
    assert all(st["state"] in ("done", "skipped") for st in run.steps.values())
    _pages_output_is_written(run, {p: "other" for p in range(1, PAGES + 1)})
    # the same with only the four pages that are not medical selected, as a run by hand can do it
    four = _Job().submit(screened.flow(), DOC, pages="1,7,8,16")
    assert [t["pages"] for t in four.calls("classify")] == [[1], [7], [8], [16]]
    four.finish("classify", [{"category": "other", "reason": "not medical"}] * 4)
    assert four.steps["summarize"]["skip_reason"] == "No results matched category is medical (0 of 4), so Summarize page did not run"
    assert four.steps["out_summary"]["state"] == "skipped" and four.steps["out_pages"]["state"] == "done" and len(four.tasks) == 4


def test_the_outcome_is_what_it_was_when_the_flow_had_a_gate():
    """The figures below were taken from this flow as it was drawn with the gate block, before the switch
    replaced it, run in the same way. The switch must change none of them: the same calls with the same pages,
    the same payloads and the same sizes, the same steps skipped, and the same estimate."""
    from doc_engine import prompts
    classify_payload = {"consume": "pages", "sources": [], "instruction": "map", "stream": False, "prefix_hash": None,
                        "src": "source", "refs": []}
    step = flows.step_data(flows.nodes_by_id(screened.flow())["summarize"])
    h = prompts.prefix_hash("sonnet", prompts.system_text(step, False))

    def shape(run: _Job) -> list[tuple]:
        return [(t["node_id"], t["pages"], t["payload"], t["input_estimate"]) for t in run.tasks]

    def states(run: _Job) -> dict[str, tuple]:
        return {k: (v["state"], v.get("items_in"), v.get("items_kept"), v.get("tasks_total")) for k, v in run.steps.items()
                if k != "switch"}

    classify = [("classify", [p], classify_payload, pytest.approx(3084.3888888888887)) for p in range(1, PAGES + 1)]
    # the mixed record: 16 classify calls, then one call for each of the 12 medical pages, and one warm-up
    mixed = _run(dict.fromkeys((1, 7, 8, 16), "other"))
    medical = [2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15]
    assert shape(mixed) == classify + [
        ("summarize", [p], {"consume": "pages", "sources": [p], "instruction": "filter", "stream": False, "prefix_hash": h,
                            "src": "source", "refs": []}, pytest.approx(1878.0)) for p in medical]
    assert len(mixed.warmups()) == 1 and all(t["state"] == "waiting" for t in mixed.calls("summarize"))
    assert states(mixed) == {"source": ("done", 16, None, None), "classify": ("done", 16, None, 16),
                             "summarize": ("waiting", 16, 12, 12), "final": ("waiting", None, None, None),
                             "out_summary": ("waiting", None, None, None), "out_pages": ("done", None, None, None)}
    assert mixed.steps["switch"]["state"] == "done"
    # one denial page: the 16 classify calls and nothing else, with everything behind the switch skipped
    denial = _run({3: "claim_denial"})
    assert shape(denial) == classify and not denial.warmups()
    assert states(denial) == {"source": ("done", 16, None, None), "classify": ("done", 16, None, 16),
                              "summarize": ("skipped", None, None, None), "final": ("skipped", None, None, None),
                              "out_summary": ("skipped", None, None, None), "out_pages": ("done", None, None, None)}
    # no medical page: the same calls, and the Filter says it kept nothing, in the very same words
    none = _run({p: "other" for p in range(1, PAGES + 1)})
    assert shape(none) == classify and not none.warmups()
    assert states(none) == {"source": ("done", 16, None, None), "classify": ("done", 16, None, 16),
                            "summarize": ("skipped", 16, 0, None), "final": ("skipped", None, None, None),
                            "out_summary": ("skipped", None, None, None), "out_pages": ("done", None, None, None)}
    assert none.steps["summarize"]["skip_reason"] == "No results matched category is medical (0 of 16), so Summarize page did not run"
    assert none.steps["final"]["skip_reason"] == "Summarize page did not run, because no results matched category is medical (0 of 16)"
    assert none.steps["out_summary"]["skip_reason"] == "Final summary did not run, because no results matched category is medical (0 of 16)"
    # the estimate, to the cent and the token
    est = flows.estimate(screened.flow(), 16, CFG)
    assert {k: est[k] for k in ("calls", "warmups", "output_tokens", "input_tokens", "cached_tokens", "cost")} == {
        "calls": 21, "warmups": 1, "output_tokens": pytest.approx(6760.0), "input_tokens": pytest.approx(65736.66666666666),
        "cached_tokens": pytest.approx(7163.333333333333), "cost": pytest.approx(0.13167688333333333)}
    per = est["per_node"]
    assert {n: (per[n].get("items_in"), per[n].get("items_kept"), per[n].get("calls"), per[n]["items_out"]) for n in per} == {
        "source": (None, None, None, 16), "classify": (16, None, 16, 16), "switch": (16, None, None, 16),
        "summarize": (16, 4, 4, 4), "final": (4, None, 1, 1), "out_summary": (1, None, None, 1), "out_pages": (16, None, None, 16)}
    assert (per["classify"]["cost"], per["summarize"]["cost"], per["final"]["cost"]) == (
        pytest.approx(0.005415022222222223), pytest.approx(0.037017416666666664), pytest.approx(0.08924444444444445))
    # and it is the same flow as its earlier graph, converted: only the names a person gave the path differ
    old = screened.flow()
    sw = flows.nodes_by_id(old)["switch"]
    sw["type"], sw["data"] = "gate", {"title": "Appeal or denial?", "over": "any", "rule": dict(screened.STOP_RULE)}
    next(e for e in old["edges"] if e["id"] == "e3")["data"]["exit"] = "otherwise"
    was = _Job().submit(old, DOC).finish("classify", _answers(dict.fromkeys((1, 7, 8, 16), "other")))
    assert shape(was) == shape(mixed) and states(was) == states(mixed)
    assert flows.estimate(old, 16, CFG)["cost"] == pytest.approx(est["cost"])


def _pages_output_is_written(run: _Job, not_medical: dict[int, str]) -> None:
    """The output fed by Classify page holds one item per page, however the run ended, and reads as a table of
    page, category and reason."""
    from doc_engine.api import _table
    out = run.steps["out_pages"]
    assert out["state"] == "done" and out["skip_reason"] is None
    assert [it["pages"] for it in out["items"]] == [[p] for p in range(1, PAGES + 1)]
    by_id = {t["task_id"]: t for t in run.calls("classify")}
    tasks = [{"pages": it["pages"], "output_data": by_id[it["task_id"]]["output_data"]} for it in out["items"]]
    table = _table(tasks, flows.step_data(flows.nodes_by_id(screened.flow())["classify"])["output"]["fields"])
    assert table["columns"] == ["page", "category", "reason"] and len(table["rows"]) == PAGES
    assert [r["category"] for r in table["rows"]] == [not_medical.get(p, "medical") for p in range(1, PAGES + 1)]
    assert table["rows"][0] == {"page": "1", "category": not_medical.get(1, "medical"), "reason": f"page 1 is {not_medical.get(1, 'medical')}"}


def test_the_switch_and_the_filter_read_the_same_field_so_they_cannot_disagree():
    # One answer per page decides both. A page called claim_denial stops the run; it can never be "not an appeal
    # or denial" for the switch and "claim_denial" for the Filter, as it could if the switch read a field of its own.
    for cat, exit_ in (("claim_denial", "stop"), ("claim_appeal", "stop"), ("other", "else"), ("medical", "else")):
        run = _Job().submit(screened.flow(), DOC).finish("classify", _answers({4: cat}))
        assert run.steps["switch"]["gate_exit"] == exit_, cat
        if exit_ == "else":
            assert (4 in [t["pages"][0] for t in run.calls("summarize")]) is (cat == "medical")
    # an answer in another case, or with spaces, is the same category to both
    answers = _answers({})
    answers[3] = {"category": " Claim_Denial ", "reason": "as the model wrote it"}
    assert _Job().submit(screened.flow(), DOC).finish("classify", answers).steps["switch"]["gate_exit"] == "stop"


def test_classify_page_fails_the_switch_and_everything_behind_it_and_leaves_the_pages_output_to_the_job():
    """The classifier really fails (its retries are used up): the job fails, and the switch and both summary steps
    say which step failed. Nothing is reported as not run, and nothing as taking no path. The pages output is not
    behind the switch, so this part of the failure leaves it as it was: planner.fail_job marks it failed with
    the rest of the job, which the end-to-end check covers."""
    from .test_switch import _Failing
    g = screened.flow()
    states = {"source": "done", "classify": "running"}
    r = _Failing(g, states, {"classify": "Invalid reply: the reply did not match the output schema"}).go(
        "Classify page: Invalid reply: the reply did not match the output schema")
    why = "Did not run, because Classify page failed: Invalid reply: the reply did not match the output schema"
    now = r.now()
    assert now["switch"] == now["summarize"] == now["final"] == now["out_summary"] == ("failed", why)
    # Page categories is not behind the switch: it is marked failed with the rest of the job, by fail_job
    assert now["out_pages"] == ("waiting", None) and now["classify"] == ("running", None)


# ------------------------------------------------------------ the fake gateway and the three outcomes by hand

def _fake_reply(file: str, page: int, graph: dict | None = None) -> dict:
    """What the fake gateway answers when Classify page is sent one page of a file, built as the worker builds it."""
    from doc_engine import prompts
    step = flows.step_data(flows.nodes_by_id(graph or screened.flow())["classify"])
    params = prompts.build_request(CFG, step=step, model="haiku", doc_name=file, pages=[page], pdf=b"%PDF-1.4 /Type /Page",
                                   sources=[], instruction="map", max_tokens=300)
    info = fake.measure(params, 1700)
    text, _, _ = fake.make_reply(params, info, random.Random(7))
    return json.loads(text)


def test_the_fake_gateway_gives_the_sample_files_their_intended_categories():
    # it cannot read a page (the sample files are scans), so it goes by the file's name and the page's number
    assert fake.SCREEN_CATEGORIES == screened.CATEGORIES and set(fake.SCREEN_OTHER_PAGES) == set(samples.MIXED_OTHER)
    assert set(fake.SCREEN_SAMPLES) == {samples.SHORT_DOCS[d][0] for d in ("doc_sample_claim_appeal", "doc_sample_claim_denial",
                                                                         "doc_sample_medical_mixed")}
    mixed = {p: _fake_reply("Patient record with other pages.pdf", p) for p in range(1, PAGES + 1)}
    assert {p: r["category"] for p, r in mixed.items()} == {p: ("other" if p in samples.MIXED_OTHER else "medical")
                                                            for p in range(1, PAGES + 1)}
    assert mixed[7]["reason"] == "Fake gateway: page 7 of this sample file is a billing statement."
    assert set(mixed[2]) == {"category", "reason"} and "page 2" in mixed[2]["reason"]
    assert [_fake_reply("Claim appeal letter.pdf", p)["category"] for p in (1, 2)] == ["claim_appeal"] * 2
    assert [_fake_reply("Claim denial notice.pdf", p)["category"] for p in (1, 2)] == ["claim_denial"] * 2
    # so the three sample files give the three outcomes, and the mixed record's four other pages give the fourth
    def outcome(file: str, pages: list[int]) -> tuple:
        run = _Job().submit(screened.flow(), {**DOC, "name": file, "pages": max(pages)}, pages=", ".join(map(str, pages)))
        run.finish("classify", [_fake_reply(file, p) for p in pages])
        return run.steps["switch"]["gate_exit"], run.steps["summarize"]["state"], [t["pages"][0] for t in run.calls("summarize")]
    assert outcome("Claim appeal letter.pdf", [1, 2]) == ("stop", "skipped", [])
    assert outcome("Claim denial notice.pdf", [1, 2]) == ("stop", "skipped", [])
    assert outcome("Patient record with other pages.pdf", list(range(1, 17))) == \
        ("else", "waiting", [p for p in range(1, 17) if p not in samples.MIXED_OTHER])
    assert outcome("Patient record with other pages.pdf", [1, 7, 8, 16]) == ("else", "skipped", [])


def test_the_fake_gateway_answers_everything_else_as_it_always_did():
    def plain(schema: dict, user_text: str, seed: int = 7) -> str:
        return json.dumps(fake.fake_value(schema, random.Random(seed)))
    schema = flows.json_schema(flows.step_data(flows.nodes_by_id(screened.flow())["classify"])["output"]["fields"])
    # another file, with the same schema: at random, as before
    assert fake.screened_answer(schema, 'The document above is page 3 of "Some other record.pdf".') is None
    other = _fake_reply("Some other record.pdf", 3)
    assert other == json.loads(plain(schema, "")) and other["category"] in screened.CATEGORIES
    # a sample file, with another schema: a category field that allows other values, or no category at all
    here = 'The document above is page 7 of "Patient record with other pages.pdf".'
    for fields in ([{"name": "category", "type": "enum", "values": ["medical", "other"]}, {"name": "reason", "type": "string"}],
                   [{"name": "category", "type": "enum", "values": ["other", "claim_denial", "claim_appeal", "medical"]}],
                   [{"name": "category", "type": "string"}], [{"name": "urgency", "type": "enum", "values": ["URGENT", "ROUTINE"]}]):
        assert fake.screened_answer(flows.json_schema(fields), here) is None, fields
    # a window of several pages is not one page of the file
    assert fake.screened_answer(schema, 'The document above holds pages 7-8 of "Patient record with other pages.pdf" (x).') is None
    # the name must be the file's whole name, in the quotes the request puts it in
    assert fake.screened_answer(schema, 'The document above is page 7 of "My Patient record with other pages.pdf".') is None


# ------------------------------------------------------------ the sample files

def test_the_three_sample_files_for_the_three_outcomes():
    want = {"doc_sample_claim_appeal": ("Claim appeal letter.pdf", 2), "doc_sample_claim_denial": ("Claim denial notice.pdf", 2),
            "doc_sample_medical_mixed": ("Patient record with other pages.pdf", 16)}
    for doc_id, (name, pages) in want.items():
        got_name, pdf = samples.build_short_document(doc_id)
        doc = documents.prepare(got_name, pdf)
        assert (got_name, doc["kind"], doc["pages"]) == (name, "pdf", pages), doc_id
        assert len(pdf) < 200_000                                           # built on install, small pages
    text = {doc_id: samples.blocks_to_text(samples.SHORT_DOCS[doc_id][1]()) for doc_id in want}
    assert "appeal your decision" in text["doc_sample_claim_appeal"] and "reconsider" in text["doc_sample_claim_appeal"]
    assert "Notice of Adverse Benefit Determination".upper() in text["doc_sample_claim_denial"] and "DENIED" in text["doc_sample_claim_denial"]
    # the mixed record: four pages that are not medical, where MIXED_OTHER says, and no appeal or denial anywhere
    mixed = samples.SHORT_DOCS["doc_sample_medical_mixed"][1]()
    titles = {i + 1: page[0][1] for i, page in enumerate(mixed)}
    assert samples.MIXED_OTHER == {1: "fax cover sheet", 7: "billing statement", 8: "separator sheet", 16: "fax transmission report"}
    assert (titles[1], titles[7], titles[8], titles[16]) == ("Fax Cover Sheet", "Patient Account Statement", "Separator Sheet",
                                                              "Fax Transmission Report")
    medical = {t for p, t in titles.items() if p not in samples.MIXED_OTHER}
    assert {"Progress Note", "Laboratory Report", "Medication List"} <= medical and len(mixed) == samples.MIXED_PAGES == 16
    low = text["doc_sample_medical_mixed"].lower()
    assert not any(word in low for word in ("appeal", "denied", "denial", "reconsider"))
    # every page of every sample file says that it is invented
    assert all(text[d].count(samples.FOOTER) == want[d][1] for d in want)
