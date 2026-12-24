import { ReactNode, useEffect, useMemo, useState } from "react";
import { api, fmtCost, fmtInt, fmtSecs, fmtWhen, Job, navigate, pageRanges, upgradeGraph } from "./lib";
import { Icon, Link, PathPages, toast, TopBar } from "./ui";

interface OutItem { pages: number[]; text: string | null; data: any; truncated: boolean; input: string | null }
/** `pages` is the file's page count. `selection` names the pages that were sent when the source selected some. */
interface Input { node_id: string; input: string; document_id: string; name: string; pages: number; kind?: "pdf" | "image" | "text" | null; selection?: string; selected?: number; notes?: string[] }

/** One page of a source file: the PDF page, the image, or that page of a text file. */
function PageView({ doc, page }: { doc: Input; page: number }) {
  const url = `/api/documents/${doc.document_id}/pages/${Math.min(page, doc.pages)}`;
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    if (doc.kind !== "text") return;
    let stale = false;
    setText(null);
    fetch(url).then((r) => (r.ok ? r.text() : Promise.reject(new Error("not found")))).then((t) => { if (!stale) setText(t); })
      .catch(() => { if (!stale) setText("This page could not be loaded."); });
    return () => { stale = true; };
  }, [url, doc.kind]);
  if (doc.kind === "image") return <div className="view-img"><img src={url} alt={doc.name} /></div>;
  if (doc.kind === "text") return <pre className="view-text">{text ?? "Loading…"}</pre>;
  return <iframe title={`Page ${page}`} src={`${url}#toolbar=0&view=FitH`} />;
}
/** A page of one of the job's documents: which input, and the page number. */
interface Ref { input: string; page: number }
interface Output { node_id: string; title: string; state: string; format: string; items: OutItem[]; table: { columns: string[]; rows: Record<string, any>[] } | null }
/** A switch of the flow and what it decided. Whole document: `exit` and `path` are the path it took, `reason`
 *  why. Each page: those are null, and `paths` says how many pages went down each path, and which. A switch that
 *  took no path, or failed, has no mode and its `reason` says why. A job from before the switch block has no
 *  counts: each path's `items` and `pages` are null. */
interface SwitchResult {
  node_id: string; title: string; state: string; mode: "document" | "item" | null; exit: string | null; path: string | null; reason: string | null;
  paths: { id: string; name: string; items: number | null; pages: number[] | null }[];
}
/** One step's use of the prompt cache, counted from the record of calls. The figures on the step are its ordinary
 *  calls; its warm-up call is in `warmup` and nowhere else. `read_share` is null when no call came back. */
interface CacheStep {
  node_id: string; step: string; model: string | null; calls: number; answered: number; input_tokens: number;
  cache_read: number; cache_write: number; calls_read: number; calls_wrote: number; read_share: number | null;
  warmup: { sent: boolean; status: string; text: string; calls: number; input_tokens: number; cache_read: number; cache_write: number };
  hints: string[];
}
interface CacheUse {
  steps: CacheStep[]; hints: string[];
  totals: { calls: number; answered: number; input_tokens: number; cache_read: number; cache_write: number; calls_read: number; read_share: number | null };
  cost?: CostSplit;
}
/** The run's tokens and cost by kind of token, every call counted, warm-ups included. Each kind is priced at the
 *  prices in the settings now. `recorded` is what was stored with the calls when they came back. */
interface CostSplit {
  input: { tokens: number; cost: number }; output: { tokens: number; cost: number };
  cache_read: { tokens: number; cost: number }; cache_write: { tokens: number; cost: number };
  total: number; recorded: number | null; unpriced: string[]; long_prompt: boolean;
}
const COST_KINDS: [keyof Pick<CostSplit, "input" | "output" | "cache_read" | "cache_write">, string][] =
  [["input", "Input"], ["output", "Output"], ["cache_read", "Cache read"], ["cache_write", "Cache write"]];

