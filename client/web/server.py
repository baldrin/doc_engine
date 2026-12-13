#!/usr/bin/env python3
"""Record Review: a small web application that uses the Document Engine, and nothing else.

It serves one page (index.html, next to this file) and passes that page's requests on to the engine's public
endpoint (/api/v1). The engine never sees the browser and the browser never sees the engine's address or the
token: this program stands between them, as the back end of any real application would.

    python server.py                     http://localhost:8200, engine at http://localhost:8000
    python server.py --port 8300 --engine https://engine.example

Settings may also come from the environment: DOC_ENGINE_URL (the engine's address) and DOC_ENGINE_TOKEN (a
bearer token, if a sign-in stands in front of the engine; it is added here and never sent to the browser).
Only Python's standard library is used.
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_BODY = 210 * 1024 * 1024            # the engine accepts files up to 200 MB
PASS_BACK = ("content-type", "cache-control", "content-disposition")


class Handler(BaseHTTPRequestHandler):
    engine = "http://localhost:8000"
    token: str | None = None
    hosts: set[str] = {"localhost", "127.0.0.1", "[::1]"}
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: object) -> None:
        if os.environ.get("RECORD_REVIEW_QUIET"):
            return
        sys.stderr.write("%s  %s\n" % (self.log_date_time_string(), fmt % args))

    def _reply(self, status: int, body: bytes, headers: dict[str, str]) -> None:
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _page(self) -> None:
        body = (HERE / "index.html").read_bytes()
        self._reply(200, body, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"})

    def _name(self, value: str) -> str:
        """The host name in a Host header or an Origin, without scheme or port."""
        value = value.split("://", 1)[-1].split("/", 1)[0].strip().lower()
        return value if value.endswith("]") else value.rsplit(":", 1)[0] if ":" in value else value

    def _from_this_page(self, method: str) -> bool:
        """This server adds a token to what it forwards, so it forwards only for its own page. A request that
        names another host (a web page elsewhere that resolves a name of its own to this machine), or that
        another site's page sent, is refused."""
        if self._name(self.headers.get("Host") or "") not in self.hosts:
            return False
        origin = self.headers.get("Origin")
        if origin and self._name(origin) not in self.hosts:
            return False
        # A page on another site cannot add a header of its own to a request without asking first, and that
        # question (a preflight) is never answered here.
        return method == "GET" or self.headers.get("X-Record-Review") == "1"

    def _forward(self, method: str) -> None:
        """Passes a request under /api/v1/ to the engine and the engine's answer back."""
        if not self._from_this_page(method):
            self.close_connection = True
            # Opened under a name it was not started for, the page loads and then every request fails here:
            # say which name, and how to allow it, and not that the request came from somewhere else.
            asked = self._name(self.headers.get("Host") or "")
            if asked not in self.hosts:
                msg = (f"This application was not started to be opened as {asked or 'that address'}. "
                       f"Start it with --allowed-host {asked or 'NAME'}, or open it as localhost.")
            else:
                msg = "This request did not come from the Record Review page."
            import json as _json
            self._reply(403, _json.dumps({"error": msg, "code": "forbidden"}).encode(), {"Content-Type": "application/json"})
            return
        declared = self.headers.get("Content-Length") or "0"
        if self.headers.get("Transfer-Encoding") or not declared.isdigit():
            self.close_connection = True              # a body of unknown length cannot be skipped safely
            self._reply(411, b'{"error": "Send the request with a Content-Length.", "code": "length_required"}',
                        {"Content-Type": "application/json"})
            return
        length = int(declared)
        if length > MAX_BODY:
            self.close_connection = True
            self._reply(413, b'{"error": "The file is larger than 200 MB.", "code": "file_too_large"}',
                        {"Content-Type": "application/json"})
            return
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(self.engine + self.path, data=body, method=method)
        for name in ("Content-Type", "Accept"):
            if self.headers.get(name):
                req.add_header(name, self.headers[name])
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                status, data, got = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            status, data, got = e.code, e.read(), e.headers
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            msg = f'{{"error": "The Document Engine could not be reached: {str(reason)[:120]}", "code": "engine_unreachable"}}'
            self._reply(502, msg.encode(), {"Content-Type": "application/json"})
            return
        self._reply(status, data, {k: got[k] for k in got.keys() if k.lower() in PASS_BACK})

    def _plain(self, path: str) -> bool:
        """Whether a path can only mean what it says. The path is forwarded as it came, and a hop in front of
        the engine may resolve dot segments or decode an encoded slash. A path that could then leave /api/v1/
        is refused here: dot segments, empty segments, backslashes, and the encoded forms of ".", "/", "\\"
        and "%" itself."""
        low = path.lower()
        return not ("\\" in path or "//" in path or ".." in path or "." in path.split("/")
                    or any(code in low for code in ("%2e", "%2f", "%5c", "%25")))

    def _api(self) -> bool:
        """True for a request under /api/v1/ that may be forwarded. Other requests are answered here."""
        path = self.path.split("?")[0]
        if path.startswith("/api/v1/") and self._plain(path):
            return True
        if self.command != "GET":
            self.close_connection = True              # the body, if any, is not read
        self._reply(404, b"not found", {"Content-Type": "text/plain"})
        return False

    def do_GET(self) -> None:
        if self.path.split("?")[0] in ("/", "/index.html"):
            self._page()
        elif self._api():
            self._forward("GET")

    def do_POST(self) -> None:
        if self._api():
            self._forward("POST")


def main() -> int:
    ap = argparse.ArgumentParser(description="Record Review: a small application built on the Document Engine.")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8200")))
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this machine only)")
    ap.add_argument("--allowed-host", action="append", default=[], metavar="NAME",
                    help="another name or address this application may be opened under (may be repeated)")
    ap.add_argument("--engine", default=os.environ.get("DOC_ENGINE_URL", "http://localhost:8000"),
                    help="address of the Document Engine (or DOC_ENGINE_URL)")
    args = ap.parse_args()
    Handler.engine = args.engine.rstrip("/")
    Handler.token = os.environ.get("DOC_ENGINE_TOKEN") or None
    # Given as a name, an address, or either with a port or a scheme: only the name is compared.
    Handler.hosts = Handler.hosts | {Handler._name(None, h) for h in args.allowed_host if h.strip()}
    print(f"Record Review on http://localhost:{args.port}   (Document Engine at {Handler.engine})")
    try:
        ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
