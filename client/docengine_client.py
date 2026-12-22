#!/usr/bin/env python3
"""A caller of the Document Engine, outside the application.

It uses only the public endpoint (/api/v1), as any other program would, and nothing but Python's standard
library, so this one file can be copied to any machine with Python 3.9 or newer.

    python docengine_client.py flows
    python docengine_client.py describe "Medical record summary"
    python docengine_client.py run "Medical record summary" --file "Patient record=record.pdf" --out results
    python docengine_client.py batch "Medical record summary" --input "Patient record" records/*.pdf --out results
    python docengine_client.py status JOB_ID
    python docengine_client.py results JOB_ID --out results
    python docengine_client.py cancel JOB_ID

The address comes from --url or the variable DOC_ENGINE_URL (default http://localhost:8000). If the
application sits behind a sign-in, put a bearer token in the variable DOC_ENGINE_TOKEN; it is never printed.
"""
from __future__ import annotations

import argparse
import csv
import glob
import http.client
import io
import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ENDED = ("done", "failed", "cancelled")
MISSES = 20        # status requests in a row that may fail before a job is given up on; it keeps running


def passing(e: "Refused") -> bool:
    """True for a failure that may be gone on the next try: no connection, a timeout, the server's own error."""
    return e.status in (0, 408, 429) or e.status >= 500


