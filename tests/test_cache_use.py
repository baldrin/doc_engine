"""Unit tests for the cache table of the Results screen (doc_engine/cache_use.py).

They need neither a database nor a gateway: the rows the table is counted from are written out here as the
record of calls would hold them.  Run:  python -m pytest -q
"""
from __future__ import annotations

import asyncio

from doc_engine import cache_use, flows, prompts
from doc_engine.config import ROOT, load_config

from .test_pages import _Db, _doc, _flow as _short_flow

CFG = load_config(ROOT / "config.example.yaml")
LONG = "Read every page with care and note what it holds. " * 80          # long enough to cache on Sonnet
SHORT = "Read the pages."


def _flow() -> dict:
    """Record -> Read (a Map, a long prompt) -> Summarize (a Reduce, a long prompt) -> Summary.
    Label is a second Map with a prompt too short to cache."""
    def step(nid: str, title: str, system: str) -> dict:
        return {"id": nid, "type": "step", "data": {"title": title, "model": "sonnet", "max_tokens": 500, "system": system,
                                                    "instructions": "Do it.", "output": {"type": "text", "fields": []}}}
    return {"nodes": [
        {"id": "src", "type": "source", "data": {"title": "Record"}},
        step("read", "Read", LONG), step("sum", "Summarize", LONG), step("label", "Label", SHORT),
        {"id": "out", "type": "output", "data": {"title": "Summary"}},
    ], "edges": [
        {"id": "e1", "source": "src", "target": "read", "data": {"instruction": "map", "window": 3}},
        {"id": "e2", "source": "read", "target": "sum", "data": {"instruction": "reduce"}},
        {"id": "e3", "source": "src", "target": "label", "data": {"instruction": "map", "window": 3}},
        {"id": "e4", "source": "sum", "target": "out", "data": {}},
    ]}


def _row(node: str, kind: str = "call", calls: int = 1, *, answered: int | None = None, ok: int | None = None,
         inp: int = 0, read: int = 0, wrote: int = 0, readers: int = 0, writers: int = 0) -> dict:
    """One row of cache_use.CALLS_SQL: a step's ordinary calls, or its warm-up."""
    answered = calls if answered is None else answered
    return {"node_id": node, "kind": kind, "model": "sonnet", "calls": calls, "answered": answered,
            "ok": answered if ok is None else ok, "input_tokens": inp, "cache_read": read, "cache_write": wrote,
            "calls_read": readers, "calls_wrote": writers}


def _plan(tasks: int, *, warmup: bool = False, shared: bool = False, cacheable: bool = True, found_warm: bool = False) -> dict:
    return {"tasks": tasks, "warmup": warmup, "shared_warmup": shared, "cacheable": cacheable, "found_warm": found_warm}


def _by_step(out: dict) -> dict[str, dict]:
    return {s["step"]: s for s in out["steps"]}


def test_the_prompts_of_the_test_flow_are_what_the_tests_take_them_to_be():
    assert prompts.is_cacheable(CFG, "sonnet", prompts.system_text(flows.step_data(flows.nodes_by_id(_flow())["read"])))
    assert not prompts.is_cacheable(CFG, "sonnet", prompts.system_text(flows.step_data(flows.nodes_by_id(_flow())["label"])))


def test_one_row_per_step_with_the_warm_up_apart_from_the_ordinary_calls():
    out = cache_use.summarize(CFG, _flow(), [
        _row("read", "warmup", inp=4, wrote=1735, writers=1),
        _row("read", calls=8, inp=16000, read=8 * 1735, readers=8),
        _row("sum", inp=9000, wrote=1800, writers=1),
    ], {"read": _plan(8, warmup=True), "sum": _plan(1)}, {"read": "done"})
    assert [s["step"] for s in out["steps"]] == ["Read", "Summarize"]          # in the order the steps run
    read, summ = out["steps"]
    # the step's own figures are its ordinary calls; the warm-up is counted in "warmup" and nowhere else
    assert (read["calls"], read["input_tokens"], read["cache_read"], read["cache_write"]) == (8, 16000, 13880, 0)
    assert (read["calls_read"], read["answered"], read["read_share"]) == (8, 8, 1.0)
    w = read["warmup"]
    assert w["sent"] and w["status"] == "ok" and (w["calls"], w["input_tokens"], w["cache_read"], w["cache_write"]) == (1, 4, 0, 1735)
    assert w["text"] == "Sent. Wrote 1,735 tokens to the cache." and read["hints"] == []
    # a step with one call gets no warm-up: its first call writes the cache, and the hint says why
    assert summ["warmup"] == {"sent": False, "status": "few_calls", "text": "Not sent. The step has too few calls.", "calls": 0,
                              "input_tokens": 0, "cache_read": 0, "cache_write": 0}
    assert (summ["cache_write"], summ["calls_wrote"], summ["read_share"]) == (1800, 1, 0.0)
    assert summ["hints"] == ["This step has 1 call. A warm-up is sent only for a step with at least 3 calls. "
                             "Its first call writes the cache instead."]
    t = out["totals"]
    assert (t["calls"], t["input_tokens"], t["cache_read"], t["cache_write"], t["warmups"]) == (9, 25000, 13880, 1800, 1)
    assert (t["calls_read"], t["answered"]) == (8, 9) and abs(t["read_share"] - 8 / 9) < 1e-9
    assert (t["job_cache_read"], t["job_cache_write"], t["warmup_cache_write"]) == (13880, 3535, 1735)
    assert out["hints"] == []                         # the job wrote the cache itself: nothing to remark on


