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
                fold    designed, not built
  flow        a versioned graph of steps
  job         one execution of one flow against one document per source
  task        one model call within a job; what the scheduler schedules

A flow may have several sources. Each is a named input (its title) that takes one document.
A step has exactly one *material* connection, which it works through by its instruction, and any
number of *reference* connections. A reference hands the step something whole on every call: the
finished outputs of another step, or a complete source document. A step waits for its references.

Graph shape (the same JSON the canvas edits):
  {"nodes": [{"id", "type": "source"|"step"|"output", "position": {"x","y"}, "data": {...}}],
   "edges": [{"id", "source", "target", "data": {"role": "material"|"reference",
                                                  "instruction", "window", "overlap", "consume", "rule"}}],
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
from typing import Any

from .config import THINKING_LEVELS, Section

INSTRUCTIONS = ("map", "reduce", "filter")
BUILT = ("map", "reduce", "filter")
FIELD_TYPES = ("string", "number", "boolean", "enum", "list", "table")
VALUE_TYPES = ("text", "number", "choice", "yesno", "json")
VALUE_TYPE_LABEL = {"text": "text", "number": "a number", "choice": "one of the listed choices",
                    "yesno": "yes or no", "json": "JSON"}
RULE_OPS = ("equals", "not_equals", "in", "contains", "is_true", "is_false", "greater_than", "less_than")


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
    """Edge settings with defaults filled in."""
    d = dict(edge.get("data") or {})
    d["role"] = "reference" if d.get("role") == "reference" else "material"
    d.setdefault("instruction", "map")
    d.setdefault("window", 1)
    d.setdefault("overlap", 0)
    if not d.get("consume"):
        d["consume"] = "pages" if (source_type == "source" or d["instruction"] == "filter") else "outputs"
    if source_type == "source":
        d["consume"] = "pages"
    return d


def is_reference(edge: dict) -> bool:
    return (edge.get("data") or {}).get("role") == "reference"


def run_condition(node: dict | None) -> dict | None:
    """The condition a step runs under, or None when it always runs:
    {"step": the id of the step that decides, "field", "op", "value", "over": "any" | "all"}.

    The deciding step's result is looked at when it has finished. If it made several calls (a Map), the condition
    holds when any of their results matches ("any") or when every one does ("all")."""
    c = ((node or {}).get("data") or {}).get("run_if")
    if not isinstance(c, dict) or not c.get("step"):
        return None
    return {"step": str(c["step"]), "field": str(c.get("field") or "").strip(), "op": c.get("op") or "equals",
            "value": c.get("value"), "over": "all" if c.get("over") == "all" else "any"}


def condition_holds(cond: dict, results: list[Any]) -> bool:
    """Whether a step with this condition runs, given the structured results of the step that decides.
    No result at all (the deciding step had nothing to work on) means the condition does not hold."""
    hits = [rule_matches(cond, r) for r in results]
    return bool(hits) and (all(hits) if cond.get("over") == "all" else any(hits))


def describe_condition(cond: dict, deciding_title: str) -> str:
    """The condition in words: "Decide: route equals URGENT"."""
    many = "every result of " if cond.get("over") == "all" else ""
    return f"{many}{deciding_title}: {describe_rule(cond)}"


def conditioned_on(graph: dict, node_id: str) -> list[dict]:
    """The steps whose condition is decided by this node."""
    return [n for n in graph.get("nodes", []) if n.get("type") == "step" and (run_condition(n) or {}).get("step") == node_id]


def needs(graph: dict, node_id: str) -> list[str]:
    """Every node this one waits for: what it works through, what it references, and the step that decides its
    condition."""
    nodes = nodes_by_id(graph)
    out = [e["source"] for e in incoming(graph, node_id) if e["source"] in nodes]
    cond = run_condition(nodes.get(node_id))
    if cond and cond["step"] in nodes and cond["step"] not in out:
        out.append(cond["step"])
    return out


def material_edges(graph: dict, node_id: str) -> list[dict]:
    nodes = nodes_by_id(graph)
    return [e for e in incoming(graph, node_id) if e["source"] in nodes and not is_reference(e)]


def material_edge(graph: dict, node_id: str) -> dict | None:
    """The one connection a step works through (None when it has none, or more than one)."""
    m = material_edges(graph, node_id)
    return m[0] if len(m) == 1 else None


def reference_edges(graph: dict, node_id: str) -> list[dict]:
    nodes = nodes_by_id(graph)
    return [e for e in incoming(graph, node_id) if e["source"] in nodes and is_reference(e)]


def sources(graph: dict) -> list[dict]:
    """Source nodes, top to bottom as drawn."""
    out = [n for n in graph.get("nodes", []) if n["type"] == "source"]
    return sorted(out, key=lambda n: ((n.get("position") or {}).get("y", 0), (n.get("position") or {}).get("x", 0)))


def multi_source(graph: dict) -> bool:
    return len(sources(graph)) > 1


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
    d.setdefault("stamp_pages", False)      # a strip on each PDF page that states its page number
    exp = d.get("expected_output")
    d["expected_output"] = float(exp) if exp else round(0.6 * d["max_tokens"])
    return d


def has_prompt(d: dict) -> bool:
    return bool((d.get("system") or "").strip() or (d.get("instructions") or "").strip())


def thinking_label(level: str) -> str:
    return level if level in THINKING_LEVELS else "off"


def profile_key(flow_id: str | None, node_id: str, model: str, thinking: str) -> str:
    return f"{flow_id or 'adhoc'}:{node_id}:{model}:{thinking_label(thinking)}"


def meaning(graph: dict | None) -> dict:
    """A graph without its layout: what runs, not where the blocks sit. Two graphs with the same meaning
    behave the same, so moving a block does not make a draft differ from a saved version."""
    g = graph or {}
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
            opts = str(target or "").split(",")
        return v is not None and any(same(v, o) for o in opts)
    if op == "contains":
        if isinstance(v, list):
            return norm(target) in {norm(x) for x in v}
        return v is not None and norm(target) in norm(v)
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
    v = (rule or {}).get("value")
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]


