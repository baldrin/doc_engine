"""How well a job used prompt caching, step by step. For the cache table of the Results screen.

Every number here is counted from the record of calls (the `calls` table): how many calls a step sent, their
input tokens, the tokens they read from the cache and the tokens they wrote to it. The warm-up call of a step
(kind 'warmup') is kept apart from its ordinary calls, so a reader can see whether a warm-up was sent, whether
it wrote the cache, and whether it failed.

Why a step had no warm-up is not in the record of calls. It is read from what the planner noted when it planned
the step (the `step_planned` event). A job planned before that note was kept is judged by today's settings.

Nothing is stored and nothing about the job changes. See docs/how-it-works/prompt-caching.md.
"""
from __future__ import annotations

from typing import Any

from . import flows, prompts
from .config import Section
from .db import Db

# One row per step and kind of call. A call "answered" when it came back with token counts: a rejection (429) and
# a gateway error carry none, and say nothing about the cache.
CALLS_SQL = """
    SELECT node_id, kind, min(model) AS model, count(*) AS calls,
           count(*) FILTER (WHERE coalesce(input_tokens, 0) + coalesce(cache_read, 0) + coalesce(cache_write, 0) > 0) AS answered,
           count(*) FILTER (WHERE outcome = 'ok') AS ok,
           coalesce(sum(input_tokens), 0) AS input_tokens,
           coalesce(sum(cache_read), 0) AS cache_read, coalesce(sum(cache_write), 0) AS cache_write,
           count(*) FILTER (WHERE cache_read > 0) AS calls_read, count(*) FILTER (WHERE cache_write > 0) AS calls_wrote
    FROM calls WHERE job_id = %s AND node_id IS NOT NULL GROUP BY node_id, kind"""

# The tokens of a job by kind, for the cost table. One row per model, and apart for the calls whose prompt was
# over the model's long-prompt size (config.prices): those are charged at other prices. Every call of the job is
# counted, warm-ups included, as in the job's cost.
COST_SQL = """
    SELECT c.model,
           coalesce(c.input_tokens, 0) + coalesce(c.cache_read, 0) + coalesce(c.cache_write, 0) > coalesce(t.over, 'infinity'::float8) AS long,
           coalesce(sum(c.input_tokens), 0) AS input_tokens, coalesce(sum(c.output_tokens), 0) AS output_tokens,
           coalesce(sum(c.cache_read), 0) AS cache_read, coalesce(sum(c.cache_write), 0) AS cache_write,
           coalesce(sum(c.cost), 0) AS stored,
           count(*) FILTER (WHERE c.cost IS NULL AND coalesce(c.input_tokens, 0) + coalesce(c.output_tokens, 0)
                                  + coalesce(c.cache_read, 0) + coalesce(c.cache_write, 0) > 0) AS unrecorded
    FROM calls c LEFT JOIN unnest(%s::text[], %s::float8[]) AS t(model, over) ON t.model = c.model
    WHERE c.job_id = %s GROUP BY 1, 2"""

_KINDS = (("input", "input_tokens"), ("output", "output_tokens"), ("cache_read", "cache_read"), ("cache_write", "cache_write"))


def long_prompt_sizes(cfg: Section) -> tuple[list[str], list[float]]:
    """The models that have long-prompt prices, and the prompt size past which each applies them."""
    models = [m for m in cfg.models if cfg.models[m].pricing.get("long_prompt")]
    return models, [float(cfg.models[m].pricing["long_prompt"]["over"]) for m in models]


def cost_split(cfg: Section, rows: list[dict]) -> dict:
    """A job's tokens and cost by kind of token, from the rows of COST_SQL.

    The cost of each kind is worked out at the prices in the settings now. `recorded` is what was stored with the
    calls when they came back, or None when a call with tokens has no stored cost (a job from before costs were
    stored). The two differ when a price was changed since the run, and for calls of a model the settings no
    longer name (their tokens are counted and they are priced at nothing; `unpriced` names the models)."""
    kinds = {k: {"tokens": 0, "cost": 0.0} for k, _ in _KINDS}
    recorded, unpriced, long_calls = 0.0, set(), False
    whole = True
    for r in rows:
        recorded += float(r["stored"] or 0)
        whole = whole and not r.get("unrecorded")
        known = r["model"] in cfg.models
        p = None
        if known:
            pricing = cfg.models[r["model"]].pricing
            p = pricing["long_prompt"] if r["long"] and pricing.get("long_prompt") else pricing
            long_calls = long_calls or bool(r["long"] and pricing.get("long_prompt"))
        for k, col in _KINDS:
            n = int(r[col] or 0)
            kinds[k]["tokens"] += n
            if known:
                kinds[k]["cost"] += n * float(p[k]) / 1e6
            elif n:
                unpriced.add(r["model"] or "")
    return {**kinds, "total": sum(v["cost"] for v in kinds.values()), "recorded": recorded if whole else None,
            "unpriced": sorted(unpriced), "long_prompt": long_calls}


_ZERO = {"calls": 0, "answered": 0, "ok": 0, "input_tokens": 0, "cache_read": 0, "cache_write": 0, "calls_read": 0,
         "calls_wrote": 0}

