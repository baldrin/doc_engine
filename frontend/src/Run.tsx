import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  Background, BackgroundVariant, BaseEdge, Edge, EdgeLabelRenderer, EdgeProps, getBezierPath, Handle, Node, NodeProps,
  Position, ReactFlow, ReactFlowProvider,
} from "@xyflow/react";
import {
  api, AppConfig, EngineEvent, feederId, fmtClock, fmtCost, fmtInt, fmtK, fmtSecs, fmtWhen, Job, modelLabel, modeWords,
  navigate, pageCount, pageRanges, Quota, QuotaModel, switchExits, SwitchRecord, upgradeGraph, useConfig,
} from "./lib";
import { Icon, Link, Modal, PathPages, toast, TopBar } from "./ui";

// ---------------------------------------------------------------- state built from events

interface NState {
  state: "idle" | "run" | "done" | "failed" | "skipped";
  /** Why it did not run: it is behind a path its switch did not take or sent no pages down, its Filter kept
   *  nothing, or what it works through did not run. In a run that failed, for a switch that had not decided and
   *  the blocks behind it: the step that really failed, and its error. */
  reason?: string;
  /** For a switch: what it decided. */
  sw?: SwitchRecord;
  total: number;
  done: number;
  inflight: number;
  kept: number | null;
  itemsIn: number | null;
  tokens: number;
  instruction: string | null;
  window?: number;
  overlap?: number;
}
interface FeedItem { id: string; t: number; text: string; color: string }
interface Rate { t: number; model: string; out: number; inp: number }
interface RState {
  nodes: Record<string, NState>;
  feed: FeedItem[];
  rates: Rate[];
  calls: number;
  planned: number;
  rejections: number;
  inflight: number;
  job: string;
  error: string | null;
  t0: number;
  last: number;
  end: number | null;
  lastId: number;
}
// Theme colours (styles.css). Use mix() where a hex alpha suffix would have been used.
const C = { blue: "var(--blue)", teal: "var(--teal)", orange: "var(--orange)", green: "var(--green)", purple: "var(--purple)", red: "var(--red)" };
const mix = (color: string, pct: number) => `color-mix(in srgb, ${color} ${pct}%, transparent)`;

function initial(job: Job): RState {
  const nodes: Record<string, NState> = {};
  for (const n of job.graph?.nodes || []) {
    nodes[n.id] = { state: "idle", total: 0, done: 0, inflight: 0, kept: null, itemsIn: null, tokens: 0, instruction: null };
  }
  const t0 = new Date(job.submitted_at).getTime() / 1000;
  return { nodes, feed: [], rates: [], calls: 0, planned: 0, rejections: 0, inflight: 0, job: "queued", error: null, t0, last: t0, end: null, lastId: 0 };
}

function apply(s: RState, ev: EngineEvent, titles: Record<string, string>): RState {
  const t = new Date(ev.ts).getTime() / 1000;
  const d = ev.data || {};
  const nid = ev.node_id || "";
  const title = titles[nid] || "Step";
  const nodes = { ...s.nodes };
  const n: NState | undefined = nodes[nid] ? { ...nodes[nid] } : undefined;
  const out: RState = { ...s, nodes, last: Math.max(s.last, t), lastId: Math.max(s.lastId, ev.event_id) };
  const say = (text: string, color: string) => { out.feed = [{ id: `${ev.event_id}`, t, text, color }, ...s.feed].slice(0, 40); };
  switch (ev.kind) {
    case "job_submitted":
      say(`Job submitted · ${d.pages} pages · ${d.priority}`, C.blue);
      // What the run says about its pages: a range trimmed to the file's length, or a setting not applied.
      for (const note of (d.notes as string[] | undefined) || []) out.feed = [{ id: `${ev.event_id}n${out.feed.length}`, t, text: note, color: C.orange }, ...out.feed].slice(0, 40);
      break;
    case "job_started":
      out.job = "running";
      break;
    case "step_planned":
      if (n) {
        n.total = d.tasks; n.instruction = d.instruction; n.window = d.window; n.overlap = d.overlap;
        if (d.kept != null) n.kept = d.kept;
        // Calls that warm the prompt cache are not counted, here or in Calls done: Activity and the public
        // endpoint count a job's calls the same way.
        out.planned = s.planned + d.tasks;
        if (d.tasks > 0) say(`${title} · ${fmtInt(d.tasks)} ${d.tasks === 1 ? "task" : "tasks"} scheduled`, C.blue);
      }
      break;
    case "filter_applied":
      if (n) { n.kept = d.kept; say(`Filter · ${d.kept} kept (${d.rule})`, C.orange); }
      break;
    case "task_admitted":
      out.inflight = s.inflight + 1;
      if (out.job === "queued") out.job = "running";
      if (n) {
        n.inflight += 1;
        if (n.state === "idle") n.state = "run";
        if (d.kind === "warmup") say(`${title} · warming the prompt cache`, C.purple);
      }
      break;
    case "task_progress":
      if (n) n.tokens = d.tokens;
      break;
    case "task_done":
      out.inflight = Math.max(0, s.inflight - 1);
      if (d.kind !== "warmup") out.calls = s.calls + 1;
      // Only the last minute is ever read, so older entries are dropped: the list stays short however long the run.
      out.rates = [...(s.rates.length && s.rates[0].t <= t - 60 ? s.rates.filter((r) => r.t > t - 60) : s.rates),
        { t, model: ev.model || "", out: d.output_tokens || 0, inp: (d.input_tokens || 0) + (d.cache_write || 0) }];
      if (n) {
        n.inflight = Math.max(0, n.inflight - 1);
        if (d.kind === "warmup") say(`${title} · cache is warm`, C.purple);
        else {
          n.done += 1;
          n.tokens = d.output_tokens || n.tokens;
          const pg = d.pages?.length ? (d.pages.length === 1 ? `page ${d.pages[0]}` : `pages ${pageRanges(d.pages)}`) : "";
          const extra = d.summary ? ` · ${d.summary}` : d.truncated ? " · cut off at max output" : pg && n.total > 1 ? " done" : "";
          say(`${title}${pg && n.total > 1 ? ` · ${pg}` : ""}${extra || (n.total === 1 ? ` · ${fmtInt(d.output_tokens)} tokens` : "")}`, d.truncated ? C.orange : INS(n.instruction));
        }
      }
      break;
    case "task_rejected":
      out.inflight = Math.max(0, s.inflight - 1);
      out.rejections = s.rejections + 1;
      if (n) n.inflight = Math.max(0, n.inflight - 1);
      say(`Gateway rejected a call (${d.limit_type || "limit"}) · ${modelName(ev.model)} paused ${d.hold_s ?? 1} s`, C.red);
      break;
    case "task_retry":
      out.inflight = Math.max(0, s.inflight - 1);
      if (n) n.inflight = Math.max(0, n.inflight - 1);
      say(`${title} · retrying${d.delay_s ? ` in ${d.delay_s} s` : ""} (${d.error || d.outcome})`, C.orange);
      break;
    case "task_failed":
      out.inflight = Math.max(0, s.inflight - 1);
      if (n) { n.inflight = Math.max(0, n.inflight - 1); if (d.kind !== "warmup") n.state = "failed"; }
      say(`${title} · ${d.kind === "warmup" ? "warm-up failed, continuing without the cache" : d.error || "failed"}`, C.red);
      break;
    case "task_recovered":
      out.inflight = Math.max(0, s.inflight - 1);
      if (n) n.inflight = Math.max(0, n.inflight - 1);
      say(`${title} · a lost call was returned to the queue`, C.orange);
      break;
    case "switch_decided":
      if (n) {
        const rec = d as SwitchRecord;
        n.state = "done"; n.sw = rec;
        if (rec.mode === "item") say(`${title} · ${(rec.paths || []).filter((x) => x.items).map((x) => `${x.name}: ${pageCount(x.items || 0)}`).join(", ") || "no pages to sort"}`, SWITCH);
        else say(`${title} · took the path ${rec.taken?.name || ""}${rec.why ? `: ${rec.why}` : ""}`, SWITCH);
      }
      break;
    case "step_skipped":
      if (n) {
        n.state = "skipped"; n.reason = d.reason;
        // A step whose Filter kept nothing says so itself; what follows it is only marked.
        const first = !!d.filter || !/ did not run/.test(String(d.reason || "").split(", because ")[0]);
        // A switch that could not test its rules says so. A switch's choice is said once, by each step on a
        // path it did not take; what follows those steps is only marked.
        if (d.switch && first) say(`${title} · took no path: ${d.reason}`, C.orange);
        else if (!d.output && first) say(`${title} · not run: ${d.reason}`, C.orange);
      }
      break;
    case "step_failed":
      // The run failed before this switch could decide. It and the blocks behind its paths are failed, and each
      // holds the step that really failed. The switch says it once; the blocks behind it are only marked.
      if (n) {
        n.state = "failed"; n.reason = d.reason;
        if (d.switch) say(`${title} · ${String(d.reason || "did not run").replace(/^D/, "d")}`, C.red);
      }
      break;
    case "step_done":
      if (n) {
        n.state = "done";
        if (d.source) { n.total = d.items; n.done = d.items; say(`${title} loaded · ${d.items} page${d.items === 1 ? "" : "s"}`, C.blue); }
        else if (d.output) say(`${title} · ready`, C.green);
        else if (d.items > 0) say(`${title} · all ${fmtInt(d.tasks ?? d.items)} done`, C.green);
        else say(`${title} · nothing to do`, C.green);
        if (d.items != null) n.itemsIn = n.itemsIn ?? d.items;
      }
      break;
    case "job_done":
      out.job = "done"; out.end = t;
      say(`Run complete · ${d.rejections ?? out.rejections} rejections`, C.green);
      break;
    case "job_failed":
      out.job = "failed"; out.end = t; out.error = d.error;
      say(`Run failed · ${d.error}`, C.red);
      break;
    case "job_cancelled":
      out.job = "cancelled"; out.end = t; out.error = "Cancelled";
      say("Run cancelled", C.orange);
      break;
  }
  if (n) nodes[nid] = n;
  if (ev.kind === "job_failed" || ev.kind === "job_cancelled") {
    // Calls still in flight when a run ends are discarded and send no event of their own.
    out.inflight = 0;
    for (const id of Object.keys(nodes)) {
      const x = nodes[id];
      if (x.inflight || x.state === "run") nodes[id] = { ...x, inflight: 0, state: x.state === "run" ? "idle" : x.state };
    }
  }
  return out;
}
const INS = (i: string | null) => (i === "reduce" ? C.teal : i === "filter" ? C.orange : C.blue);
const SWITCH = "var(--ins-switch)";
const modelName = (m: string | null) => (m ? m[0].toUpperCase() + m.slice(1) : "model");

