"""Connection check for Databricks Apps with Lakebase.

A small stand-alone app, deployed before the Document Engine itself. It reports whether an app on this
workspace can do what the engine needs: reach Lakebase with the app's own identity, create tables and
functions, use LISTEN/NOTIFY, call the gateway, stream events to a browser and accept an upload.
It prints no secret: tokens and the client secret are never shown.
"""
from __future__ import annotations

import importlib.metadata as md
import json
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCHEMA = "docengine_check"
SHOWN = ["PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGSSLMODE", "PGAPPNAME", "LAKEBASE_ENDPOINT",
         "DATABRICKS_HOST", "DATABRICKS_APP_NAME", "DATABRICKS_APP_PORT", "DATABRICKS_APP_URL",
         "DATABRICKS_CLIENT_ID", "DATABRICKS_WORKSPACE_ID", "GATEWAY_PATH", "GATEWAY_MODEL",
         "UVICORN_HOST", "UVICORN_PORT"]
PRESENCE_ONLY = ["DATABRICKS_CLIENT_SECRET", "PGPASSWORD", "DATABRICKS_TOKEN"]
PACKAGES = ["databricks-sdk", "psycopg", "psycopg-binary", "anthropic", "fastapi", "uvicorn", "pypdf", "pyyaml",
            "jsonschema", "pillow", "python-multipart", "httpx"]


def short(e: BaseException) -> str:
    text = str(e).strip()
    return f"{type(e).__name__}: {text.splitlines()[0][:300] if text else ''}"


def workspace():
    from databricks.sdk import WorkspaceClient
    return WorkspaceClient()


def passwords() -> list[tuple[str, object]]:
    """Each way of getting a Postgres password, as (name, function). Tried in this order."""
    def workspace_token() -> str:
        return workspace().config.oauth_token().access_token

    def endpoint_credential() -> str:
        return workspace().postgres.generate_database_credential(endpoint=os.environ["LAKEBASE_ENDPOINT"]).token

    def instance_credential() -> str:
        import uuid
        w = workspace()
        given, host = os.environ.get("LAKEBASE_ENDPOINT", ""), os.environ.get("PGHOST", "")
        names = [given] if given and "/" not in given and "." not in given else []
        if not names:                                    # find the instance by the host name the platform gave
            names = [i.name for i in w.database.list_database_instances() if host and host in (i.read_write_dns, i.read_only_dns)]
        if not names:
            raise RuntimeError(f"no instance matches PGHOST, and the resource value {given!r} is not an instance name")
        return w.database.generate_database_credential(request_id=str(uuid.uuid4()), instance_names=names).token

    def env_password() -> str:
        return os.environ["PGPASSWORD"]

    out: list[tuple[str, object]] = [("A  the app's own OAuth token (what the engine does today)", workspace_token)]
    value = os.environ.get("LAKEBASE_ENDPOINT", "")
    out.append(("B  a database credential for a Lakebase project endpoint", endpoint_credential if "/" in value else None))
    out.append(("C  a database credential for a Lakebase instance", instance_credential))
    if os.environ.get("PGPASSWORD"):
        out.append(("D  PGPASSWORD from the environment", env_password))
    return out


def connect(password: str):
    import psycopg
    return psycopg.connect(host=os.environ.get("PGHOST"), port=os.environ.get("PGPORT") or 5432,
                           dbname=os.environ.get("PGDATABASE"), user=os.environ.get("PGUSER"),
                           sslmode=os.environ.get("PGSSLMODE") or "require", password=password,
                           application_name="docengine_check", connect_timeout=15, autocommit=True)


def report() -> str:
    lines: list[str] = []
    say = lines.append
    say("DOCUMENT ENGINE: CONNECTION CHECK")
    say(time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()))

    say("\n== runtime ==")
    say(f"  python {sys.version.split()[0]}")
    for p in PACKAGES:
        try:
            say(f"  {p} {md.version(p)}")
        except md.PackageNotFoundError:
            say(f"  {p}: not installed")

    say("\n== environment ==")
    for k in SHOWN:
        say(f"  {k} = {os.environ.get(k, '(not set)')}")
    for k in PRESENCE_ONLY:
        say(f"  {k}: {'set (not shown)' if os.environ.get(k) else '(not set)'}")
    others = sorted(k for k in os.environ if k.startswith(("PG", "DATABRICKS_", "LAKEBASE")) and k not in SHOWN + PRESENCE_ONLY)
    if others:
        say(f"  other names present: {', '.join(others)}")

    say("\n== lakebase: which password works ==")
    working = None
    if not os.environ.get("PGHOST"):
        say("  FAIL  PGHOST is not set: no Lakebase resource reached this app")
    for name, fn in passwords():
        if fn is None:
            say(f"  SKIP  {name}: the resource value is not a project endpoint")
            continue
        try:
            pw = fn()
        except Exception as e:
            say(f"  FAIL  {name}: could not get it: {short(e)}")
            continue
        try:
            with connect(pw) as c:
                who = c.execute("select current_user").fetchone()[0]
            say(f"  PASS  {name}: connected as {who}")
            working = working or fn
        except Exception as e:
            say(f"  FAIL  {name}: got one, but the connection failed: {short(e)}")

    say("\n== lakebase: what the engine needs ==")
    if working is None:
        say("  not checked: no password worked")
    else:
        try:
            database(working, say)
        except Exception as e:
            say(f"  FAIL  stopped early: {short(e)}")

    say("\n== gateway, with the app's own identity ==")
    gateway(say)

    say("\n== browser checks ==")
    say("  see the two sections below this report on the page: live events and upload")
    return "\n".join(lines)