def test_reads_with_no_write_anywhere_in_the_job_mean_another_job_warmed_the_entry():
    out = cache_use.summarize(CFG, _flow(), [_row("read", calls=8, inp=16000, read=13880, readers=8)],
                              {"read": _plan(8, found_warm=True)})
    assert out["hints"] == ["This job read the cache and wrote nothing to it. It reused an entry that another job had "
                            "already warmed. That is correct, and it is the cheapest outcome."]
    read = out["steps"][0]
    assert read["warmup"]["status"] == "already_warm" and read["warmup"]["text"] == "Not sent. The cache was warm already."
    assert not read["warmup"]["sent"] and read["hints"] == [] and read["read_share"] == 1.0
    # a step that waited for the warm-up another job had sent
    shared = cache_use.summarize(CFG, _flow(), [_row("read", calls=8, read=13880, readers=8)], {"read": _plan(8, shared=True)})
    assert shared["steps"][0]["warmup"]["text"] == "Not sent. The step waited for another job's warm-up."
    assert len(shared["hints"]) == 1
    # one write anywhere in the job, here by a warm-up, and the remark is not made
    own = cache_use.summarize(CFG, _flow(), [_row("read", "warmup", wrote=1735, writers=1), _row("read", calls=8, read=13880, readers=8)],
                              {"read": _plan(8, warmup=True)}, {"read": "done"})
    assert own["hints"] == []
    # a job that read nothing and wrote nothing has no remark either
    assert cache_use.summarize(CFG, _flow(), [_row("label", calls=4, inp=800)], {"label": _plan(4, cacheable=False)})["hints"] == []


def test_a_prompt_too_short_to_cache_and_a_step_with_too_few_calls_each_say_so():
    calls = [_row("label", calls=4, inp=800), _row("sum", inp=9000, wrote=1800, writers=1)]
    out = _by_step(cache_use.summarize(CFG, _flow(), calls, {"label": _plan(4, cacheable=False), "sum": _plan(1)}))
    assert out["Label"]["warmup"]["status"] == "too_short"
    assert out["Label"]["hints"] == ["The prompt of this step is too short to be cached on Claude Sonnet. It gets no warm-up, "
                                     "and every call pays the full input price for it."]
    assert out["Label"]["read_share"] == 0.0 and out["Summarize"]["warmup"]["status"] == "few_calls"
    # too short comes first: a short prompt with one call is not told to make more calls
    one = cache_use.summarize(CFG, _flow(), [_row("label", inp=200)], {"label": _plan(1, cacheable=False)})
    assert one["steps"][0]["warmup"]["status"] == "too_short"
    # a job planned before the planner kept these notes is judged by the flow it ran and today's settings
    old = _by_step(cache_use.summarize(CFG, _flow(), calls, {"label": {"tasks": 4, "warmup": False, "shared_warmup": False},
                                                             "sum": {"tasks": 1, "warmup": False, "shared_warmup": False}}))
    assert (old["Label"]["warmup"]["status"], old["Summarize"]["warmup"]["status"]) == ("too_short", "few_calls")
    # nothing known about why: the table says only that none was sent
    bare = cache_use.summarize(CFG, _flow(), [_row("read", calls=8, read=13880, readers=8)])
    assert bare["steps"][0]["warmup"] == {"sent": False, "status": "none", "text": "Not sent.", "calls": 0, "input_tokens": 0,
                                         "cache_read": 0, "cache_write": 0}
    # a prompt marked for caching that no call read or wrote: most likely under the model's own minimum
    marked = cache_use.summarize(CFG, _flow(), [_row("sum", inp=9000)], {"sum": _plan(1)})
    assert any("marked for caching, and no call read or wrote the cache" in h for h in marked["steps"][0]["hints"])