class Refused(Exception):
    """The engine answered with an error."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{message} ({status} {code})" if code else f"{message} ({status})")
        self.status, self.code, self.message = status, code, message


class Engine:
    def __init__(self, url: str, token: str | None = None, timeout: float = 600) -> None:
        # A token read from a file often ends in a line break, which cannot be sent. It is taken off here, and a
        # token that still holds one is refused in words that do not repeat it.
        token = (token or "").strip() or None
        if token and any(ord(c) < 32 or ord(c) == 127 for c in token):
            raise ValueError("The token holds a line break or another control character. Check DOC_ENGINE_TOKEN.")
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    # ------------------------------------------------------------ plumbing

    def _send(self, method: str, path: str, body: bytes | None = None, ctype: str | None = None,
              timeout: float | None = None) -> Any:
        req = urllib.request.Request(self.url + path, data=body, method=method)
        req.add_header("Accept", "application/json")
        if ctype:
            req.add_header("Content-Type", ctype)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                d = json.loads(raw)
                if not isinstance(d, dict):
                    raise ValueError("not an object")
                raise Refused(e.code, str(d.get("code") or ""), str(d.get("error") or d.get("detail") or raw[:300])) from None
            except ValueError:
                text = raw.decode("utf-8", "replace").strip()
                hint = " Is a sign-in in front of the application? Set DOC_ENGINE_TOKEN." if e.code in (401, 403) else ""
                raise Refused(e.code, "", (text[:200] or e.reason) + hint) from None
        except urllib.error.URLError as e:
            raise Refused(0, "unreachable", f"could not reach {self.url}: {e.reason}") from None
        except (OSError, http.client.HTTPException) as e:
            # A connection reset or closed half way, or a reply that stopped arriving: the same thing to a caller.
            raise Refused(0, "unreachable", f"lost the connection to {self.url}: {e}") from None
        try:
            return json.loads(raw)
        except ValueError:
            raise Refused(200, "not_json", "the reply was not JSON. Is the address right, and is a sign-in page "
                                           "answering in place of the application?") from None

    @staticmethod
    def _form(fields: list[tuple[str, str]], files: list[tuple[str, Path]]) -> tuple[bytes, str]:
        boundary = "----docengine" + uuid.uuid4().hex
        out: list[bytes] = []
        for name, value in fields:
            out += [f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{_q(name)}"\r\n\r\n'.encode(), value.encode(), b"\r\n"]
        for name, path in files:
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            out += [f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{_q(name)}"; filename="{_q(path.name)}"\r\n'.encode(),
                    f"Content-Type: {mime}\r\n\r\n".encode(), path.read_bytes(), b"\r\n"]
        out.append(f"--{boundary}--\r\n".encode())
        return b"".join(out), f"multipart/form-data; boundary={boundary}"

    # ------------------------------------------------------------ the endpoint

    def flows(self) -> list[dict]:
        d = self._send("GET", "/api/v1/flows")
        return d["flows"] if isinstance(d, dict) and "flows" in d else d

    def describe(self, flow: str) -> dict:
        return self._send("GET", "/api/v1/flows/" + urllib.parse.quote(flow, safe=""))

    def submit(self, flow: str, files: dict[str, str], values: dict[str, Any] | None = None,
               priority: str = "interactive", label: str | None = None,
               pages: dict[str, str] | str | None = None) -> dict:
        """files: input name -> a path on this machine, or the id of a file the engine already holds.
        pages: the pages to send, for a file input that lets a caller choose: input name -> "1-5, 9", or the
        pages alone when the flow takes one file."""
        path = "/api/v1/flows/" + urllib.parse.quote(flow, safe="") + "/jobs"
        uploads = [(k, Path(v)) for k, v in files.items() if Path(v).is_file()]
        ids = {k: v for k, v in files.items() if not Path(v).is_file()}
        if not uploads:
            body: dict[str, Any] = {"files": ids, "priority": priority}
            if values:
                body["values"] = values
            if pages:
                body["pages"] = pages
            if label:
                body["label"] = label
            return self._send("POST", path, json.dumps(body).encode(), "application/json")
        fields = [(k, v) for k, v in ids.items()] + [("priority", priority)]
        if values:
            fields.append(("values", json.dumps(values)))
        if pages:
            fields.append(("pages", pages if isinstance(pages, str) else json.dumps(pages)))
        if label:
            fields.append(("label", label))
        data, ctype = self._form(fields, uploads)
        return self._send("POST", path, data, ctype)

    def status(self, job_id: str, timeout: float | None = None) -> dict:
        # A status is small and quick. A caller that is itself waiting gives a short timeout, so that a server
        # which accepts the connection and then says nothing does not hold it for the long one uploads need.
        return self._send("GET", "/api/v1/jobs/" + urllib.parse.quote(str(job_id), safe=""), timeout=timeout)

    def results(self, job_id: str) -> dict:
        return self._send("GET", "/api/v1/jobs/" + urllib.parse.quote(str(job_id), safe="") + "/results")

    def cancel(self, job_id: str) -> dict:
        return self._send("POST", "/api/v1/jobs/" + urllib.parse.quote(str(job_id), safe="") + "/cancel", b"")

    def wait(self, job_id: str, every: float = 2.0, on_status: Any = None) -> dict:
        """Polls until the job has ended and returns its last status."""
        misses = 0
        while True:
            try:
                st = self.status(job_id)
                misses = 0
            except Refused as e:
                # One failed request does not end the watching: the job is running on the server either way.
                misses += 1
                if not passing(e) or misses >= MISSES:
                    raise
                time.sleep(min(30.0, every * misses))
                continue
            if on_status:
                on_status(st)
            if st["status"] in ENDED:
                return st
            time.sleep(every)


# ---------------------------------------------------------------- helpers

def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def clock() -> str:
    return time.strftime("%H:%M:%S")


def took(seconds: float) -> str:
    seconds = max(0, round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def safe_name(s: Any) -> str:
    """A name that is safe as one file or folder name: no separators, and never ".", ".." or empty."""
    name = re.sub(r"[^\w.\- ]+", "_", str(s)).strip()
    return name if name.strip(". ") else "output"


def folder_in(out: str, name: Any) -> Path:
    """The folder `name` under `out`. The name may come from the server (a job id), so it is cleaned first and
    the result is checked to lie inside `out`."""
    folder = Path(out) / safe_name(name)
    if Path(out).resolve() not in folder.resolve().parents:
        sys.exit(f'refusing to write outside {out}: "{name}" is not a usable folder name')
    return folder


def csv_cell(v: Any) -> Any:
    """A cell that a spreadsheet would read as a formula gets a leading apostrophe, so it stays text. This is
    the rule of the engine's own CSV download: text that starts with = + - @, a tab or a carriage return,
    unless it is a plain number such as -12.5."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") and not re.fullmatch(r"-?\d+([.,]\d+)?", v):
        return "'" + v
    return v