# What the Warm-up column says, by status.
_NOT_SENT = {
    "shared": "Not sent. The step waited for another job's warm-up.",
    "already_warm": "Not sent. The cache was warm already.",
    "too_short": "Not sent. The prompt is too short to cache.",
    "few_calls": "Not sent. The step has too few calls.",
    "off": "Not sent. Warm-ups are switched off.",
    "none": "Not sent.",
}


def _plural(n: int, word: str = "call") -> str:
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def _cacheable_now(cfg: Section, graph: dict, node: dict | None, model: str | None) -> bool | None:
    """Whether the step's static prompt would be marked for caching at today's settings. None when not known."""
    try:
        if node is None or not model or model not in cfg.models:
            return None
        return prompts.is_cacheable(cfg, model, prompts.system_text(flows.step_data(node), flows.multi_source(graph)))
    except Exception:
        return None


def summarize(cfg: Section, graph: dict, calls: list[dict], planned: dict[str, dict] | None = None,
              warmup_states: dict[str, str] | None = None) -> dict:
    """The cache table of one job.

    calls: the rows of CALLS_SQL. planned: node id -> what the planner noted for the step ({"tasks", "warmup",
    "shared_warmup", "cacheable", "found_warm"}; the last two are absent for older jobs). warmup_states: node id
    -> the state of the step's warm-up task ('done', 'failed', 'ready', ...)."""
    planned, warmup_states = planned or {}, warmup_states or {}
    nodes = flows.nodes_by_id(graph)
    by: dict[str, dict[str, dict]] = {}
    for r in calls:
        by.setdefault(r["node_id"], {})["warmup" if r["kind"] == "warmup" else "call"] = r
    w = cfg.worker
    min_tasks = int(w.get("warmup_min_tasks", 3))
    for nid in warmup_states:
        by.setdefault(nid, {})
    order = [n for n in flows.topo_order(graph) if n in by] + sorted(n for n in by if n not in nodes)

    steps: list[dict] = []
    for nid in order:
        c = {**_ZERO, **{k: int(v) for k, v in (by[nid].get("call") or {}).items() if k in _ZERO}}
        wu_row = by[nid].get("warmup")
        wu = {**_ZERO, **{k: int(v) for k, v in (wu_row or {}).items() if k in _ZERO}}
        model = (by[nid].get("call") or wu_row or {}).get("model")
        label = cfg.models[model].get("label", model) if model in cfg.models else (model or "")
        pe = planned.get(nid) or {}
        cacheable = pe["cacheable"] if "cacheable" in pe else _cacheable_now(cfg, graph, nodes.get(nid), model)
        tasks = pe.get("tasks")
        hints: list[str] = []

        # ------------------------------------------------ the warm-up: sent or not, and how it went
        if wu_row is not None:
            state = warmup_states.get(nid)
            # A job that failed or was cancelled leaves its queued warm-up 'cancelled' (planner.fail_job). That is
            # not a warm-up that failed: the step's calls were stopped with it and never sent.
            status = ("ok" if wu["ok"] else "cancelled" if state == "cancelled"
                      else "failed" if state == "failed" or state is None else "pending")
            if status == "ok":
                text = (f"Sent. Wrote {wu['cache_write']:,} tokens to the cache." if wu["cache_write"]
                        else "Sent. Wrote nothing: it read an entry that was there already." if wu["cache_read"]
                        else "Sent. Wrote nothing to the cache.")
                if not wu["cache_write"] and not wu["cache_read"]:
                    hints.append("The warm-up was sent and wrote nothing to the cache. The prompt is most likely "
                                 "under the model's own minimum size.")
            elif status == "failed":
                text = "Sent. It failed."
                hints.append("The warm-up failed. The step's calls were sent without it.")
            elif status == "cancelled":
                text = "Sent. The job ended before it finished."
            else:
                text = "Sent. Not finished."
            if wu["calls"] > 1:
                text += f" Sent {wu['calls']} times."
        elif nid in warmup_states:
            # A warm-up was planned and no call of it is on record: it has not been sent yet, or it was lost.
            state = warmup_states[nid]
            status = "failed" if state == "failed" else "cancelled" if state == "cancelled" else "pending"
            text = ("Planned. It failed before a call was recorded." if status == "failed"
                    else "Not sent. The job ended first." if status == "cancelled" else "Planned. Not sent yet.")
            if status == "failed":
                hints.append("The warm-up failed. The step's calls were sent without it.")
        else:
            if pe.get("shared_warmup"):
                status = "shared"
            elif pe.get("found_warm"):
                status = "already_warm"
            elif cacheable is False:
                status = "too_short"
                hints.append(f"The prompt of this step is too short to be cached on {label}. It gets no warm-up, "
                             f"and every call pays the full input price for it.")
            elif tasks is not None and int(tasks) < min_tasks:
                status = "few_calls"
                # What the calls did is said only when the record of calls shows it.
                did = (" Its first call writes the cache instead." if c["calls_wrote"]
                       else f" {'Its call' if c['calls'] == 1 else 'Its calls'} read an entry that was in the cache already."
                       if c["calls_read"] else "")
                hints.append(f"This step has {_plural(int(tasks))}. A warm-up is sent only for a step with at least "
                             f"{min_tasks} calls.{did}")
            elif not w.get("cache_warmup", True):
                status = "off"
            elif "found_warm" not in pe and tasks is not None and cacheable:
                # A job planned before the planner noted it. The prompt can be cached, the step has enough calls,
                # warm-ups are on, and the step neither sent a warm-up nor waited for another job's: the one way
                # left through planner.plan_target is that the cache was found warm. Judged by today's settings.
                status = "already_warm"
            else:
                status = "none"
            text = _NOT_SENT[status]

        # ------------------------------------------------ the ordinary calls
        # Calls that wrote the cache although it should have been warm: they were sent before the entry could be
        # read. Seen on the real gateway in the first calls after a warm-up (worker.first_wave_size).
        if status == "ok" and c["calls_wrote"]:
            hints.append(f"{_plural(c['calls_wrote'])} wrote the cache after the warm-up. "
                         f"{'It was' if c['calls_wrote'] == 1 else 'They were'} sent before the entry could be read.")
        elif status in ("shared", "already_warm") and c["calls_wrote"]:
            hints.append(f"{_plural(c['calls_wrote'])} wrote the cache although it was taken to be warm. "
                         f"{'It was' if c['calls_wrote'] == 1 else 'They were'} sent before the entry could be read, "
                         f"or after it had expired.")
        if (cacheable and status != "too_short" and c["answered"] and not c["cache_read"] and not c["cache_write"]
                and not wu["cache_read"] and not wu["cache_write"] and wu_row is None):
            hints.append("The prompt of this step was marked for caching, and no call read or wrote the cache. "
                         "The prompt is most likely under the model's own minimum size.")

        steps.append({
            "node_id": nid, "step": flows.node_title(nodes[nid]) if nid in nodes else nid, "model": model,
            # Ordinary calls only. The warm-up is counted in "warmup" and nowhere else.
            "calls": c["calls"], "answered": c["answered"], "input_tokens": c["input_tokens"],
            "cache_read": c["cache_read"], "cache_write": c["cache_write"],
            "calls_read": c["calls_read"], "calls_wrote": c["calls_wrote"],
            # The share of the ordinary calls that came back with token counts and read the cache. None when
            # no call came back.
            "read_share": (c["calls_read"] / c["answered"]) if c["answered"] else None,
            "warmup": {"sent": wu_row is not None, "status": status, "text": text, "calls": wu["calls"],
                       "input_tokens": wu["input_tokens"], "cache_read": wu["cache_read"],
                       "cache_write": wu["cache_write"]},
            "hints": hints,
        })

    def total(key: str) -> int:
        return sum(s[key] for s in steps)

    read = total("cache_read") + sum(s["warmup"]["cache_read"] for s in steps)
    wrote = total("cache_write") + sum(s["warmup"]["cache_write"] for s in steps)
    hints = []
    if read and not wrote:
        hints.append("This job read the cache and wrote nothing to it. It reused an entry that another job had "
                     "already warmed. That is correct, and it is the cheapest outcome.")
    return {
        "steps": steps,
        "totals": {"calls": total("calls"), "answered": total("answered"), "input_tokens": total("input_tokens"),
                   "cache_read": total("cache_read"), "cache_write": total("cache_write"),
                   "calls_read": total("calls_read"), "calls_wrote": total("calls_wrote"),
                   "read_share": (total("calls_read") / total("answered")) if total("answered") else None,
                   "warmups": sum(1 for s in steps if s["warmup"]["sent"]),
                   "warmup_cache_read": sum(s["warmup"]["cache_read"] for s in steps),
                   "warmup_cache_write": sum(s["warmup"]["cache_write"] for s in steps),
                   # With the warm-ups: what the whole job read from the cache and wrote to it.
                   "job_cache_read": read, "job_cache_write": wrote},
        "hints": hints,
    }


async def job_cache(db: Db, cfg: Section, job_id: str) -> dict | None:
    """The cache table of a job, or None when there is no such job."""
    job = flows.stored(await db.fetchone("SELECT job_id, state, graph FROM jobs WHERE job_id = %s", (job_id,)))
    if job is None:
        return None
    calls = await db.fetch(CALLS_SQL, (job_id,))
    events = await db.fetch("SELECT node_id, data FROM events WHERE job_id = %s AND kind = 'step_planned' "
                            "ORDER BY event_id", (job_id,))
    planned: dict[str, dict[str, Any]] = {e["node_id"]: dict(e["data"] or {}) for e in events if e["node_id"]}
    tasks = await db.fetch("SELECT node_id, state FROM tasks WHERE job_id = %s AND kind = 'warmup'", (job_id,))
    out = summarize(cfg, job["graph"], calls, planned, {t["node_id"]: t["state"] for t in tasks})
    models, overs = long_prompt_sizes(cfg)
    cost = cost_split(cfg, await db.fetch(COST_SQL, (models, overs, job_id)))
    return {"job_id": job_id, "state": job["state"], **out, "cost": cost}
