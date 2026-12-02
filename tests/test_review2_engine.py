"""Tests for fixes from the review of 2026-12-02 (R65, R69, R85, R93, R95, R96, R97, R98, R100, R102).
None needs a database or the network: the public routes are called in-process with a stand-in database."""
from __future__ import annotations

import asyncio
import io
import json
import time

import jsonschema
import pytest
from fastapi import FastAPI, HTTPException
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, NameObject, NumberObject

from doc_engine import flows, planner, prompts, public_api
from doc_engine.api import _table
from doc_engine.config import ROOT, load_config
from doc_engine.documents import page_stamp, prepare_image, stamp_page
from doc_engine.samples import medical_flow

CFG = load_config(ROOT / "config.example.yaml")
MODELS = list(CFG.models)


def _errors(graph: dict) -> list[str]:
    return [p["message"] for p in flows.validate(graph, MODELS) if p["level"] == "error"]


def _table_step(graph: dict) -> tuple[dict, dict]:
    """A step of the graph with a table field in its schema, and that field."""
    for n in graph["nodes"]:
        for f in ((n.get("data") or {}).get("output") or {}).get("fields") or []:
            if f.get("type") == "table":
                return n, f
    raise AssertionError("the sample flow has no table field")


# ---------------------------------------------------------------- R65

def test_r65_later_input_is_sized_by_the_text_passed_on_not_by_billed_output():
    # 600 tokens of text billed as 1,400 with its thinking: the next step is sent the text only
    assert planner.forwarded_tokens(2160, 1400) == pytest.approx(600)
    # the reviewer's case: 150 such outputs into a model that takes 200,000 a minute
    assert 150 * planner.forwarded_tokens(2160, 1400) < 200_000 < 150 * 1400
    # the billed figure stays a ceiling, since the text was part of it
    assert planner.forwarded_tokens(3600, 700) == 700
    # no billed figure stored: the text alone decides; nothing passed on costs nothing
    assert planner.forwarded_tokens(360, None) == pytest.approx(100)
    assert planner.forwarded_tokens(360, 0) == pytest.approx(100)
    assert planner.forwarded_tokens(0, 900) == 0 and planner.forwarded_tokens(None, None) == 0
    assert "output_text" in planner._FORWARDED_SQL and "output_data" in planner._FORWARDED_SQL


# ---------------------------------------------------------------- R69

def _grey16(values: list[int], fmt: str) -> bytes:
    """A 16-bit greyscale image of vertical bands, one per value."""
    from PIL import Image
    row = b"".join(v.to_bytes(2, "little") * 40 for v in values)
    img = Image.frombytes("I;16", (40 * len(values), 40), row * 40)
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "TIFF"])
def test_r69_sixteen_bit_greyscale_is_not_a_blank_page(fmt):
    from PIL import Image
    data, media_type, _ = prepare_image("scan", _grey16([0, 16384, 32768, 65535], fmt))
    out = Image.open(io.BytesIO(data)).convert("L")
    got = [out.getpixel((40 * i + 20, 20)) for i in range(4)]
    assert media_type == "image/png"
    assert got[0] == 0 and got[3] == 255 and abs(got[1] - 64) <= 1 and abs(got[2] - 128) <= 1, got

    # 12-bit data stored in 16 bits is brought up to the full range, not left dark
    data, _, _ = prepare_image("scan", _grey16([0, 2048, 4095], fmt))
    out = Image.open(io.BytesIO(data)).convert("L")
    got = [out.getpixel((40 * i + 20, 20)) for i in range(3)]
    assert got[0] == 0 and got[2] == 255 and abs(got[1] - 128) <= 1, got


def test_r69_other_images_are_prepared_as_before():
    from PIL import Image
    # 8-bit values in a 16-bit file were never clipped, and stay as they are
    data, _, _ = prepare_image("scan", _grey16([0, 100, 200], "PNG"))
    out = Image.open(io.BytesIO(data)).convert("L")
    assert [out.getpixel((40 * i + 20, 20)) for i in range(3)] == [0, 100, 200]
    buf = io.BytesIO()
    Image.new("L", (30, 30), 117).save(buf, "PNG")
    data, _, _ = prepare_image("grey", buf.getvalue())
    assert Image.open(io.BytesIO(data)).convert("L").getpixel((5, 5)) == 117


