"""The public endpoint: run a published flow by name, then poll for status and results.

    GET  /api/v1/flows                    the published flows and what each one needs
    GET  /api/v1/flows/{flow}             one flow: its files, values and outputs
    POST /api/v1/flows/{flow}/jobs        start a job; the reply holds the job id
    GET  /api/v1/jobs/{job_id}            status
    GET  /api/v1/jobs/{job_id}/results    the outputs, once the job is done
    POST /api/v1/jobs/{job_id}/cancel     stop a job
    POST /api/v1/files                    store a file for reuse; the reply holds its id

`{flow}` is the flow's name (case, spacing and punctuation do not matter, so "Contract file review" and
"contract-file-review" are the same flow) or its flow id. Only the published version of a flow runs here;
edits made in the builder, a new name included, change nothing for callers until the flow is published again.

Everything a caller sends is checked before a job exists: a refused request creates no job and stores no file
it did not already hold. There are no callbacks; callers poll the status address.
"""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import flows, planner
from .config import Section
from .db import Db
from .documents import MAX_FILE_BYTES, FileTooLarge, read_body, read_part
from .documents import store_document
from .page_selection import PagesError

ACTIVE = ("queued", "running")
MAX_JSON_BYTES = 2 * 1024 * 1024


def flow_key(name: Any) -> str:
    """A flow's name as callers may write it: case, spacing and punctuation do not matter."""
    return flows.name_key(name)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def output_contract(graph: dict, nodes: dict, n: dict) -> dict:
    """What one Output block gives a caller: its name and format, the step that writes it, and what each of its
    results holds. "result" is "fields" when that step has a schema: every item of the output then has "data"
    with the "fields" listed here, and the output has a "table" with these "columns" first (flows.table_columns).
    It is "text" otherwise: the items hold text only, and there is no table. The format ("text" or "table") is
    how the Results screen shows the output; it does not change what a caller receives."""
    inc = flows.incoming(graph, n["id"])
    feeder = nodes.get(inc[0]["source"]) if inc else None
    out = flows.step_data(feeder)["output"] if feeder and feeder["type"] == "step" else {"type": "text", "fields": []}
    fields = [f for f in out.get("fields") or [] if (f.get("name") or "").strip()] if out.get("type") == "schema" else []
    entry: dict[str, Any] = {"name": flows.node_title(nodes[n["id"]]), "format": (n.get("data") or {}).get("format", "text"),
                             "step": flows.node_title(feeder) if feeder else None,
                             "result": "fields" if fields else "text"}
    if fields:
        entry["fields"] = [{"name": f["name"].strip(), "type": f.get("type", "string"),
                            **({"choices": [str(v) for v in f.get("values") or []]} if f.get("type") == "enum" else {}),
                            **({"columns": [str(c) for c in f.get("columns") or []]} if f.get("type") == "table" else {}),
                            "description": (f.get("description") or "").strip()} for f in fields]
        entry["columns"] = flows.table_columns(fields)
    return entry


def _example_value(f: dict) -> Any:
    t = f["type"]
    if t == "number":
        return 0
    if t == "boolean":
        return True
    if t == "enum":
        return (f.get("choices") or ["…"])[0]
    if t == "list":
        return ["…"]
    if t == "table":
        return [{c: "…" for c in f.get("columns") or []}]
    return "…"


def _example_input(v: dict) -> Any:
    """A placeholder of the input's type, for a value that has no default and so is always sent."""
    return {"number": 0, "yesno": True, "json": {}}.get(v["type"], (v.get("choices") or ["…"])[0] if v["type"] == "choice" else "…")


def _default(i: dict) -> Any:
    """An input's default as the engine reads it: 5 and not "5" for a number, true and not "yes" for a yes or no."""
    if i["default"] is None:
        return None
    try:
        return flows.coerce_value(i, i["default"])
    except ValueError:
        return i["default"]