def value_uses(graph: dict) -> list[tuple[str, str, str | None, str | None]]:
    """Every {{Name}} in the flow: (key, name as written, node id, edge id)."""
    out = []
    for n in graph.get("nodes", []):
        if n["type"] != "step":
            continue
        d = n.get("data") or {}
        for text in (d.get("system"), d.get("instructions")):
            out += [(value_key(p), p, n["id"], None) for p in placeholders(text)]
        for text in _rule_texts(run_condition(n)):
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

    g = copy.deepcopy(graph)
    for n in g.get("nodes", []):
        if n["type"] == "step":
            d = n.setdefault("data", {})
            for f in ("system", "instructions"):
                if f in d:
                    d[f] = fill(d[f])
    for e in g.get("edges", []):
        rule = (e.get("data") or {}).get("rule")
        if rule and "value" in rule:
            rule["value"] = [fill(x) for x in rule["value"]] if isinstance(rule["value"], list) else fill(rule["value"])
    for n in g.get("nodes", []):
        cond = (n.get("data") or {}).get("run_if")
        if isinstance(cond, dict) and "value" in cond:
            cond["value"] = [fill(x) for x in cond["value"]] if isinstance(cond["value"], list) else fill(cond["value"])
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


def validate(graph: dict, models: list[str], max_value_chars: int = 20000) -> list[dict]:
    """Everything that would stop this flow from running, in plain words."""
    out: list[dict] = []
    too_big = size_problem(graph)
    if too_big:
        return [problem(too_big)]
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
        r = ed.get("rule")
        if ed.get("instruction") == "filter" and isinstance(r, dict) and r.get("op") not in (None, "") and r.get("op") not in RULE_OPS:
            out.append(problem(f"A filter's comparison is {r.get('op')!r}, which is not one the engine knows.", edge_id=e.get("id")))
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
        e = mats[0]
        src = nodes[e["source"]]
        if src["type"] == "output":
            out.append(problem(f"{title} is fed by an output block. Connect it to the step before that output.",
                               n["id"], e["id"]))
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
            if int(ed["window"]) < 1:
                out.append(problem(f"The window into {title} must be at least 1.", n["id"], e["id"]))
            if int(ed["overlap"]) >= int(ed["window"]):
                out.append(problem(f"The overlap into {title} must be smaller than the window.", n["id"], e["id"]))
        if ins == "filter":
            if src["type"] != "step":
                out.append(problem(f"The filter into {title} needs an earlier step to read a field from.", n["id"], e["id"]))
            else:
                sd = step_data(src)
                rule = ed.get("rule") or {}
                fields = [(f.get("name") or "").strip() for f in sd["output"]["fields"]]
                if sd["output"]["type"] != "schema":
                    out.append(problem(f"The filter into {title} needs {sd['title']} to have a schema output.", n["id"], e["id"]))
                elif not rule.get("field"):
                    out.append(problem(f"The filter into {title} needs a rule.", n["id"], e["id"]))
                elif rule["field"] not in fields:
                    out.append(problem(f"The filter into {title} uses a field {sd['title']} does not output ({rule['field']}).", n["id"], e["id"]))
                elif rule.get("op") not in ("is_true", "is_false") and rule.get("value") in (None, "", []):
                    out.append(problem(f"The filter into {title} needs a value to compare with.", n["id"], e["id"]))
        if ed["consume"] in ("outputs", "both") and src["type"] == "source":
            out.append(problem(f"{title} reads earlier outputs, but it is connected to the source.", n["id"], e["id"]))

    out += _validate_values(graph, nodes, max_value_chars)

    # conditions: a step that runs only if another step's result matches a rule
    for n in steps:
        cond = run_condition(n)
        if cond is None:
            continue
        title = node_title(n)
        decider = nodes.get(cond["step"])
        if decider is None or decider.get("type") != "step":
            out.append(problem(f"{title} runs only if a step that is no longer in the flow says so. Choose the step again, "
                               f"or remove the condition.", n["id"]))
            continue
        if decider["id"] == n["id"]:
            out.append(problem(f"{title} cannot decide for itself whether it runs. Choose another step.", n["id"]))
            continue
        dd = step_data(decider)
        fields = {str(f.get("name") or "").strip(): f for f in dd["output"].get("fields") or []} if dd["output"].get("type") == "schema" else {}
        if not fields:
            out.append(problem(f"{title} runs only if {node_title(decider)} says so, and {node_title(decider)} has no schema "
                               f"output to look at. Give it one, or choose another step.", n["id"]))
        elif cond["field"] not in fields:
            out.append(problem(f"{title}: {node_title(decider)} has no field named \"{cond['field']}\". Choose a field of its "
                               f"schema.", n["id"]))
        elif fields[cond["field"]].get("type") == "table":
            out.append(problem(f"{title}: \"{cond['field']}\" is a table. A condition looks at a single value.", n["id"]))
        if cond["op"] not in RULE_OPS:
            out.append(problem(f"{title}: its condition has a comparison the engine does not know.", n["id"]))
        elif cond["op"] not in ("is_true", "is_false") and cond["value"] in (None, "", []):
            out.append(problem(f"{title}: its condition needs a value to compare with.", n["id"]))

    # cycles
    if _has_cycle(graph, nodes):
        out.append(problem("The flow loops back on itself. Remove the connection that closes the loop."))
    return out