def parse_pairs(items: list[str], what: str) -> dict[str, str]:
    out = {}
    for it in items or []:
        if "=" not in it:
            sys.exit(f'{what} "{it}" is not in the form "Name=value".')
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def parse_pages(items: list[str]) -> dict[str, str] | str | None:
    """--pages "1-5, 9" (a flow with one file), or --pages "Input=1-5, 9" once per file input."""
    items = items or []
    bare = [it for it in items if "=" not in it]
    if len(bare) > 1 or (bare and len(bare) < len(items)):
        sys.exit('--pages: give the pages once ("1-5, 9"), or "Input=pages" for each file input, not both.')
    return bare[0] if bare else (parse_pairs(items, "--pages") or None)


def say_notes(job: dict) -> None:
    """What the engine said about the pages of an accepted job: a range trimmed to the file, a setting not applied."""
    for note in job.get("notes") or []:
        print(f"{clock()}  note: {note}")


def parse_values(items: list[str]) -> dict[str, Any]:
    # Sent as typed. The engine reads each by its input's type; guessing here turned the text "1.10" into 1.1.
    return dict(parse_pairs(items, "--value"))


def write_file(path: Path, text: str) -> None:
    """Writes a file by writing a new one beside it and putting that in its place. A link that already has the
    name is then replaced, not followed: the text never lands in the file the link points at."""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "x", newline="", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_results(res: dict, folder: Path) -> list[Path]:
    """Writes results.json, one .md per output with text, one .csv per output with a table, and, when a flow
    returns several text outputs, all-sections.md with them joined in order."""
    folder.mkdir(parents=True, exist_ok=True)
    written = [folder / "results.json"]
    write_file(written[0], json.dumps(res, indent=2, ensure_ascii=False))
    # A flow may return its document as several outputs, one per section, in reading order. Putting them one
    # after another is the caller's job, and this is all it takes.
    parts = [f'# {o.get("name") or "Output"}\n\n{o["text"].strip()}' for o in res.get("outputs", [])
             if o.get("format") == "text" and (o.get("text") or "").strip()]
    if len(parts) > 1:
        p = folder / "all-sections.md"
        write_file(p, "\n\n".join(parts) + "\n")
        written.append(p)
    used = {"results", "all-sections"}          # two outputs with one name, or names that clean to the same, each get a file
    for o in res.get("outputs", []):
        base = stem = safe_name(o.get("name") or "output")
        n = 1
        while base.lower() in used:
            n += 1
            base = f"{stem} ({n})"
        used.add(base.lower())
        if o.get("text"):
            p = folder / f"{base}.md"
            write_file(p, o["text"])
            written.append(p)
        t = o.get("table")
        if t and t.get("rows"):
            p = folder / f"{base}.csv"
            buf = io.StringIO(newline="")
            w = csv.writer(buf)
            w.writerow([csv_cell(c) for c in t["columns"]])
            w.writerows([csv_cell(r.get(c, "")) for c in t["columns"]] for r in t["rows"])
            write_file(p, buf.getvalue())
            written.append(p)
    return written


def job_seconds(st: dict) -> float | None:
    a, b = st.get("submitted_at"), st.get("finished_at")
    if not a or not b:
        return None
    try:
        from datetime import datetime
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()
    except ValueError:
        return None


# ---------------------------------------------------------------- commands