# ---------------------------------------------------------------- R85

def test_r85_code_fences_are_removed_as_before():
    for text in ('```json\n{"a": 1}\n```', '```JSON\n{"a": 1}\n```', '```\n{"a": 1}\n```', '  ```json {"a": 1} ```  \n',
                 '{"a": 1}', '\n\n{"a": 1}\n', '```json\n{"a": 1}', '{"a": 1}\n```', 'Here it is: {"a": 1} done',
                 'Here:\n```json\n{"a": 1}\n```\nThat is all.'):
        assert prompts.extract_json(text) == {"a": 1}, text
    assert prompts.extract_json('```json\n[1, 2]\n```') == [1, 2]
    for text in ("", None, "```", "``` ```", "no json here"):
        with pytest.raises(ValueError):
            prompts.extract_json(text)


def test_r85_a_reply_of_whitespace_does_not_take_quadratic_time():
    # The old pattern took about 12 s on a run of 100,000 and about 190 s on 400,000.
    for run in (" " * 400_000, "\n" * 400_000, " \n\t" * 130_000):
        for text in ('{"a": 1}' + run, run + '{"a": 1}', '{"a":' + run + '1}', "```json\n" + '{"a": 1}' + run + "```"):
            t0 = time.perf_counter()
            assert prompts.extract_json(text) == {"a": 1}
            assert time.perf_counter() - t0 < 1.0
        t0 = time.perf_counter()
        with pytest.raises(ValueError):
            prompts.extract_json(run)
        assert time.perf_counter() - t0 < 1.0


# ---------------------------------------------------------------- R93

def test_r93_a_column_named_twice_is_reported_and_cannot_break_the_schema():
    g = medical_flow()
    assert _errors(g) == []
    step, field = _table_step(g)
    field["columns"] = ["Date", "Page", "Finding", " Page "]
    msgs = _errors(g)
    assert any("two columns with the same name (Page)" in m and field["name"] in m for m in msgs), msgs

    # a flow published before the check: the schema is still one that a reply can match
    schema = flows.json_schema([{"name": "rows", "type": "table", "columns": ["Date", "Page", "Finding", "Page"]}])
    items = schema["properties"]["rows"]["items"]
    assert items["required"] == ["Date", "Page", "Finding"] and list(items["properties"]) == ["Date", "Page", "Finding"]
    jsonschema.validate({"rows": [{"Date": "2026-01-02", "Page": 3, "Finding": "x"}]}, schema)

    # columns that differ are untouched, in their order
    schema = flows.json_schema([{"name": "rows", "type": "table", "columns": ["b", "a", "", "c"]}])
    assert schema["properties"]["rows"]["items"]["required"] == ["b", "a", "c"]


# ---------------------------------------------------------------- R95

def test_r95_the_output_contract_keeps_the_authors_order():
    step = {"system": "s", "output": {"type": "schema", "fields": [
        {"name": "evidence", "type": "string"}, {"name": "quoted_text", "type": "string"},
        {"name": "decision", "type": "enum", "values": ["yes", "no"]},
        {"name": "labs", "type": "table", "columns": ["Date", "Test", "Value", "Page"]}]}}
    text = prompts.system_text(step)
    at = [text.index(f'"{k}": {{') for k in ("evidence", "quoted_text", "decision", "labs")]
    assert at == sorted(at)
    cols = [text.index(f'"{k}": {{') for k in ("Date", "Test", "Value", "Page")]
    assert cols == sorted(cols)
    # the text is part of the cache prefix: the same step gives the same text and the same hash, also after
    # the step has been through JSON storage, which does not keep the order of an object's keys
    stored = json.loads(json.dumps(step, sort_keys=True))
    assert prompts.system_text(stored) == text
    assert prompts.prefix_hash("m", prompts.system_text(stored)) == prompts.prefix_hash("m", text)
    assert json.loads(text.split("JSON Schema exactly:\n", 1)[1]) == flows.json_schema(step["output"]["fields"])


# ---------------------------------------------------------------- R96