def test_ordinary_calls_that_wrote_the_cache_after_a_warm_up_are_pointed_out():
    out = cache_use.summarize(CFG, _flow(), [
        _row("read", "warmup", wrote=1735, writers=1),
        _row("read", calls=30, inp=60000, read=11 * 1735, wrote=19 * 1735, readers=11, writers=19),
    ], {"read": _plan(30, warmup=True)}, {"read": "done"})
    read = out["steps"][0]
    assert read["hints"] == ["19 calls wrote the cache after the warm-up. They were sent before the entry could be read."]
    assert (read["calls_wrote"], read["calls_read"]) == (19, 11) and abs(read["read_share"] - 11 / 30) < 1e-9
    one = cache_use.summarize(CFG, _flow(), [_row("read", "warmup", wrote=1735, writers=1),
                                             _row("read", calls=8, read=7 * 1735, wrote=1735, readers=7, writers=1)],
                              {"read": _plan(8, warmup=True)}, {"read": "done"})
    assert one["steps"][0]["hints"] == ["1 call wrote the cache after the warm-up. It was sent before the entry could be read."]
    # the same when the entry was taken to be warm and was not
    warm = cache_use.summarize(CFG, _flow(), [_row("read", calls=8, read=6 * 1735, wrote=2 * 1735, readers=6, writers=2)],
                               {"read": _plan(8, found_warm=True)})
    assert warm["steps"][0]["hints"] == ["2 calls wrote the cache although it was taken to be warm. They were sent before the "
                                         "entry could be read, or after it had expired."]
    # a step with no warm-up whose first call writes the cache is as it should be: no such remark
    few = cache_use.summarize(CFG, _flow(), [_row("sum", wrote=1800, writers=1)], {"sum": _plan(1)})
    assert not any("wrote the cache" in h and "after" in h for h in few["steps"][0]["hints"])


def test_a_warm_up_that_failed_or_wrote_nothing_is_shown_as_that():
    calls = [_row("read", "warmup", calls=3, answered=0, ok=0), _row("read", calls=8, inp=30000, wrote=1735, writers=1)]
    failed = cache_use.summarize(CFG, _flow(), calls, {"read": _plan(8, warmup=True)}, {"read": "failed"})["steps"][0]
    assert failed["warmup"]["sent"] and failed["warmup"]["status"] == "failed" and failed["warmup"]["calls"] == 3
    assert failed["warmup"]["text"] == "Sent. It failed. Sent 3 times."
    assert failed["hints"] == ["The warm-up failed. The step's calls were sent without it."]
    # still in the queue after a rejection: not a failure
    waiting = cache_use.summarize(CFG, _flow(), calls[:1], {"read": _plan(8, warmup=True)}, {"read": "ready"})["steps"][0]
    assert waiting["warmup"]["status"] == "pending" and waiting["calls"] == 0 and waiting["read_share"] is None
    # planned, and lost before any call was recorded
    lost = cache_use.summarize(CFG, _flow(), calls[1:], {"read": _plan(8, warmup=True)}, {"read": "failed"})["steps"][0]
    assert not lost["warmup"]["sent"] and lost["warmup"]["status"] == "failed"
    assert lost["warmup"]["text"] == "Planned. It failed before a call was recorded."
    # sent and answered, and nothing written or read
    nothing = cache_use.summarize(CFG, _flow(), [_row("read", "warmup", inp=1700), _row("read", calls=8, inp=30000)],
                                  {"read": _plan(8, warmup=True)}, {"read": "done"})["steps"][0]
    assert nothing["warmup"]["text"] == "Sent. Wrote nothing to the cache."
    assert nothing["hints"] == ["The warm-up was sent and wrote nothing to the cache. The prompt is most likely under the "
                                "model's own minimum size."]
    # a warm-up that read an entry another job had written
    there = cache_use.summarize(CFG, _flow(), [_row("read", "warmup", read=1735, readers=1)], {"read": _plan(8, warmup=True)},
                                {"read": "done"})
    assert there["steps"][0]["warmup"]["text"] == "Sent. Wrote nothing: it read an entry that was there already."
    assert len(there["hints"]) == 1                    # reads and no write anywhere in the job