def cmd_flows(eng: Engine, args: argparse.Namespace) -> int:
    flows = eng.flows()
    if not flows:
        print("No flow is published. Publish one in the builder first.")
        return 0
    for f in flows:
        files = ", ".join(x["name"] for x in f.get("files", []))
        values = ", ".join(x["name"] + ("*" if x.get("required") else "") for x in f.get("values", []))
        print(f'{f["name"]}  (v{f.get("version")})')
        print(f"    files:  {files or '-'}")
        if values:
            print(f"    values: {values}" + ("   (* must be given)" if "*" in values else ""))
    return 0


def cmd_describe(eng: Engine, args: argparse.Namespace) -> int:
    print(json.dumps(eng.describe(args.flow), indent=2, ensure_ascii=False))
    return 0


def cmd_run(eng: Engine, args: argparse.Namespace) -> int:
    files = parse_pairs(args.file, "--file")
    t0 = time.monotonic()
    job = eng.submit(args.flow, files, parse_values(args.value), args.priority, args.label, parse_pages(args.pages))
    jid = job["job_id"]
    print(f'{clock()}  accepted: {jid}  ({job["flow"]}, v{job["flow_version"]})')
    say_notes(job)
    last = [""]

    def show(st: dict) -> None:
        p = st["progress"]
        line = f'{st["status"]}  {p["calls_done"]}/{p["calls_planned"]} calls'
        if line != last[0]:
            print(f"{clock()}  {line}")
            last[0] = line

    try:
        st = eng.wait(jid, args.every, show)
    except KeyboardInterrupt:
        print(f"\nstopped watching. The job keeps running: {jid}")
        return 130
    except Refused as e:
        print(f"\nstopped watching: {e}\nThe job was started and may still be running: {jid}")
        return 3
    print(f'{clock()}  {st["status"]} after {took(time.monotonic() - t0)}')
    if st["status"] != "done":
        print(f'  {st.get("error") or "no reason given"}')
        return 1
    res = eng.results(jid)
    if args.out:
        for p in save_results(res, folder_in(args.out, jid)):     # the job id is the server's: never used as a path as given
            print(f"  wrote {p}")
    else:
        for o in res["outputs"]:
            print(f'\n== {o["name"]} ==')
            t = o.get("table")
            if t and t.get("rows") and o.get("format") == "table":
                print(f'{len(t["rows"])} rows; columns: {", ".join(t["columns"])}')
            print((o.get("text") or "(no text)")[: args.show])
    return 0


