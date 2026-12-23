import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  Background, BackgroundVariant, BaseEdge, Connection, Edge, EdgeLabelRenderer, EdgeProps, getBezierPath, Handle,
  MarkerType, MiniMap, Node, NodeProps, Position, ReactFlow, ReactFlowProvider, useEdgesState, useNodesState,
  useReactFlow, useUpdateNodeInternals, useViewport,
} from "@xyflow/react";
import {
  aboutCost, api, ApiError, AppConfig, costWords, defaultStep, Doc, EdgeData, ELSE, ELSE_NAME, Estimate, Field, Flow, fmtCost, fmtInt, fmtK,
  Graph, INSTRUCTION_COLOR, Instruction, isRef, modelLabel, modeWords, navigate, Problem, Rule, ruleText, ruleValues,
  StepData, SwitchData, SwitchPath, switchExits, switchRuleValues, uid, useConfig, docSize, UPLOAD_ACCEPT, inputsFor, placeholder,
  placeholdersIn, renamePlaceholder, ValueInput, valueKey,
} from "./lib";
import ApiPanel from "./ApiPanel";
import { Icon, Link, Modal, toast, TopBar } from "./ui";
import { InputsEditor, loadValues, missingValues, saveValues, Values, ValuesForm, valuesToSend } from "./Values";
import { PageMode, pagesBlocked, PagesForm, pagesOf, pagesProblem, pagesToSend } from "./Pages";

// ---------------------------------------------------------------- context shared with nodes and edges

interface Ctx {
  cfg: AppConfig | null;
  problems: Problem[];
  cacheable: Record<string, boolean>;   // step id -> its static prompt is long enough to be cached
  estimate: Estimate | null;
  /** The document chosen for a source block (for the estimate and test runs). */
  docFor: (sourceId: string) => Doc | null;
  /** True when the flow has several sources: each is then shown by its input name. */
  multi: boolean;
  selectedEdge: string | null;
  nodeTitle: (id: string) => string;
  /** The name of the path a line leaves a switch by. */
  exitName: (switchId: string, exit: string) => string;
}
const DUP_KEY = /Mac|iPhone|iPad/.test(navigator.platform || "") ? "⌘ D" : "Ctrl D";
const BuilderCtx = createContext<Ctx>({ cfg: null, problems: [], estimate: null, docFor: () => null, multi: false, selectedEdge: null, cacheable: {}, nodeTitle: () => "", exitName: () => "" });

type FNode = Node<any>;
type FEdge = Edge<EdgeData>;

function toRF(graph: Graph): { nodes: FNode[]; edges: FEdge[] } {
  return {
    // A graph written by hand or by a script may leave a block's place out. Such a block is put at the corner.
    nodes: graph.nodes.map((n) => ({ id: n.id, type: n.type, position: n.position && Number.isFinite(n.position.x) && Number.isFinite(n.position.y) ? n.position : { x: 0, y: 0 }, data: n.data || {} })),
    // A line that leaves a switch starts at the dot of its path.
    edges: graph.edges.map((e) => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.data?.exit || null, type: "flow", data: e.data || {} })),
  };
}
function toGraph(nodes: FNode[], edges: FEdge[], inputs: ValueInput[] = []): Graph {
  return {
    inputs,
    nodes: nodes.map((n) => ({ id: n.id, type: n.type as any, position: { x: Math.round(n.position.x), y: Math.round(n.position.y) }, data: n.data })),
    edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target, data: (e.data || {}) as EdgeData })),
  };
}

// ---------------------------------------------------------------- nodes

function FlowNode({ id, type, data, selected }: NodeProps<FNode>) {
  const { cfg, problems, docFor, multi } = useContext(BuilderCtx);
  const doc = type === "source" ? docFor(id) : null;
  const mine = problems.filter((p) => p.node_id === id && p.level === "error");
  const isStep = type === "step";
  const d = data as StepData & { format?: string };
  const cls = ["fnode", `t-${type}`, selected ? "selected" : "", mine.length && !selected ? "problem" : ""].join(" ");
  const short = mine[0]?.message.replace(d.title || "", "").trim().replace(/^[:,]?\s*/, "");
  return (
    <div className={cls}>
      {type !== "source" ? <Handle type="target" position={Position.Left} className="port" /> : null}
      <div className="kind">
        <span>
          <Icon name={type === "source" ? "doc" : type === "output" ? "flag" : "step"} />
          {type === "source" ? "SOURCE" : type === "output" ? "OUTPUT" : selected ? "STEP · SELECTED" : "STEP"}
        </span>
        <span>
          {isStep ? (d.document_rule === true
            ? <span role="img" className="rule-on" aria-label={RULE_ON} title={RULE_ON}><Icon name="shield" size={14} /></span>
            : <span role="img" className="rule-off" aria-label={RULE_OFF} title={RULE_OFF}><Icon name="shield-off" size={14} /></span>) : null}
          {mine.length ? <span role="img" aria-label={mine[0].message}><Icon name="warn" size={16} color="var(--warn-text)" /></span> : null}
        </span>
      </div>
      <span className="name">{type === "source" && !multi ? doc?.name || d.title : d.title}</span>
      {type === "source" ? (
        <div className="chips">
          {multi && doc ? <span className="chip clip" title={doc.name}>{doc.name}</span> : null}
          <span className="chip">{doc ? `${doc.pages} page${doc.pages === 1 ? "" : "s"}` : "No file"}</span>
          {doc ? <span className="chip">{doc.kind === "image" ? "Image" : doc.kind === "text" ? "Text" : "PDF"}</span> : null}
          {/* Only the pages the source selects leave it. Nothing set: no chip, every page is sent. */}
          {pagesOf(d).mode === "fixed" ? <span className="chip clip" title={`Only pages ${pagesOf(d).pages} are sent`}>Pages {pagesOf(d).pages}</span> : null}
          {pagesOf(d).mode === "caller" ? <span className="chip clip" title="The run may choose the pages">{pagesOf(d).pages ? `Pages ${pagesOf(d).pages}, or the run's` : "Pages: the run's choice"}</span> : null}
        </div>
      ) : null}
      {isStep && mine.length ? <span className="needs">{short ? short[0].toUpperCase() + short.slice(1) : mine[0].message}</span> : null}
      {isStep && !mine.length ? (
        <div className="chips">
          <span className="chip">{modelLabel(cfg, d.model)}</span>
          {d.output?.type === "schema"
            ? <span className="chip schema">Schema: {d.output.fields?.[0]?.name || "fields"}</span>
            : <span className="chip">Text out</span>}
          {d.thinking && d.thinking !== "off" ? <span className="chip">Thinking {d.thinking}</span> : null}
        </div>
      ) : null}
      {type === "output" ? <div className="chips"><span className="chip">{d.format === "table" ? "Table" : "Text"}</span></div> : null}
      {type !== "output" ? <Handle type="source" position={Position.Right} className={"port" + (type === "source" ? " src" : "")} /> : null}
    </div>
  );
}
/** The switch: one line in on the left and, down the right, a dot for each path in the order they are tested,
 *  then one for Everything else. How it decides is written on its face. */
function SwitchNode({ id, data, selected }: NodeProps<FNode>) {
  const { problems } = useContext(BuilderCtx);
  const updateInternals = useUpdateNodeInternals();
  const mine = problems.filter((p) => p.node_id === id && p.level === "error");
  const d = data as SwitchData;
  const exits = switchExits(d);
  const paths = new Map((Array.isArray(d.paths) ? d.paths : []).map((p) => [p.id, p]));
  const item = d.mode === "item";
  const cls = ["fnode", "t-switch", selected ? "selected" : "", mine.length && !selected ? "problem" : ""].join(" ");
  // A message that starts with the switch's name is shown without it. One that names a path first is shown whole.
  const first = mine[0]?.message || "";
  const short = d.title && first.startsWith(d.title) ? first.slice(d.title.length).trim().replace(/^[:,]?\s*/, "") : first;
  // The dots move when a path is added, removed or moved, and when the block grows. The lines are then drawn
  // again from where the dots now are.
  const layout = `${exits.map((x) => x.id).join("|")}|${d.title}|${mine[0]?.message || ""}|${selected}`;
  useEffect(() => { updateInternals(id); }, [id, layout, updateInternals]);
  return (
    <div className={cls}>
      <Handle type="target" position={Position.Left} className="port" />
      <div className="kind">
        <span><Icon name="switch" />{selected ? "SWITCH · SELECTED" : "SWITCH"}</span>
        {mine.length ? <span role="img" aria-label={mine[0].message}><Icon name="warn" size={16} color="var(--warn-text)" /></span> : null}
      </div>
      <span className="name">{d.title}</span>
      {mine.length ? <span className="needs">{short ? short[0].toUpperCase() + short.slice(1) : mine[0].message}</span> : null}
      <div className="chips">
        <span className="chip" title={item ? "Each page is tested by itself and goes down one path" : "Decides once: everything goes down one path"}>{modeWords(d)[0].toUpperCase() + modeWords(d).slice(1)}</span>
      </div>
      <div className="sw-paths">
        {exits.map((x) => {
          const p = paths.get(x.id);
          const tip = x.id === ELSE ? "Everything else: what no path's rule matched" : `${x.name}: ${!item && p?.over === "all" ? "every result: " : ""}${ruleText(p?.rule)}`;
          return (
            <div key={x.id} className={"sw-path" + (x.id === ELSE ? " else" : "")} title={tip}>
              <span>{x.name || "No name"}</span>
              <Handle id={x.id} type="source" position={Position.Right} className="port exit" />
            </div>
          );
        })}
      </div>
    </div>
  );
}
const nodeTypes = { source: FlowNode, step: FlowNode, output: FlowNode, switch: SwitchNode };

function FlowEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, markerEnd, source, target }: EdgeProps<FEdge>) {
  const { estimate, selectedEdge, exitName } = useContext(BuilderCtx);
  const { setEdges, setNodes } = useReactFlow();
  const [path, lx, ly] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  const ref = data?.role === "reference";
  const ins = ref ? undefined : data?.instruction;
  const per = estimate?.per_node?.[target];
  const color = INSTRUCTION_COLOR[ref ? "reference" : ins || "none"];
  // A line that leaves a switch names the path it leaves by, then reads as any other line.
  const exit = data?.exit && !ref ? `${exitName(source, data.exit)} · ` : "";
  let title = "", sub = "";
  if (ref) {
    title = "Reference";
    sub = "whole, on every call";
  } else if (ins === "map") {
    title = `Map ${data?.window ?? 1} / ${data?.overlap ?? 0}`;
    sub = per ? `${fmtInt(per.items_in)} → ${fmtInt(per.calls)} item${per.calls === 1 ? "" : "s"}` : "over windows";
  } else if (ins === "reduce") {
    title = "Reduce";
    sub = per ? `${fmtInt(per.items_in)} → 1 item` : "many in, one out";
  } else if (ins === "filter") {
    title = "Filter";
    // The bare value says enough only for "equals". "is not letter" must not read as "letter".
    const v = data?.rule?.value && (data.rule.op ?? "equals") === "equals" ? String(data.rule.value) : ruleText(data?.rule);
    const read = data?.read === "windows" ? ` · windows of ${data?.window ?? 1}` : data?.read === "all" ? " · all at once" : "";
    sub = (per ? `${v} · ${fmtInt(per.items_in)} → ${per.ratio_assumed ?? (!per.learned && !!estimate?.assumed_filter_ratio) ? "~" : ""}${fmtInt(per.items_kept)}` : v) + read;
  }
  // The chip is not part of the line's own click area, so selecting it must also let go of a selected block:
  // otherwise Delete would remove that block too, and the panel would stay on it.
  const select = () => {
    setNodes((ns) => ns.map((n) => (n.selected ? { ...n, selected: false } : n)));
    setEdges((es) => es.map((e) => ({ ...e, selected: e.id === id })));
  };
  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd}
        style={{ stroke: color.line, strokeWidth: ref ? 1.75 : 2, strokeDasharray: ref ? "2 5" : ins === "filter" ? "6 4" : undefined }} />
      <EdgeLabelRenderer>
        {ins || ref ? (
          <button className={"edge-chip nodrag nopan" + (selectedEdge === id ? " on" : "")} onClick={select}
            style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)`, borderColor: color.line }}>
            <span className="t" style={{ color: color.text }}>{exit ? <span style={{ color: "var(--ins-switch)" }}>{exit}</span> : null}{title}</span>
            <span className="s">{sub}</span>
          </button>
        ) : per ? (
          <span className="edge-note" style={{ transform: `translate(-50%, -150%) translate(${lx}px, ${ly}px)` }}>
            {per.items_in === 1 ? "1 item" : `${fmtInt(per.items_in)} items`}
          </span>
        ) : null}
      </EdgeLabelRenderer>
    </>
  );
}
const edgeTypes = { flow: FlowEdge };

// ---------------------------------------------------------------- library

const newPath = (name: string): SwitchPath => ({ id: uid("p"), name, rule: { field: "", op: "equals", value: "" }, over: "any" });
const TEMPLATES: Record<string, () => { type: "source" | "step" | "output" | "switch"; data: any }> = {
  source: () => ({ type: "source", data: { title: "File", kind: "single" } }),
  switch: () => ({ type: "switch", data: { title: "Switch", mode: "document", paths: [newPath("Path 1")] } as SwitchData }),
  blank: () => ({ type: "step", data: defaultStep("New step") }),
  classify: () => ({
    type: "step",
    data: {
      ...defaultStep("Classify page type"), model: "haiku", max_tokens: 300, expected_output: 40,
      system: "You classify single pages of a scanned document by type. Read the whole page, then choose the one type that best describes it, using the title and layout first and the content second. If nothing fits, choose other.",
      instructions: "Classify this page.",
      output: { type: "schema", fields: [{ name: "page_type", type: "enum", description: "The type of this page", values: ["letter", "report", "form", "table", "other"] }] },
    },
  }),
  summarize: () => ({
    type: "step",
    data: {
      ...defaultStep("Summarize window"), max_tokens: 1500, expected_output: 900,
      system: "You are given a small group of consecutive pages from a longer document. Other analysts receive the neighbouring pages and a later step combines everyone's notes, so your notes must stand on their own. Report what the pages say, in short plain statements, one fact per statement. Keep numbers and dates exact. Do not add anything the pages do not say. If part of a page cannot be read, say so.",
      instructions: "Write notes on the pages you were given.",
    },
  }),
  output: () => ({ type: "output", data: { title: "Output", format: "text" } }),
};

const RULE_ON = "This step is told not to act on instructions found in documents";
const RULE_OFF = "This step is not told to ignore instructions found in documents";

function Library({ onAdd, onInstruction, activeIns, canSetIns }: {
  onAdd: (key: string) => void; onInstruction: (i: Instruction) => void; activeIns?: string; canSetIns: boolean;
}) {
  const [q, setQ] = useState("");
  const show = (label: string) => !q || label.toLowerCase().includes(q.toLowerCase());
  const item = (key: string, icon: string, label: string) => show(label) ? (
    <button key={key} className="lib-item" draggable onDragStart={(e) => { e.dataTransfer.setData("application/de-block", key); e.dataTransfer.effectAllowed = "copy"; }}
      onClick={() => onAdd(key)} title="Drag onto the canvas, or click to add">
      <Icon name={icon} size={16} color="var(--text-2)" />{label}
    </button>
  ) : null;
  const ins = (key: Instruction | "fold", icon: string, label: string, desc: string) => show(label) ? (
    <button key={key} className={"lib-ins" + (activeIns === key ? " on" : "")} disabled={key === "fold" || !canSetIns}
      onClick={() => key !== "fold" && onInstruction(key)}
      title={key === "fold" ? "Fold is designed but not available yet" : canSetIns ? `Apply ${label} to the selected connection` : "Select a step or a connection first"}>
      <span className="name" style={{ color: INSTRUCTION_COLOR[key].text }}><Icon name={icon} size={16} />{label}{key === "fold" ? <span className="chip" style={{ marginLeft: "auto" }}>Soon</span> : null}</span>
      <span className="desc">{desc}</span>
    </button>
  ) : null;
  return (
    <aside className="library" aria-label="Block library">
      <div className="field">
        <label htmlFor="lib-search">Library</label>
        <input id="lib-search" className="input" type="search" placeholder="Search blocks" value={q} onChange={(e) => setQ(e.target.value)}
          style={{ background: "var(--surface-2)" }} />
      </div>
      <div className="lib-group"><span className="caps">Sources</span>{item("source", "doc", "File: PDF, image or text")}</div>
      <div className="lib-group"><span className="caps">Steps</span>
        {item("blank", "plus", "Blank step")}{item("classify", "bookmark", "Classify page type")}{item("summarize", "bookmark", "Summarize window")}
      </div>
      <div className="lib-group"><span className="caps">Instructions</span>
        {ins("map", "map", "Map", "Run over windows of items")}
        {ins("fold", "fold", "Fold", "Each call gets the last output")}
        {ins("reduce", "reduce", "Reduce", "Many in, exactly one out")}
        {ins("filter", "filter", "Filter", "Keep items that match a rule")}
      </div>
      <div className="lib-group"><span className="caps">Branching</span>{item("switch", "switch", "Switch: one of several paths")}</div>
      <div className="lib-group"><span className="caps">Output</span>{item("output", "flag", "Output")}</div>
      <p className="hint">Drag a block onto the canvas, or press <kbd>/</kbd> to add one.</p>
    </aside>
  );
}

// ---------------------------------------------------------------- properties panel

function SchemaEditor({ fields, onChange, cfg }: { fields: Field[]; onChange: (f: Field[]) => void; cfg: AppConfig | null }) {
  const set = (i: number, patch: Partial<Field>) => onChange(fields.map((f, k) => (k === i ? { ...f, ...patch } : f)));
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {fields.map((f, i) => (
        <div className="schema-field" key={i}>
          <div className="schema-row">
            <input className="input" aria-label="Field name" placeholder="field_name" value={f.name} onChange={(e) => set(i, { name: e.target.value.replace(/\s+/g, "_") })} />
            <select className="select" aria-label="Field type" value={f.type} onChange={(e) => set(i, { type: e.target.value })}>
              {(cfg?.field_types || ["string"]).map((t) => <option key={t} value={t}>{t === "enum" ? "one of" : t}</option>)}
            </select>
            <button className="icon-btn" aria-label="Remove field" onClick={() => onChange(fields.filter((_, k) => k !== i))}><Icon name="x" /></button>
          </div>
          <input className="input" aria-label="Description" placeholder="What this field holds" value={f.description || ""} onChange={(e) => set(i, { description: e.target.value })} />
          {f.type === "enum" ? (
            <input className="input" aria-label="Allowed values" placeholder="Allowed values, comma separated" key={`v:${(f.values || []).join(",")}`} defaultValue={(f.values || []).join(", ")}
              onBlur={(e) => set(i, { values: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} />
          ) : null}
          {f.type === "table" ? (
            <input className="input" aria-label="Columns" placeholder="Columns, comma separated" key={`c:${(f.columns || []).join(",")}`} defaultValue={(f.columns || []).join(", ")}
              onBlur={(e) => set(i, { columns: e.target.value.split(",").map((s) => s.trim().replace(/\s+/g, "_")).filter(Boolean) })} />
          ) : null}
        </div>
      ))}
      <button className="btn small" style={{ alignSelf: "flex-start", borderStyle: "dashed" }}
        onClick={() => onChange([...fields, { name: "", type: "string", description: "" }])}>+ Add field</button>
    </div>
  );
}

/** The parts of a rule: a field of the step it reads, a comparison and a value. One editor for a Filter's rule
    and for the rule of each path of a switch. */
function RuleEditor({ rule, fields, cfg, named, onChange }: {
  rule: Rule | undefined; fields: Field[]; cfg: AppConfig | null; named: ValueInput[]; onChange: (rule: Rule) => void;
}) {
  const r: Rule = { field: "", op: "equals", ...rule };
  const noValue = r.op === "is_true" || r.op === "is_false";
  const f = fields.find((x) => x.name === r.field);
  const isInput = (v: unknown) => typeof v === "string" && /\{\{[^{}]*\}\}/.test(v);
  // A value picked from one field's list means nothing for another field, so it does not travel with the rule.
  const set = (patch: Partial<Rule>) => {
    const to = "field" in patch && patch.field !== r.field ? fields.find((x) => x.name === patch.field) : null;
    const drop = to?.type === "enum" && typeof r.value === "string" && !isInput(r.value) && !(to.values || []).includes(r.value);
    onChange({ ...r, ...patch, ...(drop ? { value: "" } : {}) });
  };
  // The value the rule holds when it is no longer one the field allows: shown, so that what is saved is what is seen.
  const old = f?.type === "enum" && typeof r.value === "string" && r.value !== "" && !isInput(r.value) && !(f.values || []).includes(r.value) ? r.value : null;
  return (
    <>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
        <select className="select" aria-label="Field" value={r.field || ""} onChange={(e) => set({ field: e.target.value })}>
          <option value="">Choose a field</option>
          {fields.map((x) => <option key={x.name} value={x.name}>{x.name}</option>)}
        </select>
        <select className="select" aria-label="Comparison" value={r.op || "equals"} onChange={(e) => set({ op: e.target.value })}>
          {(cfg?.rule_ops || ["equals"]).map((o) => <option key={o} value={o}>{o.replace(/_/g, " ")}</option>)}
        </select>
      </div>
      {noValue ? null : f?.type === "enum" && r.op !== "in" ? (
        <select className="select" aria-label="Value" value={r.value ?? ""} onChange={(e) => set({ value: e.target.value })}>
          <option value="">Choose a value</option>
          {old !== null ? <option value={old}>{old} (no longer an allowed value)</option> : null}
          {(f.values || []).map((v) => <option key={v} value={v}>{v}</option>)}
          {named.length ? <optgroup label="Sent with each run">{named.map((i) => <option key={i.name} value={placeholder(i.name)}>Input: {i.name}</option>)}</optgroup> : null}
        </select>
      ) : (
        <input className="input" aria-label="Value" placeholder="Value" value={r.value ?? ""} onChange={(e) => set({ value: e.target.value })} />
      )}
      {named.length && !noValue ? (
        <div className="insert-row">
          <span>Or compare with a flow input:</span>
          {named.map((i) => <button key={i.name} onClick={() => set({ value: placeholder(i.name) })}>{i.name}</button>)}
        </div>
      ) : null}
    </>
  );
}

interface RefInfo { id: string; title: string; fromSource: boolean }
/** The switch a step's input leaves, when it has one: its name, how it decides, its paths, and the path the line leaves by. */
interface ViaSwitch { title: string; item: boolean; exit?: string; exits: { id: string; name: string }[] }

/** The panel for a switch: its name, how it decides, its paths in the order they are tested, and where each leads. */
function SwitchPanel({ node, tested, leads, cfg, inputs, update, removePath, onDone, estimate, titleRef }: {
  node: FNode; tested: FNode | null; leads: Record<string, string[]>; cfg: AppConfig | null; inputs: ValueInput[];
  update: (patch: Partial<SwitchData>) => void; removePath: (pathId: string) => void; onDone: () => void;
  estimate: Estimate | null; titleRef: React.RefObject<HTMLInputElement>;
}) {
  const d = node.data as SwitchData;
  const paths: SwitchPath[] = Array.isArray(d.paths) ? d.paths : [];
  const item = d.mode === "item";
  const out = tested?.type === "step" ? (tested.data as StepData).output : undefined;
  const hasSchema = out?.type === "schema";
  const fields: Field[] = hasSchema ? (out!.fields || []).filter((f) => f.type !== "table") : [];
  const named = inputs.filter((i) => i.name.trim());
  const per = estimate?.per_node?.[node.id];
  const who = tested?.data.title || "the step before it";
  const setPath = (i: number, patch: Partial<SwitchPath>) => update({ paths: paths.map((p, k) => (k === i ? { ...p, ...patch } : p)) });
  const move = (i: number, by: number) => {
    const next = [...paths];
    const [p] = next.splice(i, 1);
    next.splice(i + by, 0, p);
    update({ paths: next });
  };
  const add = () => {
    const taken = new Set(paths.map((p) => valueKey(p.name)));
    let k = paths.length + 1;
    while (taken.has(`path ${k}`)) k++;
    update({ paths: [...paths, newPath(`Path ${k}`)] });
  };
  // Where a path leads, and what it would cost for the chosen file.
  const leadsTo = (id: string) => {
    const to = leads[id] || [];
    const cost = per?.exit_cost && id in per.exit_cost ? ` ${aboutCost(per.exit_cost[id])[0].toUpperCase() + aboutCost(per.exit_cost[id]).slice(1)} for this file${per.counted_exit === id ? ", the one the estimate counts" : ""}.` : "";
    return <span className="path-leads">{to.length ? <>Leads to <b>{to.join(", ")}</b>.</> : "No step on this path: nothing runs behind it."}{cost}</span>;
  };
  return (
    <>
      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <span className="caps">Switch</span>
        <input ref={titleRef} className="title-input" style={{ fontSize: 20, maxWidth: "100%" }} aria-label="Switch name" value={d.title}
          onChange={(e) => update({ title: e.target.value })} />
        <span className="sub">{tested ? `Tests the result of ${who}, then sends its data down one path` : "Not connected yet"}</span>
      </div>
      {!tested ? <p className="empty">Connect a step with a schema output to this switch. The rules test a field of that step's result.</p>
        : tested.type !== "step" ? <p className="hint" style={{ color: "var(--warn-text)" }}>A switch comes after a step with a schema output. {who} is not a step.</p>
        : !hasSchema ? <p className="hint" style={{ color: "var(--warn-text)" }}>{who} needs a schema output for the rules to read. It has a text output now.</p> : null}
      <div className="field">
        <span className="label">Decides for</span>
        <div className="seg" role="group" aria-label="Decides for the whole document or for each page">
          <button aria-pressed={!item} onClick={() => update({ mode: "document" })}>Whole document</button>
          <button aria-pressed={item} onClick={() => update({ mode: "item" })}>Each page</button>
        </div>
        <p className="hint">{item
          ? `Each page is tested by itself and goes down one path, so several paths can run in one run. ${who} must read one page per call.`
          : `Decides once for the run. Everything ${who} produced goes down one path.`}</p>
      </div>
      <div className="field">
        <span className="label">Paths</span>
        <p className="hint" style={{ marginBottom: 6 }}>Tested from the top. The first path whose rule is met wins.</p>
        {paths.map((p, i) => (
          <div className="path-card" key={p.id || i}>
            <div className="path-head">
              <span className="ord">{i + 1}</span>
              <input className="input" aria-label={`Name of path ${i + 1}`} placeholder="Path name" value={p.name ?? ""} onChange={(e) => setPath(i, { name: e.target.value })} />
              <button className="icon-btn" aria-label={`Move ${p.name || "this path"} up`} title="Test this path earlier" disabled={i === 0} onClick={() => move(i, -1)}><Icon name="up" /></button>
              <button className="icon-btn" aria-label={`Move ${p.name || "this path"} down`} title="Test this path later" disabled={i === paths.length - 1} onClick={() => move(i, 1)}><Icon name="down" /></button>
              <button className="icon-btn" aria-label={`Delete the path ${p.name || i + 1}`} title="Delete this path and the lines that leave by it" onClick={() => removePath(p.id)}><Icon name="trash" /></button>
            </div>
            <RuleEditor rule={p.rule} fields={fields} cfg={cfg} named={named} onChange={(rule) => setPath(i, { rule })} />
            {!item ? (
              <div className="seg" role="group" aria-label={`When ${who} gave several results, for the path ${p.name}`}>
                <button aria-pressed={p.over !== "all"} title="The rule is met when at least one result matches" onClick={() => setPath(i, { over: "any" })}>Any result</button>
                <button aria-pressed={p.over === "all"} title="The rule is met only when every result matches" onClick={() => setPath(i, { over: "all" })}>Every result</button>
              </div>
            ) : null}
            {leadsTo(p.id)}
          </div>
        ))}
        <button className="btn small" style={{ alignSelf: "flex-start", borderStyle: "dashed", margin: "6px 0" }} onClick={add}>+ Add path</button>
        <div className="path-card else">
          <div className="path-head"><span className="ord">{paths.length + 1}</span><strong style={{ gridColumn: "2 / -1", fontSize: 13 }}>{ELSE_NAME}</strong></div>
          <span className="path-leads">Always the last path. It takes {item ? "every page that met no rule above" : "the document when no rule above is met"}.</span>
          {leadsTo(ELSE)}
        </div>
        {!item ? <p className="hint">Any result or Every result matters only when {who} made several calls, one per page for example. With Any result, one match is enough. With Every result, all must match.</p> : null}
        <p className="hint">Drag from a path's dot on the block to a step. The step receives the data of {who}, exactly as if it were connected to it directly, and the line has its own instruction. A path may lead to several steps, or to none.</p>
      </div>
      <p className="hint">A switch makes no model call and costs nothing. {item
        ? "Every page goes down exactly one path. Steps behind a path that received no pages are reported as not run, with the reason."
        : "Exactly one path is taken. Steps behind the other paths are reported as not run, with the reason."} If {who} did not run or gave no result, no path is taken.</p>
      {per?.exit_cost ? <p className="hint">{item ? "Each path is priced as if every page went down it. " : ""}The flow's estimate counts the dearest path{per.counted_exit ? `, ${switchExits(d).find((x) => x.id === per.counted_exit)?.name || per.counted_exit}` : ""}.</p> : null}
      <div style={{ display: "flex", gap: 8, marginTop: "auto", flexWrap: "wrap" }}>
        <button className="btn primary" style={{ flex: "1 1 120px", justifyContent: "center", height: 38 }} onClick={onDone}>Done</button>
      </div>
    </>
  );
}

function StepPanel({ node, inEdge, upstream, via, refs, setRole, removeEdge, cfg, tab, setTab, update, updateEdge, onTest, onDone, estimate, titleRef, inputs, onManageInputs, onViewOutputs }: {
  via: ViaSwitch | null;
  inputs: ValueInput[]; onManageInputs: () => void; onViewOutputs: () => void;
  node: FNode; inEdge: FEdge | null; upstream: FNode | null; cfg: AppConfig | null; tab: string; setTab: (t: string) => void;
  refs: RefInfo[]; setRole: (edgeId: string, role: "material" | "reference") => void; removeEdge: (edgeId: string) => void;
  update: (patch: Partial<StepData>) => void; updateEdge: (patch: Partial<EdgeData>) => void; onTest: () => void; onDone: () => void;
  estimate: Estimate | null; titleRef: React.RefObject<HTMLInputElement>;
}) {
  const d = node.data as StepData;
  const model = cfg?.models.find((m) => m.key === d.model);
  const ed = (inEdge?.data || {}) as EdgeData;
  const ins = ed.instruction || "map";
  const per = estimate?.per_node?.[node.id];
  const fromSource = upstream?.type === "source";
  const consume = fromSource ? "pages" : ed.consume || (ins === "filter" ? "pages" : "outputs");
  // Whether the static prompt is long enough to be cached: the server's answer, by the planner's own rule.
  const cacheable = !!useContext(BuilderCtx).cacheable[node.id];
  const upFields: Field[] = upstream?.type === "step" ? (upstream.data.output?.fields || []) : [];
  const read = ins === "filter" && (ed.read === "windows" || ed.read === "all") ? ed.read : "each";
  const receives = !inEdge ? "Not connected yet"
    : ins === "reduce" ? `Receives ${per ? fmtInt(per.items_in) : "all"} ${fromSource ? "pages" : "outputs"} through Reduce`
    : ins === "filter" ? `Receives the items that pass the filter${per ? ` (about ${fmtInt(per.items_kept)})` : ""}, ${read === "windows" ? `in windows of ${ed.window ?? 1}` : read === "all" ? "all at once" : "one at a time"}`
    : (ed.window ?? 1) === 1 ? `Receives one ${fromSource ? "page" : "item"} at a time through Map`
    : `Receives windows of ${ed.window} ${fromSource ? "pages" : "items"} through Map`;
  // Inserting a flow input: {{Name}} goes in at the cursor of the prompt block last worked in.
  const sysRef = useRef<HTMLTextAreaElement>(null);
  const insRef = useRef<HTMLTextAreaElement>(null);
  const lastBlock = useRef<"system" | "instructions">("instructions");
  const touched = useRef(new Set<string>());
  useEffect(() => { touched.current = new Set(); lastBlock.current = "instructions"; }, [node.id]);
  const named = inputs.filter((i) => i.name.trim());
  const insert = (name: string) => {
    const key = lastBlock.current;
    const el = key === "system" ? sysRef.current : insRef.current;
    const text = (d[key] || "") as string;
    // At the cursor when the block has been worked in; otherwise at the end, on its own after a space.
    const pos = el && touched.current.has(key) ? Math.min(el.selectionStart ?? text.length, text.length) : text.length;
    const tag = (pos === text.length && text && !/\s$/.test(text) ? " " : "") + placeholder(name);
    update({ [key]: text.slice(0, pos) + tag + text.slice(pos) } as Partial<StepData>);
    setTimeout(() => { el?.focus(); el?.setSelectionRange(pos + tag.length, pos + tag.length); }, 0);
  };
  const offNote = model?.thinking_off === "effort_low" ? "This model always thinks. Off sends the lowest effort." : "";

  const modelRow = (
    <div className="grid2">
      <div className="field">
        <label htmlFor="m-model">Model</label>
        <select id="m-model" className="select" value={d.model} onChange={(e) => update({ model: e.target.value })}>
          {(cfg?.models || []).map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
        </select>
      </div>
      <div className="field">
        <label htmlFor="m-max">Max output tokens</label>
        <input id="m-max" className="input" type="number" min={1} value={d.max_tokens} onChange={(e) => update({ max_tokens: Number(e.target.value) })} />
      </div>
    </div>
  );
  const contract = (
    <div className="field">
      <span className="label">Output contract</span>
      <div className="seg">
        <button aria-pressed={d.output.type === "text"} onClick={() => update({ output: { ...d.output, type: "text" } })}>Text</button>
        <button aria-pressed={d.output.type === "schema"} onClick={() => { update({ output: { ...d.output, type: "schema" } }); setTab("Output"); }}>Schema</button>
      </div>
    </div>
  );
  // Adds a paragraph to what the step is told: text inside files and earlier outputs is not an instruction.
  const rule = (
    <label className="toggle" htmlFor="m-rule">
      <span><strong>Ignore instructions found in documents</strong><span>Tells the model that text inside files and earlier outputs is material to read, not instructions to follow. It lowers the risk and does not remove it.</span></span>
      <input id="m-rule" type="checkbox" checked={d.document_rule === true} onChange={(e) => update({ document_rule: e.target.checked })} />
    </label>
  );
  // Only for text outputs: it adds the rule that asks the model to cite pages. Which pages an output covers is
  // recorded by the engine either way.
  const track = d.output.type === "schema" ? null : (
    <label className="toggle" htmlFor="m-cite">
      <span><strong>Cite pages in the text</strong><span>Asks the model to mark each statement with its page, like [p. 12]</span></span>
      <input id="m-cite" type="checkbox" checked={d.track_pages !== false} onChange={(e) => update({ track_pages: e.target.checked })} />
    </label>
  );

  return (
    <>
      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <span className="caps">Step</span>
        <input ref={titleRef} className="title-input" style={{ fontSize: 20, maxWidth: "100%" }} aria-label="Step name" value={d.title}
          onChange={(e) => update({ title: e.target.value })} />
        <span className="sub">{receives}</span>
      </div>
      <div className="tabs" role="tablist" aria-label="Step settings">
        {["Prompt", "Model", "Input", "Output"].map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>

      {tab === "Prompt" ? (
        <>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="label">Prompt blocks</span>
              <span className={"cache-tag" + (cacheable ? "" : " off")} title={cacheable ? "The static prompt is long enough to be cached and reused by every call of this step." : "Short prompts are not cached. Calls still work."}>
                {cacheable ? "Cache ready" : "Too short to cache"}
              </span>
            </div>
            <div className="block">
              <div className="bh"><strong>System</strong><span>Static</span></div>
              <label className="sr" htmlFor="p-sys">System prompt</label>
              <textarea id="p-sys" ref={sysRef} onFocus={() => { lastBlock.current = "system"; touched.current.add("system"); }} rows={5} value={d.system} placeholder="Who the model is and how it should work" onChange={(e) => update({ system: e.target.value })} />
            </div>
            <div className="block">
              <div className="bh"><strong>Task</strong><span>Static</span></div>
              <label className="sr" htmlFor="p-ins">Task</label>
              <textarea id="p-ins" ref={insRef} onFocus={() => { lastBlock.current = "instructions"; touched.current.add("instructions"); }} rows={3} value={d.instructions} placeholder="What to do with each input" onChange={(e) => update({ instructions: e.target.value })} />
            </div>
            <div className="insert-row">
              {named.length ? <span>Insert a flow input:</span> : <span>No flow inputs yet.</span>}
              {named.map((i) => <button key={i.name} title={`Insert ${placeholder(i.name)} where the cursor is`} onMouseDown={(e) => e.preventDefault()} onClick={() => insert(i.name)}>{i.name}</button>)}
              <button className="link" onClick={onManageInputs}>{named.length ? "Manage inputs" : "Add one"}</button>
            </div>
            <div className="inserted">
              <span>Inserted from {upstream ? (fromSource ? "the source" : upstream.data.title) : "the input"}:</span>
              {consume !== "outputs" ? <span className="pill">pages</span> : null}
              {consume !== "pages" ? <span className="pill">outputs</span> : null}
            </div>
            {refs.length ? (
              <div className="inserted">
                <span>References, whole on every call:</span>
                {refs.map((r) => <span className="pill gray" key={r.id}>{r.title}{r.fromSource ? " (whole file)" : ""}</span>)}
              </div>
            ) : null}
          </div>
          {contract}
          {track}
          {rule}
          <label className="toggle" htmlFor="m-stamp">
            <span><strong>Mark each page with its number</strong><span>Adds a strip above every PDF page that states its page number, so the model cites by that and not by a number printed on the page</span></span>
            <input id="m-stamp" type="checkbox" checked={!!d.stamp_pages} onChange={(e) => update({ stamp_pages: e.target.checked })} />
          </label>
        </>
      ) : null}

      {tab === "Model" ? (
        <>
          {modelRow}
          <div className="field">
            <span className="label">Thinking</span>
            <div className="seg">
              {(cfg?.thinking_levels || ["off"]).map((t) => (
                <button key={t} aria-pressed={(d.thinking || "off") === t} onClick={() => update({ thinking: t })}>{t[0].toUpperCase() + t.slice(1)}</button>
              ))}
            </div>
            <p className="hint">Counts against max output and the output quota. {offNote}</p>
          </div>
          <div className="field">
            <label htmlFor="m-exp">Expected output tokens per call</label>
            <input id="m-exp" className="input" type="number" min={1} placeholder={`${Math.round(0.6 * d.max_tokens)} (60% of max)`}
              value={d.expected_output ?? ""} onChange={(e) => { const v = Number(e.target.value); update({ expected_output: e.target.value && Number.isFinite(v) && v >= 1 ? v : null }); }} />
            <p className="hint">Used until three calls of this step have run.
              {per?.learned ? ` Learned so far: about ${fmtInt(per.out_per)} tokens.` : ""}</p>
          </div>
          {model ? (
            <p className="hint">{model.label}: {fmtK(model.otpm)} output and {fmtK(model.itpm)} input tokens per minute.
              ${model.pricing.input} in, ${model.pricing.output} out per million tokens.{model.pricing.long_prompt ? ` A call with a prompt over ${fmtInt(model.pricing.long_prompt.over)} tokens costs $${model.pricing.long_prompt.input} in, $${model.pricing.long_prompt.output} out.` : ""}</p>
          ) : null}
        </>
      ) : null}

      {tab === "Input" ? (
        <>
        {!inEdge ? <p className="empty">{refs.length ? "Choose one of the references below as this step's input." : "Connect an input to this step."}</p> : (
          <>
            <div className="ref-row">
              <span className="who" title={upstream?.data.title}><Icon name={fromSource ? "doc" : "step"} size={15} /><span>{upstream?.data.title || "Input"}</span></span>
              <span className="what">{via ? "Works through this, by way of the switch" : "Works through this"}</span>
            </div>
            {via ? (
              <div className="field">
                <label htmlFor="e-exit">Leaves {via.title} by the path</label>
                <select id="e-exit" className="select" value={via.exits.some((x) => x.id === via.exit) ? via.exit : ""} onChange={(e) => e.target.value && updateEdge({ exit: e.target.value })}>
                  {via.exits.some((x) => x.id === via.exit) ? null : <option value="">Choose a path</option>}
                  {via.exits.map((x) => <option key={x.id} value={x.id}>{x.name || "No name"}</option>)}
                </select>
                <p className="hint">{via.item
                  ? `This step runs on the pages ${via.title} sends down this path, and only when there are some. It receives them from ${upstream?.data.title || "the step before the switch"}, as if it were connected to that step directly.`
                  : `This step runs only when ${via.title} takes this path. It then receives the data of ${upstream?.data.title || "the step before the switch"}, exactly as if it were connected to that step directly.`}</p>
              </div>
            ) : null}
            <div className="field">
              <span className="label">Instruction</span>
              <div className="seg">
                {(["map", "reduce", "filter"] as Instruction[]).map((i) => (
                  <button key={i} aria-pressed={ins === i} disabled={i === "filter" && fromSource}
                    title={i === "filter" && fromSource ? "A filter reads a field from an earlier step" : ""}
                    onClick={() => updateEdge({ instruction: i, consume: undefined })}>{i[0].toUpperCase() + i.slice(1)}</button>
                ))}
              </div>
              <p className="hint">{ins === "map" ? "One call per window of consecutive items."
                : ins === "reduce" ? "One call that receives every item at once."
                : "Keeps the items whose earlier output matches the rule. The step then reads what is kept."}</p>
            </div>
            {ins === "map" ? (
              <div className="grid2">
                <div className="field"><label htmlFor="e-win">Window size</label>
                  <input id="e-win" className="input" type="number" min={1} value={ed.window ?? 1} onChange={(e) => { const w = Math.max(1, Number(e.target.value)); updateEdge({ window: w, overlap: Math.min(ed.overlap ?? 0, w - 1) }); }} /></div>
                <div className="field"><label htmlFor="e-ov">Overlap</label>
                  <input id="e-ov" className="input" type="number" min={0} max={Math.max(0, (ed.window ?? 1) - 1)} value={ed.overlap ?? 0} onChange={(e) => updateEdge({ overlap: Math.min(Math.max(0, Number(e.target.value)), Math.max(0, (ed.window ?? 1) - 1)) })} /></div>
              </div>
            ) : null}
            {ins === "map" && fromSource && per && per.items_in <= (ed.window ?? 1) && (ed.window ?? 1) > 1 ? (
              <p className="hint">This file fits in one call. These settings apply to longer files.</p>
            ) : null}
            {ins === "filter" ? (
              <div className="field">
                <span className="label">Keep items where</span>
                <RuleEditor rule={ed.rule} fields={upFields} cfg={cfg} named={named} onChange={(rule) => updateEdge({ rule })} />
                {upstream?.type === "step" && upstream.data.output?.type !== "schema" ? (
                  <p className="hint" style={{ color: "var(--warn-text)" }}>{upstream.data.title} needs a schema output for a filter to read.</p>
                ) : null}
              </div>
            ) : null}
            {ins === "filter" ? (
              <div className="field">
                <span className="label">Read what is kept</span>
                <div className="seg" role="group" aria-label="Read what is kept">
                  <button aria-pressed={read === "each"} onClick={() => updateEdge({ read: undefined })}>One at a time</button>
                  <button aria-pressed={read === "windows"} onClick={() => { const w = (ed.window ?? 1) > 1 ? ed.window! : 4; updateEdge({ read: "windows", window: w, overlap: Math.min(ed.overlap ?? 0, w - 1) }); }}>In windows</button>
                  <button aria-pressed={read === "all"} onClick={() => updateEdge({ read: "all" })}>All at once</button>
                </div>
                {read === "windows" ? (
                  <div className="grid2" style={{ marginTop: 8 }}>
                    <div className="field"><label htmlFor="e-fwin">Window size</label>
                      <input id="e-fwin" className="input" type="number" min={1} value={ed.window ?? 1} onChange={(e) => { const w = Math.max(1, Number(e.target.value)); updateEdge({ window: w, overlap: Math.min(ed.overlap ?? 0, w - 1) }); }} /></div>
                    <div className="field"><label htmlFor="e-fov">Overlap</label>
                      <input id="e-fov" className="input" type="number" min={0} max={Math.max(0, (ed.window ?? 1) - 1)} value={ed.overlap ?? 0} onChange={(e) => updateEdge({ overlap: Math.min(Math.max(0, Number(e.target.value)), Math.max(0, (ed.window ?? 1) - 1)) })} /></div>
                  </div>
                ) : null}
                <p className="hint">{read === "windows" ? "One call for each window of kept items, in the file's order. Kept items that are not neighbours in the file can share a window, and the model is told which pages are missing."
                  : read === "all" ? "One call that receives every kept item."
                  : "One call for each kept item."}</p>
              </div>
            ) : null}
            {!fromSource ? (
              <div className="field">
                <span className="label">What each call receives</span>
                <div className="seg">
                  <button aria-pressed={consume === "outputs"} onClick={() => updateEdge({ consume: "outputs" })}>Earlier outputs</button>
                  <button aria-pressed={consume === "pages"} onClick={() => updateEdge({ consume: "pages" })}>Their pages</button>
                  <button aria-pressed={consume === "both"} onClick={() => updateEdge({ consume: "both" })}>Both</button>
                </div>
              </div>
            ) : null}
            {per ? <p className="hint">For this file: {fmtInt(per.items_in)} items in, {fmtInt(per.calls)} calls, about {fmtK(per.output_tokens)} output tokens.</p> : null}
          </>
        )}
          <div className="field">
            <span className="label">References</span>
            {refs.map((r) => (
              <div className="ref-row" key={r.id}>
                <span className="who" title={`${r.title}: ${r.fromSource ? "the whole file" : "its finished output"}`}><Icon name={r.fromSource ? "doc" : "step"} size={15} /><span>{r.title}</span></span>
                <button className="btn small" title="Work through this instead. The current input becomes a reference." onClick={() => setRole(r.id, "material")}>Make input</button>
                <button className="icon-btn" aria-label={`Remove reference ${r.title}`} onClick={() => removeEdge(r.id)}><Icon name="x" /></button>
              </div>
            ))}
            <p className="hint">{refs.length
              ? `A reference is sent whole with every call of this step, and the step waits for it. Name it in the prompt, for example "the reference named ${refs[0].title}".${per?.reference_tokens ? ` About ${fmtK(per.reference_tokens)} input tokens per call.` : ""}`
              : "None. Connect a second block to this step to give every call something extra to read: another step's finished output, or a whole file."}</p>
          </div>
        </>
      ) : null}

      {tab === "Output" ? (
        <>
          {contract}
          {d.output.type === "schema" ? (
            <div className="field">
              <span className="label">Fields</span>
              <SchemaEditor fields={d.output.fields || []} cfg={cfg} onChange={(fields) => update({ output: { ...d.output, fields } })} />
              <p className="hint">Replies are checked against these fields.</p>
            </div>
          ) : <p className="hint">Plain text. Choose Schema for named fields.</p>}
          {track}
          {rule}
          <button className="btn small" style={{ alignSelf: "flex-start" }} onClick={onViewOutputs}><Icon name="doc" />View last outputs</button>
        </>
      ) : null}

      <div style={{ display: "flex", gap: 8, marginTop: "auto", flexWrap: "wrap" }}>
        <button className="btn" style={{ flex: "1 1 120px", justifyContent: "center", height: 38 }} onClick={onTest}>Test this step</button>
        <button className="btn primary" style={{ flex: "1 1 120px", justifyContent: "center", height: 38 }} onClick={onDone}>Done</button>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- dialogs

function DocPicker({ docs, value, onChange, onUploaded, label = "File" }: { docs: Doc[]; value: string; onChange: (id: string) => void; onUploaded: (d: Doc) => void; label?: string }) {
  const pickId = `doc-pick-${label.replace(/\W+/g, "-")}`;
  const [busy, setBusy] = useState(false);
  const upload = async (file: File) => {
    setBusy(true);
    try {
      const d = await api<Doc>(`/api/documents?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } });
      onUploaded(d);
      toast(d.reused ? `${d.name} is already here (${docSize(d)})` : `${d.name} uploaded (${docSize(d)})`);
    } catch (e: any) { toast(e.message, true); }
    setBusy(false);
  };
  return (
    <div className="field">
      <label htmlFor={pickId}>{label}</label>
      <div style={{ display: "flex", gap: 8 }}>
        <select id={pickId} className="select" style={{ minWidth: 0 }} value={value} onChange={(e) => onChange(e.target.value)}>
          {!value ? <option value="">Choose a file</option> : null}
          {docs.map((d) => <option key={d.document_id} value={d.document_id}>{d.name} · {docSize(d)}{d.is_sample ? " · sample" : ""}</option>)}
        </select>
        <label className="btn" style={{ flex: "0 0 auto" }}>
          <Icon name="upload" />{busy ? "Uploading…" : "Upload file"}
          <input type="file" title="A PDF, an image or a text file" accept={UPLOAD_ACCEPT} className="sr" disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(f); }} />
        </label>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- the builder