// ---------------------------------------------------------------- canvas

interface RunCtxT {
  st: RState; cfg: AppConfig | null; docName: string; pages: number; docs: NonNullable<Job["documents"]>; multi: boolean;
  /** For each switch, the step before it: the step whose data the lines leaving the switch carry. */
  tested: Record<string, string>;
  /** For each switch, the names of its paths by id. */
  exits: Record<string, Record<string, string>>;
}
const RunCtx = createContext<RunCtxT | null>(null);

function RunNode({ id, type, data }: NodeProps<Node<any>>) {
  const ctx = useContext(RunCtx)!;
  const n = ctx.st.nodes[id] || { state: "idle", total: 0, done: 0, inflight: 0, tokens: 0, instruction: null };
  const inEdgeIns = n.instruction;
  const color = type === "source" ? C.blue : type === "output" ? C.green : INS(inEdgeIns);
  const single = type === "step" && n.total === 1;
  const pct = n.state === "done" ? 100 : type !== "step" ? 0
    : single ? Math.min(95, (n.tokens / Math.max(1, data.expected_output || data.max_tokens * 0.6)) * 100)
    : n.total ? (n.done / n.total) * 100 : 0;
  const status = n.state === "idle" ? "Waiting"
    : n.state === "skipped" ? "Not run"
    : n.state === "failed" ? "Failed"
    : type === "source" ? "Ready"
    : type === "output" ? (n.state === "done" ? "Ready" : "Saving")
    : n.state === "done" ? (n.total === 0 ? "Skipped" : `${fmtInt(n.done)} done`)
    : single ? (n.tokens ? `${fmtInt(n.tokens)} tok` : "Working") : `${fmtInt(n.done)} / ${fmtInt(n.total)}`;
  const sColor = n.state === "idle" ? "var(--faint)" : n.state === "skipped" ? C.orange : n.state === "done" ? C.green : n.state === "failed" ? C.red : color;
  return (
    <div className={`rnode t-${type} ${n.state}`} title={n.state === "skipped" ? `Not run: ${n.reason || ""}` : n.state === "failed" && n.reason ? `Failed. ${n.reason}` : undefined} style={{ ["--c" as any]: color, ["--g" as any]: mix(color, 40) }}>
      {type !== "source" ? <Handle type="target" position={Position.Left} className="rport" isConnectable={false} /> : null}
      <div className="top">
        <span className="lab">{type === "source" ? "SOURCE" : type === "output" ? "OUTPUT" : "STEP"}</span>
        {n.state === "run" ? (
          <svg className="spin" aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth="2.5" strokeLinecap="round"><path d="M12 3a9 9 0 1 1-9 9" /></svg>
        ) : n.state === "done" ? (
          <svg className="pop" role="img" aria-label="Done" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke={C.green} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9" /><path d="M8 12.5l2.5 2.5L16 9.5" /></svg>
        ) : n.state === "failed" ? <Icon name="warn" size={15} color={C.red} /> : null}
      </div>
      <span className="name" title={type === "source" ? ctx.docs[id]?.name : undefined}>{type === "source" && !ctx.multi ? ctx.docName : data.title}</span>
      <div className="row">
        <span title={type === "source" && ctx.docs[id]?.selection ? `Pages ${ctx.docs[id]!.selection} of ${ctx.docs[id]!.pages} are sent` : undefined}>{type === "source"
          ? (ctx.docs[id]?.selection ? `${ctx.docs[id]!.selected} of ${ctx.docs[id]!.pages} pages · ${ctx.docs[id]!.selection}`
            : `${ctx.docs[id]?.pages ?? ctx.pages} page${(ctx.docs[id]?.pages ?? ctx.pages) === 1 ? "" : "s"}`)
          : type === "step" ? modelLabel(ctx.cfg, data.model) : ""}</span>
        <span style={{ color: sColor }}>{status}</span>
      </div>
      <div className="bar"><div className={n.state === "run" ? "shimmer" : ""} style={{ width: `${pct}%`, backgroundColor: n.state === "done" ? "#2F8F63" : n.state === "failed" ? C.red : color }} /></div>
      {type !== "output" ? <Handle type="source" position={Position.Right} className="rport" isConnectable={false} /> : null}
    </div>
  );
}
/** A switch on the Run screen. Whole document: the path it took, and why. Each page: every path with how many
 *  pages went there, and which. It makes no call, so it has no progress bar. */
function RunSwitch({ id, data }: NodeProps<Node<any>>) {
  const ctx = useContext(RunCtx)!;
  const n: Partial<NState> = ctx.st.nodes[id] || { state: "idle" };
  const rec = n.state === "done" ? n.sw : undefined;
  const item = (rec?.mode || data.mode) === "item";
  const sorted = (rec?.paths || []).reduce((a, x) => a + (x.items || 0), 0);
  const status = n.state === "idle" ? "Waiting" : n.state === "skipped" ? "No path taken" : n.state === "failed" ? "Failed"
    : item ? `Sorted ${pageCount(sorted)}` : `Took the path ${rec?.taken?.name || ""}`;
  const why = n.state === "skipped" || (n.state === "failed" && n.reason) ? n.reason : n.state === "done" && !item ? rec?.why : "";
  return (
    <div className={`rnode t-switch ${n.state}`} title={n.state === "skipped" ? `Took no path: ${n.reason || ""}` : n.state === "failed" && n.reason ? `Failed. ${n.reason}` : "Select to see the paths"}
      style={{ ["--c" as any]: SWITCH, ["--g" as any]: mix(SWITCH, 40) }}>
      <Handle type="target" position={Position.Left} className="rport" isConnectable={false} />
      <div className="top"><span className="lab" style={{ color: SWITCH }}>SWITCH · {modeWords(data).toUpperCase()}</span></div>
      <span className="name">{data.title}</span>
      <div className="row"><span style={{ color: n.state === "idle" ? "var(--faint)" : n.state === "skipped" ? C.orange : n.state === "failed" ? C.red : C.green }}>{status}</span></div>
      {why ? <span className="why">{why}</span> : null}
      <div className="sw-paths">
        {switchExits(data).map((x) => {
          const went = rec?.paths?.find((q) => q.id === x.id);
          // A job from before the switch block has no counts: only the path taken is known.
          const got = rec ? (item ? (went?.items || 0) > 0 : rec.taken?.id === x.id) : false;
          return (
            <div key={x.id} className={"sw-path" + (rec ? (got ? " taken" : " not-taken") : n.state === "skipped" ? " not-taken" : "")}>
              <span>{x.name}{rec && item && went?.items != null ? ` · ${pageCount(went.items)}` : ""}</span>
              {rec && item && went?.pages?.length ? <span className="pg" title={`Pages ${pageRanges(went.pages)}`}>{pageRanges(went.pages)}</span> : null}
              <Handle id={x.id} type="source" position={Position.Right} className="rport" isConnectable={false} />
            </div>
          );
        })}
      </div>
    </div>
  );
}
const nodeTypes = { source: RunNode, step: RunNode, output: RunNode, switch: RunSwitch };