def results_example(c: dict, graph: dict | None = None) -> dict:
    """A results reply of the shape GET /api/v1/jobs/{id}/results gives for this flow, with placeholder values.
    Made from the flow's description alone, so a caller can see what comes back before running anything."""
    outs = []
    # With more than one file, each item says which file input its pages are from.
    many = len(c["files"]) > 1
    from_file: list[str | None] = []           # per output, in the description's order: the file its pages are from
    if many and graph is not None:
        nodes, order = flows.nodes_by_id(graph), flows.drawn_order(graph)
        for n in sorted((n for n in graph.get("nodes", []) if n["type"] == "output"), key=lambda n: order(n["id"])):
            src = flows.lineage_source(graph, n["id"])
            from_file.append(flows.node_title(nodes[src]) if src in nodes else None)
    for k, o in enumerate(c["outputs"]):
        which = {"input": (from_file[k] if k < len(from_file) else None) or c["files"][0]["name"]} if many else {}
        fields = o.get("fields") or []
        data = {f["name"]: _example_value(f) for f in fields} if fields else None
        entry: dict[str, Any] = {"name": o["name"], "format": o["format"], "text": "…",
                                 "items": [{"pages": [1], **which, "text": "…", "data": data, "truncated": False}], "skipped": False}
        if fields:
            entry["table"] = {"columns": o["columns"], "rows": [{col: "…" for col in o["columns"]}]}
        outs.append(entry)
    return {"job_id": "job_…", "status": "done", "flow": c["name"], "flow_version": c["version"],
            "finished_at": "2026-01-01T00:00:00Z",
            "files": [{"input": f["name"], "file_id": "doc_…", "name": "…", "kind": "pdf", "pages": 1, "pages_sent": 1,
                       "selected_pages": None, "notes": []} for f in c["files"]],
            "values": {v["name"]: (v["default"] if v["default"] is not None else _example_input(v)) for v in c["values"]},
            "switches": _example_switches(graph), "outputs": outs}


def _example_switches(graph: dict | None) -> list[dict]:
    """One placeholder entry per switch of the flow, in the shape the results give (planner.switch_summary): a
    switch that decides for the whole document is shown as having taken its first path, and one that sorts item
    by item as having sorted one item to it."""
    if graph is None:
        return []
    nodes = flows.nodes_by_id(graph)
    out = []
    for nid in flows.topo_order(graph):
        n = nodes.get(nid)
        if n is None or not flows.is_switch(n):
            continue
        exits = flows.switch_exits(n)
        by_item = flows.switch_data(n)["mode"] == "item"
        first = exits[0]
        out.append({"switch": flows.node_title(n), "status": "done", "mode": "item" if by_item else "document",
                    "exit": None if by_item else first["id"], "path": None if by_item else first["name"],
                    "reason": None if by_item else "…",
                    "paths": [{"id": x["id"], "name": x["name"], "items": 1 if x is first else 0,
                               "pages": [1] if x is first else []} for x in exits]})
    return out


def contract(flow: dict, graph: dict, base: str = "") -> dict:
    """What a caller needs to know to run a published flow."""
    nodes = flows.nodes_by_id(graph)
    order = flows.drawn_order(graph)
    outs = sorted((n for n in graph.get("nodes", []) if n["type"] == "output"), key=lambda n: order(n["id"]))
    return {
        "name": flow["name"], "flow_id": flow["flow_id"], "version": flow["published_version"],
        "description": flow.get("description") or "",
        # "page_selection" says what a file input does with pages: "all" (every page is sent), "fixed" (the flow
        # sends the pages in "selected_pages" and a caller cannot change them) or "caller" (a caller may send
        # "pages" with the job; "selected_pages" is what is sent when it does not, and "" there means every page).
        "files": [{"name": flows.node_title(n), "page_selection": flows.source_pages(n)["mode"],
                   "selected_pages": flows.source_pages(n)["pages"]} for n in flows.sources(graph)],
        "values": [{"name": i["name"], "type": i["type"], "required": i["default"] is None, "default": _default(i),
                    **({"choices": i["choices"]} if i["type"] == "choice" else {}),
                    "description": i.get("description") or ""} for i in flows.value_inputs(graph)],
        "outputs": [output_contract(graph, nodes, n) for n in outs],
        "submit_url": f"{base}/api/v1/flows/{flow['flow_id']}/jobs",
    }


