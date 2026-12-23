import { useEffect, useState } from "react";
import { api, ApiError, Flow } from "./lib";
import { Icon, Modal, toast } from "./ui";

interface Contract {
  name: string; flow_id: string; version: number; description: string;
  /** page_selection: "all", "fixed" (the flow's own pages, in selected_pages) or "caller" (a caller may send pages). */
  files: { name: string; page_selection?: "all" | "fixed" | "caller"; selected_pages?: string }[];
  values: { name: string; type: string; required: boolean; default: unknown; choices?: string[]; description: string }[];
  /** result: "fields" when the step that writes the output has a schema (each item then has data, and the output a table). */
  outputs: { name: string; format: string; step: string | null; result: "text" | "fields";
    fields?: { name: string; type: string; choices?: string[]; columns?: string[]; description: string }[]; columns?: string[] }[];
  results_example?: unknown;
}
const FIELD: Record<string, string> = { string: "text", number: "number", boolean: "yes or no", enum: "one of", list: "list", table: "table" };
const TYPE: Record<string, string> = { text: "Text", number: "Number", choice: "Choice", yesno: "Yes or no", json: "JSON" };

/** The flow's name as it can be written in an address: "Contract file review" -> contract-file-review. */
export function flowSlug(name: string): string {
  // As the server matches names: letters and digits of any script, everything else a separator.
  return name.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "");
}
const fileName = (input: string) => (flowSlug(input) || "file") + ".pdf";
const example = (v: Contract["values"][number]): unknown =>
  v.default ?? (v.type === "number" ? 1 : v.type === "yesno" ? true : v.type === "choice" ? v.choices?.[0] ?? "" : v.type === "json" ? {} : "…");