def database(get_password, say) -> None:
    c = connect(get_password())
    try:
        say(f"  server: {c.execute('select version()').fetchone()[0][:70]}")
        row = c.execute("select current_database(), current_schema(), current_setting('max_connections')").fetchone()
        say(f"  database {row[0]}, default schema {row[1]}, max_connections {row[2]}")
        t = time.perf_counter()
        for _ in range(20):
            c.execute("select 1").fetchone()
        say(f"  round trip: {(time.perf_counter() - t) / 20 * 1000:.1f} ms average over 20 queries")

        def attempt(label: str, sql: list[str]) -> bool:
            try:
                for s in sql:
                    c.execute(s)
                say(f"  PASS  {label}")
                return True
            except Exception as e:
                say(f"  FAIL  {label}: {short(e)}")
                return False

        attempt("create a table in schema public",
                ["create table public.docengine_check_t (id int primary key)", "drop table public.docengine_check_t"])
        if not attempt("create a schema of its own", [f"drop schema if exists {SCHEMA} cascade", f"create schema {SCHEMA}"]):
            return
        attempt("tables, an index and jsonb in that schema", [
            f"create table {SCHEMA}.t (id bigserial primary key, data jsonb, at timestamptz default clock_timestamp())",
            f"create index on {SCHEMA}.t (at)", f"insert into {SCHEMA}.t (data) values ('{{\"a\": 1}}')"])
        attempt("a PL/pgSQL function with a row lock", [
            f"""create function {SCHEMA}.f(n int) returns int language plpgsql as $$
                declare r {SCHEMA}.t%rowtype;
                begin select * into r from {SCHEMA}.t order by id limit 1 for update; return n + 1; end $$""",
            f"select {SCHEMA}.f(1)"])
        attempt("bytea storage of 5 MB (uploaded files are kept this way)", [
            f"create table {SCHEMA}.b (id int, body bytea)",
            f"insert into {SCHEMA}.b values (1, decode(repeat('00', 5000000), 'hex'))"])
        try:                                             # LISTEN / NOTIFY across two connections
            listener, sender = connect(get_password()), connect(get_password())
            try:
                listener.execute("listen docengine_check")
                sender.execute("notify docengine_check, 'hello'")
                got = [n.payload for n in listener.notifies(timeout=5, stop_after=1)]
                say("  PASS  LISTEN/NOTIFY across two connections" if got == ["hello"]
                    else "  FAIL  LISTEN/NOTIFY: nothing arrived within 5 s (the engine falls back to timed checks)")
            finally:
                listener.close()
                sender.close()
        except Exception as e:
            say(f"  FAIL  LISTEN/NOTIFY: {short(e)}")
        try:                                             # as many connections as the engine's pool opens
            pw = get_password()
            pool = [connect(pw) for _ in range(16)]
            for p in pool:
                p.close()
            say("  PASS  16 connections open at once")
        except Exception as e:
            say(f"  FAIL  16 connections at once: {short(e)}")
        attempt("remove the check schema", [f"drop schema {SCHEMA} cascade"])
    finally:
        c.close()