def register(app: FastAPI, db: Db, cfg: Section, nudge: Callable[[], None],
             job_outputs: Callable[[str], Awaitable[dict | None]],
             page_view: Callable[[str, int], Awaitable[tuple[bytes, str]]] | None = None) -> None:
    def J(data: Any, status: int = 200) -> Response:
        from .api import J as _J
        return _J(data, status)

    @app.exception_handler(ApiError)
    async def api_error(_: Request, e: ApiError) -> Response:
        return JSONResponse({"error": e.message, "code": e.code, **e.extra}, status_code=e.status)

    # Two refusals are raised by the framework before or inside a handler, and by default answer {"detail": ...}:
    # a parameter of the wrong type (a page that is not a number) and a form that cannot be read (no boundary,
    # too many parts). Under /api/v1 they take the shape every other refusal has. Anywhere else they are
    # answered exactly as before, because the screens read that shape.
    def _is_v1(request: Request) -> bool:
        return request.url.path.startswith("/api/v1/")

    @app.exception_handler(RequestValidationError)
    async def v1_bad_parameter(request: Request, e: RequestValidationError) -> Response:
        if not _is_v1(request):
            return await request_validation_exception_handler(request, e)
        parts = []
        for err in e.errors()[:5]:
            where = ".".join(str(x) for x in (err.get("loc") or ())[1:])
            parts.append(f"{where}: {err.get('msg', 'not valid')}" if where else str(err.get("msg", "not valid")))
        return JSONResponse({"error": "The request is not valid. " + "; ".join(parts), "code": "invalid_request"},
                            status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def v1_http_error(request: Request, e: StarletteHTTPException) -> Response:
        if not _is_v1(request):
            return await http_exception_handler(request, e)
        code = {404: "not_found", 405: "method_not_allowed", 411: "length_required",
                413: "request_too_large"}.get(e.status_code, "invalid_request" if e.status_code < 500 else "server_error")
        return JSONResponse({"error": str(e.detail), "code": code}, status_code=e.status_code,
                            headers=getattr(e, "headers", None))

    def base_url(request: Request) -> str:
        return str(request.base_url).rstrip("/")

    async def _drop_unused(file_id: str) -> None:
        """Removes a file a refused request brought, unless a job uses it. The same content under the same name
        is stored once, so another request arriving in the same moment can have been handed this very file and
        started a job on it. The file's row is locked first: a job being stored on it holds the row until it is
        in (planner.submit_job), and is then seen by the second statement."""
        async def go(conn: Any) -> None:
            await conn.execute("SELECT 1 FROM documents WHERE document_id = %s FOR UPDATE", (file_id,))
            await conn.execute(
                "DELETE FROM documents d WHERE d.document_id = %s AND NOT d.is_sample AND NOT EXISTS "
                "(SELECT 1 FROM jobs j, jsonb_each(j.documents) e WHERE e.value->>'document_id' = d.document_id)",
                (file_id,))
        await db.tx(go)

    async def published(ref: str) -> tuple[dict, dict]:
        """The flow a caller named and the graph of its published version."""
        # The name callers use is the name the flow had when it was published. Renaming the draft changes
        # nothing for callers until the flow is published again.
        rows = await db.fetch(
            """SELECT f.flow_id, v.name, coalesce(v.description, f.description) AS description, f.version,
                      f.published_version FROM flows f
               JOIN flow_versions v ON v.flow_id = f.flow_id AND v.version = f.published_version
               WHERE f.published_version IS NOT NULL""")
        hit = [r for r in rows if r["flow_id"] == ref] or [r for r in rows if flow_key(r["name"]) == flow_key(ref)]
        if not hit:
            drafts = await db.fetch("SELECT flow_id, name FROM flows WHERE published_version IS NULL")
            if any(d["flow_id"] == ref or flow_key(d["name"]) == flow_key(ref) for d in drafts):
                raise ApiError(404, "flow_not_published", f'The flow "{ref}" exists but is not published. '
                                                          f'Publish it in the builder to make it callable.')
            raise ApiError(404, "flow_not_found", f'No published flow is named "{ref}".')
        if len(hit) > 1:
            raise ApiError(409, "flow_name_ambiguous", f'{len(hit)} published flows are named "{ref}". Use a flow id.',
                           flow_ids=[r["flow_id"] for r in hit])
        flow = hit[0]
        v = flows.stored(await db.fetchone("SELECT graph FROM flow_versions WHERE flow_id = %s AND version = %s",
                                           (flow["flow_id"], flow["published_version"])))
        if v is None:
            raise ApiError(404, "flow_not_published", f'The published version of "{flow["name"]}" is missing. Publish it again.')
        return flow, v["graph"]

    # ------------------------------------------------------------ flows

    @app.get("/api/v1/flows")
    async def v1_flows(request: Request) -> Response:
        rows = await db.fetch(
            """SELECT f.flow_id, v.name, coalesce(v.description, f.description) AS description, f.published_version,
                      v.graph FROM flows f
               JOIN flow_versions v ON v.flow_id = f.flow_id AND v.version = f.published_version
               WHERE f.published_version IS NOT NULL ORDER BY lower(v.name)""")
        return J({"flows": [contract(r, flows.stored(r)["graph"], base_url(request)) for r in rows]})

    @app.get("/api/v1/flows/{flow:path}")
    async def v1_flow(flow: str, request: Request) -> Response:
        try:
            f, graph = await published(flow)
        except ApiError as e:
            # GET on the address that starts a job. A flow may itself be named "... /jobs", so that is tried first.
            if e.code == "flow_not_found" and flow.endswith("/jobs"):
                try:
                    await published(flow[:-len("/jobs")])
                except ApiError:
                    raise e from None
                raise ApiError(405, "method_not_allowed", "This address starts a job: send a POST to it. "
                                                          "To read about the flow, leave /jobs off.") from None
            raise
        c = contract(f, graph, base_url(request))
        # One flow asked for by name also gets an example of the results reply. The list of every flow does not.
        return J({**c, "results_example": results_example(c, graph)})

    # ------------------------------------------------------------ files

    @app.post("/api/v1/files")
    async def v1_upload(request: Request, name: str = "") -> Response:
        """The file as the request body (with ?name=), or as one multipart part named `file`."""
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("multipart/form-data"):
            _form_size(request, 1)
            form = await request.form()
            part = form.get("file")
            if not isinstance(part, UploadFile):
                raise ApiError(400, "invalid_request", 'Send the file as a form part named "file".')
            name = name or part.filename or ""
            data = await _limited(read_part(part, name or "The file"))
        else:
            data = await _limited(read_body(request, name or "The file"))
        if not name:
            raise ApiError(400, "invalid_request", "Give the file a name: add ?name=report.pdf to the address.")
        return J(_file(await _store(name, data)), 201)

    @app.get("/api/v1/files/{file_id}/pages/{page}")
    async def v1_file_page(file_id: str, page: int) -> Response:
        """One page of a stored file, as a person sees it: a one-page PDF, the image, or that page of a text
        file. It lets a caller show the page behind a page reference in a result."""
        if page_view is None or page < 1:
            raise ApiError(404, "page_not_found", f'File "{file_id}" has no page {page}.')
        try:
            data, media_type = await page_view(file_id, page)
        except (KeyError, IndexError):
            raise ApiError(404, "page_not_found", f'File "{file_id}" has no page {page}.') from None
        # As on the internal page route: a page may be a page of a medical record, so no copy is kept by a browser.
        return Response(data, media_type=media_type, headers={"Cache-Control": "no-store",
                                                              "X-Content-Type-Options": "nosniff"})

    def _form_size(request: Request, files: int) -> None:
        """Refuses a form upload by its declared length, before any of it is read or written to disk."""
        declared = request.headers.get("content-length", "")
        if not declared.isdigit():
            raise ApiError(411, "length_required", "Send a Content-Length header with a form upload.")
        if int(declared) > max(1, files) * MAX_FILE_BYTES + 4 * 1024 * 1024:
            raise ApiError(413, "file_too_large", "The request is larger than the files of this flow may be "
                                                  "(200 MB each).")

    async def _limited(reading: Awaitable[bytes]) -> bytes:
        try:
            return await reading
        except FileTooLarge as e:
            raise ApiError(413, "file_too_large", f"{e}.") from None

    async def _store(name: str, data: bytes) -> dict:
        if not data:
            raise ApiError(400, "invalid_file", f"{name} is empty.")
        if len(data) > MAX_FILE_BYTES:
            raise ApiError(413, "file_too_large", f"{name} is larger than 200 MB.")
        try:
            return await store_document(db, name, data, cfg=cfg, via_api=True)
        except ValueError as e:
            raise ApiError(400, "invalid_file", str(e)) from None

    def _file(d: dict) -> dict:
        return {"file_id": d["document_id"], "name": d["name"], "kind": d.get("kind") or "pdf", "pages": d["pages"]}

    # ------------------------------------------------------------ jobs

    @app.post("/api/v1/flows/{flow:path}/jobs")
    async def v1_submit(flow: str, request: Request) -> Response:
        f, graph = await published(flow)
        # A published flow that this deployment can no longer run (its model was taken out of the settings, say)
        # is the server's fault, not the caller's, and is said so.
        broken = [p["message"] for p in flows.validate(graph, list(cfg.models), int(cfg.worker.get("max_value_chars", 20000)))
                  if p["level"] == "error"]
        if broken:
            raise ApiError(503, "flow_not_runnable", "This flow cannot run on this deployment as it is set up: "
                           + broken[0] + " Tell whoever looks after the flow.")
        srcs = flows.sources(graph)
        by_key = {flow_key(flows.node_title(n)): n for n in srcs}
        declared = {flows.value_key(i["name"]): i["name"] for i in flows.value_inputs(graph)}
        ctype = request.headers.get("content-type", "")
        uploads: dict[str, tuple[str, bytes]] = {}      # source node id -> (file name, content)
        file_ids: dict[str, str] = {}                   # source node id -> file id
        values: dict[str, Any] = {}
        opts: dict[str, Any] = {}
        asked: dict[str, Any] = {}                      # the pages the caller sent: file input name -> selection

        def source_for(field: str) -> dict | None:
            if flow_key(field) in by_key:
                return by_key[flow_key(field)]
            return srcs[0] if field == "file" and len(srcs) == 1 else None

        def bad(message: str) -> ApiError:
            return ApiError(400, "invalid_request", message)

        def take_values(raw: Any) -> None:
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except (ValueError, RecursionError):      # very deep nesting is not a ValueError
                    raise bad('"values" must be a JSON object, such as {"Price tolerance": 10}.') from None
            if not isinstance(raw, dict):
                raise bad('"values" must be an object of input name to value.')
            values.update(raw)

        def take_pages(raw: Any) -> None:
            """ "pages": {"Record": "1-5, 9"}, or the selection alone ("1-5, 9") when the flow takes one file."""
            if isinstance(raw, str) and raw.strip().startswith("{"):
                try:
                    raw = json.loads(raw)
                except (ValueError, RecursionError):
                    raise bad('"pages" must be a JSON object, such as {"Record": "1-5, 9"}, or the pages alone.') from None
            if isinstance(raw, dict):
                asked.update(raw)
            elif isinstance(raw, (str, int)) and not isinstance(raw, bool):
                if len(srcs) != 1:
                    raise ApiError(400, "invalid_pages", 'This flow takes several files. Send "pages" as an object of file '
                                   "input name to pages: " + ", ".join(f'"{flows.node_title(n)}"' for n in srcs) + ".")
                asked[srcs[0]["id"]] = raw
            else:
                raise bad('"pages" must be an object of file input name to pages, such as {"Record": "1-5, 9"}.')

        if ctype.startswith("multipart/form-data"):
            _form_size(request, len(srcs))
            form = await request.form()
            for field, v in form.multi_items():
                src = source_for(field)
                if isinstance(v, UploadFile):
                    if src is None:
                        raise bad(f'This flow has no file input named "{field}". It takes: '
                                  + ", ".join(flows.node_title(n) for n in srcs) + ".")
                    fname = v.filename or flows.node_title(src)
                    uploads[src["id"]] = (fname, await _limited(read_part(v, fname)))
                elif src is not None:
                    file_ids[src["id"]] = str(v).strip()
                elif field == "values":
                    take_values(v)
                elif field == "pages" and "pages" not in declared:     # a value input of that name keeps the field
                    take_pages(v)
                elif field in ("priority", "label"):
                    opts[field] = str(v)
                elif flows.value_key(field) in declared:
                    values[field] = v
                else:
                    raise bad(f'Unknown field "{field}".')
        else:
            try:
                body = json.loads(await read_body(request, "The request", MAX_JSON_BYTES))
            except FileTooLarge:
                raise ApiError(413, "request_too_large", "The JSON body is larger than 2 MB. Send long content as a file.") from None
            except (ValueError, RecursionError):
                raise bad("Send multipart/form-data with the files, or a JSON body with file ids.") from None
            if not isinstance(body, dict):
                raise bad("The JSON body must be an object.")
            for k, v in body.items():
                if k == "files":
                    if not isinstance(v, dict):
                        raise bad('"files" must be an object of file input name to file id.')
                    for name, fid in v.items():
                        src = source_for(name)
                        if src is None:
                            raise bad(f'This flow has no file input named "{name}".')
                        file_ids[src["id"]] = str(fid)
                elif k == "values":
                    take_values(v)
                elif k == "pages":
                    take_pages(v)
                elif k in ("priority", "label"):
                    if v is not None:            # null means "not given": the default applies
                        opts[k] = str(v)
                else:
                    raise bad(f'Unknown field "{k}".')

        priority = opts.get("priority") or "interactive"
        if priority not in ("interactive", "bulk"):
            raise bad('"priority" must be interactive or bulk.')
        missing = [flows.node_title(n) for n in srcs if n["id"] not in uploads and n["id"] not in file_ids]
        if missing:
            raise bad("A file is needed for: " + ", ".join(missing) + ".")
        # Values first: they cost nothing to check, and a refusal here must not leave new files behind.
        try:
            resolved = flows.resolve_values(graph, values, int(cfg.worker.get("max_value_chars", 20000)))
        except ValueError as e:
            raise ApiError(400, "invalid_values", str(e)) from None
        # Pages next, for the same reason: a selection that cannot be read, or pages for a file input that does
        # not take them, is refused before any file is stored. The file's length is checked once it is known.
        try:
            flows.resolve_pages(graph, asked)
        except PagesError as e:
            raise ApiError(400, "invalid_pages", str(e)) from None
        for nid, fid in file_ids.items():
            if nid not in uploads and not await db.fetchone("SELECT 1 AS x FROM documents WHERE document_id = %s", (fid,)):
                raise ApiError(400, "file_not_found", f'No file has the id "{fid}".')
        stored: list[str] = []
        try:
            for nid, (name, data) in uploads.items():
                d = await _store(name, data)
                if not d.get("reused"):
                    stored.append(d["document_id"])
                file_ids[nid] = d["document_id"]
            documents = await planner.resolve_documents(db, graph, file_ids)
            job_id = await planner.submit_job(
                db, cfg, graph=graph, flow_id=f["flow_id"], flow_name=f["name"], flow_version=f["published_version"],
                documents=documents, priority=priority, label=(opts.get("label") or "API")[:200], values=resolved,
                values_resolved=True, pages=asked)
        except Exception as e:
            for fid in stored:      # nothing ran on them: do not keep what the refused request brought
                await _drop_unused(fid)
            if isinstance(e, PagesError):       # a page the file does not have, or a selection that leaves no page
                raise ApiError(400, "invalid_pages", str(e)) from None
            if isinstance(e, ValueError):
                raise ApiError(400, "invalid_request", str(e)) from None
            raise
        nudge()
        base = base_url(request)
        # What the run has to say about its pages (a range trimmed to the file's length, a setting not applied to
        # a file that is not a PDF) is in the reply, and stays in the job's status.
        said = (await job_row(job_id))["documents"] or {}
        notes = [note for d in said.values() for note in d.get("notes") or []]
        return J({"job_id": job_id, "status": "queued", "flow": f["name"], "flow_version": f["published_version"],
                  **({"notes": notes} if notes else {}),
                  "status_url": f"{base}/api/v1/jobs/{job_id}", "results_url": f"{base}/api/v1/jobs/{job_id}/results"}, 202)

    async def job_row(job_id: str) -> dict:
        job = await db.fetchone(
            """SELECT j.job_id, j.flow_name, j.flow_version, j.state, j.priority, j.label, j.error, j.graph, j.documents,
                      j.document_id, j.document_name, j.pages, j.input_values, j.submitted_at, j.started_at, j.finished_at,
                      coalesce(s.planned, 0) AS planned, coalesce(s.done, 0) AS done, s.steps
               FROM jobs j LEFT JOIN LATERAL (
                   SELECT sum(tasks_total) AS planned, sum(tasks_done) AS done,
                          jsonb_agg(jsonb_build_object('node_id', node_id, 'step', title, 'instruction', instruction,
                                                       'status', state, 'calls_done', tasks_done, 'calls_planned', tasks_total,
                                                       'reason', skip_reason))
                              FILTER (WHERE node_type = 'step') AS steps
                   FROM job_steps WHERE job_id = j.job_id) s ON true
               WHERE j.job_id = %s""", (job_id,))
        if job is None:
            raise ApiError(404, "job_not_found", f'No job has the id "{job_id}".')
        flows.stored(job)                    # a job from before the switch block holds a gate in its own graph
        job["switches"] = await db.fetch(planner.SWITCH_ROWS_SQL, (job_id,))
        return job

    def status_of(job: dict, base: str) -> dict:
        nodes = flows.nodes_by_id(job["graph"])
        docs = planner.job_documents(job)
        # The steps in the order they run. Their number is known from the start, unlike the number of calls.
        by_id = {s["node_id"]: s for s in (job.get("steps") or [])}
        order = flows.topo_order(job["graph"])
        steps = [{k: v for k, v in by_id[n].items() if k != "node_id"} for n in order if n in by_id]
        # Each switch of the flow and what it decided (planner.switch_summary): its mode, the path it took and why
        # when it decides for the whole document, and every path with how many items went down it and their
        # pages. A switch that has not been reached is "waiting"; one that took no path is "skipped", with the
        # reason; one that could not decide because the job failed is "failed", and its reason names the step
        # that failed.
        switch_by = {g["node_id"]: g for g in (job.get("switches") or [])}
        switches = [{"switch": switch_by[n]["title"], "status": switch_by[n]["state"],
                     **planner.switch_summary(switch_by[n])} for n in order if n in switch_by]
        return {
            "job_id": job["job_id"], "status": job["state"], "flow": job["flow_name"], "flow_version": job["flow_version"],
            "priority": job["priority"], "label": job["label"],
            "submitted_at": job["submitted_at"], "started_at": job["started_at"], "finished_at": job["finished_at"],
            # Calls are planned as earlier steps finish, so "planned" grows while a job runs.
            "progress": {"calls_done": int(job["done"]), "calls_planned": int(job["planned"]),
                         "steps_done": sum(1 for s in steps if s["status"] in ("done", "skipped")), "steps_total": len(steps),
                         "steps": steps, "switches": switches},
            "error": job["error"],
            # "pages" is the number of pages in the file. "pages_sent" is how many of them the run sends, and
            # "selected_pages" names them ("1-5, 9"), or is null when every page is sent.
            "files": [{"input": flows.node_title(n), "file_id": docs[n["id"]]["document_id"], "name": docs[n["id"]]["name"],
                       "kind": docs[n["id"]].get("kind") or "pdf", "pages": docs[n["id"]]["pages"],
                       "pages_sent": planner.sent_count(docs[n["id"]]), "selected_pages": docs[n["id"]].get("selection"),
                       "notes": list(docs[n["id"]].get("notes") or [])}
                      for n in flows.sources(job["graph"]) if n["id"] in docs and n["id"] in nodes],
            # Every note of the files above, in one list: a range trimmed to a file's length, or a page setting
            # that was not applied because the file is not a PDF.
            "notes": [note for n in flows.sources(job["graph"]) if n["id"] in docs
                      for note in docs[n["id"]].get("notes") or []],
            "values": job["input_values"] or {},
            "status_url": f"{base}/api/v1/jobs/{job['job_id']}",
            "results_url": f"{base}/api/v1/jobs/{job['job_id']}/results",
        }

    @app.get("/api/v1/jobs/{job_id}")
    async def v1_status(job_id: str, request: Request) -> Response:
        return J(status_of(await job_row(job_id), base_url(request)))

    @app.get("/api/v1/jobs/{job_id}/results")
    async def v1_results(job_id: str, request: Request) -> Response:
        job = await job_row(job_id)
        if job["state"] in ACTIVE:
            raise ApiError(409, "job_not_finished", f"The job is {job['state']}. Poll its status until it is done.",
                           job_status=job["state"])
        if job["state"] != "done":
            raise ApiError(409, f"job_{job['state']}", job["error"] or f"The job was {job['state']}.", job_status=job["state"])
        raw = await job_outputs(job_id) or {"outputs": []}
        outs = []
        for o in raw["outputs"]:
            items = [{"pages": it["pages"], **({"input": it["input"]} if it.get("input") else {}),
                      "text": it["text"], "data": it["data"], "truncated": it["truncated"]} for it in o["items"]]
            # Every output of the flow is always here. One whose step did not run says so, with the reason.
            entry: dict[str, Any] = {"name": o["title"], "format": o["format"],
                                     "text": "\n\n".join(it["text"] for it in items if it["text"]), "items": items,
                                     "skipped": bool(o.get("skipped"))}
            if o.get("skipped"):
                entry["reason"] = o.get("skip_reason") or "the step that writes it did not run"
            if o.get("table"):
                entry["table"] = o["table"]
            outs.append(entry)
        st = status_of(job, base_url(request))
        return J({"job_id": job_id, "status": "done", "flow": st["flow"], "flow_version": st["flow_version"],
                  "finished_at": st["finished_at"], "files": st["files"], "values": st["values"],
                  # What each switch decided and why, as in the job's status: it explains a skipped output.
                  "switches": st["progress"]["switches"], "outputs": outs})

    @app.post("/api/v1/jobs/{job_id}/cancel")
    async def v1_cancel(job_id: str, request: Request) -> Response:
        await job_row(job_id)
        await planner.cancel_job(db, job_id)
        return J(status_of(await job_row(job_id), base_url(request)))

    @app.api_route("/api/v1/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def v1_unknown(rest: str, request: Request) -> Response:
        # An address that exists and was asked for the wrong way is said to be that, not to be missing.
        from starlette.routing import Match
        allowed: set[str] = set()
        for route in request.app.router.routes:
            if getattr(route, "endpoint", None) is v1_unknown or not hasattr(route, "matches"):
                continue
            match, _ = route.matches(request.scope)
            if match == Match.PARTIAL:
                allowed |= set(getattr(route, "methods", None) or ()) - {"HEAD"}
        if allowed:
            raise ApiError(405, "method_not_allowed", f"/api/v1/{rest} takes {', '.join(sorted(allowed))}, not {request.method}.")
        raise ApiError(404, "not_found", f"There is no /api/v1/{rest} here.")


__all__ = ["register", "flow_key", "contract", "ApiError"]
