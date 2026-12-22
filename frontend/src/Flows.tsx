import { useEffect, useRef, useState } from "react";
import { api, Flow, fmtAgo, navigate } from "./lib";
import { Icon, Link, Modal, toast, TopBar } from "./ui";

type Folder = { folder_id: string; name: string; parent_id: string | null };
const here = (id: string | null) => (id ? `/folders/${id}` : "/");

/** A window that asks for a folder's name: for a new folder and for renaming one. */
function NameWindow({ title, start, action, onDone, onClose }: {
  title: string; start: string; action: string; onDone: (name: string) => Promise<void>; onClose: () => void;
}) {
  const [name, setName] = useState(start);
  const go = () => { if (name.trim()) onDone(name.trim()); };
  return (
    <Modal title={title} onClose={onClose}>
      <div className="field">
        <label htmlFor="folder-name">Name</label>
        <input id="folder-name" className="input" autoFocus maxLength={80} value={name} onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && go()} />
      </div>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={!name.trim()} onClick={go}>{action}</button>
      </div>
    </Modal>
  );
}

/** A window that lists every place a flow or a folder can be moved to. A folder cannot go into itself or into
 *  a folder inside it, and the place something is already in is shown but cannot be chosen. */
function MoveWindow({ what, folders, from, moving, onPick, onClose }: {
  what: string; folders: Folder[]; from: string | null; moving?: string; onPick: (to: string | null) => void; onClose: () => void;
}) {
  const rows: { id: string | null; name: string; depth: number }[] = [{ id: null, name: "Flows (top level)", depth: 0 }];
  const walk = (parent: string | null, depth: number) => {
    for (const f of folders.filter((x) => x.parent_id === parent && x.folder_id !== moving)) {
      rows.push({ id: f.folder_id, name: f.name, depth });
      walk(f.folder_id, depth + 1);
    }
  };
  walk(null, 1);
  return (
    <Modal title={`Move "${what}" to`} onClose={onClose}>
      <div className="move-list">
        {rows.map((r) => (
          <button key={r.id || "top"} disabled={r.id === from} style={{ paddingLeft: 8 + r.depth * 18 }} onClick={() => onPick(r.id)}>
            <Icon name={r.id ? "folder" : "list"} />{r.name}{r.id === from ? " · it is here now" : ""}
          </button>
        ))}
      </div>
    </Modal>
  );
}