def _has_cycle(graph: dict, nodes: dict[str, dict]) -> bool:
    state: dict[str, int] = {}

    def visit(nid: str) -> bool:
        if state.get(nid) == 1:
            return True
        if state.get(nid) == 2:
            return False
        state[nid] = 1
        after = [e["target"] for e in outgoing(graph, nid)] + [n["id"] for n in conditioned_on(graph, nid)]
        for t in after:
            if t in nodes and visit(t):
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
        for before in needs(graph, nid):
            visit(before)
        order.append(nid)

    for n in nodes:
        visit(n)
    return order


def prune_to(graph: dict, node_id: str) -> dict:
    """The part of the flow needed to run one step: the step, everything before it, and an output for it."""
    nodes = nodes_by_id(graph)
    if node_id not in nodes:
        raise ValueError("that step is not in the flow")
    keep: set[str] = set()
    todo = [node_id]
    feeders: dict[str, list[str]] = {}          # built once: looking the edges over for every block is quadratic
    for e in graph.get("edges", []):
        feeders.setdefault(e["target"], []).append(e["source"])
    for n in graph.get("nodes", []):
        cond = run_condition(n)
        if cond:                                    # the step that decides whether this one runs is needed too
            feeders.setdefault(n["id"], []).append(cond["step"])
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
    used = {u[0] for u in value_uses(pruned)}        # only the inputs this part of the flow reads
    pruned["inputs"] = [i for i in graph.get("inputs") or [] if value_key(i.get("name")) in used]
    return pruned