def gateway(say) -> None:
    host = os.environ.get("DATABRICKS_HOST", "")
    if not host:
        say("  not checked: DATABRICKS_HOST is not set")
        return
    base = (host if host.startswith("http") else "https://" + host).rstrip("/") + os.environ.get("GATEWAY_PATH", "")
    model = os.environ.get("GATEWAY_MODEL", "")
    say(f"  address {base}/v1/messages   model {model}")
    try:
        token = workspace().config.oauth_token().access_token
    except Exception as e:
        say(f"  FAIL  could not get the app's OAuth token: {short(e)}")
        return
    body = json.dumps({"model": model, "max_tokens": 8,
                       "messages": [{"role": "user", "content": "Reply with the single word: ok"}]}).encode()
    req = urllib.request.Request(base + "/v1/messages", data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "content-type": "application/json", "anthropic-version": "2023-06-01"})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            reply = json.loads(r.read())
        text = "".join(b.get("text", "") for b in reply.get("content", []))
        say(f"  PASS  HTTP 200 in {time.perf_counter() - t:.1f}s, reply {text!r}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300].replace("\n", " ")
        say(f"  FAIL  HTTP {e.code}: {detail}")
        if e.code in (401, 403):
            say("        the app's own identity may not call this model. The engine can use a token kept as an")
            say("        app secret instead, or the model can be added to the app as a resource.")
    except Exception as e:
        say(f"  FAIL  {short(e)}")


PAGE = """<!doctype html><meta charset="utf-8"><title>Connection check</title>
<style>body{font:14px/1.5 system-ui,sans-serif;margin:24px;max-width:1100px;background:#111;color:#ddd}
pre{background:#1b1b1b;border:1px solid #333;border-radius:8px;padding:14px;white-space:pre-wrap;font:13px/1.45 ui-monospace,Consolas,monospace}
h2{font-size:15px;margin:22px 0 6px}button{font:inherit;padding:6px 12px;margin-right:8px}</style>
<h1 style="font-size:18px">Document Engine: connection check</h1>
<pre id="report">Running the checks. This takes up to a minute...</pre>
<h2>Live events (the engine's screens depend on these)</h2>
<pre id="sse">waiting</pre>
<h2>Upload</h2>
<p><button onclick="up(10)">Send 10 MB</button><button onclick="up(50)">Send 50 MB</button><button onclick="up(200)">Send 200 MB</button></p>
<pre id="upload">not run. Press a button; the data is empty bytes and is thrown away.</pre>
<script>
fetch('report').then(r=>r.text()).then(t=>document.getElementById('report').textContent=t)
  .catch(e=>document.getElementById('report').textContent='the report request failed: '+e);
const s=document.getElementById('sse'),t0=performance.now();let n=0;s.textContent='';
const es=new EventSource('stream');
es.onmessage=e=>{n++;s.textContent+='event '+e.data+' arrived at '+((performance.now()-t0)/1000).toFixed(1)+' s\\n';
  if(e.data=='10'){es.close();s.textContent+='\\nPASS if the ten events arrived about one second apart. FAIL if they all arrived together at the end.';}};
es.onerror=()=>{if(n<10){s.textContent+='\\nFAIL  the event stream closed after '+n+' events';es.close();}};
async function up(mb){const o=document.getElementById('upload');o.textContent='sending '+mb+' MB...';
  const t=performance.now();try{const r=await fetch('upload',{method:'POST',body:new Blob([new Uint8Array(mb*1048576)])});
  o.textContent=(r.ok?'PASS':'FAIL')+'  '+mb+' MB: HTTP '+r.status+' '+(await r.text()).slice(0,200)+' in '+((performance.now()-t)/1000).toFixed(1)+' s';}
  catch(e){o.textContent='FAIL  '+mb+' MB: '+e;}}
</script>"""


RUN = threading.Lock()                                   # one run of the checks at a time
LAST: dict = {"at": 0.0, "text": ""}                     # the last finished run: when it ended, and its report


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a) -> None:
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?")[0].rstrip("/")
        if path.endswith("/report"):
            # The checks create and drop objects with fixed names, so only one run may be under way. A request
            # that arrives during a run (a reload, a second viewer) waits for that run and gets its report.
            arrived = time.monotonic()
            with RUN:
                if LAST["at"] >= arrived:
                    text = LAST["text"]
                else:
                    try:
                        text = report()
                    except Exception:
                        text = "the check itself failed:\n" + traceback.format_exc()
                    print(text, flush=True)              # also in the app's log
                    LAST.update(at=time.monotonic(), text=text)
            self._send(200, text.encode(), "text/plain; charset=utf-8")
        elif path.endswith("/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                for i in range(1, 11):
                    self.wfile.write(f"data: {i}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(1)
            except OSError:
                pass
            self.close_connection = True
        else:
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")

    def do_POST(self) -> None:
        left = int(self.headers.get("Content-Length") or 0)
        got = 0
        while left > 0:
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            got += len(chunk)
            left -= len(chunk)
        self._send(200, f"received {got / 1048576:.0f} MB".encode(), "text/plain")


if __name__ == "__main__":
    port = int(os.environ.get("DATABRICKS_APP_PORT") or os.environ.get("PORT") or 8000)
    print(f"connection check on port {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