def test_r96_max_output_tokens_has_a_ceiling():
    def with_max(v):
        g = medical_flow()
        next(n for n in g["nodes"] if n["type"] == "step")["data"]["max_tokens"] = v
        return _errors(g)

    assert with_max(flows.MAX_OUTPUT_TOKENS) == []
    for v in (flows.MAX_OUTPUT_TOKENS + 1, 3_000_000_000, "3000000000", 1e15):
        msgs = with_max(v)
        assert len(msgs) == 1 and "Max output tokens above 128,000" in msgs[0], (v, msgs)
    assert any("above zero" in m for m in with_max(0))


# ---------------------------------------------------------------- R97

def test_r97_strip_on_a_page_whose_box_is_written_corner_for_corner():
    def inverted(*names: str) -> bytes:
        src = PdfWriter()
        page = src.add_blank_page(width=612, height=792)
        for name in names:
            page[NameObject(name)] = ArrayObject(NumberObject(v) for v in (612, 792, 0, 0))
        raw = io.BytesIO()
        src.write(raw)
        return raw.getvalue()

    for names in (("/MediaBox",), ("/MediaBox", "/CropBox")):
        out = PdfWriter()
        stamp_page(out, out.add_page(PdfReader(io.BytesIO(inverted(*names))).pages[0]), page_stamp(7))
        buf = io.BytesIO()
        out.write(buf)
        page = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
        assert page.extract_text().strip() == "[ORIGINAL DOCUMENT PAGE 7]"
        # the whole page is kept, with the strip above it
        assert [round(float(v), 1) for v in page["/MediaBox"]] == [0.0, 0.0, 612.0, 810.0]
        assert [round(float(v), 1) for v in page["/CropBox"]] == [0.0, 0.0, 612.0, 810.0]
        ops = page.get_contents().get_data().decode("latin-1")
        assert "0.0 792 612 18 re" in ops           # the strip: across the page, above its old top
        assert "7.2 797.04 Td" in ops               # the words: inside the strip, at the left


# ---------------------------------------------------------------- R98

def test_r98_a_list_that_is_not_all_objects_is_not_read_as_a_table():
    fields = [{"name": "findings", "type": "table", "columns": ["test", "value"]}]
    reply = {"findings": [{"test": "Hb", "value": 13.1}, {"test": "WBC", "value": 6}],
             "citations": [{"page": 3}, "p. 5"]}
    table = _table([{"output_data": reply, "pages": [4, 5], "input": None}], fields)      # raised TypeError before
    assert table["columns"][:3] == ["page", "test", "value"]
    assert [(r["test"], r["value"], r["page"]) for r in table["rows"]] == [("Hb", 13.1, "4-5"), ("WBC", 6, "4-5")]
    assert all(isinstance(r["citations"], str) and "p. 5" in r["citations"] for r in table["rows"])

    # unchanged: a table as before, a reply with no table, and a reply that is not an object
    table = _table([{"output_data": {"findings": [{"test": "Hb", "value": 1}], "note": "n", "tags": ["a", "b"]},
                     "pages": [2], "input": "Chart"}], fields)
    assert table["rows"] == [{"page": "Chart 2", "note": "n", "tags": "a, b", "test": "Hb", "value": 1}]
    assert _table([{"output_data": {"a": 1, "tags": ["x", 2]}, "pages": [1], "input": None}], [])["rows"] == [
        {"page": "1", "a": 1, "tags": "x, 2"}]
    assert _table([{"output_data": ["x"], "pages": [1], "input": None}], fields) is None


# ---------------------------------------------------------------- R100, R102

class _NoDatabase:
    """Stands in for the database: one published flow, nothing else."""
    graph = medical_flow()

    async def fetch(self, sql: str, params: tuple = ()) -> list[dict]:
        if "published_version IS NOT NULL" in sql:
            return [{"flow_id": "flow_1", "name": "Medical", "description": "", "version": 1, "published_version": 1}]
        return []

    async def fetchone(self, sql: str, params: tuple = ()) -> dict | None:
        return {"graph": self.graph} if "FROM flow_versions" in sql else None