def cmd_batch(eng: Engine, args: argparse.Namespace) -> int:
    paths: list[str] = []
    for pattern in args.files:
        if Path(pattern).is_file():                # a file of exactly this name, even one with [ ] or * in it
            paths.append(pattern)
            continue
        found = sorted(glob.glob(pattern))
        paths += found if found else [pattern]
    missing = [p for p in paths if not Path(p).is_file()]
    if missing:
        sys.exit("not a file: " + ", ".join(missing))
    if not paths:
        sys.exit("no files given")
    # A file named twice (directly and through a pattern, say) is submitted once.
    seen: set[str] = set()
    given, paths = paths, []
    for p in given:
        key = os.path.normcase(os.path.realpath(p))
        if key not in seen:
            seen.add(key)
            paths.append(p)
    if len(paths) < len(given):
        print(f"{clock()}  {len(given) - len(paths)} file(s) were given more than once and are submitted once")
    fixed, values, pages = parse_pairs(args.file, "--file"), parse_values(args.value), parse_pages(args.pages)
    contract = eng.describe(args.flow)
    inputs = [f["name"] for f in contract.get("files", [])]
    vary = args.input or (inputs[0] if len(inputs) == 1 else None)
    if vary is None:
        sys.exit(f"this flow takes several files ({', '.join(inputs)}). Say which one varies with --input, "
                 f"and give the others with --file.")
    print(f'{clock()}  {contract["name"]} (v{contract.get("version")}): {len(paths)} job(s), '
          f'one per file as "{vary}", priority {args.priority}')

    jobs: dict[str, dict] = {}          # path -> {"id", "status", "progress", "error", "t0", "t1"}
    lock = threading.Lock()

    def submit(path: str) -> None:
        t0 = time.monotonic()
        try:
            job = eng.submit(args.flow, {**fixed, vary: path}, values, args.priority, args.label or Path(path).name, pages)
            entry = {"id": job["job_id"], "status": "queued", "progress": {"calls_done": 0, "calls_planned": 0}, "t0": t0}
        except Refused as e:
            entry = {"id": None, "status": "refused", "error": str(e), "t0": t0, "t1": time.monotonic()}
        with lock:
            jobs[path] = entry

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.parallel) as pool:
        list(pool.map(submit, paths))
    refused = [p for p in paths if jobs[p]["status"] == "refused"]
    print(f"{clock()}  submitted {len(paths) - len(refused)} in {took(time.monotonic() - started)}"
          + (f", {len(refused)} refused" if refused else ""))

    def poll(path: str) -> None:
        j = jobs[path]
        if j["id"] is None or j["status"] in ENDED:
            return
        try:
            st = eng.status(j["id"])
            j["misses"] = 0
        except Refused as e:
            # A missed poll is tried again on the next round, but not for ever: a refusal that will not pass
            # (a sign-in that ran out, a job that is gone) or too many misses in a row end the watching of
            # this job, and the summary says so. The job itself is not touched.
            j["misses"] = j.get("misses", 0) + 1
            if passing(e) and j["misses"] < MISSES:
                return
            with lock:
                j.update(status="failed", error=f"stopped watching: {e}. The job may still be running: {j['id']}", t1=time.monotonic())
                print(f'{clock()}    lost      {took(j["t1"] - j["t0"]):>6}  {Path(path).name}  {j["error"]}')
            return
        with lock:
            j.update(status=st["status"], progress=st["progress"], error=st.get("error"), server=st)
            if st["status"] in ENDED and "t1" not in j:
                j["t1"] = time.monotonic()
                print(f'{clock()}    {st["status"]:<9} {took(j["t1"] - j["t0"]):>6}  {Path(path).name}'
                      + (f'  {st.get("error")}' if st["status"] != "done" and st.get("error") else ""))

    last = ""
    try:
        while any(j["id"] and j["status"] not in ENDED for j in jobs.values()):
            with ThreadPoolExecutor(max_workers=args.parallel) as pool:
                list(pool.map(poll, paths))
            n = {s: sum(1 for j in jobs.values() if j["status"] == s) for s in ("queued", "running", "done", "failed", "cancelled")}
            done = sum(j.get("progress", {}).get("calls_done", 0) for j in jobs.values())
            planned = sum(j.get("progress", {}).get("calls_planned", 0) for j in jobs.values())
            line = (f'done {n["done"]}/{len(paths)}  running {n["running"]}  queued {n["queued"]}'
                    + (f'  failed {n["failed"]}' if n["failed"] else "") + f"  calls {done}/{planned}")
            if line != last:
                print(f"{clock()}  {line}")
                last = line
            time.sleep(args.every)
    except KeyboardInterrupt:
        print("\nstopped watching. The jobs keep running. Their ids:")
        for p in paths:
            if jobs[p]["id"]:
                print(f'  {jobs[p]["id"]}  {Path(p).name}')
        return 130

    total = time.monotonic() - started
    ok = [p for p in paths if jobs[p]["status"] == "done"]
    unsaved = 0
    if args.out:
        for p in ok:
            try:
                # One folder per job: files with the same name in different folders must never share one.
                save_results(eng.results(jobs[p]["id"]), folder_in(args.out, f'{Path(p).stem}_{jobs[p]["id"]}'))
            except Refused as e:
                unsaved += 1
                print(f"  could not fetch the results of {Path(p).name}: {e}")
            except OSError as e:        # a name too long for the disk, a full disk, a read timeout
                unsaved += 1
                print(f"  could not fetch or save the results of {Path(p).name}: {e}")
        print(f"{clock()}  results written under {args.out}{os.sep}<file name>_<job id>{os.sep}"
              + (f" ({unsaved} not saved)" if unsaved else ""))

    print("\n== summary ==")
    width = max(len(Path(p).name) for p in paths)
    for p in paths:
        j = jobs[p]
        own = job_seconds(j.get("server") or {})
        print(f'  {Path(p).name:<{width}}  {j["status"]:<9}  {took(own) if own is not None else "-":>6}'
              f'  {j.get("progress", {}).get("calls_done", 0):>5} calls  {j["id"] or ""}'
              + (f'  {j.get("error")}' if j.get("error") and j["status"] != "done" else ""))
    times = sorted(t for t in (job_seconds(jobs[p].get("server") or {}) for p in ok) if t is not None)
    print(f"\n  {len(ok)} of {len(paths)} done in {took(total)} overall"
          + (f"; a job took {took(times[0])} at best, {took(times[len(times) // 2])} at the median, "
             f"{took(times[-1])} at worst" if times else ""))
    return 0 if len(ok) == len(paths) and not unsaved else 1


