"""Unit tests for the sample flow "Medical record summary, screened" and the sample files it runs on.

They need neither a database nor a gateway. The planner's own decisions and its own plan_target run for real
(tests/test_gate.py, tests/test_pages.py): the gate, the Filter on its Otherwise exit, and the calls each step
is given. The Classify page step "answers" by being handed its results, one per page.
Run:  python -m pytest -q
"""
from __future__ import annotations

from typing import Any

import pytest

from doc_engine import documents, flows, samples, screened_summary_flow as screened
from doc_engine.config import ROOT, load_config

from .test_gate import _Cursor, _Planned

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
        out.append({"category": cat, "is_appeal_or_denial": "yes" if cat in ("claim_appeal", "claim_denial") else "no",
                    "reason": f"page {p} is {cat}"})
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
    assert not run.calls("summarize") and not run.calls("final")                                 # nothing before the gate decides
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
                                                        "Final summary", "Summary with citations"]
    assert nodes["source"]["data"]["default_document"] == "doc_sample_medical_mixed" in samples.SHORT_DOCS
    # Classify page: Haiku, one page per call, and a schema with the three fields
    classify = flows.step_data(nodes["classify"])
    e1 = flows.edge_data(next(e for e in g["edges"] if e["id"] == "e1"), "source")
    assert classify["model"] == "haiku" and (e1["instruction"], e1["window"], e1["overlap"]) == ("map", 1, 0)
    fields = {f["name"]: f for f in classify["output"]["fields"]}
    assert list(fields) == ["category", "is_appeal_or_denial", "reason"]
    assert fields["category"]["values"] == ["medical", "claim_appeal", "claim_denial", "other"]
    assert fields["is_appeal_or_denial"]["values"] == ["yes", "no"] and fields["reason"]["type"] == "string"
    # the gate: any result, nothing on If, one line on Otherwise
    gate = flows.gate_data(nodes["gate"])
    assert gate["over"] == "any" and gate["rule"] == {"field": "is_appeal_or_denial", "op": "equals", "value": "yes"}
    assert flows.describe_gate(nodes["gate"]["data"], "Classify page") == "Classify page: is_appeal_or_denial is yes"
    leaving = flows.outgoing(g, "gate")
    assert [(flows.edge_exit(e), e["target"]) for e in leaving] == [("otherwise", "summarize")]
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
    assert est["gates"] == [{"node_id": "gate", "title": "Appeal or denial?", "counted": "otherwise", "if": 0.0,
                             "otherwise": pytest.approx(per["summarize"]["cost"] + per["final"]["cost"])}]
    assert all(per[n]["counted"] for n in ("classify", "gate", "summarize", "final", "out_summary"))
    assert per["summarize"]["instruction"] == "filter" and 0 < per["summarize"]["calls"] <= PAGES


# ------------------------------------------------------------ the three ways a run ends

def test_one_appeal_or_denial_page_stops_the_whole_document():
    for cat in ("claim_denial", "claim_appeal"):
        run = _run({1: "other", 5: cat})
        gate = run.steps["gate"]
        why = "Classify page: is_appeal_or_denial is yes was so for 1 of 16 results, and the rule needs at least one"
        assert (gate["state"], gate["gate_exit"], gate["gate_why"]) == ("done", "if", why)
        # nothing is on the If exit, so nothing else runs: every block behind the gate says why
        took = f"Appeal or denial? took its If exit ({why})"
        assert (run.steps["summarize"]["state"], run.steps["summarize"]["skip_reason"]) == ("skipped", took)
        behind = f"Summarize page did not run, because {took}"
        assert (run.steps["final"]["state"], run.steps["final"]["skip_reason"]) == ("skipped", behind)
        # the output is still there, marked as not written, with the reason
        out = run.steps["out_summary"]
        assert (out["state"], out["items"]) == ("skipped", []) and out["skip_reason"].endswith(took)
        assert out["skip_reason"] == f"Final summary did not run, because {took}"
        # the only calls of the run are the classify calls: no summary call, and no warm-up for one
        assert len(run.tasks) == PAGES and {t["node_id"] for t in run.tasks} == {"classify"} and not run.warmups()
        assert all(s["state"] in ("done", "skipped") for s in run.steps.values())            # the job would finish
    # a document that is nothing but the notice: two pages, both the denial
    two = _Job().submit(screened.flow(), {**DOC, "pages": 2}).finish("classify", _answers({1: "claim_denial", 2: "claim_denial"}, 2))
    assert two.steps["gate"]["gate_exit"] == "if" and "2 of 2 results" in two.steps["gate"]["gate_why"] and len(two.tasks) == 2


def test_only_the_medical_pages_are_summarized_under_their_own_page_numbers():
    other = dict.fromkeys(samples.MIXED_OTHER, "other")                     # pages 1, 7, 8 and 16 of the sample record
    medical = [p for p in range(1, PAGES + 1) if p not in other]
    run = _run(other)
    gate = run.steps["gate"]
    assert gate["gate_exit"] == "otherwise"
    assert gate["gate_why"] == "Classify page: is_appeal_or_denial is yes was so for 0 of 16 results, and the rule needs at least one"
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


def test_no_medical_page_means_no_summary_call_and_a_clean_end():
    run = _run({p: "other" for p in range(1, PAGES + 1)})
    assert run.steps["gate"]["gate_exit"] == "otherwise"                    # the rule was tested and not met
    # the gate did lead to Summarize page, so it is done, not skipped: its Filter kept nothing and it made no call
    s = run.steps["summarize"]
    assert (s["state"], s["items"], s["items_kept"], s["skip_reason"]) == ("done", [], 0, None)
    # what follows receives no items: no call, and an output that is written but empty
    assert (run.steps["final"]["state"], run.steps["final"]["items"], run.steps["final"]["skip_reason"]) == ("done", [], None)
    assert (run.steps["out_summary"]["state"], run.steps["out_summary"]["items"], run.steps["out_summary"]["skip_reason"]) == ("done", [], None)
    assert len(run.tasks) == PAGES and {t["node_id"] for t in run.tasks} == {"classify"} and not run.warmups()
    assert all(st["state"] == "done" for st in run.steps.values())          # nothing failed and nothing was skipped


def test_the_gate_reads_the_yes_no_field_and_the_filter_reads_the_category():
    # The two fields are separate answers of the model. Should they disagree, each block reads its own field:
    # a page called claim_denial with "no" does not stop the run, and is left out of the summary as not medical.
    answers = _answers({})
    answers[3] = {"category": "claim_denial", "is_appeal_or_denial": "no", "reason": "the two fields disagree"}
    run = _Job().submit(screened.flow(), DOC).finish("classify", answers)
    assert run.steps["gate"]["gate_exit"] == "otherwise"
    assert [t["pages"][0] for t in run.calls("summarize")] == [p for p in range(1, PAGES + 1) if p != 4]
    # and a page called medical with "yes" stops the run
    answers[3] = {"category": "medical", "is_appeal_or_denial": "yes", "reason": "the two fields disagree"}
    assert _Job().submit(screened.flow(), DOC).finish("classify", answers).steps["gate"]["gate_exit"] == "if"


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