/** What a switch of this run decided, in full: the path taken and why, or every path with its pages. */
function SwitchDetail({ title, n, onClose }: { title: string; n?: NState; onClose: () => void }) {
  const rec = n?.state === "done" ? n.sw : undefined;
  return (
    <Modal title={title} onClose={onClose} aside>
      {!n || n.state === "idle" || n.state === "run" ? <p className="empty">This switch has not decided yet.</p>
        : n.state === "skipped" ? <p>Took no path{n.reason ? `: ${n.reason}.` : "."}</p>
        : n.state === "failed" ? <p>Failed{n.reason ? `. ${n.reason}.` : "."}</p>
        : rec?.mode === "item" ? (
          <div className="switch-took">
            <span>Each page went down one path.</span>
            <PathPages paths={rec.paths} />
          </div>
        ) : (
          <div className="switch-took">
            <span>Took the path <b>{rec?.taken?.name}</b>.</span>
            {rec?.why ? <span>{rec.why}.</span> : null}
          </div>
        )}
    </Modal>
  );
}

function RunEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, target, source }: EdgeProps<Edge<any>>) {
  const ctx = useContext(RunCtx)!;
  const [path, lx, ly] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  const tn = ctx.st.nodes[target];
  // A line that leaves a switch carries the data of the step before the switch: its counts are that step's,
  // or, when the switch sorts each page, the pages that went down the line's path.
  const sw = ctx.tested[source] ? ctx.st.nodes[source] : undefined;
  const rec = sw?.state === "done" ? sw.sw : undefined;
  const went = rec?.mode === "item" ? rec.paths?.find((x) => x.id === data?.exit)?.items : undefined;
  const sn = ctx.st.nodes[ctx.tested[source] || source];
  const ref = data?.role === "reference";
  const ins: string | undefined = ref ? undefined : data?.instruction;
  const color = ref ? "var(--muted)" : ins ? INS(ins) : C.green;
  const bright = ref ? "var(--ins-ref)" : ins === "reduce" ? "var(--ins-reduce)" : ins === "filter" ? "var(--ins-filter)" : "var(--ins-map)";
  const st = !tn ? "idle" : tn.state === "run" ? "run" : tn.state === "done" ? "done" : "idle";
  const active = st === "run";
  const exit = sw && data?.exit ? `${ctx.exits[source]?.[data.exit] || "No path"} · ` : "";
  // The switch has decided, and nothing came this way; or it could not test its rules and took no path.
  const notTaken = !!sw && (sw.state === "skipped" || (!!rec && (rec.mode === "item" ? went === 0 : rec.taken?.id !== data?.exit)));
  let title = "", line = "";
  if (ref) {
    title = "Reference";
    line = sn?.state === "skipped" ? "did not run" : sn?.state !== "done" ? "waiting for it" : st === "idle" ? "ready" : st === "run" ? "on every call" : "used";
  } else if (ins === "map") {
    title = `Map ${data.window ?? 1} / ${data.overlap ?? 0}`;
    line = tn?.total ? `${fmtInt(tn.done)} / ${fmtInt(tn.total)} ${(data.window ?? 1) > 1 ? "windows" : "pages"}` : "waiting";
  } else if (ins === "reduce") {
    title = "Reduce";
    const k = went ?? sn?.total ?? 0;
    line = st === "idle" ? `${k ? fmtInt(k) : "many"} → 1` : st === "run" ? `merging ${fmtInt(k)}` : `${fmtInt(k)} → 1 done`;
  } else if (ins === "filter") {
    title = "Filter";
    line = tn?.kept != null ? `${fmtInt(tn.kept)} of ${fmtInt(went ?? sn?.total ?? 0)} kept` : "waiting";
  }
  if (notTaken) line = rec?.mode === "item" ? "no pages came this way" : "path not taken";
  return (
    <>
      <BaseEdge id={id} path={path} style={{ stroke: st === "idle" ? "var(--line-2)" : color, strokeWidth: ref ? 1.75 : 2, strokeDasharray: ref ? "2 6" : undefined, opacity: st === "done" ? 0.7 : 1, filter: active && !ref ? `drop-shadow(0 0 4px ${color})` : "none" }} />
      {active && !ref ? (
        <g>
          <path className="march" d={path} fill="none" stroke="#FFFFFF" strokeOpacity={0.55} strokeWidth={2} />
          {[0, 1, 2, 3].map((i) => (
            <circle key={i} className="flowdot" r={4} fill={color} style={{ filter: `drop-shadow(0 0 5px ${color})` }}>
              <animateMotion dur="1.5s" repeatCount="indefinite" path={path} begin={`${-i * 0.375}s`} />
            </circle>
          ))}
        </g>
      ) : null}
      {ins || ref ? (
        <EdgeLabelRenderer>
          <div className="rchip" style={{
            transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)`,
            borderColor: st === "run" ? color : st === "done" ? mix(color, 60) : "var(--line-2)",
            boxShadow: st === "run" ? `0 0 14px ${mix(color, 33)}` : "none",
          }}>
            <span className="t" style={{ color: bright }}>{exit ? <span style={{ color: SWITCH }}>{exit}</span> : null}{title}</span>
            <span className="s">{line}</span>
          </div>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}
const edgeTypes = { run: RunEdge };

// ---------------------------------------------------------------- gauges

/** Checks on this run that need no model: page references, pages nothing refers to, and how the run went. */
/** "24 pages", or "7 pages sent" when the two runs were sent only some of the file's pages. */
const sentOf = (f: any) => (f.pages_sent != null && f.pages_sent !== f.pages ? `${fmtInt(f.pages_sent)} pages sent` : `${fmtInt(f.pages)} pages`);

function ChecksWindow({ jobId, onClose }: { jobId: string; onClose: () => void }) {
  const [c, setC] = useState<any | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api(`/api/jobs/${jobId}/checks`).then(setC).catch((e: any) => setErr(e.message || "Could not be loaded.")); }, [jobId]);
  // Another run of the same file, to set beside this one.
  const [others, setOthers] = useState<any[]>([]);
  const [other, setOther] = useState("");
  const [cmp, setCmp] = useState<any | null>(null);
  const [cmpErr, setCmpErr] = useState("");
  const [othersErr, setOthersErr] = useState("");
  useEffect(() => {
    setOthersErr("");
    api<any[]>(`/api/jobs/${jobId}/checks/others`).then(setOthers).catch((e: any) => { setOthers([]); setOthersErr(e.message || "Could not be loaded."); });
  }, [jobId]);
  useEffect(() => {
    setCmp(null); setCmpErr("");
    if (!other) return;
    let live = true;
    api(`/api/jobs/${jobId}/checks/compare?other=${encodeURIComponent(other)}`)
      .then((x) => { if (live) setCmp(x); }).catch((e: any) => { if (live) setCmpErr(e.message || "Could not be compared."); });
    return () => { live = false; };
  }, [jobId, other]);
  const pct = (a: number, b: number) => (b ? `${Math.floor((a / b) * 1000) / 10}%` : "none");
  return (
    <Modal title="Checks on this run" onClose={onClose} wide>
      {err ? <p className="empty">{err}</p> : !c ? <p className="empty">Loading…</p> : (() => {
        const r = c.references, t = c.totals;
        const refs = r.in_text + r.in_data, sound = r.in_text_sound + r.in_data_sound;
        const never = (c.coverage || []).reduce((a: number, x: any) => a + x.never_cited.length, 0);
        const pages = (c.coverage || []).reduce((a: number, x: any) => a + x.pages, 0);
        return (
          <div className="checks">
            <p className="hint">Worked out from what the run kept, with no model. A sound reference names a page the call that wrote it was shown. It does not say the statement is true: that takes a reader.</p>
            <div className="checks-top">
              <div><b className={refs && sound === refs ? "ok" : refs ? "warn" : ""}>{pct(sound, refs)}</b><span>page references sound</span><small>{fmtInt(sound)} of {fmtInt(refs)}</small></div>
              <div><b className={never ? "warn" : "ok"}>{fmtInt(never)}</b><span>pages nothing refers to</span><small>of {fmtInt(pages)}</small></div>
              <div><b className={c.lines_without_reference.count ? "warn" : "ok"}>{fmtInt(c.lines_without_reference.count)}</b><span>lines without a reference</span><small>{fmtInt(c.lines_nothing_found?.count ?? 0)} more say nothing was found</small></div>
              <div><b className={t.failed || t.cut_off ? "warn" : "ok"}>{fmtInt(t.sent_again)}</b><span>calls sent again</span><small>{fmtInt(t.cut_off)} cut off · {fmtInt(t.failed)} failed</small></div>
            </div>

            <div className="sent-h">Beside another run of the same file</div>
            {othersErr ? <p className="empty">The other runs of this file could not be listed: {othersErr}</p> : !others.length ? <p className="empty">No other finished run has read this file. Run it again to see how far two runs agree.</p> : (
              <select className="select" value={other} onChange={(e) => setOther(e.target.value)} aria-label="The run to compare with" style={{ maxWidth: 560 }}>
                <option value="">Choose a run to compare with…</option>
                {others.map((o: any) => (
                  <option key={o.job_id} value={o.job_id}>{fmtWhen(o.submitted_at)} · {o.flow_name}{o.flow_version ? ` v${o.flow_version}` : ""}{o.same_flow ? "" : " (another flow)"}{o.label ? ` · ${o.label}` : ""}{o.state === "failed" ? " · failed" : ""}</option>
                ))}
              </select>
            )}
            {cmpErr ? <p className="empty">{cmpErr}</p> : other && !cmp ? <p className="empty">Comparing…</p> : cmp ? (
              <div className="checks-cmp">
                {!cmp.same_flow ? <p className="hint">The other run used another flow, so the steps are matched by name where they can be.</p>
                  : !cmp.same_version ? <p className="hint">The other run used another version of this flow, so some difference is expected.</p> : null}
                <table className="table" style={{ fontSize: 12 }}>
                  <thead><tr><th></th><th className="num">This run</th><th className="num">The other run</th></tr></thead>
                  <tbody>
                    <tr><td>Submitted</td><td className="num">{fmtWhen(cmp.a.submitted_at)}</td><td className="num">{fmtWhen(cmp.b.submitted_at)}</td></tr>
                    <tr><td>Page references, sound of all</td><td className="num">{fmtInt(cmp.a.references_sound)} of {fmtInt(cmp.a.references)}</td><td className="num">{fmtInt(cmp.b.references_sound)} of {fmtInt(cmp.b.references)}</td></tr>
                    <tr><td>Pages nothing refers to</td><td className="num">{fmtInt(cmp.a.pages_never_cited)}</td><td className="num">{fmtInt(cmp.b.pages_never_cited)}</td></tr>
                    <tr><td>References that name more than {r.broad_over} pages at once</td><td className="num">{fmtInt(cmp.a.broad_references)}</td><td className="num">{fmtInt(cmp.b.broad_references)}</td></tr>
                    <tr><td>Lines without a reference</td><td className="num">{fmtInt(cmp.a.lines_without_reference)}</td><td className="num">{fmtInt(cmp.b.lines_without_reference)}</td></tr>
                    <tr><td>Lines that say nothing was found</td><td className="num">{fmtInt(cmp.a.lines_nothing_found ?? 0)}</td><td className="num">{fmtInt(cmp.b.lines_nothing_found ?? 0)}</td></tr>
                    <tr><td>Output tokens written</td><td className="num">{fmtInt(cmp.a.output_tokens)}</td><td className="num">{fmtInt(cmp.b.output_tokens)}</td></tr>
                    <tr><td>Calls sent again · cut off · failed</td><td className="num">{cmp.a.sent_again} · {cmp.a.cut_off} · {cmp.a.failed}</td><td className="num">{cmp.b.sent_again} · {cmp.b.cut_off} · {cmp.b.failed}</td></tr>
                  </tbody>
                </table>
                <p style={{ margin: "8px 0 2px", fontWeight: 600 }}>Pages the outputs refer to in one run and not in the other</p>
                {cmp.files.map((f: any, i: number) => (
                  <div key={i} style={{ margin: "2px 0 6px" }}>
                    {cmp.several_files ? <div className="hint">{f.file}</div> : null}
                    {!f.only_a.count && !f.only_b.count ? <p style={{ margin: 0 }}>None: both runs refer to the same {fmtInt(f.both)} of {sentOf(f)}.</p> : (
                      <>
                        <p style={{ margin: "2px 0" }}>Only this run: {f.only_a.count ? <>pages <b>{f.only_a.ranges}</b> ({f.only_a.count})</> : "none"}</p>
                        <p style={{ margin: "2px 0" }}>Only the other run: {f.only_b.count ? <>pages <b>{f.only_b.ranges}</b> ({f.only_b.count})</> : "none"}</p>
                        <p className="hint" style={{ margin: "2px 0" }}>Both: {fmtInt(f.both)} of {sentOf(f)}{f.neither.count ? ` · neither: pages ${f.neither.ranges}` : ""}</p>
                      </>
                    )}
                  </div>
                ))}
                <p style={{ margin: "8px 0 2px", fontWeight: 600 }}>Step by step</p>
                <table className="table" style={{ fontSize: 12 }}>
                  <thead><tr><th>Step</th><th className="num">References<br />this · other</th><th className="num">Output tokens<br />this · other</th><th className="num">Pages referred to<br />this · other</th><th>Pages only this run</th><th>Pages only the other run</th></tr></thead>
                  <tbody>{cmp.steps.map((s: any, i: number) => {
                    const v = (k: string) => `${s.a ? fmtInt(s.a[k]) : "–"} · ${s.b ? fmtInt(s.b[k]) : "–"}`;
                    const list = (side: "only_a" | "only_b") => s.differences.filter((d: any) => d[side].count)
                      .map((d: any) => `${cmp.several_files ? `${d.file}: ` : ""}${d[side].ranges}`).join("; ");
                    return (
                      <tr key={i}><td>{s.step}{s.shown ? "" : <span className="hint"> (not an output)</span>}</td><td className="num">{v("references")}</td><td className="num">{v("output_tokens")}</td><td className="num">{v("pages")}</td>
                        <td>{s.only_a ? <><b>{list("only_a")}</b> ({s.only_a})</> : "none"}</td><td>{s.only_b ? <><b>{list("only_b")}</b> ({s.only_b})</> : "none"}</td></tr>
                    );
                  })}</tbody>
                </table>
                <p className="hint">How to read it: a page that a reading step refers to in one run only was read differently. A page the reading steps agree on, and a writing step refers to in one run only, was left out when writing. Neither says which run is right: open the page.</p>
              </div>
            ) : null}

            <div className="sent-h">Page references that are not sound ({fmtInt(r.unsound_count)})</div>
            {!r.unsound_count ? <p className="empty">Every reference names a page its call was shown.</p> : (
              <table className="table" style={{ fontSize: 12 }}>
                <thead><tr><th>Step</th><th>Reference</th><th>Why</th><th>The call was shown</th></tr></thead>
                <tbody>{r.unsound.map((b: any, i: number) => (
                  <tr key={i}><td>{b.step}</td><td><b>{b.reference}</b>{b.before ? <div className="hint">{b.before}</div> : null}</td><td>{b.why}</td><td>{b.shown_pages ? `pages ${b.shown_pages}` : "no pages"}</td></tr>
                ))}</tbody>
              </table>
            )}
            {r.unsound_count > r.unsound.length ? <p className="hint">The first {r.unsound.length} are listed.</p> : null}

            <div className="sent-h">Pages nothing refers to</div>
            {(c.coverage || []).map((x: any, i: number) => (
              <p key={i} style={{ margin: "2px 0" }}>{x.file || x.input}: {x.never_cited.length ? <>pages <b>{x.never_cited_ranges}</b> ({x.never_cited.length} of {x.selected ?? x.pages}{x.selection ? " pages sent" : ""})</> : x.selection ? `every one of the ${x.selected} pages sent (${x.selection}) is referred to` : `every one of its ${x.pages} pages is referred to`}</p>
            ))}
            {r.broad_count ? (
              <>
                <p style={{ margin: "6px 0 2px" }}><b>{fmtInt(r.broad_count)}</b> reference{r.broad_count === 1 ? " names" : "s name"} more than {r.broad_over} pages at once. Such a reference points at no page in particular, so it is counted once and not as a reference to each page:</p>
                <ul className="checks-lines">{r.broad.map((b: any, i: number) => <li key={i}><span className="hint">{b.step}</span> {b.before ? `${b.before} ` : ""}<b>{b.reference}</b> ({b.count} pages)</li>)}</ul>
              </>
            ) : null}
            <p className="hint">A page nothing refers to is not an error. It is a page to glance at: it may be a cover sheet, or it may hold something the outputs left out.</p>

            <div className="sent-h">Lines without a page reference ({fmtInt(c.lines_without_reference.count)})</div>
            {!c.lines_without_reference.count ? <p className="empty">None.</p> : (
              <ul className="checks-lines">{c.lines_without_reference.lines.map((l: any, i: number) => <li key={i}><span className="hint">{l.step}</span> {l.line}</li>)}</ul>
            )}
            {c.lines_without_reference.count > c.lines_without_reference.lines.length ? <p className="hint">The first {c.lines_without_reference.lines.length} are listed.</p> : null}

            {/* Counted apart from the lines above, and listed all the same: "No fracture was found" should point to a page. */}
            <div className="sent-h">Lines that say nothing was found ({fmtInt(c.lines_nothing_found?.count ?? 0)})</div>
            {!c.lines_nothing_found?.count ? <p className="empty">None.</p> : (
              <ul className="checks-lines">{c.lines_nothing_found.lines.map((l: any, i: number) => <li key={i}><span className="hint">{l.step}</span> {l.line}</li>)}</ul>
            )}
            {c.lines_nothing_found && c.lines_nothing_found.count > c.lines_nothing_found.lines.length ? <p className="hint">The first {c.lines_nothing_found.lines.length} are listed.</p> : null}
            <p className="hint">These lines carry no page reference either. They are not counted with the lines above, because a sentence such as "No pages from another patient were identified" has no page to point to. A claim such as "No fracture was found" should point to the page that shows it.</p>

            <div className="sent-h">How the run went</div>
            <table className="table" style={{ fontSize: 12 }}>
              <thead><tr><th>Step</th><th className="num">Calls</th><th className="num">Sent again</th><th className="num">Replies not matching the schema</th><th className="num">Cut off</th><th className="num">Rejections</th><th className="num">Failed</th></tr></thead>
              <tbody>{c.health.map((h: any, i: number) => (
                <tr key={i}><td>{h.step}</td><td className="num">{h.calls}</td><td className="num">{h.sent_again}</td><td className="num">{h.invalid_replies}</td><td className="num">{h.cut_off}</td><td className="num">{h.rejections}</td><td className="num">{h.failed}</td></tr>
              ))}</tbody>
            </table>
          </div>
        );
      })()}
    </Modal>
  );
}

/** The request one call was sent: rebuilt by the engine from what the job keeps, and checked against the size
    recorded when the call went out. Files are named with their pages, not shown in place. */
function SentRequest({ jobId, taskId, state }: { jobId: string; taskId: number; state?: string }) {
  const [r, setR] = useState<any | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    setR(null); setErr("");
    api(`/api/jobs/${jobId}/tasks/${taskId}/request`).then(setR).catch((e: any) => setErr(e.message || "Could not be loaded."));
  }, [jobId, taskId]);
  if (err) return <p className="empty">{err}</p>;
  if (!r) return <p className="empty">Loading…</p>;
  const kb = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);
  const part = (p: any, i: number) => p.type === "text" ? (
    <div key={i}>
      {p.cached ? <div className="hint" style={{ marginBottom: 2 }}>Cached from here up</div> : null}
      <pre className="raw">{p.text}</pre>
    </div>
  ) : (
    <div key={i} className="sent-file">
      <strong>{p.form === "image" ? "Image" : "PDF"}</strong>
      <span>{p.name || p.title || "file"}{p.page_ranges ? ` · page${p.pages.length === 1 ? "" : "s"} ${p.page_ranges}` : ""} · {kb(p.bytes)}{p.stamped ? " · pages marked with their numbers" : ""}</span>
      {p.file_id && p.pages?.length ? <span className="sent-pages">{p.pages.slice(0, 12).map((n: number) => (
        <a key={n} href={`/api/documents/${p.file_id}/pages/${n}`} target="_blank" rel="noreferrer">p. {n}</a>))}{p.pages.length > 12 ? <span>…</span> : null}</span> : null}
    </div>
  );
  return (
    <div className="sent">
      <div className="hint">
        {r.matches === true ? <span className="sent-ok">Matches what was sent</span>
          : r.matches === false ? <span className="sent-bad">Differs from what was sent</span>
          : <span>{r.refused_as_too_large ? "Not sent: larger than the gateway accepts" : state === "running" ? "Sent; the size is checked once the reply is recorded" : state === "cancelled" || state === "failed" ? "No size recorded for this call" : "Not sent yet"}</span>}
        {" · "}{fmtInt(r.bytes_rebuilt)} bytes{r.matches === false ? ` here, ${fmtInt(r.bytes_sent)} sent` : ""}
        {" · "}{Object.entries(r.settings || {}).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ")}
      </div>
      <div className="sent-h">System</div>
      {(r.system || []).map(part)}
      {(r.messages || []).map((m: any, i: number) => (
        <div key={i}><div className="sent-h">{m.role === "user" ? "Message" : m.role}</div>{(m.parts || []).map(part)}</div>
      ))}
    </div>
  );
}

/** What one step produced in one run: every call of the step, in order, with its pages and its reply. */
function StepOutputs({ jobId, nodeId, title, onClose }: { jobId: string; nodeId: string; title?: string; onClose: () => void }) {
  const [tasks, setTasks] = useState<any[] | null>(null);
  const [tasksErr, setTasksErr] = useState("");
  useEffect(() => {
    setTasks(null); setTasksErr("");
    api<any[]>(`/api/jobs/${jobId}/tasks?node_id=${encodeURIComponent(nodeId)}&limit=201`).then(setTasks).catch((e: any) => { setTasks([]); setTasksErr(e.message || "Could not be loaded."); });
  }, [jobId, nodeId]);
  const done = (tasks || []).filter((t) => t.state === "done").length;
  const done200 = (tasks || []).slice(0, 200).filter((t) => t.state === "done").length;
  const [sent, setSent] = useState<Record<string, boolean>>({});
  return (
    <Modal title={`Outputs of ${title || "this step"} in this run`} onClose={onClose} wide>
      {!tasks ? <p className="empty">Loading…</p> : tasksErr ? <p className="empty">The calls of this step could not be loaded: {tasksErr}</p> : !tasks.length ? <p className="empty">This step has made no calls in this run.</p> : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <p className="hint">{tasks.length > 200 ? `The first 200 calls are shown; ${done200} of them done` : `${done} of ${tasks.length} call${tasks.length === 1 ? "" : "s"} done`}</p>
          {tasks.slice(0, 200).map((t) => (
            <div key={t.task_id}>
              <div className="hint" style={{ marginBottom: 4 }}>
                {(t.pages || []).length ? `Pages ${t.pages.join(", ")} · ` : ""}{t.state === "done" ? `${t.output_tokens ?? 0} tokens` : t.state}
                {t.duration_s != null && t.state === "done" ? ` · ${fmtSecs(Number(t.duration_s))}` : ""}{t.stop_reason === "max_tokens" ? " · cut off at max output" : t.stop_reason === "model_context_window_exceeded" ? " · cut off: the request filled the model's context" : ""}
                {(() => { const tries = t.state === "done" ? (t.attempts ?? 0) + 1 : (t.attempts ?? 0); return tries > 1 ? ` · ${tries} attempts` : ""; })()}
              </div>
              <div className="seg small" role="group" aria-label="What to show for this call" style={{ marginBottom: 6 }}>
                <button aria-pressed={!sent[t.task_id]} onClick={() => setSent((m) => ({ ...m, [t.task_id]: false }))}>Reply</button>
                <button aria-pressed={!!sent[t.task_id]} onClick={() => setSent((m) => ({ ...m, [t.task_id]: true }))}>Sent</button>
              </div>
              {sent[t.task_id] ? <SentRequest jobId={jobId} taskId={t.task_id} state={t.state} />
                : t.state === "done" ? <pre className="raw">{t.output_data ? JSON.stringify(t.output_data, null, 1) : t.output_text}</pre>
                : t.error ? <pre className="raw">{typeof t.error === "string" ? t.error : t.error.message || JSON.stringify(t.error)}</pre> : null}
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

export function Gauge({ name, value, pct, from, to, mark }: { name: string; value: string; pct: number; from: string; to: string; mark?: number }) {
  return (
    <div className="gauge">
      <div className="gh"><span>{name}</span><span>{value}</span></div>
      <div className="track">
        <div className="fill" style={{ width: `${Math.max(0, Math.min(100, pct))}%`, background: `linear-gradient(90deg, ${from}, ${to})`, boxShadow: `0 0 10px ${to}` }} />
        {mark != null ? <div className="mark" style={{ left: `${mark}%` }} /> : null}
      </div>
    </div>
  );
}

export function ModelGauges({ q, cfg, margin }: { q: QuotaModel; cfg: AppConfig | null; margin: number }) {
  const budget = q.out_level + q.open_output;
  return (
    <>
      <div className="model-head">
        <span>{modelLabel(cfg, q.model)}</span>
        <span>{q.hold_s > 0 ? "paused after a rejection" : `${q.open_calls} in flight · ${q.ready} ready`}</span>
      </div>
      <Gauge name="Output tokens per minute" value={`${fmtK(q.out_60)} / ${fmtK(q.otpm)}`} pct={(q.out_60 / q.otpm) * 100} from="#2F6FEB" to="#7FB0FF" mark={(1 - margin) * 100} />
      <Gauge name="Burst budget in use" value={`${fmtK(budget)} / ${fmtK(q.out_capacity)}`} pct={(budget / q.out_capacity) * 100} from="#6B3FC9" to="#A07CFF" />
      <Gauge name="Input tokens per minute" value={`${fmtK(q.in_60)} / ${fmtK(q.itpm)}`} pct={(q.in_60 / q.itpm) * 100} from="#16907F" to="#5ED8C7" mark={(1 - margin) * 100} />
    </>
  );
}

// ---------------------------------------------------------------- the screen

function RunInner({ jobId }: { jobId: string }) {
  const cfg = useConfig();
  const [job, setJob] = useState<Job | null>(null);
  const [st, setSt] = useState<RState | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  const [replay, setReplay] = useState<null | { clock: number; playing: boolean; speed: number }>(null);
  // A step's outputs in this run, and the end-of-run card moved aside so the steps behind it can be selected.
  const [outputsOf, setOutputsOf] = useState<string | null>(null);
  const [switchOf, setSwitchOf] = useState<string | null>(null);
  const [cardAside, setCardAside] = useState(false);
  const [checksOpen, setChecksOpen] = useState(false);
  useEffect(() => { setCardAside(false); setOutputsOf(null); setSwitchOf(null); }, [jobId]);
  const [now, setNow] = useState(Date.now() / 1000);
  const [settling, setSettling] = useState(false);   // calls are still finishing after a failure or a cancel
  const [streamDown, setStreamDown] = useState(false);    // live updates were refused; being reconnected
  const [loadFailed, setLoadFailed] = useState<string | null>(null);
  const titles = useRef<Record<string, string>>({});
  const allEvents = useRef<EngineEvent[]>([]);
  const lastSched = useRef(0);
  const replayAt = useRef<{ job: string; s: RState; i: number; clock: number } | null>(null);

  // load, then follow live
  useEffect(() => {
    let es: EventSource | null = null;
    let closed = false;
    let again: number | undefined;
    setJob(null); setSt(null); setReplay(null); setStreamDown(false); setLoadFailed(null);
    api<Job>(`/api/jobs/${jobId}`).then((loaded) => {
      if (closed) return;
      const j: Job = { ...loaded, graph: upgradeGraph(loaded.graph) };
      titles.current = Object.fromEntries((j.graph?.nodes || []).map((n) => [n.id, n.type === "source" && Object.keys(j.documents || {}).length < 2 ? j.document_name : n.data?.title || n.id]));
      allEvents.current = j.events || [];
      // The stream starts a little before the last event read, and a browser that reconnects is sent a few it
      // already has: each event is taken once, by its id.
      const have = new Set<number>(allEvents.current.map((x) => x.event_id));
      let s = initial(j);
      for (const ev of allEvents.current) s = apply(s, ev, titles.current);
      setJob(j);
      setSt(s);
      let lastId = s.lastId;
      // The browser reconnects a stream that drops, but not one that is refused (a restart behind a proxy
      // answers an error for a moment). That one is opened again here, from the last event received.
      const open = () => {
        if (closed) return;
        es = new EventSource(`/api/stream?job_id=${encodeURIComponent(jobId)}&after=${lastId}`);
        es.onopen = () => setStreamDown(false);
        es.onerror = () => {
          if (closed || !es || es.readyState !== EventSource.CLOSED) return;
          setStreamDown(true);
          again = window.setTimeout(open, 3000);
        };
        es.addEventListener("event", (m) => {
          const ev: EngineEvent = JSON.parse((m as MessageEvent).data);
          if (typeof ev.event_id === "number" && ev.event_id > lastId) lastId = ev.event_id;
          if (have.has(ev.event_id)) return;
          have.add(ev.event_id);
          allEvents.current.push(ev);
          setSt((cur) => (cur ? apply(cur, ev, titles.current) : cur));
        });
        es.addEventListener("quota", (m) => setQuota(JSON.parse((m as MessageEvent).data)));
      };
      open();
    }).catch((e) => { toast(e.message, true); setLoadFailed(e.message || "The run could not be loaded."); });
    return () => { closed = true; clearTimeout(again); es?.close(); };
  }, [jobId]);

  // The final cost is known only once the job has ended. After a failure or a cancel, the calls then in flight
  // still finish and are paid for, so the cost is read again until none is left (for 15 minutes at most).
  useEffect(() => {
    setSettling(false);
    const end = st?.job;
    if (end !== "done" && end !== "failed" && end !== "cancelled") return;
    let stopped = false;
    let t: number | undefined;
    const until = Date.now() + 15 * 60_000;
    const again = () => { if (!stopped && end !== "done" && Date.now() < until) t = window.setTimeout(load, 4000); };
    const load = () => {
      api<Job>(`/api/jobs/${jobId}?events=false`).then((j) => {
        if (stopped) return;
        const open = end !== "done" && j.in_flight > 0;
        setJob((cur) => (cur ? { ...cur, cost: j.cost, state: j.state } : cur));
        setSettling(open);
        if (open) again();
      }).catch(() => {
        // A read that failed is tried again whatever way the run ended, and the cost is shown as "so far"
        // until one succeeds: the figure on screen is otherwise the one from when the page was opened.
        setSettling(true);
        if (!stopped && Date.now() < until) t = window.setTimeout(load, 4000);
      });
    };
    load();
    return () => { stopped = true; clearTimeout(t); };
  }, [st?.job, jobId]);

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now() / 1000), 250);
    return () => clearInterval(t);
  }, []);

  // replay clock
  useEffect(() => {
    if (!replay?.playing) return;
    const t = setInterval(() => setReplay((r) => (r ? { ...r, clock: r.clock + 0.05 * r.speed } : r)), 50);
    return () => clearInterval(t);
  }, [replay?.playing]);

  const shown: RState | null = useMemo(() => {
    if (!job || !st) return null;
    if (!replay) { replayAt.current = null; return st; }
    // Carried on from where the last tick stopped. Building the state again from the first event on every
    // tick made a long run slower with each second of replay, until the page stopped answering.
    let at = replayAt.current;
    if (!at || at.job !== job.job_id || replay.clock < at.clock) {
      // An event can arrive after a later one (its id is taken before it is committed): a replay reads them in the order they happened.
      allEvents.current.sort((a, b) => (a.ts < b.ts ? -1 : a.ts > b.ts ? 1 : a.event_id - b.event_id));
      at = { job: job.job_id, s: initial(job), i: 0, clock: 0 };
    }
    let { s, i } = at;
    const limit = s.t0 + replay.clock;
    const evs = allEvents.current;
    while (i < evs.length && new Date(evs[i].ts).getTime() / 1000 <= limit) s = apply(s, evs[i++], titles.current);
    replayAt.current = { job: job.job_id, s, i, clock: replay.clock };
    return s;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job, st, replay?.clock, !!replay]);

  useEffect(() => {
    if (replay?.playing && st?.end && replay.clock > st.end - st.t0 + 0.8) setReplay({ ...replay, playing: false });
  }, [replay, st]);

  // a line in the feed when the scheduler is holding work back
  useEffect(() => {
    if (!quota || !st || replay || st.job !== "running") return;
    const mine = new Set((job?.graph?.nodes || []).map((n) => n.data?.model).filter(Boolean));
    for (const q of quota.models) {
      if (!mine.has(q.model) || q.ready < 1) continue;
      const pct = ((q.out_level + q.open_output) / q.out_capacity) * 100;
      if (pct >= 80 && Date.now() - lastSched.current > 6000) {
        lastSched.current = Date.now();
        const text = q.hold_s > 0 ? `Scheduler · ${modelName(q.model)} paused after a rejection, ${q.ready} tasks waiting`
          : `Scheduler · ${modelName(q.model)} output budget at ${Math.round(pct)}%, holding ${fmtInt(q.ready)} tasks`;
        setSt((cur) => (cur ? { ...cur, feed: [{ id: `s${Date.now()}`, t: Date.now() / 1000, text, color: C.purple }, ...cur.feed].slice(0, 40) } : cur));
        break;
      }
    }
  }, [quota]); // eslint-disable-line

  const rfNodes = useMemo(() => (job?.graph?.nodes || []).map((n) => ({ id: n.id, type: n.type, position: Number.isFinite(n.position?.x) && Number.isFinite(n.position?.y) ? n.position : { x: 0, y: 0 }, data: n.data || {}, draggable: false, selectable: false })), [job]);
  const rfEdges = useMemo(() => (job?.graph?.edges || []).map((e) => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.data?.exit || null, type: "run", data: e.data || {} })), [job]);
  const { tested, exits } = useMemo(() => {
    const switches = (job?.graph?.nodes || []).filter((n) => n.type === "switch");
    const ids = new Set(switches.map((n) => n.id));
    const edges = job?.graph?.edges || [];
    return { tested: Object.fromEntries([...ids].map((g) => [g, feederId(edges, ids, { source: g })])),
             exits: Object.fromEntries(switches.map((n) => [n.id, Object.fromEntries(switchExits(n.data).map((x) => [x.id, x.name]))])) };
  }, [job]);

  if (!job || !shown || !st) {
    return (
      <div className="screen">
        <TopBar crumbs={<span>Document Engine</span>} title={<h1>{loadFailed ? "Run" : "Loading run…"}</h1>} />
        {loadFailed ? (
          <div style={{ margin: "60px auto", maxWidth: 520, textAlign: "center" }}>
            <p style={{ fontSize: 16, fontWeight: 600 }}>This run could not be loaded.</p>
            <p className="hint" style={{ margin: "8px 0 18px" }}>{loadFailed}</p>
            <button className="btn" onClick={() => window.location.reload()}>Try again</button>{" "}
            <button className="btn primary" onClick={() => navigate("/activity")}>Back to Activity</button>
          </div>
        ) : null}
      </div>
    );
  }

  const finished = st.job === "done" || st.job === "failed" || st.job === "cancelled";
  const view = replay ? (shown.end && replay.clock >= shown.end - shown.t0 ? shown.job : shown.job === "queued" ? "queued" : "running") : st.job;
  const clock = replay ? Math.min(replay.clock, (st.end ?? st.last) - st.t0) : (st.end ?? now) - st.t0;
  const complete = view === "done";
  const bad = view === "failed" || view === "cancelled";
  const statusCls = replay && !replay.playing && !complete && !bad ? "paused" : view;
  const statusText = replay && !replay.playing && !complete && !bad ? "Paused" : view === "running" ? "Running" : view === "queued" ? "Queued" : view === "done" ? "Complete" : view === "failed" ? "Failed" : "Cancelled";
  const planned = Math.max(shown.planned, shown.calls);
  const pct = complete ? 100 : planned ? (shown.calls / planned) * 100 : 0;
  const usedModels = [...new Set((job.graph?.nodes || []).filter((n) => n.type === "step").map((n) => n.data.model as string))];
  const margin = cfg?.safety_margin ?? 0.05;
  const tNow = shown.t0 + clock;
  const liveModels: QuotaModel[] = replay || finished || !quota
    ? usedModels.map((m) => {
      const mc = cfg?.models.find((x) => x.key === m);
      const win = shown.rates.filter((r) => r.model === m && r.t > tNow - 60 && r.t <= tNow);
      return {
        model: m, otpm: mc?.otpm || 100000, itpm: mc?.itpm || 1000000, out_capacity: mc?.out_capacity || 42750, out_level: 0, hold_s: 0,
        rejections: 0, open_output: 0, open_calls: 0, out_60: win.reduce((a, r) => a + r.out, 0), in_60: win.reduce((a, r) => a + r.inp, 0),
        rej_60: 0, ready: 0, ready_interactive: 0, waiting: 0,
      };
    })
    : quota.models.filter((q) => usedModels.includes(q.model));
  // Interactive calls waiting on the models this run uses: work on another model does not go ahead of it.
  const runModels = new Set((job.graph?.nodes || []).map((n) => n.data?.model).filter(Boolean));
  const lane = !replay && quota ? quota.models.reduce((a, q) => a + (runModels.has(q.model) ? q.ready_interactive : 0), 0) : 0;
  const outputNodes = (job.graph?.nodes || []).filter((n) => n.type === "output");
  const notWritten = outputNodes.filter((n) => shown.nodes[n.id]?.state === "skipped").length;    // their step did not run
  const outputs = outputNodes.length - notWritten;
  const multi = Object.keys(job.documents || {}).length > 1;
  const ctx: RunCtxT = { st: shown, cfg, docName: job.document_name, pages: job.pages, docs: job.documents || {}, multi, tested, exits };

  const cancel = async () => {
    if (!window.confirm("Cancel this run? Calls already sent will finish and be paid for; their replies are not used.")) return;
    try { await api(`/api/jobs/${jobId}/cancel`, { method: "POST" }); } catch (e: any) { toast(e.message, true); }
  };

  return (
    <RunCtx.Provider value={ctx}>
      <div className="screen" style={{ height: "100%" }}>
        <TopBar
          crumbs={<><Link to="/activity">Activity</Link><span>/</span>
            {job.flow_id ? <Link to={`/flows/${job.flow_id}`}>{job.flow_name}</Link> : <span>{job.flow_name}</span>}
            <span>· {job.flow_version ? `v${job.flow_version}` : "draft"} · {job.label || "Run"}{replay ? " · Replay" : ""}</span></>}
          title={<h1 style={{ color: "var(--text-hi)" }} title={job.document_name}>{multi ? `${Object.keys(job.documents || {}).length} files · ${job.pages} pages` : job.document_name}</h1>}
          badge={<><span className={`status ${statusCls}`}><i className={view === "running" && statusCls !== "paused" ? "blink" : ""} />{statusText}</span>
            <span className={`badge ${job.priority}`}>{job.priority === "interactive" ? "Interactive" : "Bulk"}</span></>}
          middle={
            <div style={{ display: "flex", gap: 18, alignItems: "center" }}>
              <div className="stat"><span>{replay ? "Replay time" : "Elapsed"}</span><span>{fmtClock(clock)}</span></div>
              <div className="stat"><span>Calls done</span><span>{fmtInt(shown.calls)} / {fmtInt(planned)}</span></div>
            </div>
          }>
          {replay ? (
            <>
              <div className="speed" role="group" aria-label="Replay speed">
                {[1, 2, 8].map((x) => <button key={x} aria-pressed={replay.speed === x} onClick={() => setReplay({ ...replay, speed: x })}>{x}×</button>)}
              </div>
              {!complete && !bad ? <button className="btn" onClick={() => setReplay({ ...replay, playing: !replay.playing })}>{replay.playing ? "Pause" : "Resume"}</button> : null}
              <button className="btn" onClick={() => setReplay(null)}>Exit replay</button>
            </>
          ) : null}
          {!replay && !finished ? <button className="btn" onClick={cancel}><Icon name="stop" />Cancel</button> : null}
          {finished ? <button className="btn" onClick={() => setChecksOpen(true)} title="Page references, pages nothing refers to, and how the run went"><Icon name="check" />Checks</button> : null}
          {finished ? <button className="btn" onClick={() => setReplay({ clock: 0, playing: true, speed: replay?.speed || 2 })}><Icon name="fold" />Replay</button> : null}
          {st.job === "done" ? <button className="btn primary" onClick={() => navigate(`/runs/${jobId}/results`)}>View results<Icon name="arrow" color="#fff" /></button> : null}
        </TopBar>

        <div className="overall"><div className={complete || bad ? "" : "shimmer"} style={{ width: `${pct}%`, backgroundColor: complete ? C.green : bad ? C.red : C.blue, boxShadow: `0 0 12px ${complete ? C.green : C.blue}` }} /></div>

        {/* What the run says about its pages stays in view: a range trimmed to the file's length, or a page
            setting that was not applied because the file is not a PDF. */}
        {Object.values(job.documents || {}).some((d) => d.notes?.length) ? (
          <div className="notice" style={{ margin: "10px 16px 0" }} role="status">
            {Object.values(job.documents || {}).flatMap((d) => d.notes || []).map((note, i) => <div key={i}>{note}</div>)}
          </div>
        ) : null}

        <div className="run-body">
          <main className="run-canvas" aria-label="Flow running">
            <div className="run-flow">
              <ReactFlow nodes={rfNodes} edges={rfEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} fitView fitViewOptions={{ padding: 0.1, maxZoom: 1.15 }}
                nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} zoomOnDoubleClick={false} minZoom={0.3} maxZoom={1.6}
                onNodeClick={(_, n) => { if (n.type === "step") setOutputsOf(n.id); if (n.type === "switch") setSwitchOf(n.id); }}
                proOptions={{ hideAttribution: true }}>
                <Background variant={BackgroundVariant.Dots} gap={22} size={1.3} color="rgba(140,160,190,0.22)" />
              </ReactFlow>
              {(complete || bad) && !cardAside ? (
                <div className={"done-card fadein" + (bad ? " bad" : "")}>
                  <button className="done-x" title="Hide this card to see the steps behind it" aria-label="Hide this card" onClick={() => setCardAside(true)}>×</button>
                  {bad ? <Icon name="warn" size={36} color={C.red} /> : (
                    <svg className="pop" aria-hidden="true" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke={C.green} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10" /><path d="M7.5 12.5l3 3L17 9" /></svg>
                  )}
                  <div style={{ display: "flex", flexDirection: "column", gap: 4, flex: "1 1 auto", minWidth: 0 }}>
                    <h3>{complete ? "Run complete" : view === "failed" ? "Run failed" : "Run cancelled"}</h3>
                    <p>{fmtInt(shown.calls)} calls · {shown.rejections} rejections · {fmtClock(clock)}{job.cost != null && !replay ? ` · ${fmtCost(job.cost)}${settling ? " so far" : ""}` : ""}</p>
                    <p>{complete ? `${outputs} output${outputs === 1 ? "" : "s"} ready${notWritten ? ` · ${notWritten} not written (a step did not run)` : ""}` : shown.error}</p>
                  </div>
                  {complete && !replay ? <button className="btn primary" onClick={() => navigate(`/runs/${jobId}/results`)}>Results</button> : null}
                </div>
              ) : null}
            </div>
            <div className="legend">
              <span><i style={{ background: C.blue }} />Map</span>
              <span><i style={{ background: C.teal }} />Reduce</span>
              <span><i style={{ background: C.orange }} />Filter</span>
              <span><b style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--blue)", boxShadow: "0 0 8px var(--blue)", display: "block" }} />Items in motion</span>
              <span>Select a step to see its outputs{Object.keys(tested).length ? ", or a switch to see its paths" : ""}</span>
              {replay ? <span style={{ marginLeft: "auto" }}>Replay of a recorded run.</span> : null}
            </div>
          </main>

          <aside className="live" aria-label="Live scheduler and events">
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              <span className="caps">Scheduler</span>
              <span style={{ fontSize: 12, color: "var(--muted-2)" }}>
                {replay || finished ? "This run's share of the quota" : "One shared quota per model, kept just under the ceiling"}
              </span>
            </div>
            {liveModels.map((q) => (
              <div key={q.model} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {replay || finished || !quota ? (
                  <>
                    <div className="model-head"><span>{modelLabel(cfg, q.model)}</span><span>last 60 s of this run</span></div>
                    <Gauge name="Output tokens per minute" value={`${fmtK(q.out_60)} / ${fmtK(q.otpm)}`} pct={(q.out_60 / q.otpm) * 100} from="#2F6FEB" to="#7FB0FF" mark={(1 - margin) * 100} />
                  </>
                ) : <ModelGauges q={q} cfg={cfg} margin={margin} />}
              </div>
            ))}
            <div className="tiles">
              <div className="tile"><span>In flight</span><span className="v">{shown.inflight}</span></div>
              <div className="tile"><span>Rejections</span><span className="v" style={{ color: shown.rejections ? C.red : C.green }}>{shown.rejections}</span></div>
              <div className={"tile" + (lane > 0 && job.priority === "bulk" ? " lane-on" : "")}><span>Interactive lane</span>
                <span className="t">{job.priority === "interactive" ? (finished || replay ? "Clear" : "This run") : lane > 0 ? "Going first" : "Clear"}</span></div>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 10, flex: "1 1 auto", minHeight: 0 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                <span className="caps">Live events{streamDown ? <span style={{ color: C.red, fontWeight: 600, textTransform: "none", letterSpacing: 0 }}> · not updating, reconnecting…</span> : null}</span>
                <span className={view === "running" ? "blink" : ""} style={{ width: 7, height: 7, borderRadius: "50%", background: complete ? C.green : bad ? C.red : "var(--blue)" }} />
              </div>
              {shown.feed.length === 0 ? <span style={{ fontSize: 12, color: "var(--faint)" }}>Waiting for the first task…</span> : null}
              <div className="feed">
                {shown.feed.slice(0, 9).map((f) => (
                  <div className="ev" key={f.id}>
                    <span className="tm">{fmtClock(f.t - shown.t0)}</span>
                    <i style={{ background: f.color, boxShadow: `0 0 6px ${f.color}` }} />
                    <span className="tx">{f.text}</span>
                  </div>
                ))}
              </div>
            </div>
          </aside>
        </div>
      </div>
      {checksOpen ? <ChecksWindow jobId={jobId} onClose={() => setChecksOpen(false)} /> : null}
      {switchOf ? <SwitchDetail title={(job.graph?.nodes || []).find((n: any) => n.id === switchOf)?.data?.title || "Switch"} n={shown.nodes[switchOf]} onClose={() => setSwitchOf(null)} /> : null}
      {outputsOf ? <StepOutputs jobId={jobId} nodeId={outputsOf} title={(job.graph?.nodes || []).find((n: any) => n.id === outputsOf)?.data?.title} onClose={() => setOutputsOf(null)} /> : null}
    </RunCtx.Provider>
  );
}

export default function Run({ jobId }: { jobId: string }) {
  return <ReactFlowProvider><RunInner jobId={jobId} /></ReactFlowProvider>;
}