def test_a_warm_up_stopped_with_its_job_is_not_a_warm_up_that_failed():
    # A job that fails or is cancelled leaves its queued warm-up 'cancelled'. The step's calls were stopped too.
    plan = {"read": _plan(8, warmup=True)}
    unsent = cache_use.summarize(CFG, _flow(), [], plan, {"read": "cancelled"})["steps"][0]
    assert unsent["step"] == "Read" and unsent["calls"] == 0 and unsent["hints"] == []
    assert unsent["warmup"]["status"] == "cancelled" and not unsent["warmup"]["sent"]
    assert unsent["warmup"]["text"] == "Not sent. The job ended first."
    # sent once, rejected, back in the queue, and then the job ended
    sent = cache_use.summarize(CFG, _flow(), [_row("read", "warmup", answered=0, ok=0)], plan, {"read": "cancelled"})["steps"][0]
    assert sent["warmup"]["sent"] and sent["warmup"]["status"] == "cancelled" and sent["hints"] == []
    assert sent["warmup"]["text"] == "Sent. The job ended before it finished."
    for step in (unsent, sent):
        assert "failed" not in step["warmup"]["text"] and "without it" not in " ".join(step["hints"])
    # a warm-up that did write the cache before the job ended is still one that worked
    ok = cache_use.summarize(CFG, _flow(), [_row("read", "warmup", wrote=1735, writers=1)], plan, {"read": "done"})["steps"][0]
    assert ok["warmup"]["status"] == "ok"


def test_a_step_with_too_few_calls_says_what_its_calls_did_and_nothing_it_cannot_know():
    base = "This step has 1 call. A warm-up is sent only for a step with at least 3 calls."
    wrote = cache_use.summarize(CFG, _flow(), [_row("sum", inp=9000, wrote=1800, writers=1)], {"sum": _plan(1)})
    assert wrote["steps"][0]["hints"] == [base + " Its first call writes the cache instead."]
    # the call read an entry that was there: the step's note must not say it wrote one, beside a job note that says
    # the job wrote nothing
    read = cache_use.summarize(CFG, _flow(), [_row("sum", inp=9000, read=1800, readers=1)], {"sum": _plan(1)})
    assert read["steps"][0]["hints"] == [base + " Its call read an entry that was in the cache already."]
    assert len(read["hints"]) == 1 and "wrote nothing" in read["hints"][0]
    assert not any("writes the cache" in h for h in read["steps"][0]["hints"])
    two = cache_use.summarize(CFG, _flow(), [_row("sum", calls=2, read=3600, readers=2)], {"sum": _plan(2)})
    assert two["steps"][0]["hints"] == ["This step has 2 calls. A warm-up is sent only for a step with at least 3 calls. "
                                        "Its calls read an entry that was in the cache already."]
    # no call came back yet: only the rule is said
    none = cache_use.summarize(CFG, _flow(), [_row("sum", answered=0)], {"sum": _plan(1)})
    assert none["steps"][0]["hints"][0] == base


def test_a_job_planned_before_the_planner_noted_a_warm_cache_is_still_read_as_one():
    old = {"tasks": 8, "warmup": False, "shared_warmup": False}                 # the note of an earlier version
    calls = [_row("read", calls=8, inp=16000, read=13880, readers=8)]
    out = cache_use.summarize(CFG, _flow(), calls, {"read": old})
    # cacheable, enough calls, warm-ups on, no warm-up of its own and none shared: the cache was found warm
    assert out["steps"][0]["warmup"]["status"] == "already_warm"
    assert out["steps"][0]["warmup"]["text"] == "Not sent. The cache was warm already." and out["steps"][0]["hints"] == []
    assert len(out["hints"]) == 1
    # each of the other ways through the planner is still told apart
    assert cache_use.summarize(CFG, _flow(), calls, {"read": {**old, "shared_warmup": True}})["steps"][0]["warmup"]["status"] == "shared"
    assert cache_use.summarize(CFG, _flow(), calls, {"read": {**old, "tasks": 2}})["steps"][0]["warmup"]["status"] == "few_calls"
    short = [dict(_row("label", calls=8, inp=1600))]
    assert cache_use.summarize(CFG, _flow(), short, {"label": old})["steps"][0]["warmup"]["status"] == "too_short"
    assert cache_use.summarize(CFG, _flow(), calls, {"read": {**old, "warmup": True}}, {"read": "ready"})["steps"][0]["warmup"]["status"] == "pending"
    # today's note says it outright, and a job with no note at all is not guessed at
    assert cache_use.summarize(CFG, _flow(), calls, {"read": _plan(8)})["steps"][0]["warmup"]["status"] == "none"
    assert cache_use.summarize(CFG, _flow(), calls)["steps"][0]["warmup"]["status"] == "none"
    off = load_config(ROOT / "config.example.yaml")
    off.worker["cache_warmup"] = False
    assert cache_use.summarize(off, _flow(), calls, {"read": old})["steps"][0]["warmup"]["status"] == "off"