def _app() -> FastAPI:
    app = FastAPI()

    async def page_view(file_id: str, page: int) -> tuple[bytes, str]:
        if page > 2:
            raise IndexError(page)
        return b"%PDF-1.4 page", "application/pdf"

    async def job_outputs(job_id: str) -> dict | None:
        return None

    @app.get("/api/inside/{n}")
    async def inside(n: int) -> dict:
        raise HTTPException(404, "job not found")

    public_api.register(app, _NoDatabase(), CFG, lambda: None, job_outputs, page_view)
    return app


def _call(app: FastAPI, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None):
    """(status, headers, body) of one request, sent to the application in-process."""
    head = {"content-length": str(len(body)), **(headers or {})}
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in head.items()],
             "server": ("testserver", 80), "client": ("127.0.0.1", 1)}
    sent: list[dict] = []
    parts = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict:
        if parts:
            return parts.pop(0)
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    async def run() -> None:
        await asyncio.wait_for(app(scope, receive, send), 30)

    asyncio.run(run())
    start = next(m for m in sent if m["type"] == "http.response.start")
    out = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], {k.decode().lower(): v.decode() for k, v in start["headers"]}, out


def _refusal(reply) -> tuple[int, dict]:
    status, headers, body = reply
    assert headers["content-type"].startswith("application/json"), (status, body)
    data = json.loads(body)
    assert isinstance(data.get("error"), str) and data["error"] and isinstance(data.get("code"), str), data
    assert "detail" not in data
    return status, data


def test_r100_a_page_is_not_kept_by_the_browser():
    status, headers, body = _call(_app(), "GET", "/api/v1/files/doc_1/pages/1")
    assert status == 200 and body == b"%PDF-1.4 page"
    assert headers["cache-control"] == "no-store" and headers["x-content-type-options"] == "nosniff"
    # the internal page route sends the same header (read from the source: the route needs the whole application)
    source = (ROOT / "doc_engine" / "api.py").read_text()
    assert "max-age=3600" not in source and '"Cache-Control": "no-store"' in source


def test_r102_public_refusals_all_have_the_documented_shape():
    app = _app()
    # as before
    assert _refusal(_call(app, "GET", "/api/v1/files/doc_1/pages/9"))[0] == 404
    assert _refusal(_call(app, "GET", "/api/v1/nothing/here"))[1]["code"] == "not_found"

    # (1) a page that is not a number
    status, data = _refusal(_call(app, "GET", "/api/v1/files/doc_1/pages/abc"))
    assert (status, data["code"]) == (400, "invalid_request") and "page" in data["error"]

    # (2) a form that cannot be read
    form = {"content-type": "multipart/form-data"}
    for path in ("/api/v1/files", "/api/v1/flows/medical/jobs"):
        status, data = _refusal(_call(app, "POST", path, b"abc", form))
        assert (status, data["code"]) == (400, "invalid_request"), (path, data)

    # (3) JSON nested too deeply to read, as the body and as the "values" field of a form
    deep = b"[" * 100_000 + b"]" * 100_000
    status, data = _refusal(_call(app, "POST", "/api/v1/flows/medical/jobs", deep, {"content-type": "application/json"}))
    assert (status, data["code"]) == (400, "invalid_request")
    body = (b'--b\r\nContent-Disposition: form-data; name="values"\r\n\r\n' + deep + b"\r\n--b--\r\n")
    status, data = _refusal(_call(app, "POST", "/api/v1/flows/medical/jobs", body,
                                  {"content-type": "multipart/form-data; boundary=b"}))
    assert (status, data["code"]) == (400, "invalid_request") and "values" in data["error"]

    # a "json" value nested too deeply is a refusal that names the input, not a fault
    with pytest.raises(ValueError, match="nested too deeply"):
        flows.coerce_value({"name": "Rules", "type": "json", "choices": [], "default": None}, deep.decode(), 10 ** 9)


def test_r102_refusals_outside_the_public_endpoint_keep_their_shape():
    app = _app()
    status, _, body = _call(app, "GET", "/api/inside/abc")
    assert status == 422 and isinstance(json.loads(body)["detail"], list)
    status, _, body = _call(app, "GET", "/api/inside/1")
    assert status == 404 and json.loads(body) == {"detail": "job not found"}
    status, _, body = _call(app, "GET", "/nowhere")
    assert status == 404 and json.loads(body) == {"detail": "Not Found"}