# ---------------------------------------------------------------- estimate

def estimate(graph: dict, pages: int | dict[str, int], cfg: Section, flow_id: str | None = None,
             profiles: dict[str, dict] | None = None, keep_ratios: dict[str, float] | None = None,
             page_tokens: dict[str, float] | None = None) -> dict:
    """Calls, tokens and cost for one run. `pages` is the page count of the document, or a
    {source node id: pages} map when the flow has several sources.

    Learned profiles are used where a step has them; otherwise the step's own settings.
    A filter's keep ratio comes from the last run of this flow when there is one, else 25%.
    `page_tokens` gives the input tokens per page for sources that are not PDFs ({source node id: tokens}).
    """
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
    total = {"calls": 0, "warmups": 0, "output_tokens": 0.0, "input_tokens": 0.0, "cached_tokens": 0.0, "cost": 0.0}
    assumed = False
    from . import prompts                    # here, not at the top: prompts imports this module
    multi = len(sources(graph)) > 1
    warmups = bool(cfg.worker.get("cache_warmup", True))
    warmup_min = int(cfg.worker.get("warmup_min_tasks", 3))
    for nid in topo_order(graph):
        n = nodes[nid]
        if n["type"] == "source":
            items[nid] = src_pages[nid] = int(by_source.get(nid, default_pages))
            src_of[nid] = nid
            per_node[nid] = {"items_out": items[nid]}
            continue
        e = material_edge(graph, nid)
        if e is None or e["source"] not in items:
            continue
        src = nodes[e["source"]]
        n_in = items[e["source"]]
        doc_pages = src_pages[nid] = src_pages.get(e["source"], default_pages)
        src_of[nid] = src_of.get(e["source"], "")
        if n["type"] == "output":
            items[nid] = n_in
            per_node[nid] = {"items_in": n_in, "items_out": n_in}
            continue
        d = step_data(n)
        ed = edge_data(e, src["type"])
        ins = ed["instruction"]
        kept = n_in
        if ins == "reduce":
            calls = 1 if n_in > 0 else 0
        elif ins == "filter":
            ratio = keep_ratios.get(nid)
            if ratio is None:
                ratio = 0.25
                assumed = True
            kept = max(1, round(n_in * ratio)) if n_in else 0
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
        if ed["consume"] in ("pages", "both"):
            # A filter passes on whole items: each call covers the pages of one upstream item.
            pages_per = (doc_pages / max(1, calls) if ins == "reduce" else doc_pages / max(1, n_in) if ins == "filter"
                         else min(int(ed["window"]), max(1, n_in)))
            dyn = pages_per * per_page
        else:
            dyn = 0.0
        if ed["consume"] in ("outputs", "both") and src["type"] == "step":
            up = per_node.get(src["id"], {}).get("out_per", 800)
            per_call_items = n_in if ins == "reduce" else (1 if ins == "filter" else min(int(ed["window"]), max(1, n_in)))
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
        price = m.pricing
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
                         "window": ed["window"], "overlap": ed["overlap"],
                         "reference_tokens": ref_tokens, "input_per_call": static_tokens + dyn, "warmup": warmup}
        total["calls"] += calls                 # warm-ups are counted apart: they do no work of the flow
        total["warmups"] += warmup
        total["output_tokens"] += out_tokens
        total["input_tokens"] += calls * (static_tokens + dyn)
        total["cached_tokens"] += cached
        total["cost"] += cost
    total["per_node"] = per_node
    total["pages"] = sum(v for k, v in items.items() if nodes[k]["type"] == "source")
    total["assumed_filter_ratio"] = assumed
    return total


def text_tokens(text: str | None) -> float:
    """Rough token count for planning. The ledger corrects itself from real usage."""
    return len(text or "") / 3.6