def test_the_share_counts_only_calls_that_came_back_with_token_counts():
    # 10 sends: 2 were rejected and carry no token counts. 6 of the 8 that answered read the cache.
    out = cache_use.summarize(CFG, _flow(), [_row("read", calls=10, answered=8, inp=16000, read=6 * 1735, readers=6)],
                              {"read": _plan(8, found_warm=True)})
    assert (out["steps"][0]["calls"], out["steps"][0]["answered"], out["steps"][0]["read_share"]) == (10, 8, 0.75)
    none = cache_use.summarize(CFG, _flow(), [_row("read", calls=2, answered=0)], {"read": _plan(8, found_warm=True)})
    assert none["steps"][0]["read_share"] is None and none["totals"]["read_share"] is None
    # a job with no call has an empty table
    assert cache_use.summarize(CFG, _flow(), []) == {"steps": [], "hints": [], "totals": {
        "calls": 0, "answered": 0, "input_tokens": 0, "cache_read": 0, "cache_write": 0, "calls_read": 0, "calls_wrote": 0,
        "read_share": None, "warmups": 0, "warmup_cache_read": 0, "warmup_cache_write": 0, "job_cache_read": 0,
        "job_cache_write": 0}}
    # a call of a step the flow no longer names is still listed, by its id
    gone = cache_use.summarize(CFG, _flow(), [_row("vanished", calls=2, inp=10)])
    assert gone["steps"][0]["step"] == "vanished"


def test_the_planner_notes_why_a_step_gets_no_warm_up():
    run = _Db().submit(_short_flow(window=1), _doc(6))
    note = next(d for k, d in run.events if k == "step_planned")
    assert note["tasks"] == 6 and note["cacheable"] is False and note["found_warm"] is False and note["warmup"] is False
    out = cache_use.summarize(CFG, run.job["graph"], [dict(_row("read", calls=6, inp=12000), model="haiku")], {"read": note})
    assert out["steps"][0]["warmup"]["status"] == "too_short" and "Claude Haiku" in out["steps"][0]["hints"][0]


def test_the_table_of_a_job_is_read_from_its_calls_its_planning_notes_and_its_warm_up_tasks():
    asked: list[str] = []

    class Db:
        async def fetchone(self, sql, params=()):
            return {"job_id": params[0], "state": "done", "graph": _flow()} if params[0] == "job_1" else None

        async def fetch(self, sql, params=()):
            asked.append(" ".join(sql.split()))
            if "FROM calls c" in sql:
                assert params == (["haiku"], [100000.0], "job_1")
                return [{"model": "sonnet", "long": False, "input_tokens": 9000, "output_tokens": 800, "cache_read": 13880,
                         "cache_write": 1735, "stored": 0.03, "unrecorded": 0}]
            if "FROM calls" in sql:
                return [_row("read", "warmup", wrote=1735, writers=1), _row("read", calls=8, read=13880, readers=8)]
            if "FROM events" in sql:
                return [{"node_id": "read", "data": _plan(8, warmup=True)}]
            return [{"node_id": "read", "state": "done"}]

    out = asyncio.run(cache_use.job_cache(Db(), CFG, "job_1"))
    assert out["job_id"] == "job_1" and out["state"] == "done" and out["steps"][0]["warmup"]["status"] == "ok"
    assert out["cost"]["cache_read"]["tokens"] == 13880 and out["cost"]["recorded"] == 0.03 and out["cost"]["total"] > 0
    assert asyncio.run(cache_use.job_cache(Db(), CFG, "nope")) is None
    # the numbers come from the record of calls, with the warm-up kept apart by its kind
    calls_sql = next(s for s in asked if "FROM calls WHERE" in s)
    assert "GROUP BY node_id, kind" in calls_sql and "cache_read" in calls_sql and "cache_write" in calls_sql
    assert any("kind = 'step_planned'" in s for s in asked) and any("kind = 'warmup'" in s for s in asked)