const sh = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`;

function Code({ text, label }: { text: string; label: string }) {
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Could not copy. Select the text instead.", true); }
  };
  return (
    <div className="code-box">
      <div className="code-head"><span>{label}</span><button className="btn small ghost" onClick={copy}><Icon name="copy" />Copy</button></div>
      <pre>{text}</pre>
    </div>
  );
}

/** How to run the published version of a flow from code: what it needs and commands to copy. */
export default function ApiPanel({ flow, dirty, onClose, onUnpublished }: {
  flow: Flow; dirty: boolean; onClose: () => void; onUnpublished: (f: Flow) => void;
}) {
  const [c, setC] = useState<Contract | null>(null);
  const [state, setState] = useState<"loading" | "ok" | "none">("loading");
  const [failed, setFailed] = useState("");       // a request that failed is not the same as a flow that is not published
  useEffect(() => {
    api<Contract>(`/api/v1/flows/${flow.flow_id}`).then((r) => { setC(r); setState("ok"); })
      .catch((e) => { setFailed(e instanceof ApiError && e.status === 404 ? "" : e.message || "The request failed."); setState("none"); });
  }, [flow.flow_id, flow.published_version]);

  const unpublish = async () => {
    if (!window.confirm(`Unpublish "${flow.name}"? Callers will no longer be able to start it. Jobs already started carry on.`)) return;
    try { onUnpublished(await api<Flow>(`/api/flows/${flow.flow_id}/unpublish`, { method: "POST" })); toast("Unpublished"); }
    catch (e: any) { toast(e.message, true); }
  };

  const origin = window.location.origin;
  let body = null;
  if (state === "loading") body = <p className="hint">Loading…</p>;
  else if (failed) body = <p className="hint">This could not be loaded: {failed}</p>;
  else if (state === "none" || !c) {
    body = <p className="hint">This flow is not published, so it cannot be run from code yet. Choose <strong>Publish</strong> in the
      top bar. Publishing makes the flow as it is now available under its name.</p>;
  } else {
    const url = `${origin}/api/v1/flows/${encodeURI(flowSlug(c.name)) || c.flow_id}/jobs`;
    const vals = Object.fromEntries(c.values.map((v) => [v.name, example(v)]));
    // Pages are sent only for the file inputs that let a caller choose them. One file: the pages alone.
    const choosers = c.files.filter((f) => f.page_selection === "caller");
    const pagesField = !choosers.length ? [] : c.files.length === 1 ? [`  --form-string ${sh(`pages=${choosers[0].selected_pages || "1-5"}`)}`]
      : [`  --form-string ${sh(`pages=${JSON.stringify(Object.fromEntries(choosers.map((f) => [f.name, f.selected_pages || "1-5"])))}`)}`];
    // The hosted application answers only a request that carries a sign-in token. On this machine none is needed.
    const hosted = !["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
    const auth = hosted ? ` -H "Authorization: Bearer $DATABRICKS_TOKEN"` : "";
    const submit = [`curl -X POST ${sh(url)}${auth}`,
      ...c.files.map((f) => `  -F ${sh(`${c.files.length === 1 ? "file" : f.name}=@${fileName(f.name)}`)}`),
      ...pagesField,
      ...(c.values.length ? [`  --form-string ${sh(`values=${JSON.stringify(vals)}`)}`] : [])].join(" \\\n");
    const stale = dirty || flow.version !== flow.published_version;
    body = (
      <>
        <p className="hint">Callers run <strong>version {c.version}</strong> of this flow by its name{c.name !== flow.name ? <>, which is still <strong>{c.name}</strong> until you publish again</> : null}.
          {stale ? " Changes made since then are not live until you publish again." : " It matches what is on the canvas."}</p>
        <div className="api-needs">
          <div><span className="caps">Files</span>
            {c.files.map((f) => <div key={f.name} className="api-row"><strong>{f.name}</strong><span>a PDF, an image or a text file{
              f.page_selection === "fixed" ? ` · only pages ${f.selected_pages} are sent`
              : f.page_selection === "caller" ? ` · the caller may send "pages"; without them ${f.selected_pages ? `pages ${f.selected_pages} are sent` : "every page is sent"}` : ""}</span></div>)}
          </div>
          <div><span className="caps">Values</span>
            {c.values.length === 0 ? <div className="api-row"><span>None</span></div> : null}
            {c.values.map((v) => (
              <div key={v.name} className="api-row"><strong>{v.name}</strong>
                <span>{TYPE[v.type] || v.type}{v.choices?.length ? `: ${v.choices.join(", ")}` : ""} · {v.required ? "required" : `default ${typeof v.default === "boolean" ? (v.default ? "yes" : "no") : JSON.stringify(v.default)}`}</span></div>
            ))}
          </div>
        </div>
        <Code label="1. Start a job. The reply holds the job id." text={submit} />
        <Code label="2. Check its status until it is done." text={`curl ${sh(`${origin}/api/v1/jobs/JOB_ID`)}${auth}`} />
        <Code label="3. Fetch the results." text={`curl ${sh(`${origin}/api/v1/jobs/JOB_ID/results`)}${auth}`} />
        <p className="hint">Replace the file names and JOB_ID. The file names are examples only: a file can be a PDF, an image or a text file.
          {hosted ? <> Set <code>DATABRICKS_TOKEN</code> first to a Databricks OAuth token for this workspace: the hosted application refuses a request without one.</> : null}</p>
        <div className="api-back">
          <span className="caps">What comes back</span>
          <p className="hint" style={{ margin: 0 }}>The results hold one entry in <code>outputs</code> for each output of the flow, in this order.
            Every entry has <code>text</code> and <code>items</code>. An output whose step did not run is still listed, with <code>skipped</code> and a <code>reason</code>.</p>
          {c.outputs.length === 0 ? <div className="api-row"><span>This flow has no outputs.</span></div> : null}
          {c.outputs.map((o, i) => (
            <div key={i} className="api-row">
              <strong>{o.name}</strong>
              <span>{o.step ? `written by ${o.step} · ` : ""}{o.result === "fields"
                ? <>each item has <code>data</code> with the fields below, and the output has a <code>table</code></>
                : <>text only, with page references where the step gives them</>}</span>
              {o.fields?.length ? (
                <details>
                  <summary>{o.fields.length} field{o.fields.length === 1 ? "" : "s"} · table columns: {(o.columns || []).join(", ")}</summary>
                  <table className="api-fields"><tbody>
                    {o.fields.map((f) => (
                      <tr key={f.name}><td><code>{f.name}</code></td>
                        <td>{FIELD[f.type] || f.type}{f.choices?.length ? ` ${f.choices.join(", ")}` : ""}{f.columns?.length ? ` with columns ${f.columns.join(", ")}` : ""}</td>
                        <td>{f.description}</td></tr>
                    ))}
                  </tbody></table>
                </details>
              ) : null}
            </div>
          ))}
          {c.results_example ? (
            <details>
              <summary>An example of the results reply</summary>
              <Code label="The shape of the reply, with placeholder values." text={JSON.stringify(c.results_example, null, 2)} />
            </details>
          ) : null}
        </div>
        <div style={{ display: "flex", justifyContent: "flex-end" }}>
          <button className="btn danger" onClick={unpublish}>Unpublish</button>
        </div>
      </>
    );
  }
  return <Modal title={`Run "${flow.name}" from code`} onClose={onClose} wide>{body}</Modal>;
}
