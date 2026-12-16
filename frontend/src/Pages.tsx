// Page selection on a source: which pages of a file leave it. Written as pages and ranges with commas between
// them ("1-5, 9, 56-60", "10-"); nothing written means every page. The engine checks what is written (see
// doc_engine/page_selection.py); the check here is the same one, so a mistake shows while it is typed.

export type PageMode = "all" | "fixed" | "caller";

/** A source's pages as its author set them: nothing, fixed pages, or pages the run may supply. */
export function pagesOf(data: any): { mode: PageMode; pages: string } {
  const pages = typeof data?.pages === "string" || typeof data?.pages === "number" ? String(data.pages).trim() : "";
  return { mode: data?.pages_caller === true ? "caller" : pages ? "fixed" : "all", pages };
}

/** What is wrong with a selection as written, or null. Nothing written is fine: it means every page. */
export function pagesProblem(spec: string): string | null {
  const text = (spec || "").trim();
  if (!text) return null;
  for (const raw of text.split(",")) {
    const part = raw.trim();
    if (!part) return "There is a comma with no page beside it.";
    if (part.startsWith("-")) return `"${part}" is not a page: page numbers start at 1, and a range needs its first page.`;
    const m = /^(\d+)\s*(-)?\s*(\d+)?$/.exec(part);
    if (!m || (!m[2] && m[3] !== undefined)) return `"${part}" is not a page or a range of pages. Write them like 1-5, 9, 56-60 or 10-.`;
    const first = Number(m[1]), last = m[3] === undefined ? null : Number(m[3]);
    if (first < 1 || (last !== null && last < 1)) return `"${part}" names page 0. Page numbers start at 1.`;
    if (last !== null && last < first) return `"${part}" runs backwards. Write it as ${last}-${first}.`;
  }
  return null;
}

export interface PageSource { id: string; title: string; data: any }

/** The pages to send with a run: only for sources that let a run choose, and only where something was typed. */
export function pagesToSend(sources: PageSource[], typed: Record<string, string>): Record<string, string> | undefined {
  const out: Record<string, string> = {};
  for (const s of sources) {
    const v = (typed[s.id] || "").trim();
    if (v && pagesOf(s.data).mode === "caller") out[s.id] = v;
  }
  return Object.keys(out).length ? out : undefined;
}

/** True when some typed selection cannot be read: the run would be refused. */
export function pagesBlocked(sources: PageSource[], typed: Record<string, string>): boolean {
  return sources.some((s) => pagesOf(s.data).mode === "caller" && pagesProblem(typed[s.id] || "") !== null);
}

/** Where a run is started: a box for each source that lets the run choose its pages, and a line for each
 *  source whose pages the flow fixes. A source with nothing set shows nothing. */
export function PagesForm({ sources, typed, onChange }: { sources: PageSource[]; typed: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const multi = sources.length > 1;
  const shown = sources.filter((s) => pagesOf(s.data).mode !== "all");
  if (!shown.length) return null;
  return (
    <>
      {shown.map((s) => {
        const { mode, pages } = pagesOf(s.data);
        if (mode === "fixed") return <p className="hint" key={s.id}>{multi ? `${s.title}: only` : "Only"} pages {pages} are sent. The flow fixes them.</p>;
        const wrong = pagesProblem(typed[s.id] || "");
        return (
          <div className="field" key={s.id}>
            <label htmlFor={`pg-${s.id}`}>{multi ? `Pages of ${s.title}` : "Pages"} <span className="vhint">optional</span></label>
            <input id={`pg-${s.id}`} className="input" placeholder={pages || "Every page"} value={typed[s.id] || ""}
              onChange={(e) => onChange({ ...typed, [s.id]: e.target.value })} />
            {wrong ? <p className="hint" style={{ color: "var(--warn-text)" }}>{wrong}</p>
              : <p className="hint">Such as 1-5, 9 or 10- for page 10 to the end. Left empty, {pages ? `pages ${pages} are sent` : "every page is sent"}. PDF files only.</p>}
          </div>
        );
      })}
    </>
  );
}