# ---------------------------------------------------------------- the cost by kind of token

def _cost_row(model: str, *, long: bool = False, inp: int = 0, out: int = 0, read: int = 0, wrote: int = 0,
              stored: float = 0.0, unrecorded: int = 0) -> dict:
    """One row of cache_use.COST_SQL."""
    return {"model": model, "long": long, "input_tokens": inp, "output_tokens": out, "cache_read": read,
            "cache_write": wrote, "stored": stored, "unrecorded": unrecorded}


def test_the_cost_is_split_by_kind_of_token_at_the_prices_in_the_settings():
    p = CFG.models["sonnet"].pricing
    c = cache_use.cost_split(CFG, [_cost_row("sonnet", inp=1_000_000, out=200_000, read=500_000, wrote=100_000, stored=4.5)])
    assert c["input"] == {"tokens": 1_000_000, "cost": p.input}
    assert c["output"] == {"tokens": 200_000, "cost": 0.2 * p.output}
    assert c["cache_read"] == {"tokens": 500_000, "cost": 0.5 * p.cache_read}
    assert c["cache_write"] == {"tokens": 100_000, "cost": 0.1 * p.cache_write}
    assert abs(c["total"] - (p.input + 0.2 * p.output + 0.5 * p.cache_read + 0.1 * p.cache_write)) < 1e-12
    assert c["recorded"] == 4.5 and c["unpriced"] == [] and c["long_prompt"] is False


def test_the_split_adds_up_to_what_the_calls_were_charged_long_prompts_included():
    """The split of a job is the sum of gateway.call_cost over its calls, when no price has changed."""
    from doc_engine import gateway
    over = CFG.models["haiku"].pricing["long_prompt"]["over"]
    calls = [("haiku", 3000, 400, 0, 0), ("haiku", over + 5000, 900, 0, 0), ("haiku", 1000, 100, over, 0),
             ("sonnet", 4000, 600, 1735, 0), ("sonnet", 4000, 600, 0, 1735)]
    rows: dict[tuple[str, bool], dict] = {}
    charged = 0.0
    for model, i, o, r, w in calls:
        res = gateway.CallResult()
        res.input_tokens, res.output_tokens, res.cache_read, res.cache_write = i, o, r, w
        cost = gateway.call_cost(CFG, model, res)
        charged += cost
        long = model == "haiku" and i + r + w > over
        row = rows.setdefault((model, long), _cost_row(model, long=long))
        for k, v in (("input_tokens", i), ("output_tokens", o), ("cache_read", r), ("cache_write", w), ("stored", cost)):
            row[k] += v
    c = cache_use.cost_split(CFG, list(rows.values()))
    assert abs(c["total"] - charged) < 1e-9 and abs(c["recorded"] - charged) < 1e-9 and c["long_prompt"] is True
    lp = CFG.models["haiku"].pricing["long_prompt"]
    assert lp["output"] > CFG.models["haiku"].pricing.output          # the long prompt is the dearer one
    assert c["output"]["tokens"] == 2600
    assert cache_use.long_prompt_sizes(CFG) == (["haiku"], [float(over)])


def test_a_model_the_settings_no_longer_name_and_a_job_from_before_costs_were_stored():
    c = cache_use.cost_split(CFG, [_cost_row("gone", inp=5000, out=100, stored=0.02), _cost_row("sonnet", inp=1000, stored=0.002)])
    assert c["unpriced"] == ["gone"] and c["input"]["tokens"] == 6000
    assert c["input"]["cost"] == 1000 * CFG.models["sonnet"].pricing.input / 1e6 and abs(c["recorded"] - 0.022) < 1e-12
    old = cache_use.cost_split(CFG, [_cost_row("sonnet", inp=1000, unrecorded=2)])
    assert old["recorded"] is None and old["total"] > 0
    assert cache_use.cost_split(CFG, []) == {
        "input": {"tokens": 0, "cost": 0.0}, "output": {"tokens": 0, "cost": 0.0}, "cache_read": {"tokens": 0, "cost": 0.0},
        "cache_write": {"tokens": 0, "cost": 0.0}, "total": 0, "recorded": 0.0, "unpriced": [], "long_prompt": False}