/** The cost table: one row per kind of token. */
function CostTable({ c }: { c: CostSplit }) {
  const differs = c.recorded != null && Math.abs(c.total - c.recorded) > Math.max(0.00005, c.recorded * 0.001);
  if (!COST_KINDS.some(([k]) => c[k].tokens)) return null;
  return (
    <details className="cache-use">
      <summary>Cost by kind of token</summary>
      <p className="hint">Every call of this run, warm-ups included, at the prices in the settings now.</p>
      <div className="tbl-wrap">
        <table className="table">
          <thead><tr><th>Kind of token</th><th className="num">Tokens</th><th className="num">Cost</th></tr></thead>
          <tbody>
            {COST_KINDS.map(([k, name]) => <tr key={k}><td>{name}</td><td className="num">{fmtInt(c[k].tokens)}</td><td className="num">{fmtCost(c[k].cost)}</td></tr>)}
            <tr className="total"><td>All kinds</td><td className="num">{fmtInt(COST_KINDS.reduce((n, [k]) => n + c[k].tokens, 0))}</td><td className="num">{fmtCost(c.total)}</td></tr>
          </tbody>
        </table>
      </div>
      {c.long_prompt ? <p className="hint">Some calls had a prompt over the model's long-prompt size. They are priced at its long-prompt prices.</p> : null}
      {c.unpriced.length ? <p className="hint">Calls of {c.unpriced.join(", ")} have no price in the settings. Their tokens are counted and their cost is not.</p> : null}
      {differs ? <p className="hint">The cost recorded when the calls came back is {fmtCost(c.recorded ?? 0)}. It differs from this table when a price in the settings has changed since the run.</p> : null}
    </details>
  );
}
const share = (read: number, answered: number, s: number | null) => (s == null ? "–" : `${Math.round(s * 100)}% (${fmtInt(read)} of ${fmtInt(answered)})`);

/** The cache table: one row per step, and under it the step's warm-up call when one was sent. */
function CacheTable({ c }: { c: CacheUse }) {
  const hints = [...c.hints.map((h) => ({ step: "", h })), ...c.steps.flatMap((s) => s.hints.map((h) => ({ step: s.step, h })))];
  return (
    <details className="cache-use">
      <summary>Cache use</summary>
      <p className="hint">How each step used the prompt cache, counted from the record of calls. A step's figures are its ordinary calls. Its warm-up call is on a line of its own.</p>
      {!c.steps.length ? <p className="empty">This run has made no call.</p> : (
        <div className="tbl-wrap">
          <table className="table">
            <thead><tr><th>Step</th><th className="num">Calls</th><th className="num">Input tokens</th><th className="num">Cache read tokens</th><th className="num">Cache write tokens</th><th className="num">Calls that read the cache</th><th>Warm-up</th></tr></thead>
            <tbody>
              {c.steps.map((s) => [
                <tr key={s.node_id}>
                  <td>{s.step}</td><td className="num">{fmtInt(s.calls)}</td><td className="num">{fmtInt(s.input_tokens)}</td>
                  <td className="num">{fmtInt(s.cache_read)}</td><td className="num">{fmtInt(s.cache_write)}</td>
                  <td className="num">{share(s.calls_read, s.answered, s.read_share)}</td>
                  <td className={s.warmup.status === "failed" ? "warn" : undefined}>{s.warmup.text}</td>
                </tr>,
                s.warmup.sent ? (
                  <tr key={`${s.node_id}-w`} className="sub">
                    <td>Warm-up call</td><td className="num">{fmtInt(s.warmup.calls)}</td><td className="num">{fmtInt(s.warmup.input_tokens)}</td>
                    <td className="num">{fmtInt(s.warmup.cache_read)}</td><td className="num">{fmtInt(s.warmup.cache_write)}</td><td /><td />
                  </tr>
                ) : null,
              ])}
              {c.steps.length > 1 ? (
                <tr className="total">
                  <td>All steps, without warm-ups</td><td className="num">{fmtInt(c.totals.calls)}</td><td className="num">{fmtInt(c.totals.input_tokens)}</td>
                  <td className="num">{fmtInt(c.totals.cache_read)}</td><td className="num">{fmtInt(c.totals.cache_write)}</td>
                  <td className="num">{share(c.totals.calls_read, c.totals.answered, c.totals.read_share)}</td><td />
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      )}
      {hints.map((x, i) => <p className="hint" key={i}>{x.step ? <b>{x.step}: </b> : null}{x.h}</p>)}
    </details>
  );
}

interface Outputs { document_id: string; document_name: string; state: string; multi: boolean; inputs: Input[]; outputs: Output[]; values?: { name: string; text: string }[]; switches?: SwitchResult[] }

// [p. 12], [pp. 12-14], with several files [Invoice p. 2], and more than one in a bracket: [p. 8; p. 22],
// [Invoice p. 2, Order p. 5].
const BRACKET = /\[([^\[\]]{1,200})\]/g;
// One reference inside a bracket: "p. 12", "pp. 12-14", "pages 3 to 5", "p. 8, 22". Whatever stands before it is the file's name.
const PAGES = /(^|[^A-Za-z])(?:pp?\.|pages?)\s*(\d+(?:\s*(?:,|-|–|to)\s*\d+)*)/gi;

function firstPage(s: string): number | null {
  const m = s.match(/\d+/);
  return m ? Number(m[0]) : null;
}

interface CiteCtx { onCite: (r: Ref) => void; current: Ref | null; inputs: Input[]; fallback: string }
/** The input a citation names. No name means the item's own input. With several files, a name that matches none of
 *  them gives nothing: the page is not credited to a file the text did not name. */
function resolve(name: string | undefined, c: CiteCtx): Input | undefined {
  let want = (name || "").trim().toLowerCase();
  if (want === "original document") want = "";       // the page strip, quoted: it names the item's own file
  const own = c.inputs.find((i) => i.input === c.fallback) || c.inputs[0];
  if (!want || c.inputs.length < 2) return own;
  return c.inputs.find((i) => i.input.toLowerCase() === want || i.name.toLowerCase() === want);
}

interface Cite { inp: Input | undefined; pages: string; raw: string }
/** The page references a bracket holds, in order, or null when the bracket is something else. A reference with no
 *  name that follows another in the same bracket belongs to the same file: [Invoice p. 2; p. 5]. */
function cites(inner: string, c: CiteCtx): Cite[] | null {
  const out: Cite[] = [];
  let at = 0;
  for (const m of inner.matchAll(PAGES)) {
    const start = (m.index ?? 0) + m[1].length;
    const end = (m.index ?? 0) + m[0].length;
    const name = inner.slice(at, start).replace(out.length ? /^[\s,;]+(?:(?:and|to)\s+|[&–-]\s*)?/i : /^\s+/, "").replace(/[\s,:]+$/, "");
    if (name.length > 60) return null;
    const inp = name || !out.length ? resolve(name, c) : out[out.length - 1].inp;
    out.push({ inp, pages: m[2].trim(), raw: inner.slice(at, end).replace(/^[\s,;]+/, "") });
    at = end;
  }
  return out.length && !inner.slice(at).trim() ? out : null;
}

function inline(text: string, c: CiteCtx, key: string): ReactNode[] {
  const multi = c.inputs.length > 1;
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of text.matchAll(BRACKET)) {
    const refs = cites(m[1], c);
    // Not a citation, or none of it can be placed in a file: the text stays as the model wrote it.
    if (!refs || !refs.some((r) => r.inp)) continue;
    const idx = m.index ?? 0;
    if (idx > last) out.push(...bold(text.slice(last, idx), `${key}-t${i}`));
    refs.forEach((r, j) => {
      const k = `${key}-c${i}-${j}`;
      const inp = r.inp;
      const p = firstPage(r.pages);
      if (!inp || p == null) { out.push(<span key={k}>[{r.raw}]</span>); return; }
      const on = c.current?.page === p && c.current.input === inp.input;
      out.push(
        <button key={k} className={"cite" + (on ? " on" : "")} onClick={() => c.onCite({ input: inp.input, page: p })}
          title={`Open page ${r.pages} of ${inp.name}`}>{multi ? `${inp.input} ` : ""}p. {r.pages.replace(/\s*-\s*/g, "–")}</button>,
      );
    });
    last = idx + m[0].length;
    i++;
  }
  if (last < text.length) out.push(...bold(text.slice(last), `${key}-e`));
  return out;
}
function bold(text: string, key: string): ReactNode[] {
  // **bold**, *italic* or _italic_, and `code`
  return text.split(/(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|\b_[^_\s][^_]*_\b|`[^`]+`)/g).map((part, i) => {
    const k = `${key}-${i}`;
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) return <strong key={k}>{part.slice(2, -2)}</strong>;
    if (part.length > 2 && ((part.startsWith("*") && part.endsWith("*")) || (part.startsWith("_") && part.endsWith("_")))) return <em key={k}>{part.slice(1, -1)}</em>;
    if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) return <code key={k}>{part.slice(1, -1)}</code>;
    return <span key={k}>{part}</span>;
  });
}

const tableRow = (line: string): string[] | null => {
  const t = line.trim();
  if (!t.startsWith("|") || t.length < 3) return null;
  return t.replace(/^\|/, "").replace(/\|\s*$/, "").split("|").map((c) => c.trim());
};
const isRule = (cells: string[]) => cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));

/** Renders the Markdown that models write: headings, lists, tables, labelled lines, bold and italic.
 *  Page references stay links. Nothing is inserted as HTML. */
function Rendered({ text, c }: { text: string; c: CiteCtx }) {
  const blocks: ReactNode[] = [];
  let list: ReactNode[] = [];
  let ordered = false;
  let table: string[][] = [];
  const flushList = () => {
    if (!list.length) return;
    blocks.push(ordered ? <ol key={`l${blocks.length}`}>{list}</ol> : <ul key={`l${blocks.length}`}>{list}</ul>);
    list = [];
  };
  const flushTable = () => {
    if (!table.length) return;
    const k = `t${blocks.length}`;
    const hasHead = table.length > 1 && isRule(table[1]);
    const head = hasHead ? table[0] : null;
    const rows = (hasHead ? table.slice(2) : table).filter((r) => !isRule(r));
    blocks.push(
      <div className="tbl-wrap md" key={k}>
        <table className="table">
          {head ? <thead><tr>{head.map((h, i) => <th key={i}>{inline(h, c, `${k}h${i}`)}</th>)}</tr></thead> : null}
          <tbody>{rows.map((r, ri) => <tr key={ri}>{r.map((cell, ci) => <td key={ci}>{inline(cell, c, `${k}r${ri}c${ci}`)}</td>)}</tr>)}</tbody>
        </table>
      </div>);
    table = [];
  };
  const flush = () => { flushList(); flushTable(); };
  text.split("\n").forEach((raw, i) => {
    const line = raw.trimEnd();
    const k = `l${i}`;
    const cells = tableRow(line);
    if (cells) { flushList(); table.push(cells); return; }
    flushTable();
    if (!line.trim()) { flushList(); return; }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { flush(); blocks.push(<hr key={k} />); return; }
    const h = line.match(/^(#{1,5})\s+(.*)$/);
    if (h) { flush(); blocks.push(h[1].length <= 2 ? <h2 key={k}>{inline(h[2], c, k)}</h2> : <h3 key={k}>{inline(h[2], c, k)}</h3>); return; }
    const num = line.match(/^\s*(\d+)[.)]\s+(.*)$/);
    const bul = line.match(/^\s*[-*•]\s+(.*)$/);
    if (num || bul) {
      if (list.length && ordered !== !!num) flushList();
      ordered = !!num;
      // The number the model wrote is kept: a blank line or a sub-item between two items starts a new list on screen.
      list.push(num ? <li key={k} value={Number(num[1])}>{inline(num[2], c, k)}</li> : <li key={k}>{inline(bul![1], c, k)}</li>);
      return;
    }
    // A line that is only a short title, or only a label in capitals, reads as a heading.
    if (/^[A-Z][A-Za-z0-9 ,&/()'-]{2,60}:?$/.test(line.trim()) && (line.trim().split(" ").length <= 6 || line.trim() === line.trim().toUpperCase())) {
      flush(); blocks.push(<h3 key={k}>{line.trim().replace(/:$/, "")}</h3>); return;
    }
    flushList();
    // LABEL: value  ->  the label stands out, as on a form
    const lab = line.match(/^\s*((?:\*\*)?[A-Z][A-Z0-9 /&()'-]{1,44}(?:\*\*)?):\s+(.+)$/);
    if (lab) { blocks.push(<p key={k} className="kv"><strong>{lab[1].replace(/\*\*/g, "")}:</strong> {inline(lab[2], c, k)}</p>); return; }
    blocks.push(<p key={k}>{inline(line, c, k)}</p>);
  });
  flush();
  return <>{blocks}</>;
}

function csv(table: { columns: string[]; rows: Record<string, any>[] }): string {
  // A cell that a spreadsheet would read as a formula gets a leading apostrophe, so it stays text.
  const esc = (v: any) => {
    const s = String(v ?? "");
    return `"${(/^[=+\-@\t\r]/.test(s) && !/^-?\d+([.,]\d+)?$/.test(s) ? "'" + s : s).replace(/"/g, '""')}"`;
  };
  return [table.columns.map(esc).join(","), ...table.rows.map((r) => table.columns.map((c) => esc(r[c])).join(","))].join("\n");
}

export default function Results({ jobId }: { jobId: string }) {
  const [job, setJob] = useState<Job | null>(null);
  const [data, setData] = useState<Outputs | null>(null);
  const [tab, setTab] = useState(0);
  const [page, setPage] = useState<Ref | null>(null);
  const [cache, setCache] = useState<CacheUse | null>(null);

  const [loadErr, setLoadErr] = useState("");
  const [loadTry, setLoadTry] = useState(0);
  useEffect(() => {
    setLoadErr("");
    api<Job>(`/api/jobs/${jobId}?events=false`).then((j) => setJob({ ...j, graph: upgradeGraph(j.graph) })).catch((e) => toast(e.message, true));
    // The cache table is an extra: when it cannot be loaded the results are shown without it.
    api<CacheUse>(`/api/jobs/${jobId}/cache`).then(setCache).catch(() => setCache(null));
    api<Outputs>(`/api/jobs/${jobId}/outputs`).then(setData).catch((e) => { toast(e.message, true); setLoadErr(e.message || "Could not be loaded."); });
  }, [jobId, loadTry]);

  const out = data?.outputs[tab];
  // The switches that have something to say: they decided, took no path, or failed.
  const decided = (data?.switches || []).filter((g) => g.state === "done" || g.state === "skipped" || g.state === "failed");
  /** Whether a line leaves this switch by this path. */
  const leads = (switchId: string, exit: string) => (job?.graph?.edges || []).some((e) => e.source === switchId && e.data?.exit === exit);
  const inputs = data?.inputs || [];
  const multi = inputs.length > 1;
  const shownDoc = page ? inputs.find((i) => i.input === page.input) || inputs[0] : undefined;
  // A table's page cell: "2", "1-3", or with several documents "Invoice 2".
  // The file each table row came from. The server builds the rows item by item, in order: one row for each entry of
  // an item's lists, or one row for an item with no list. When the counts do not add up, no row is given a file here.
  const rowInput = useMemo(() => {
    if (!out?.table) return null;
    const obj = (v: any) => v !== null && typeof v === "object" && !Array.isArray(v);
    const owner: (string | null)[] = [];
    for (const it of out.items) {
      if (!obj(it.data)) continue;
      const lists = Object.values(it.data).filter((v) => Array.isArray(v) && v.length > 0 && obj(v[0])) as any[][];
      const n = lists.length ? lists.reduce((a, v) => a + v.length, 0) : 1;
      for (let k = 0; k < n; k++) owner.push(it.input);
    }
    return owner.length === out.table.rows.length ? owner : null;
  }, [out]);
  // `own` is the row's file: a 'page' column of the step's own holds only the number the model wrote, with no name.
  const cellRef = (v: string, own?: string | null): Ref | null => {
    const s = String(v).trim();
    // The input's name first, longest first: a name may itself end in a number ("File 2 3" is page 3 of File 2).
    const named = [...inputs].sort((a, b) => b.input.length - a.input.length).find((i) => s.startsWith(i.input + " "));
    const rest = named ? s.slice(named.input.length).trim() : s;
    if (!/^\d[\d,\s\-–]*$/.test(rest)) return null;
    const p = firstPage(rest);
    const inp = named || (own ? inputs.find((i) => i.input === own) : undefined) || inputs[0];
    return p != null && inp ? { input: inp.input, page: p } : null;
  };
  const download = (name: string, body: string, type: string) => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([body], { type }));
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  return (
    <div className="screen" style={{ height: "100%" }}>
      <TopBar
        crumbs={<><Link to="/activity">Activity</Link><span>/</span><Link to={`/runs/${jobId}`}>{job?.label || "Run"}</Link><span>/ Results</span></>}
        title={<h1 title={data?.document_name}>{multi ? inputs.map((i) => i.input).join(", ") : data?.document_name || "Results"}</h1>}
        badge={job ? <span className="pill gray">{job.flow_name}{job.flow_version ? ` · v${job.flow_version}` : ""}</span> : null}>
        <button className="btn" onClick={() => navigate(`/runs/${jobId}`)}>Back to the run</button>
      </TopBar>
      <div className="results">
        <div className="results-main">
          {!data ? (loadErr
            ? <p className="empty">The results could not be loaded: {loadErr} <button className="btn small" onClick={() => setLoadTry((n) => n + 1)}>Try again</button></p>
            : <p className="empty">Loading results…</p>) : null}
          {data && data.state !== "done" ? <div className="notice">This run is {data.state}. Results shown here may be incomplete.</div> : null}
          {job ? (
            <div className="vals">
              <span>Submitted <b className="mono">{fmtWhen(job.submitted_at)}</b></span><span>·</span>
              <span>Started <b className="mono">{fmtWhen(job.started_at)}</b></span><span>·</span>
              <span>Finished <b className="mono">{fmtWhen(job.finished_at)}</b></span>
              {job.finished_at ? <><span>·</span><span>Took <b className="mono">{fmtSecs(job.wall_s)}</b></span></> : null}
            </div>
          ) : null}
          {/* The pages each source sent, when it selected some, and what the run said about them. */}
          {inputs.some((i) => i.selection) ? (
            <div className="vals"><span>Pages sent</span>{inputs.filter((i) => i.selection).map((i) => (
              <span className="pill gray" key={i.node_id} title={`${i.name}: ${i.selected} of ${i.pages} pages`}>{multi ? `${i.input}: ` : ""}{i.selection} ({i.selected} of {i.pages})</span>))}</div>
          ) : null}
          {inputs.some((i) => i.notes?.length) ? <div className="notice">{inputs.flatMap((i) => i.notes || []).map((note, k) => <div key={k}>{note}</div>)}</div> : null}
          {data?.values?.length ? (
            <div className="vals"><span>Ran with</span>{data.values.map((v) => <span className="pill gray" key={v.name} title={`${v.name}: ${v.text}`}>{v.name}: {v.text}</span>)}</div>
          ) : null}
          {decided.length ? (
            <div className="switch-took">
              {decided.map((g) => (
                // A switch of a run that failed before it could decide: it took no path, and says which step failed.
                g.state === "failed" ? <span key={g.node_id}>Switch <b>{g.title}</b> <b>failed</b>{g.reason ? `. ${g.reason}.` : "."}</span>
                  : g.mode === "item" ? (
                    <div key={g.node_id}>
                      <span>Switch <b>{g.title}</b> sent each page down one path.</span>
                      <PathPages paths={g.paths} note={(id, items) => (items && job?.graph && !leads(g.node_id, id) ? ". No steps are on this path." : "")} />
                    </div>
                  )
                  : !g.exit ? <span key={g.node_id}>Switch <b>{g.title}</b> took <b>no path</b>{g.reason ? `: ${g.reason}.` : "."}</span>
                  // The path taken has nothing on it: the run is finished, not failed. Steps elsewhere in the flow
                  // may still have run, so the line speaks for this path only.
                  : job?.graph && !leads(g.node_id, g.exit) ? <span key={g.node_id}>Switch <b>{g.title}</b>: this document went to <b>{g.path}</b>. No steps are on that path, so nothing ran after it.{g.reason ? ` ${g.reason}.` : ""}</span>
                  : <span key={g.node_id}>Switch <b>{g.title}</b> took the path <b>{g.path}</b>.{g.reason ? ` ${g.reason}.` : ""}</span>
              ))}
            </div>
          ) : null}
          {data && data.outputs.length > 1 ? (
            <div className="out-tabs" role="tablist">
              {data.outputs.map((o, i) => <button key={o.node_id} role="tab" aria-selected={tab === i} onClick={() => setTab(i)}>{o.title}</button>)}
            </div>
          ) : null}
          {out ? (
            <>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <h2 style={{ fontSize: 20 }}>{out.title}</h2>
                <span style={{ display: "flex", gap: 8 }}>
                  {out.format === "table" && out.table ? <button className="btn small" onClick={() => download(`${out.title}.csv`, csv(out.table!), "text/csv")}><Icon name="download" />CSV</button> : null}
                  {out.items.some((i) => i.text) ? <button className="btn small" onClick={() => download(`${out.title}.md`, out.items.map((i) => i.text || "").join("\n\n"), "text/markdown")}><Icon name="download" />Text</button> : null}
                </span>
              </div>
              {(out as any).skipped || ((out as any).state === "failed" && (out as any).skip_reason) ? <p className="empty">This output was not written. {(out as any).skip_reason ? `${(out as any).skip_reason}.` : "The step that writes it did not run."}</p>
                : !out.items.length ? <p className="empty">This output is empty. No items reached it.</p> : null}
              {out.format === "table" && out.table && out.items.some((i) => i.truncated) ? (
                <div className="notice" style={{ marginBottom: 12 }}>At least one reply behind this table was cut off at the step's max output tokens, so rows may be missing. Raise it and run again.</div>
              ) : null}
              {out.format === "table" && out.table ? (
                <div className="tbl-wrap keep-head">
                  <table className="table">
                    <thead><tr>{out.table.columns.map((c) => <th key={c}>{c.replace(/_/g, " ")}</th>)}</tr></thead>
                    <tbody>
                      {out.table.rows.map((r, i) => (
                        <tr key={i}>
                          {out.table!.columns.map((c) => (
                            <td key={c}>{c === "page" ? (() => {
                              const ref = cellRef(String(r[c]), rowInput?.[i]);
                              return <button className={"cite" + (ref && page?.page === ref.page && page.input === ref.input ? " on" : "")} onClick={() => setPage(ref)}>{multi && ref ? `${ref.input} ` : ""}p. {ref ? String(r[c]).replace(ref.input, "").trim() : r[c]}</button>;
                            })() : String(r[c] ?? "")}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : out.items.length ? (
                <div className="doc">
                  {out.items.map((it, i) => (
                    <div key={i}>
                      {out.items.length > 1 ? <div className="item-sep">{it.input ? `${it.input} · pages` : "Pages"} {pageRanges(it.pages)}</div> : null}
                      {it.truncated ? <div className="notice" style={{ marginBottom: 12 }}>This output was cut off at the step's max output. Raise it and run again for the full text.</div> : null}
                      {it.text ? <Rendered text={it.text} c={{ onCite: setPage, current: page, inputs, fallback: it.input || inputs[0]?.input || "" }} /> : <pre className="raw">{JSON.stringify(it.data, null, 1)}</pre>}
                    </div>
                  ))}
                </div>
              ) : null}
              <p className="hint">Select a page reference to view the page.</p>
            </>
          ) : null}
          {data && cache?.cost ? <CostTable c={cache.cost} /> : null}
          {data && cache ? <CacheTable c={cache} /> : null}
        </div>
        {page != null && data && shownDoc ? (
          <aside className="viewer" aria-label="Source page">
            <div className="vh">
              <strong>{multi ? `${shownDoc.input} · ` : ""}{shownDoc.name} · page {Math.min(page.page, shownDoc.pages)}{page.page > shownDoc.pages ? ` (the last page; the text cites page ${page.page})` : ""}</strong>
              <span style={{ display: "flex", gap: 4 }}>
                <button className="btn small" disabled={page.page <= 1} onClick={() => setPage({ ...page, page: Math.min(page.page, shownDoc.pages) - 1 })}>Previous</button>
                <button className="btn small" disabled={page.page >= shownDoc.pages} onClick={() => setPage({ ...page, page: page.page + 1 })}>Next</button>
                <button className="icon-btn" aria-label="Close page" onClick={() => setPage(null)}><Icon name="x" size={16} /></button>
              </span>
            </div>
            <PageView doc={shownDoc} page={page.page} />
          </aside>
        ) : null}
      </div>
    </div>
  );
}