def cmd_status(eng: Engine, args: argparse.Namespace) -> int:
    print(json.dumps(eng.status(args.job_id), indent=2, ensure_ascii=False))
    return 0


def cmd_results(eng: Engine, args: argparse.Namespace) -> int:
    res = eng.results(args.job_id)
    if args.out:
        for p in save_results(res, folder_in(args.out, args.job_id)):
            print(f"wrote {p}")
    else:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def cmd_cancel(eng: Engine, args: argparse.Namespace) -> int:
    print(json.dumps(eng.cancel(args.job_id), indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Runs published flows through the Document Engine's public endpoint.")
    ap.add_argument("--url", default=os.environ.get("DOC_ENGINE_URL", "http://localhost:8000"),
                    help="address of the application (or DOC_ENGINE_URL)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("flows", help="list the published flows and what each needs")
    p = sub.add_parser("describe", help="show one flow's files, values and outputs")
    p.add_argument("flow")

    def job_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--file", action="append", default=[], metavar='"Input=path or file id"',
                       help="a file for one of the flow's inputs; repeat for several")
        p.add_argument("--value", action="append", default=[], metavar='"Name=value"', help="a value input; repeat for several")
        p.add_argument("--pages", action="append", default=[], metavar='"1-5, 9" or "Input=1-5, 9"',
                       help="the pages to send, for a file input that lets a caller choose; with several file "
                            "inputs repeat as \"Input=pages\"")
        p.add_argument("--priority", choices=["interactive", "bulk"], default="interactive")
        p.add_argument("--label", help="a name for the job, shown on the Activity screen")
        p.add_argument("--out", help="folder to write the results into")
        p.add_argument("--every", type=float, default=2.0, help="seconds between status checks")

    p = sub.add_parser("run", help="start one job and follow it until it is done")
    p.add_argument("flow")
    job_options(p)
    p.add_argument("--show", type=int, default=3000, help="without --out: how much of each output to print")

    p = sub.add_parser("batch", help="start one job per file and follow them all")
    p.add_argument("flow")
    p.add_argument("files", nargs="+", help="files, or patterns such as records/*.pdf")
    p.add_argument("--input", help="the flow input that takes each file (needed when the flow has several)")
    job_options(p)
    p.add_argument("--parallel", type=int, default=8, help="requests sent at the same time")
    p.set_defaults(priority="bulk")

    for name, help_ in (("status", "show a job's status"), ("results", "fetch a finished job's results"),
                        ("cancel", "stop a job")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("job_id")
        if name == "results":
            p.add_argument("--out", help="folder to write the results into")

    args = ap.parse_args(argv)
    try:
        eng = Engine(args.url, os.environ.get("DOC_ENGINE_TOKEN") or None)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    try:
        return {"flows": cmd_flows, "describe": cmd_describe, "run": cmd_run, "batch": cmd_batch,
                "status": cmd_status, "results": cmd_results, "cancel": cmd_cancel}[args.cmd](eng, args)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