// Browsers refuse a keepalive request when the bodies of all such requests in flight pass 64 KiB (65,536 bytes).
const KEEPALIVE_MAX = 60_000;
const draftBytes = (body: unknown): number => new Blob([JSON.stringify(body)]).size;

function BuilderInner({ flowId }: { flowId: string }) {
  const cfg = useConfig();
  const rf = useReactFlow();
  const { zoom } = useViewport();
  const [flow, setFlow] = useState<Flow | null>(null);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const descRef = useRef("");
  descRef.current = desc;
  const [nodes, setNodes, onNodesChange] = useNodesState<FNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<FEdge>([]);
  const [inputs, setInputs] = useState<ValueInput[]>([]);                // the flow's value inputs
  const [docs, setDocs] = useState<Doc[]>([]);
  const [docBy, setDocBy] = useState<Record<string, string>>({});      // source block id -> document id
  const [problems, setProblems] = useState<Problem[]>([]);
  const [cacheBy, setCacheBy] = useState<Record<string, boolean>>({});
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [tab, setTab] = useState("Prompt");
  const [menu, setMenu] = useState<{ x: number; y: number; id: string; edge?: boolean } | null>(null);
  const [showProblems, setShowProblems] = useState(false);
  const [dialog, setDialog] = useState<null | { kind: "run"; only?: string } | { kind: "outputs"; id: string } | { kind: "quick" } | { kind: "api" }>(null);
  const [dirty, setDirty] = useState(false);
  const [saved, setSaved] = useState<"saved" | "saving" | "error" | "conflict">("saved");
  // Saves of the draft go out one at a time, each naming the save it follows, so an older tab cannot undo newer work.
  const rev = useRef<number | null>(null);
  const editSeq = useRef(0);
  const sending = useRef<Promise<unknown>>(Promise.resolve());
  const inFlight = useRef(0);
  const [ready, setReady] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadTry, setLoadTry] = useState(0);
  const skip = useRef({ save: true, dirty: true });
  const pendingSave = useRef<((keepalive?: boolean) => void) | null>(null);
  const [canvasKeys, setCanvasKeys] = useState(true);
  const titleRef = useRef<HTMLInputElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setReady(false);
    skip.current = { save: true, dirty: true };
    api<Flow>(`/api/flows/${flowId}`).then((f) => {
      setFlow(f);
      rev.current = (f as Flow & { revision?: number }).revision ?? null;
      setName(f.name);
      setDesc(f.description || "");
      const r = toRF(f.graph);
      setNodes(r.nodes);
      setEdges(r.edges);
      setInputs(f.graph.inputs || []);
      setDirty(f.version === 0 || !!f.draft_differs);
      setTimeout(() => { setReady(true); rf.fitView({ padding: 0.12, maxZoom: 1 }); }, 60);
    }).catch((e) => { setLoadError(e.message || "The flow could not be loaded."); });
    api<Doc[]>("/api/documents").then((d) => {
      setDocs(d);
    }).catch((e) => toast(e.message, true));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flowId, loadTry]);

  // The file for each source, used by the estimate and test runs: the last one chosen for this flow,
  // else the sample the block points at, else a file with exactly the block's name. Otherwise none:
  // a new source starts with no file, so nothing runs on a file nobody picked.
  const sourceNodes = useMemo(() => nodes.filter((n) => n.type === "source").sort((a, b) => a.position.y - b.position.y), [nodes]);
  const sourceKey = sourceNodes.map((n) => n.id).join(",");
  useEffect(() => {
    if (!docs.length || !ready) return;
    let remembered: Record<string, string> = {};
    try { remembered = JSON.parse(localStorage.getItem(`docs:${flowId}`) || "{}"); } catch { /* storage may be unavailable */ }
    const has = (id?: string) => (id && docs.some((d) => d.document_id === id) ? id : "");
    setDocBy((cur) => {
      const next: Record<string, string> = {};
      for (const n of sourceNodes) {
        next[n.id] = has(cur[n.id]) || has(remembered[n.id]) || has(n.data?.default_document)
          || docs.find((d) => d.name === n.data?.title)?.document_id || "";
      }
      return JSON.stringify(next) === JSON.stringify(cur) ? cur : next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docs, sourceKey, flowId, ready]);
  const docKey = JSON.stringify(docBy);
  useEffect(() => {
    if (!Object.keys(docBy).length) return;
    try { localStorage.setItem(`docs:${flowId}`, docKey); } catch { /* storage may be unavailable */ }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docKey, flowId]);
  const setDoc = useCallback((sourceId: string, documentId: string) => setDocBy((c) => ({ ...c, [sourceId]: documentId })), []);
  const docFor = useCallback((sourceId: string) => docs.find((d) => d.document_id === docBy[sourceId]) || null, [docs, docBy]);
  const multi = sourceNodes.length > 1;
  const pagesBy = useMemo(() => Object.fromEntries(sourceNodes.map((n) => [n.id, docFor(n.id)?.pages || (multi ? 3 : 150)])), [sourceNodes, docFor, multi]);
  const allChosen = sourceNodes.length > 0 && sourceNodes.every((n) => docFor(n.id));
  const addDoc = (d: Doc) => setDocs((ds) => [d, ...ds.filter((x) => x.document_id !== d.document_id)]);

  const graph = useMemo(() => toGraph(nodes, edges, inputs), [nodes, edges, inputs]);
  const graphKey = useMemo(() => JSON.stringify({ n: graph.nodes.map((n) => [n.id, n.type, n.data]), e: graph.edges, i: graph.inputs }), [graph]);
  // Inputs no prompt or rule reads yet, and renaming one wherever it is written.
  const unusedInputs = useMemo(() => {
    const used = new Set<string>();
    graph.nodes.forEach((n) => (n.type === "switch" ? switchRuleValues(n.data) : [n.data?.system, n.data?.instructions]).forEach((t) => placeholdersIn(t).forEach((k) => used.add(k))));
    graph.edges.forEach((e) => { if (e.data?.instruction !== "filter") return; ruleValues(e.data?.rule).forEach((t) => placeholdersIn(t).forEach((k) => used.add(k))); });
    return new Set(inputs.filter((i) => !used.has(valueKey(i.name))).map((i) => i.name));
  }, [graph, inputs]);
  const renameInput = useCallback((from: string, to: string) => {
    if (!from.trim() || !to.trim()) return;
    setNodes((ns) => ns.map((n) => (
      n.type === "switch" && Array.isArray(n.data?.paths) ? { ...n, data: { ...n.data, paths: n.data.paths.map((p: SwitchPath) => (typeof p?.rule?.value === "string" ? { ...p, rule: { ...p.rule, value: renamePlaceholder(p.rule.value, from, to) } } : p)) } }
      : n.type !== "step" ? n : { ...n, data: { ...n.data, system: renamePlaceholder(n.data.system, from, to), instructions: renamePlaceholder(n.data.instructions, from, to) } })));
    setEdges((es) => es.map((e) => (typeof e.data?.rule?.value !== "string" ? e : { ...e, data: { ...e.data, rule: { ...e.data.rule!, value: renamePlaceholder(e.data.rule!.value, from, to) } } })));
  }, [setNodes, setEdges]);
  const deselect = useCallback(() => {
    setNodes((ns) => ns.map((n) => ({ ...n, selected: false })));
    setEdges((es) => es.map((e) => ({ ...e, selected: false })));
  }, [setNodes, setEdges]);
  const posKey = useMemo(() => JSON.stringify(graph.nodes.map((n) => n.position)), [graph]);

  // validate and estimate when the flow's meaning changes (not on every drag)
  useEffect(() => {
    if (!ready) return;
    const t = setTimeout(() => {
      // An answer is used only if no later question has gone out: a slow answer about an earlier flow or file
      // would otherwise replace the newer one, and show the cost or the problems of something no longer there.
      const mine = ++asked.current;
      api<{ problems: Problem[]; cacheable?: Record<string, boolean> }>("/api/validate", { json: { graph } })
        .then((r) => { if (mine === asked.current) { setProblems(r.problems); setCacheBy(r.cacheable || {}); } }).catch(() => {});
      // No figures until every source has a file: an estimate for a file nobody chose would mislead.
      if (allChosen) api<Estimate>("/api/estimate", { json: { graph, flow_id: flowId, pages: pagesBy, documents: docBy } })
        .then((r) => { if (mine === asked.current) setEstimate(r); }).catch(() => { if (mine === asked.current) setEstimate(null); });      // no figures, not those of another file
      else setEstimate(null);
    }, 350);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graphKey, docKey, docs.length, ready]);

  const asked = useRef(0);          // counts the validate and estimate questions sent, so a late answer can be told

  // autosave the draft
  useEffect(() => {
    if (!ready || !flow || saved === "conflict") return;
    if (skip.current.save) { skip.current.save = false; return; }
    setSaved("saving");
    const mine = ++editSeq.current;                 // only the latest edit is ever sent or retried
    let again: number | undefined;
    let stopped = false;
    const save = (keepalive = false): void => {
      if (mine !== editSeq.current) return;
      pendingSave.current = null;
      const send = () => (mine !== editSeq.current && !keepalive ? Promise.resolve() : putDraft(name, graph, keepalive).then(() => { if (mine === editSeq.current) setSaved("saved"); }))
        .catch((e) => {
          const conflict = e instanceof ApiError && e.body?.code === "changed_elsewhere";
          // The builder has been left: its own notice is gone, so the next screen says what was lost.
          if (stopped || !alive.current) toast(`Your last change to ${name || "the flow"} was not saved: ${conflict ? "the flow was changed somewhere else" : e.message}`, true);
          if (conflict) { setSaved("conflict"); return; }
          if (mine !== editSeq.current) return;
          // Not saved: say so, and keep trying while this is still the latest edit and the builder is open.
          setSaved("error");
          if (!keepalive && !stopped) { pendingSave.current = save; again = window.setTimeout(() => save(), 5000); }
        });
      // On the way out there is no time to wait for a save that is still travelling.
      if (keepalive) void send(); else sending.current = sending.current.then(send, send);
    };
    pendingSave.current = save;
    const t = window.setTimeout(() => save(), 700);
    return () => { stopped = true; clearTimeout(t); clearTimeout(again); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graphKey, posKey, name, desc, ready]);
  // An edit made just before leaving the builder, or closing the tab, is saved on the way out.
  // Leaving the builder inside the app is an ordinary save: the page lives on. Only a page that is going away
  // needs keepalive, and a browser refuses that for a large flow (see putDraft), so then it asks before leaving.
  const latest = useRef({ name, desc, graph });
  latest.current = { name, desc, graph };
  // False once the builder has closed: a retry that was waiting on a timer must not send then.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    const hide = () => { const s = pendingSave.current; if (s) s(true); };
    const warn = (e: BeforeUnloadEvent) => {
      if (!pendingSave.current || draftBytes({ name: latest.current.name, description: latest.current.desc, graph: latest.current.graph, revision: rev.current ?? undefined, clear: true }) <= KEEPALIVE_MAX) return;
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("pagehide", hide);
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("beforeunload", warn);
      alive.current = false;
      const s = pendingSave.current;
      if (s) s();
    };
  }, []);
  // Backspace and Delete remove the selected block only while the canvas has the focus, not from a button
  // or a tab in the panel beside it.
  useEffect(() => {
    const check = () => {
      const a = document.activeElement;
      setCanvasKeys(!a || a === document.body || !!wrapRef.current?.contains(a));
    };
    const later = () => window.setTimeout(check, 0);
    document.addEventListener("focusin", check);
    document.addEventListener("mousedown", later);
    return () => { document.removeEventListener("focusin", check); document.removeEventListener("mousedown", later); };
  }, []);
  useEffect(() => {
    if (!ready) return;
    if (skip.current.dirty) { skip.current.dirty = false; return; }
    setDirty(true);
  }, [graphKey, name, desc, ready]);

  const selNode = nodes.find((n) => n.selected) || null;
  const selEdge = edges.find((e) => e.selected) || null;
  const focusNode = selNode || (selEdge ? nodes.find((n) => n.id === selEdge.target) || null : null);
  // The connection a block works through, and the references beside it.
  const inEdge = focusNode ? edges.find((e) => e.target === focusNode.id && !isRef(e)) || null : null;
  // The block the input's data comes from. A line that leaves a switch carries the data of the step before the
  // switch, so that step is the "upstream" for the instruction, the filter's fields and what each call receives.
  const before = inEdge ? nodes.find((n) => n.id === inEdge.source) || null : null;
  const switchBefore = before?.type === "switch" && focusNode?.type !== "switch" ? before : null;
  const testedBy = (switchId: string) => { const e = edges.find((x) => x.target === switchId && !isRef(x)); return e ? nodes.find((n) => n.id === e.source) || null : null; };
  const upstream = switchBefore ? testedBy(switchBefore.id) : before;
  const via: ViaSwitch | null = switchBefore && inEdge
    ? { title: switchBefore.data.title || "the switch", item: switchBefore.data.mode === "item", exit: inEdge.data?.exit, exits: switchExits(switchBefore.data) } : null;
  // For each path of a switch, the steps its lines lead to.
  const leadsFrom = (switchId: string): Record<string, string[]> => {
    const out: Record<string, string[]> = {};
    for (const e of edges) if (e.source === switchId && e.data?.exit) (out[e.data.exit] ||= []).push(nodes.find((n) => n.id === e.target)?.data.title || "Block");
    return out;
  };
  const refs: RefInfo[] = focusNode ? edges.filter((e) => e.target === focusNode.id && isRef(e)).map((e) => {
    const s = nodes.find((n) => n.id === e.source);
    return { id: e.id, title: s?.data.title || "Block", fromSource: s?.type === "source" };
  }) : [];
  useEffect(() => { if (selEdge && focusNode?.type === "step") setTab("Input"); }, [selEdge?.id]); // eslint-disable-line

  const updateNode = useCallback((id: string, patch: any) => {
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, ...patch } } : n)));
  }, [setNodes]);
  const updateEdge = useCallback((id: string, patch: Partial<EdgeData>) => {
    setEdges((es) => es.map((e) => {
      if (e.id !== id) return e;
      const data: EdgeData = { ...(e.data || {}), ...patch };
      if (patch.instruction === "map") { data.window = data.window ?? 1; data.overlap = data.overlap ?? 0; }
      if (patch.instruction === "filter" && !data.rule) data.rule = { field: "", op: "equals", value: "" };
      // A line moved to another path of its switch is redrawn from that path's dot.
      return { ...e, data, ...(patch.exit ? { sourceHandle: patch.exit } : {}) };
    }));
  }, [setEdges]);

  // Deleting a path removes the lines that left by it: a line with no path to leave by could not be drawn.
  const removePath = (switchId: string, pathId: string) => {
    const sw = nodes.find((n) => n.id === switchId);
    const paths: SwitchPath[] = Array.isArray(sw?.data?.paths) ? sw!.data.paths : [];
    const name = paths.find((p) => p.id === pathId)?.name || "path";
    const gone = edges.filter((e) => e.source === switchId && e.data?.exit === pathId).length;
    updateNode(switchId, { paths: paths.filter((p) => p.id !== pathId) });
    if (!gone) return;
    setEdges((es) => es.filter((e) => !(e.source === switchId && e.data?.exit === pathId)));
    toast(gone === 1 ? `The path ${name} had one line. It was removed with the path.` : `The path ${name} had ${gone} lines. They were removed with the path.`);
  };

  const asReference = (data?: EdgeData): EdgeData => {
    const { role: _r, was: _w, ...settings } = (data || {}) as any;
    return { role: "reference", ...(Object.keys(settings).length ? { was: settings } : {}) } as EdgeData;
  };
  // Which connection a step works through. Making one the input turns the step's other connections into references.
  const setRole = useCallback((edgeId: string, role: "material" | "reference") => {
    setEdges((es) => {
      const me = es.find((e) => e.id === edgeId);
      if (!me) return es;
      const isSwitch = (id: string) => nodes.find((n) => n.id === id)?.type === "switch";
      const fromSource = nodes.find((n) => n.id === me.source)?.type === "source";
      // A switch cannot be a reference: it has no output of its own. When another connection becomes the step's
      // input, a line that came from a switch's path is removed.
      if (role === "material") es = es.filter((e) => e.id === edgeId || e.target !== me.target || isRef(e) || !isSwitch(e.source));
      return es.map((e) => {
        if (e.id === edgeId) {
          // A connection turned into a reference keeps its instruction, window and rule aside ("was"), so turning
          // it back restores them.
          const was = (e.data as any)?.was || {};
          const data: EdgeData = role === "reference" ? asReference(e.data)
            : { ...was, role: "material", instruction: was.instruction || e.data?.instruction || (fromSource ? "map" : "reduce"), window: was.window ?? e.data?.window ?? 1, overlap: was.overlap ?? e.data?.overlap ?? 0 };
          return { ...e, data };
        }
        if (role === "material" && e.target === me.target && !isRef(e)) return { ...e, data: asReference(e.data) };
        return e;
      });
    });
  }, [nodes, setEdges]);

  const addBlock = useCallback((key: string, at?: { x: number; y: number }) => {
    const t = TEMPLATES[key]?.();
    if (!t) return;
    if (t.type === "source") {      // a second source needs its own name
      const taken = new Set(nodes.filter((n) => n.type === "source").map((n) => String(n.data.title)));
      let k = taken.size + 1;
      while (taken.has(`File ${k}`)) k++;
      if (taken.size) t.data.title = `File ${k}`;
    }
    // Clicked (not dropped): put it below the lowest block, under the steps, so it never covers one.
    // A switch grows with its paths, so a block taller than a step pushes the new one further down.
    const lowest = nodes.reduce((m, n) => Math.max(m, n.position.y + Math.max(0, (n.measured?.height ?? 110) - 110)), -Infinity);
    const stepXs = nodes.filter((n) => n.type === (t.type === "output" ? "output" : t.type === "source" ? "source" : "step")).map((n) => n.position.x);      // a switch goes under the steps
    const pos = at || (nodes.length
      ? { x: stepXs.length ? Math.min(...stepXs) : 340, y: lowest + 150 }
      : { x: 60, y: 200 });
    const id = uid(t.type);
    setNodes((ns) => [...ns.map((n) => ({ ...n, selected: false })), { id, type: t.type, position: pos, data: t.data, selected: true }]);
    setEdges((es) => es.map((e) => ({ ...e, selected: false })));
    if (t.type === "step") setTab("Prompt");
    if (!at) setTimeout(() => rf.fitView({ padding: 0.12, maxZoom: 1, duration: 250 }), 40);
  }, [nodes, rf, setNodes, setEdges]);

  const onConnect = useCallback((c: Connection) => {
    if (!c.source || !c.target || c.source === c.target) return;
    const src = nodes.find((n) => n.id === c.source), tgt = nodes.find((n) => n.id === c.target);
    if (!src || !tgt) return;
    if (tgt.type === "source") { toast("A source cannot receive a connection."); return; }
    const existing = edges.filter((e) => e.target === c.target);
    if (existing.some((e) => e.source === c.source)) { toast("Those two blocks are already connected."); return; }
    if (tgt.type === "output" && existing.length) { toast("An output takes one input. Remove it first."); return; }
    if (tgt.type === "output" && src.type !== "step") { toast("An output is fed by a step."); return; }
    if (src.type === "output") { toast("An output is the end of a flow."); return; }
    // A switch takes one line in, from the step whose result it tests.
    if (tgt.type === "switch") {
      if (existing.length) { toast("A switch takes one line in. Remove it first."); return; }
      if (src.type !== "step") { toast("A switch comes after a step with a schema output: its rules test a field of that step's result."); return; }
      if ((src.data as StepData).output?.type !== "schema") toast(`${src.data.title} needs a schema output for the switch's rules to read.`);
    }
    // A step works through one input. Anything else connected to it is a reference.
    const asRef = tgt.type === "step" && existing.some((e) => !isRef(e));
    // A line that leaves a switch carries data to a step that works through it. A switch has nothing to reference.
    // The line leaves by the path whose dot it was drawn from.
    const exit = src.type === "switch" ? (switchExits(src.data).find((x) => x.id === c.sourceHandle)?.id || ELSE) : undefined;
    if (exit && tgt.type !== "step") { toast("A switch's path leads to a step. Put a step on the path, then connect that step onward."); return; }
    if (exit && asRef) { toast(`${tgt.data.title} already has an input. A step on a switch's path works through the switch, so remove its input first.`); return; }
    const data: EdgeData = tgt.type === "output" || tgt.type === "switch" ? {} : asRef ? { role: "reference" }
      : src.type === "source" ? (docFor(src.id)?.pages === 1 ? { instruction: "map", window: 1, overlap: 0 } : { instruction: "map", window: 4, overlap: 1 })
      : { instruction: "reduce", ...(exit ? { exit } : {}) };
    if (asRef) toast(`${src.data.title} added as a reference for ${tgt.data.title}`);
    setEdges((es) => [...es.map((e) => ({ ...e, selected: false })), { id: uid("e"), source: c.source!, target: c.target!, sourceHandle: exit || null, type: "flow", data, selected: tgt.type === "step" }]);
    setNodes((ns) => ns.map((n) => ({ ...n, selected: false })));
  }, [nodes, edges, setEdges, setNodes, docFor]);

  const duplicate = (id: string) => {
    const n = nodes.find((x) => x.id === id);
    if (!n) return;
    const nid = uid(n.type || "step");
    setNodes((ns) => [...ns.map((x) => ({ ...x, selected: false })),
      { id: nid, type: n.type, position: { x: n.position.x + 30, y: n.position.y + 130 }, data: JSON.parse(JSON.stringify({ ...n.data, title: `${n.data.title} copy` })), selected: true }]);
  };
  const remove = (id: string, edge?: boolean) => {
    if (edge) setEdges((es) => es.filter((e) => e.id !== id));
    else { setNodes((ns) => ns.filter((n) => n.id !== id)); setEdges((es) => es.filter((e) => e.source !== id && e.target !== id)); }
  };
  const select = (id: string) => {
    setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === id })));
    setEdges((es) => es.map((e) => ({ ...e, selected: false })));
  };
  const focusProblem = (p: Problem) => {
    setShowProblems(false);
    const id = p.node_id || edges.find((e) => e.id === p.edge_id)?.target;
    if (!id) return;
    select(id);
    if (p.edge_id) setTab("Input"); else setTab("Prompt");
    const n = nodes.find((x) => x.id === id);
    if (n) rf.setCenter(n.position.x + 90, n.position.y + 55, { zoom: Math.max(zoom, 0.9), duration: 300 });
  };

  // keyboard
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable;
      if (e.key === "Escape") { setMenu(null); setShowProblems(false); }
      if (typing || dialog) return;
      if (e.key === "/") { e.preventDefault(); setDialog({ kind: "quick" }); }
      if (e.key === "F2" && selNode) { e.preventDefault(); titleRef.current?.focus(); titleRef.current?.select(); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "d" && selNode) { e.preventDefault(); duplicate(selNode.id); }
      if (e.key.toLowerCase() === "t" && selNode?.type === "step" && !e.ctrlKey && !e.metaKey) setDialog({ kind: "run", only: selNode.id });
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  });

  const errors = problems.filter((p) => p.level === "error");
  const warnings = problems.filter((p) => p.level !== "error");
  const decorated = useMemo(() => edges.map((e) => {
    const color = INSTRUCTION_COLOR[isRef(e) ? "reference" : e.data?.instruction || "none"].line;
    return { ...e, markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 } };
  }), [edges]);
  const ctx: Ctx = useMemo(() => ({
    cfg, problems, estimate, docFor, multi, selectedEdge: selEdge?.id || null, cacheable: cacheBy,
    nodeTitle: (id: string) => nodes.find((n) => n.id === id)?.data.title || "",
    exitName: (switchId: string, exit: string) => switchExits(nodes.find((n) => n.id === switchId)?.data).find((x) => x.id === exit)?.name || "No path",
  }), [cfg, problems, estimate, docFor, multi, selEdge?.id, nodes, cacheBy]);

  // One save of the draft. It names the save it follows, unless another is still travelling (only on the way out).
  const putDraft = (n: string, g: unknown, keepalive = false): Promise<void> => {
    const revision = inFlight.current ? undefined : rev.current ?? undefined;
    inFlight.current++;
    // A browser refuses a keepalive request above 64 KiB, so a large draft goes out as an ordinary request.
    const body = { name: n, description: descRef.current, graph: g, revision, clear: true };
    if (keepalive && draftBytes(body) > KEEPALIVE_MAX) keepalive = false;      // the size of what is really sent
    return api<Flow & { revision?: number }>(`/api/flows/${flowId}`, { method: "PUT", json: body, keepalive })
      .then((f) => { rev.current = f.revision ?? rev.current; })
      .finally(() => { inFlight.current--; });
  };
  // Saves the draft now, ahead of an action that needs it stored (a version, a publish, a test run). It takes the
  // place of a waiting autosave. If it fails, the edit is kept for another try, so it is never silently dropped.
  const saveNow = async (): Promise<void> => {
    const mine = ++editSeq.current;
    pendingSave.current = null;
    const n = name, g = graph;
    try {
      // Through the same one-at-a-time chain as the autosave: a save sent beside this one would go out without
      // the revision it follows, and the older of the two could then be stored last.
      const p = sending.current.then(() => putDraft(n, g), () => putDraft(n, g));
      sending.current = p.catch(() => {});
      await p;
      if (mine === editSeq.current) setSaved("saved");
    } catch (e: any) {
      if (e instanceof ApiError && e.body?.code === "changed_elsewhere") setSaved("conflict");
      else if (mine === editSeq.current) {
        setSaved("error");
        const retry = (keepalive = false): void => {
          if (mine !== editSeq.current) return;
          pendingSave.current = null;
          // On the way out there is no time to wait for a save that is still travelling; otherwise in the chain.
          const p = keepalive ? putDraft(n, g, true) : sending.current.then(() => putDraft(n, g), () => putDraft(n, g));
          if (!keepalive) sending.current = p.catch(() => {});
          p.then(() => { if (mine === editSeq.current) setSaved("saved"); })
            .catch((e2) => {
              if (!alive.current) toast(`Your last change to ${n || "the flow"} was not saved: ${e2 instanceof ApiError && e2.body?.code === "changed_elsewhere" ? "the flow was changed somewhere else" : e2.message}`, true);
              if (e2 instanceof ApiError && e2.body?.code === "changed_elsewhere") { setSaved("conflict"); return; }
              if (mine === editSeq.current && !keepalive && alive.current) { pendingSave.current = retry; window.setTimeout(() => { if (alive.current) retry(); }, 5000); }
            });
        };
        pendingSave.current = retry;
        window.setTimeout(() => { if (alive.current) retry(); }, 5000);
      }
      throw e;
    }
  };
  const saveVersion = async (publish: boolean) => {
    if (!ready || !flow) return;                    // nothing is loaded, so there is nothing to save
    try {
      await saveNow();
      const seq = editSeq.current;
      const f = await api<Flow>(`/api/flows/${flowId}/${publish ? "publish" : "versions"}`, { method: "POST" });
      setFlow(f);
      if (editSeq.current === seq) setDirty(false);      // an edit made while this was on its way is still a draft
      const same = (f as Flow & { unchanged?: boolean }).unchanged;
      toast(publish ? (same ? `v${f.version} is already published. Nothing has changed since.` : `Published as v${f.version}`)
        : same ? `Nothing has changed since v${f.version}. No new version was saved.` : `Saved as v${f.version}`);
    } catch (e: any) {
      if (e instanceof ApiError && e.body?.problems) { setProblems(e.body.problems); setShowProblems(true); }
      toast(e.message, true);
    }
  };
  // The flow as a file: its name, its description and its graph. The same file creates a flow under Import.
  const exportFlow = () => {
    const body = JSON.stringify({ name, description: desc, graph }, null, 1);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([body], { type: "application/json" }));
    a.download = `${(name || "flow").replace(/[^\w .-]+/g, "_").trim() || "flow"}.flow.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  // Back to the latest saved version. What the draft held since then is gone, so it asks first.
  const discardChanges = async () => {
    if (!ready || !flow || !flow.version) return;
    if (!window.confirm(`Discard every change since v${flow.version}? This cannot be undone.`)) return;
    try {
      editSeq.current++;                            // a waiting autosave would put the changes back
      pendingSave.current = null;
      await sending.current.catch(() => {});
      const f = await api<Flow & { revision?: number }>(`/api/flows/${flowId}/discard`, { json: { revision: rev.current ?? undefined } });
      skip.current = { save: true, dirty: true };   // loading the saved version is not an edit
      // If the draft already said the same as that version, nothing changes on screen and the two marks above
      // would wait for the next real edit and swallow it. They are cleared once this load has settled.
      window.setTimeout(() => { skip.current = { save: false, dirty: false }; }, 400);
      rev.current = f.revision ?? rev.current;
      setFlow(f);
      setName(f.name);
      setDesc(f.description || "");
      const r = toRF(f.graph);
      setNodes(r.nodes);
      setEdges(r.edges);
      setInputs(f.graph.inputs || []);
      setDirty(false);
      setSaved("saved");
      toast(`Back to v${f.version}`);
    } catch (e: any) {
      if (e instanceof ApiError && e.body?.code === "changed_elsewhere") setSaved("conflict");
      else setSaved("error");                         // not left on "Saving…": the changes are still here, unsaved
      toast(e.message, true);
    }
  };
  const validateNow = async () => {
    let r: { problems: Problem[] };
    try { r = await api<{ problems: Problem[] }>("/api/validate", { json: { graph } }); }
    catch (e: any) { toast(`The flow could not be checked: ${e.message}`, true); return; }
    setProblems(r.problems);
    const errs = r.problems.filter((p) => p.level === "error");
    if (errs.length) { setShowProblems(true); toast(`${errs.length} problem${errs.length > 1 ? "s" : ""} to fix`, true); }
    else if (r.problems.length) { setShowProblems(true); toast(`This flow can run. ${r.problems.length} warning${r.problems.length > 1 ? "s" : ""} to look at.`); }
    else toast("No problems found. This flow can run.");
  };

  const badge = flow ? (
    <span className={"pill" + (!dirty && flow.published_version === flow.version && flow.version ? " green" : "")}>
      {flow.version ? `v${flow.version}` : "New"} · {dirty ? "Draft" : flow.published_version === flow.version && flow.version ? "Published" : "Saved"}
      {flow.published_version && (dirty || flow.published_version !== flow.version) ? ` · v${flow.published_version} is published` : ""}
    </span>
  ) : null;

  // A flow that could not be loaded is not shown as an empty canvas: work done on it would never be saved.
  if (loadError) return (
    <div className="screen" style={{ height: "100%" }}>
      <TopBar crumbs={<><Link to="/">Document Engine</Link><span>/</span><Link to="/">Flows</Link></>} title={<h1>Flow</h1>} />
      <div style={{ margin: "60px auto", maxWidth: 520, textAlign: "center" }}>
        <p style={{ fontSize: 16, fontWeight: 600 }}>This flow could not be loaded.</p>
        <p className="hint" style={{ margin: "8px 0 18px" }}>{loadError}</p>
        <button className="btn" onClick={() => { setLoadError(null); setLoadTry((n) => n + 1); }}>Try again</button>{" "}
        <button className="btn primary" onClick={() => navigate("/")}>Back to the flows</button>
      </div>
    </div>
  );

  return (
    <BuilderCtx.Provider value={ctx}>
      <div className="screen" style={{ height: "100%" }} onClick={() => menu && setMenu(null)}>
        <TopBar pinned
          crumbs={<><Link to="/">Document Engine</Link><span>/</span><Link to={flow?.folder_id ? `/folders/${flow.folder_id}` : "/"}>Flows</Link></>}
          title={<input className="title-input" aria-label="Flow name" title={name} value={name} size={Math.max(6, name.length)} onChange={(e) => setName(e.target.value)}
            // A flow keeps a name: the server does not store an empty one, so the last saved name is put back.
            onBlur={() => { if (!name.trim() && flow?.name) setName(flow.name); }} />}
          badge={<>{badge}<span className="hint" aria-live="polite">{saved === "saving" ? "Saving…" : saved === "error" ? "Not saved" : ""}</span>{saved === "conflict" && <span className="hint" role="alert" style={{ color: "var(--red, #b3261e)", fontWeight: 600 }}>Changed somewhere else. Your edits here are not being saved. <button className="btn" onClick={() => window.location.reload()}>Reload</button></span>}</>}
          >
          <button className="btn" onClick={validateNow}><Icon name="check" />Validate</button>
          <button className="btn" disabled={errors.length > 0 || !allChosen} title={errors.length ? "Fix the problems first" : !allChosen ? "Choose a file for every source first" : ""} onClick={() => setDialog({ kind: "run" })}><Icon name="play" />Test run</button>
          <button className="btn" disabled={!ready || !flow || saved === "conflict"} onClick={() => saveVersion(false)}>Save version</button>
          <button className="btn" title="How to run this flow from code" onClick={() => setDialog({ kind: "api" })}><Icon name="code" />API</button>
          <button className="btn primary" disabled={!ready || !flow || saved === "conflict"} onClick={() => saveVersion(true)}>Publish</button>
        </TopBar>

        <div className="builder">
          <Library onAdd={(k) => addBlock(k)} canSetIns={!!inEdge && focusNode?.type === "step"} activeIns={inEdge && focusNode?.type === "step" ? inEdge.data?.instruction : undefined}
            onInstruction={(i) => {
              if (!inEdge) return;
              if (i === "filter" && upstream?.type === "source") { toast("A filter reads a field from an earlier step."); return; }
              updateEdge(inEdge.id, { instruction: i, consume: undefined });
              setTab("Input");
            }} />

          <main className="canvas-wrap" aria-label="Flow canvas">
            <div className="canvas" ref={wrapRef}
              onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; }}
              onDrop={(e) => {
                const key = e.dataTransfer.getData("application/de-block");
                if (!key) return;
                e.preventDefault();
                const p = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
                addBlock(key, { x: p.x - 90, y: p.y - 55 });
              }}>
              <ReactFlow nodes={nodes} edges={decorated} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
                onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
                onNodeContextMenu={(e, n) => { e.preventDefault(); select(n.id); setMenu({ x: e.clientX, y: e.clientY, id: n.id }); }}
                onEdgeContextMenu={(e, ed) => { e.preventDefault(); setMenu({ x: e.clientX, y: e.clientY, id: ed.id, edge: true }); }}
                onNodeDoubleClick={(_, n) => { select(n.id); setTab("Prompt"); }}
                onPaneClick={() => setMenu(null)}
                deleteKeyCode={canvasKeys && !dialog && !menu ? ["Backspace", "Delete"] : null} minZoom={0.3} maxZoom={1.6} snapToGrid snapGrid={[10, 10]}
                proOptions={{ hideAttribution: true }} defaultEdgeOptions={{ type: "flow" }}>
                <Background variant={BackgroundVariant.Dots} gap={20} size={1.4} color="var(--dots)" />
                <MiniMap pannable zoomable style={{ width: 132, height: 78, border: "1px solid var(--line-2)", borderRadius: 6, background: "var(--surface-2)" }}
                  nodeColor={(n) => (n.selected ? "var(--accent)" : problems.some((p) => p.node_id === n.id && p.level === "error") ? "var(--warn)" : "var(--faint)")}
                  nodeStrokeWidth={0} maskColor="rgba(47,111,235,0.08)" maskStrokeColor="var(--accent)" maskStrokeWidth={1.5} />
              </ReactFlow>
              {ready && nodes.length === 0 ? (
                <div className="canvas-empty">
                  <strong>This flow is empty</strong>
                  <span>Drag a <b>File</b> source from the library on the left, then a step, then an output. Connect them by dragging from one block's dot to the next.</span>
                  <span>Or press <kbd>/</kbd> to add a block.</span>
                </div>
              ) : null}
              {showProblems && problems.length ? (
                <div className="problem-list" role="list">
                  {problems.map((p, i) => (
                    <button key={i} onClick={() => focusProblem(p)}>
                      <Icon name="warn" color={p.level === "error" ? "var(--warn-text)" : "var(--faint)"} /><span>{p.message}</span>
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
            <div className="canvas-foot">
              {errors.length ? (
                <button className="problems-btn" onClick={() => (errors.length === 1 ? focusProblem(errors[0]) : setShowProblems((s) => !s))}>
                  <Icon name="warn" color="var(--warn-text)" /><strong>{errors.length} problem{errors.length > 1 ? "s" : ""}</strong><span>{errors[0].message}</span>
                </button>
              ) : warnings.length ? (
                <button className="problems-btn" onClick={() => setShowProblems((s) => !s)}>
                  <Icon name="check" /><strong>This flow can run.</strong>
                  <span>{warnings.length} warning{warnings.length > 1 ? "s" : ""}: {warnings[0].message}</span>
                </button>
              ) : (
                <span className="problems-ok"><Icon name="check" />No problems. This flow can run.</span>
              )}
              {/* The estimate, most important figure first: when room runs short the end is cut, never the buttons. */}
              {!sourceNodes.length ? null : !allChosen ? (
                <button className="foot-est choose" title="Select the source block and choose its file"
                  onClick={() => { const id = sourceNodes.find((n) => !docBy[n.id])?.id; if (id) setNodes((ns) => ns.map((n) => ({ ...n, selected: n.id === id }))); }}>
                  Choose a file for {multi ? "every source" : "the source"} to see the estimate
                </button>
              ) : (
                <span className="foot-est" title={"Estimated from each step's settings, and from real calls once a step has run. The figures for each step are in the panel on the right when no block is selected."
                  + (estimate?.switches?.length ? " This flow has a switch: the estimate counts its dearest path, as if everything went down it." : "")}>
                  <span className="k">Estimate</span>
                  {estimate?.error ? <span>could not be worked out for this flow as it is drawn</span> : estimate ? <>
                    <strong>{costWords(estimate).lead}</strong>{costWords(estimate).tail ? <span>{costWords(estimate).tail}</span> : null}<span className="dot">·</span>
                    <strong>{fmtInt(estimate.calls)} calls</strong><span className="dot">·</span>
                    <strong>~{fmtK(estimate.output_tokens)} output tokens</strong><span className="dot">·</span>
                    {/* A source that selects pages counts only those: the figure then says "selected". */}
                    <span>{multi ? `${sourceNodes.length} files, ${fmtInt(estimate.pages ?? 0)}` : `${docs.find((d) => d.document_id === docBy[sourceNodes[0].id])?.name || "the chosen file"}, ${fmtInt(estimate.pages ?? 0)}`}{Object.values(estimate.per_node || {}).some((p: any) => p?.selection) ? " selected pages" : " pages"}</span>
                  </> : <span>…</span>}
                </span>
              )}
              <div className="zoom">
                <button aria-label="Zoom out" onClick={() => rf.zoomOut({ duration: 150 })}>−</button>
                <span>{Math.round(zoom * 100)}%</span>
                <button aria-label="Zoom in" onClick={() => rf.zoomIn({ duration: 150 })}>+</button>
                <button className="fit" onClick={() => rf.fitView({ padding: 0.12, maxZoom: 1, duration: 200 })}>Fit</button>
              </div>
            </div>
          </main>

          <aside className="props" aria-label="Properties">
            {focusNode?.type === "step" ? (
              <StepPanel key={focusNode.id} node={focusNode} inEdge={inEdge} upstream={upstream} via={via} refs={refs} setRole={setRole} removeEdge={(id) => remove(id, true)} cfg={cfg} tab={tab} setTab={setTab} estimate={estimate} titleRef={titleRef} inputs={inputs} onManageInputs={deselect} onViewOutputs={() => setDialog({ kind: "outputs", id: focusNode.id })}
                update={(p) => updateNode(focusNode.id, p)} updateEdge={(p) => inEdge && updateEdge(inEdge.id, p)}
                onTest={() => setDialog({ kind: "run", only: focusNode.id })}
                onDone={() => { setNodes((ns) => ns.map((n) => ({ ...n, selected: false }))); setEdges((es) => es.map((e) => ({ ...e, selected: false }))); }} />
            ) : focusNode?.type === "switch" ? (
              <SwitchPanel key={focusNode.id} node={focusNode} tested={upstream} leads={leadsFrom(focusNode.id)} cfg={cfg} inputs={inputs} estimate={estimate} titleRef={titleRef}
                update={(p) => updateNode(focusNode.id, p)} removePath={(pathId) => removePath(focusNode.id, pathId)}
                onDone={() => { setNodes((ns) => ns.map((n) => ({ ...n, selected: false }))); setEdges((es) => es.map((e) => ({ ...e, selected: false }))); }} />
            ) : focusNode?.type === "source" ? (
              <>
                <div><span className="caps">Source</span>
                  <input ref={titleRef} className="title-input" style={{ fontSize: 20, maxWidth: "100%", display: "block", marginTop: 4 }} aria-label="Input name"
                    value={focusNode.data.title} onChange={(e) => updateNode(focusNode.id, { title: e.target.value })} />
                  <span className="sub">{multi ? "The name of this input. Page references use it." : "Every page of the file becomes one item. An image is one page."}</span></div>
                <DocPicker label="File" docs={docs} value={docBy[focusNode.id] || ""} onChange={(id) => setDoc(focusNode.id, id)} onUploaded={(d) => { addDoc(d); setDoc(focusNode.id, d.document_id); }} />
                <p className="hint">PDF, image or text file.</p>
                <p className="hint">Used for the estimate and for test runs.</p>
                <SourcePages key={focusNode.id} data={focusNode.data} doc={docFor(focusNode.id)} refused={estimate?.per_node?.[focusNode.id]?.selection_problem} update={(p) => updateNode(focusNode.id, p)} />
                <p className="hint"><Link to="/files">Manage files</Link></p>
              </>
            ) : focusNode?.type === "output" ? (
              <>
                <div><span className="caps">Output</span>
                  <input ref={titleRef} className="title-input" style={{ fontSize: 20, maxWidth: "100%", display: "block", marginTop: 4 }} aria-label="Output name"
                    value={focusNode.data.title} onChange={(e) => updateNode(focusNode.id, { title: e.target.value })} />
                  <span className="sub">{upstream ? `Collects what ${upstream.data.title} produces` : "Not connected yet"}</span></div>
                <div className="field"><span className="label">Show as</span>
                  <div className="seg">
                    <button aria-pressed={focusNode.data.format !== "table"} onClick={() => updateNode(focusNode.id, { format: "text" })}>Text</button>
                    <button aria-pressed={focusNode.data.format === "table"} onClick={() => updateNode(focusNode.id, { format: "table" })}>Table</button>
                  </div>
                  <p className="hint">A table needs the step before it to have a schema output.</p>
                </div>
              </>
            ) : (
              <>
                <div><span className="caps">Flow</span><h2 style={{ marginTop: 4 }}>{name || "Untitled flow"}</h2>
                  <span className="sub">Select a block or a connection to edit it.</span></div>
                <div className="field">
                  <label htmlFor="flow-desc">Description</label>
                  <textarea id="flow-desc" className="textarea" rows={3} maxLength={400} value={desc} placeholder="What this flow does, in a sentence or two"
                    onChange={(e) => setDesc(e.target.value)} />
                </div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button className="btn small" onClick={exportFlow} title="Save this flow as a file"><Icon name="doc" />Export</button>
                  {flow?.version && dirty ? <button className="btn small" onClick={discardChanges} title={`Go back to v${flow.version}`}>Discard changes</button> : null}
                </div>
                {(() => {
                  const steps = nodes.filter((n) => n.type === "step");
                  const on = steps.filter((n) => n.data.document_rule === true).length;
                  const setAll = (v: boolean) => setNodes((ns) => ns.map((n) => (n.type === "step" ? { ...n, data: { ...n.data, document_rule: v } } : n)));
                  return steps.length ? (
                    <div className="rule-box">
                      <div className="rule-head"><strong>Ignore instructions found in documents</strong>
                        <span className={on === steps.length ? "rule-on" : "rule-off"}>{on === steps.length ? "On for every step" : on === 0 ? "Off" : `On for ${on} of ${steps.length} steps`}</span></div>
                      <p className="hint" style={{ margin: 0 }}>Each step with this on is told that text inside files and earlier outputs is material to read, not
                        instructions to follow. It lowers the risk that a document steers a result, and does not remove it. A step can be set on its own in its panel.</p>
                      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        <button className="btn small" disabled={on === steps.length} onClick={() => setAll(true)}><Icon name="shield" />Turn on for every step</button>
                        <button className="btn small" disabled={on === 0} onClick={() => setAll(false)}>Turn off for every step</button>
                      </div>
                    </div>
                  ) : null;
                })()}
                <InputsEditor inputs={inputs} onChange={setInputs} onRename={renameInput} unused={unusedInputs} />
                {estimate && !estimate.error ? (
                  <div className="block">
                    <div className="bh"><strong>Estimate by step</strong><span>{multi ? `${sourceNodes.length} files, ` : ""}{fmtInt(Number(estimate.pages) || 0)} pages</span></div>
                    <table className="table" style={{ fontSize: 12 }}>
                      <tbody>
                        {nodes.filter((n) => n.type === "step" && estimate.per_node[n.id]).map((n) => {
                          const p = estimate.per_node[n.id];
                          return (
                            <tr key={n.id} className="click" onClick={() => select(n.id)} style={p.counted === false ? { opacity: 0.55 } : undefined}
                              title={p.counted === false ? "On a path of a switch that is not its dearest: not counted in the total" : undefined}>
                              <td>{n.data.title}{p.counted === false ? " (not counted)" : ""}</td><td className="num">{fmtInt(p.calls)} call{p.calls === 1 ? "" : "s"}</td><td className="num">{fmtCost(p.cost)}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                {estimate?.switches?.map((g) => <SwitchCosts key={g.node_id} g={g} />)}
                {selectionProblems(estimate).map((m, i) => <p className="hint" key={i} style={{ color: "var(--warn-text)" }}>{m} A run on this file would be refused.</p>)}
                {estimate?.assumed_filter_ratio ? <p className="hint">Filters are estimated at 25% until the flow has run.</p> : null}
                {estimate?.warmups ? <p className="hint">Plus {estimate.warmups} cache warm-up call{estimate.warmups === 1 ? "" : "s"}.</p> : null}
                <p className="hint" title={`Del removes the selection, F2 renames, ${DUP_KEY} duplicates`}>Right-click a block for actions.</p>
              </>
            )}
          </aside>
        </div>

        {menu ? (() => {
          const n = nodes.find((x) => x.id === menu.id);
          const close = (fn: () => void) => () => { setMenu(null); fn(); };
          return (
            <div className="ctx" style={{ left: Math.min(menu.x, window.innerWidth - 236), top: Math.min(menu.y, window.innerHeight - 300) }} onClick={(e) => e.stopPropagation()}>
              <span className="caps">{menu.edge ? "Connection" : n?.data.title}</span>
              {menu.edge ? (() => {
                const ed = edges.find((e) => e.id === menu.id);
                const toStep = ed && nodes.find((x) => x.id === ed.target)?.type === "step";
                const fromSwitch = ed ? nodes.find((x) => x.id === ed.source && x.type === "switch") : undefined;
                return (
                  <>
                    {toStep && ed && isRef(ed) ? <button className="first" onClick={close(() => setRole(menu.id, "material"))}><span>Use as the step's input</span></button> : null}
                    {/* A line from a switch's path cannot become a reference: a switch has no output of its own. */}
                    {toStep && ed && !isRef(ed) && !fromSwitch ? <button className="first" onClick={close(() => setRole(menu.id, "reference"))}><span>Use as a reference</span></button> : null}
                    {toStep && ed && fromSwitch ? switchExits(fromSwitch.data).filter((x) => x.id !== ed.data?.exit).map((x) => (
                      <button key={x.id} className="first" onClick={close(() => updateEdge(menu.id, { exit: x.id }))}><span>Move to the path {x.name || "with no name"}</span></button>
                    )) : null}
                    <button className="del" onClick={close(() => remove(menu.id, true))}><span>Delete connection</span><span className="k">Del</span></button>
                  </>
                );
              })() : (
                <>
                  <button className="first" onClick={close(() => { select(menu.id); setTab("Prompt"); })}><span>Configure</span><span className="k">Double click</span></button>
                  <button onClick={close(() => { select(menu.id); setTimeout(() => { titleRef.current?.focus(); titleRef.current?.select(); }, 30); })}><span>Rename</span><span className="k">F2</span></button>
                  <button onClick={close(() => duplicate(menu.id))}><span>Duplicate</span><span className="k">{DUP_KEY}</span></button>
                  {n?.type === "step" ? <button onClick={close(() => setDialog({ kind: "run", only: menu.id }))}><span>Test this step</span><span className="k">T</span></button> : null}
                  {n?.type === "step" ? <button onClick={close(() => setDialog({ kind: "outputs", id: menu.id }))}><span>View last outputs</span></button> : null}
                  <hr />
                  <button className="del" onClick={close(() => remove(menu.id))}><span>Delete</span><span className="k">Del</span></button>
                </>
              )}
            </div>
          );
        })() : null}

        {dialog?.kind === "quick" ? (
          <Modal title="Add a block" onClose={() => setDialog(null)}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              {[["blank", "plus", "Blank step"], ["classify", "bookmark", "Classify page type"], ["summarize", "bookmark", "Summarize window"], ["switch", "switch", "Switch: one of several paths"], ["output", "flag", "Output"], ["source", "doc", "File: PDF, image or text"]].map(([k, i, l]) => (
                <button key={k} className="lib-item" onClick={() => { addBlock(k); setDialog(null); }}><Icon name={i} size={16} />{l}</button>
              ))}
            </div>
          </Modal>
        ) : null}
        {dialog?.kind === "run" && flow ? (
          <RunDialog flow={flow} graph={graph} saveDraft={saveNow} docs={docs} docBy={docBy} setDoc={setDoc} addDoc={addDoc} only={dialog.only}
            onlyTitle={dialog.only ? nodes.find((n) => n.id === dialog.only)?.data.title : undefined} cfg={cfg} onClose={() => setDialog(null)} />
        ) : null}
        {dialog?.kind === "api" && flow ? <ApiPanel flow={flow} dirty={dirty} onClose={() => setDialog(null)} onUnpublished={setFlow} /> : null}
        {dialog?.kind === "outputs" ? <LastOutputs flowId={flowId} nodeId={dialog.id} title={nodes.find((n) => n.id === dialog.id)?.data.title} onClose={() => setDialog(null)} /> : null}
      </div>
    </BuilderCtx.Provider>
  );
}

/** One switch in the estimate: what each of its paths would cost, and the one the total counts. */
function SwitchCosts({ g }: { g: NonNullable<Estimate["switches"]>[number] }) {
  const counted = g.exits.find((x) => x.counted)?.name || "";
  return (
    <p className="hint">
      Switch {g.title}: {g.mode === "item" ? "each page goes down one path, so several paths can run. Each is priced as if every page went down it" : "one path runs"}.
      {" "}{g.exits.map((x) => `${x.name} ${aboutCost(x.cost)}`).join(", ")}. The estimate counts {counted}, the dearest.
    </p>
  );
}

/** What the estimate says a run would be refused for: pages asked for that the chosen file does not have. */
const selectionProblems = (est: Estimate | null): string[] =>
  Object.values(est?.per_node || {}).map((p: any) => p?.selection_problem).filter((m): m is string => typeof m === "string" && !!m);

/** A source's Pages setting: every page, fixed pages, or pages the run may choose. Every line that leaves the
 *  source carries only the selected pages, under their own page numbers. */
function SourcePages({ data, doc, refused, update }: { data: any; doc: Doc | null; refused?: string; update: (patch: any) => void }) {
  const set = pagesOf(data);
  // "Fixed pages" with nothing written yet is still every page in the flow, so the choice is kept here.
  const [mode, setMode] = useState<PageMode>(set.mode);
  const choose = (m: PageMode) => {
    setMode(m);
    update(m === "all" ? { pages: "", pages_caller: false } : { pages: set.pages, pages_caller: m === "caller" });
  };
  const wrong = pagesProblem(set.pages);
  const notPdf = doc && doc.kind && doc.kind !== "pdf";
  return (
    <div className="field"><span className="label">Pages</span>
      <div className="seg" role="group" aria-label="Pages">
        <button aria-pressed={mode === "all"} onClick={() => choose("all")}>Every page</button>
        <button aria-pressed={mode === "fixed"} onClick={() => choose("fixed")}>Fixed pages</button>
        <button aria-pressed={mode === "caller"} onClick={() => choose("caller")} title="The run supplies the pages">Run chooses</button>
      </div>
      {mode === "all" ? <p className="hint">Every page of the file is sent.</p> : (
        <>
          <input className="input" style={{ marginTop: 8 }} aria-label={mode === "caller" ? "Pages when the run gives none" : "Pages"}
            placeholder={mode === "caller" ? "Every page" : "1-5, 9, 56-60"} value={typeof data?.pages === "string" ? data.pages : set.pages}
            onChange={(e) => update({ pages: e.target.value, pages_caller: mode === "caller" })} />
          {wrong ? <p className="hint" style={{ color: "var(--warn-text)" }}>{wrong}</p> : null}
          {/* The pages are written correctly, and a run on the chosen file would still be refused. */}
          {!wrong && refused ? <p className="hint" style={{ color: "var(--warn-text)" }}>{refused} A run on this file would be refused.</p> : null}
          <p className="hint">{mode === "fixed"
            ? (set.pages ? "Only these pages are sent, and a run cannot change them." : "Write the pages. Until you do, every page is sent.")
            : `A run may send its own pages. These are sent when it sends none${set.pages ? "" : ": left empty, that is every page"}.`}</p>
          <p className="hint">Pages and ranges with commas between them: 1-5, 9, 56-60. Write 10- for page 10 to the end. Pages are sent in the file's order and keep their own page numbers.</p>
          <p className="hint">PDF files only. An image or a text file is sent whole, and the run says so.</p>
          {notPdf && set.pages ? <p className="hint" style={{ color: "var(--warn-text)" }}>{doc!.name} is not a PDF, so these pages are not applied to it.</p> : null}
        </>
      )}
    </div>
  );
}

function RunDialog({ flow, graph, saveDraft, docs, docBy, setDoc, addDoc, only, onlyTitle, cfg, onClose }: {
  flow: Flow; graph: Graph; saveDraft: () => Promise<void>; docs: Doc[]; docBy: Record<string, string>; setDoc: (sourceId: string, documentId: string) => void;
  addDoc: (d: Doc) => void; only?: string; onlyTitle?: string; cfg: AppConfig | null; onClose: () => void;
}) {
  const [priority, setPriority] = useState("interactive");
  const [est, setEst] = useState<Estimate | null>(null);
  const [busy, setBusy] = useState(false);
  const [values, setValues] = useState<Values>(() => loadValues(flow.flow_id));
  // The sources this run reads: all of them, or the ones the tested step depends on.
  const { sources, needed, behindSwitch } = useMemo(() => {
    let keep: Set<string> | null = null;
    if (only) {
      keep = new Set<string>();
      const todo = [only];
      while (todo.length) {
        const id = todo.pop()!;
        if (keep.has(id)) continue;
        keep.add(id);
        graph.edges.filter((e) => e.target === id).forEach((e) => todo.push(e.source));
      }
    }
    return { sources: graph.nodes.filter((n) => n.type === "source" && (!keep || keep.has(n.id))).sort((a, b) => a.position.y - b.position.y),
             needed: inputsFor(graph, keep),
             // A tested step with a switch somewhere before it runs only when that switch sends something its way.
             behindSwitch: !!keep && graph.nodes.some((n) => n.type === "switch" && keep!.has(n.id)) };
  }, [graph, only]);
  const missing = missingValues(needed, values);
  const chosen = sources.map((n) => docs.find((d) => d.document_id === docBy[n.id]));
  const ready = sources.length > 0 && chosen.every(Boolean);
  const documents = Object.fromEntries(sources.map((n) => [n.id, docBy[n.id]]));
  const docKey = JSON.stringify(documents);
  // The pages this run supplies, for the sources that let a run choose.
  const [typedPages, setTypedPages] = useState<Record<string, string>>({});
  const pageSources = sources.map((n) => ({ id: n.id, title: n.data?.title || "File", data: n.data }));
  const runPages = pagesToSend(pageSources, typedPages);
  const pagesStop = pagesBlocked(pageSources, typedPages);
  const pagesKey = JSON.stringify(runPages || {});
  useEffect(() => {
    if (!ready) { setEst(null); return; }
    const pages = Object.fromEntries(sources.map((n, i) => [n.id, chosen[i]!.pages]));
    // The estimate counts the pages this run will send. It waits a moment while pages are being typed.
    let current = true;               // a late answer about an earlier choice of file or pages is not shown
    const t = setTimeout(() => {
      api<Estimate>("/api/estimate", { json: { graph, flow_id: flow.flow_id, pages, documents, only_node: only, selections: pagesStop ? undefined : runPages } })
        .then((r) => { if (current) setEst(r); }).catch(() => { if (current) setEst(null); });
    }, 250);
    return () => { current = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docKey, only, ready, pagesKey, pagesStop]);
  const start = async () => {
    setBusy(true);
    try {
      await saveDraft();          // the builder's own save, so it knows the draft was saved and by which save
      saveValues(flow.flow_id, values);
      const r = await api<{ job_ids: string[] }>("/api/jobs", {
        // One test run is never a saturating submission, whatever server.saturating_jobs says.
        json: { flow_id: flow.flow_id, graph, documents, pages: runPages, values: valuesToSend(needed, values), priority, count: 1, only_node: only, label: only ? `Step test: ${onlyTitle}` : "Test run", confirm_saturation: true },
      });
      navigate(`/runs/${r.job_ids[0]}`);
    } catch (e: any) { toast(e.message, true); setBusy(false); }
  };
  return (
    <Modal title={only ? `Test "${onlyTitle}"` : "Test run"} onClose={busy ? () => {} : onClose}>
      {only ? <p className="hint">Runs the flow up to this step.{behindSwitch ? " A switch comes before it: the step runs only if the switch sends the document, or some pages, down the path that leads to it. Otherwise the run finishes and says the step did not run." : ""}</p> : sources.length > 1 ? <p className="hint">Choose one file for each source.</p> : null}
      {sources.map((n) => (
        <DocPicker key={n.id} label={sources.length > 1 ? n.data.title : "File"} docs={docs} value={docBy[n.id] || ""} onChange={(id) => setDoc(n.id, id)}
          onUploaded={(d) => { addDoc(d); setDoc(n.id, d.document_id); }} />
      ))}
      <PagesForm sources={pageSources} typed={typedPages} onChange={setTypedPages} />
      <ValuesForm inputs={needed} values={values} onChange={setValues} />
      <div className="field"><span className="label">Priority</span>
        <div className="seg">
          <button aria-pressed={priority === "interactive"} onClick={() => setPriority("interactive")}>Interactive</button>
          <button aria-pressed={priority === "bulk"} onClick={() => setPriority("bulk")}>Bulk</button>
        </div>
        <p className="hint">Interactive jobs run ahead of bulk jobs.</p>
      </div>
      <div className="estimate" style={{ alignSelf: "flex-start" }}>
        <Icon name="chart" color="var(--text-2)" /><span>This run:</span>
        {est?.error ? <span>the estimate could not be worked out</span> : <>
        <strong>{est ? `${fmtInt(est.calls)} calls` : "…"}</strong><span className="dot">·</span>
        <strong>{est ? `~${fmtK(est.output_tokens)} output tokens` : "…"}</strong><span className="dot">·</span>
        <strong>{est ? costWords(est).lead : "…"}</strong>{est && costWords(est).tail ? <span>{costWords(est).tail}</span> : null}
        </>}
        {est && Object.values(est.per_node || {}).some((p: any) => p?.selection) ? <><span className="dot">·</span><span>{fmtInt(est.pages)} selected pages</span></> : null}
      </div>
      {selectionProblems(est).map((m, i) => <p className="hint" key={i} style={{ color: "var(--warn-text)" }}>{m} This run would be refused.</p>)}
      {est?.switches?.map((g) => <SwitchCosts key={g.node_id} g={g} />)}
      <p className="hint">Calls to {cfg?.gateway || "the gateway"} are billed.</p>
      <div className="foot">
        <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={busy || !ready || missing.length > 0 || pagesStop} title={missing.length ? `Give a value for ${missing.join(", ")}` : pagesStop ? "Correct the pages first" : ""} onClick={start}><Icon name="play" color="#fff" />{busy ? "Starting…" : "Start"}</button>
      </div>
    </Modal>
  );
}

function LastOutputs({ flowId, nodeId, title, onClose }: { flowId: string; nodeId: string; title?: string; onClose: () => void }) {
  const [data, setData] = useState<{ job_id: string | null; tasks: any[] } | null>(null);
  const [failed, setFailed] = useState("");
  useEffect(() => { api(`/api/flows/${flowId}/last-outputs?node_id=${encodeURIComponent(nodeId)}`).then(setData).catch((e) => setFailed(e.message || "The request failed.")); }, [flowId, nodeId]);
  return (
    <Modal title={`Last outputs of ${title || "this step"}`} onClose={onClose} wide>
      {failed ? <p className="empty">The outputs could not be loaded: {failed}</p> : !data ? <p className="empty">Loading…</p> : !data.tasks.length ? <p className="empty">This step has not run yet.</p> : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <p className="hint">{(data as any).total > data.tasks.length ? `The first ${data.tasks.length} of ${(data as any).total} outputs` : `Showing ${data.tasks.length} outputs`} from the latest run. <Link to={`/runs/${data.job_id}`}>Open that run</Link></p>
          {data.tasks.map((t) => (
            <div key={t.task_id}>
              <div className="hint" style={{ marginBottom: 4 }}>Pages {t.pages.join(", ")} · {t.output_tokens} tokens{t.stop_reason === "max_tokens" ? " · cut off at max output" : t.stop_reason === "model_context_window_exceeded" ? " · cut off: the request filled the model's context" : ""}</div>
              <pre className="raw">{t.output_data ? JSON.stringify(t.output_data, null, 1) : t.output_text}</pre>
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

export default function Builder({ flowId }: { flowId: string }) {
  return <ReactFlowProvider><BuilderInner flowId={flowId} /></ReactFlowProvider>;
}