export default function Flows({ folderId = null }: { folderId?: string | null }) {
  const [flows, setFlows] = useState<Flow[] | null>(null);
  const [folders, setFolders] = useState<Folder[] | null>(null);
  const [win, setWin] = useState<null | { kind: "new" } | { kind: "rename"; folder: Folder } | { kind: "move-flow"; flow: Flow } | { kind: "move-folder"; folder: Folder }>(null);

  const load = () => Promise.all([api<Flow[]>("/api/flows"), api<Folder[]>("/api/folders")])
    .then(([f, d]) => { setFlows(f); setFolders(d); }).catch((e) => toast(e.message, true));
  // Read again when a folder is opened: it may have been deleted or renamed from another tab since.
  useEffect(() => { load(); }, [folderId]);

  const folder = folderId ? (folders || []).find((f) => f.folder_id === folderId) || null : null;
  const gone = !!folderId && folders !== null && !folder;         // the address names a folder that was deleted
  const trail: Folder[] = [];
  for (let f = folder; f && trail.length < 50; f = (folders || []).find((x) => x.folder_id === f!.parent_id) || null) trail.unshift(f);
  const inside = (folders || []).filter((f) => f.parent_id === folderId);
  const shown = (flows || []).filter((f) => (f.folder_id || null) === folderId);
  const holds = (id: string) => {
    const n = (flows || []).filter((f) => f.folder_id === id).length, d = (folders || []).filter((f) => f.parent_id === id).length;
    const parts = [n ? `${n} flow${n === 1 ? "" : "s"}` : "", d ? `${d} folder${d === 1 ? "" : "s"}` : ""].filter(Boolean);
    return parts.join(", ") || "Empty";
  };

  // Every folder change goes through here: the window closes and the lists are read again whether it worked or not.
  const change = async (work: () => Promise<unknown>, said: string) => {
    try { await work(); toast(said); setWin(null); } catch (e: any) { toast(e.message, true); }
    load();
  };
  const removeFolder = (f: Folder) => {
    // The server refuses a folder that is not empty; saying so here saves the round trip and the question.
    if (holds(f.folder_id) !== "Empty") { toast(`"${f.name}" is not empty. Move or delete what is inside it first.`, true); return; }
    if (!window.confirm(`Delete the folder "${f.name}"?`)) return;
    change(() => api(`/api/folders/${f.folder_id}`, { method: "DELETE" }), `${f.name} deleted`);
  };

  // One request at a time: a double click made two flows.
  const busy = useRef(false);
  const create = async () => {
    if (busy.current) return;
    busy.current = true;
    try {
      const f = await api<Flow>("/api/flows", { json: { name: "Untitled flow", folder_id: folderId } });
      navigate(`/flows/${f.flow_id}`);
    } catch (e: any) { busy.current = false; toast(e.message, true); }
  };
  // A file made by Export in the builder: a name, a description and a graph. It becomes a new draft.
  const importFlow = async (file: File | undefined) => {
    if (!file) return;
    try {
      const d = JSON.parse(await file.text());
      if (!d || typeof d !== "object" || !d.graph || typeof d.graph !== "object") throw new Error("This file does not hold a flow.");
      const f = await api<Flow>("/api/flows", { json: { name: String(d.name || file.name.replace(/(\.flow)?\.json$/i, "") || "Imported flow"), description: String(d.description || ""), graph: d.graph, folder_id: folderId } });
      toast(`${f.name} imported as a draft`);
      navigate(`/flows/${f.flow_id}`);
    } catch (e: any) { toast(e instanceof SyntaxError ? "This file is not valid JSON." : e.message, true); }
  };
  const duplicate = async (id: string) => {
    if (busy.current) return;
    busy.current = true;
    try {
      const f = await api<Flow>(`/api/flows/${id}/duplicate`, { method: "POST" });
      navigate(`/flows/${f.flow_id}`);
    } catch (e: any) { busy.current = false; toast(e.message, true); }
  };
  const remove = async (f: Flow) => {
    if (!window.confirm(`Delete "${f.name}"? Its past runs stay in Activity.`)) return;
    try {
      await api(`/api/flows/${f.flow_id}`, { method: "DELETE" });
      toast(`${f.name} deleted`);
    } catch (e: any) { toast(e.message, true); }
    load();
  };

  return (
    <div className="screen">
      <TopBar crumbs={<span>Document Engine</span>} title={<h1>Flows</h1>}>
        <label className="btn" aria-disabled={gone || undefined} style={gone ? { opacity: 0.5, pointerEvents: "none" } : { cursor: "pointer" }} title="Create a flow from an exported file">
          <Icon name="doc" />Import
          <input type="file" accept=".json,application/json" className="sr" disabled={gone} onChange={(e) => { importFlow(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
        <button className="btn" disabled={gone} onClick={() => setWin({ kind: "new" })} title="Make a folder here to group flows"><Icon name="folder" />New folder</button>
        <button className="btn primary" disabled={gone} onClick={create}><Icon name="plus" />New flow</button>
      </TopBar>
      <div className="page">
        <div className="page-head">
          <div>
            <h1>Flows</h1>
            <p>A flow is a set of steps applied to one or more files: PDFs, images or text files. Each step is a model call, and the connection into it
              says how it is applied: over windows of pages, once over everything, or only to pages that match a rule.</p>
          </div>
        </div>
        {folderId ? (
          <div className="crumbs-row">
            <Link to="/">Flows</Link>
            {trail.map((f, i) => <span key={f.folder_id} style={{ display: "contents" }}><span>›</span>
              {i === trail.length - 1 ? <strong>{f.name}</strong> : <Link to={here(f.folder_id)}>{f.name}</Link>}</span>)}
          </div>
        ) : null}
        {gone ? <p className="empty">This folder no longer exists. <Link to="/">Back to flows</Link></p> : null}
        {flows === null ? <p className="empty">Loading flows…</p> : null}
        {flows && !gone && shown.length === 0 && inside.length === 0 ? <p className="empty">{folderId ? "This folder is empty." : "No flows yet."}</p> : null}
        {inside.length ? (
          <div className="folders">
            {inside.map((f) => (
              <div key={f.folder_id} className="folder" role="button" tabIndex={0} onClick={() => navigate(here(f.folder_id))}
                onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && navigate(here(f.folder_id))}>
                <div className="head"><Icon name="folder" /><h3>{f.name}</h3></div>
                <div className="row" onClick={(e) => e.stopPropagation()}>
                  <span className="hint">{holds(f.folder_id)}</span>
                  <span style={{ display: "flex", gap: 4 }}>
                    <button className="btn small ghost" onClick={() => setWin({ kind: "rename", folder: f })}>Rename</button>
                    <button className="btn small ghost" onClick={() => setWin({ kind: "move-folder", folder: f })}>Move</button>
                    <button className="btn small ghost danger" onClick={() => removeFolder(f)}><Icon name="trash" />Delete</button>
                  </span>
                </div>
              </div>
            ))}
          </div>
        ) : null}
        <div className="cards">
          {shown.map((f) => (
            <div key={f.flow_id} className="card" role="button" tabIndex={0}
              onClick={() => navigate(`/flows/${f.flow_id}`)}
              onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && navigate(`/flows/${f.flow_id}`)}>
              <div className="row">
                <h3>{f.name}</h3>
                {f.is_sample ? <span className="pill gray">Sample</span> : null}
              </div>
              <p>{f.description || "No description."}</p>
              <div className="meta">
                <span>{f.version ? `v${f.version}` : "Draft"}{!f.published_version ? "" : f.published_version === f.version ? " · Published" : ` · v${f.published_version} is published`}</span>
                <span>{f.nodes || 0} block{f.nodes === 1 ? "" : "s"}</span>
                <span>{f.runs || 0} runs</span>
                <span>Last run {fmtAgo(f.last_run)}</span>
              </div>
              <div className="row" onClick={(e) => e.stopPropagation()}>
                <span className="hint">Edited {fmtAgo(f.updated_at)}</span>
                <span style={{ display: "flex", gap: 4 }}>
                  <button className="btn small ghost" onClick={() => setWin({ kind: "move-flow", flow: f })} title="Put this flow in a folder"><Icon name="folder" />Move</button>
                  <button className="btn small ghost" onClick={() => duplicate(f.flow_id)}><Icon name="copy" />Duplicate</button>
                  {!f.is_sample ? (
                    <button className="btn small ghost danger" onClick={() => remove(f)}><Icon name="trash" />Delete</button>
                  ) : null}
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>
      {win?.kind === "new" ? <NameWindow title="New folder" start="" action="Create" onClose={() => setWin(null)}
        onDone={(name) => change(() => api("/api/folders", { json: { name, parent_id: folderId } }), `${name} created`)} /> : null}
      {win?.kind === "rename" ? <NameWindow title={`Rename "${win.folder.name}"`} start={win.folder.name} action="Rename" onClose={() => setWin(null)}
        onDone={(name) => change(() => api(`/api/folders/${win.folder.folder_id}`, { method: "PUT", json: { name } }), "Renamed")} /> : null}
      {win?.kind === "move-flow" ? <MoveWindow what={win.flow.name} folders={folders || []} from={win.flow.folder_id || null} onClose={() => setWin(null)}
        onPick={(to) => change(() => api(`/api/flows/${win.flow.flow_id}/folder`, { method: "PUT", json: { folder_id: to } }), `${win.flow.name} moved`)} /> : null}
      {win?.kind === "move-folder" ? <MoveWindow what={win.folder.name} folders={folders || []} from={win.folder.parent_id} moving={win.folder.folder_id} onClose={() => setWin(null)}
        onPick={(to) => change(() => api(`/api/folders/${win.folder.folder_id}`, { method: "PUT", json: { parent_id: to } }), `${win.folder.name} moved`)} /> : null}
    </div>
  );
}
