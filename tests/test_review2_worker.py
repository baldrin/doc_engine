"""Unit tests for the fixes to R86, R87, R89, R90, R92 and R94 of the review of 2026-12-02.

They need neither a database nor a gateway: the database is replaced by small fakes and the gateway by an
in-process transport.  Run:  python -m pytest -q
"""
from __future__ import annotations

import asyncio
import json

import httpx2
import psycopg
import pytest
from anthropic import AsyncAnthropic

from doc_engine import db as db_module
from doc_engine import worker as worker_module
from doc_engine.config import ROOT, load_config
from doc_engine.db import DatabaseUnavailable, Db
from doc_engine.gateway import CallResult, execute_call, make_client
from doc_engine.worker import Worker, _no_nul

CFG = load_config(ROOT / "config.example.yaml")


# ------------------------------------------------------------ gateway (R92, R94)

def test_r94_the_connect_timeout_is_the_one_the_sdk_uses():
    async def go() -> None:
        client = make_client(CFG)
        try:
            whole = float(CFG.gateway.get("request_timeout_s", 600))
            assert isinstance(client.timeout, httpx2.Timeout)
            assert client.timeout.connect == 30.0 and client.timeout.read == whole
            # What a request really carries. _build_request is the SDK's own, so this part follows the SDK.
            from anthropic._models import FinalRequestOptions
            req = client._build_request(FinalRequestOptions(method="post", url="/v1/messages", json_data={}))
            assert req.extensions["timeout"]["connect"] == 30.0
            assert req.extensions["timeout"]["read"] == whole
        finally:
            await client.close()
    asyncio.run(go())


def _sse(*events: tuple[str, dict]) -> bytes:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


WHOLE_STREAM = _sse(
    ("message_start", {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "m", "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": 7, "output_tokens": 1}}}),
    ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hello"}}),
    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                       "usage": {"output_tokens": 3}}),
    ("message_stop", {"type": "message_stop"}),
)


def _streamed(monkeypatch, body: bytes, content_type: str) -> CallResult:
    assert str(CFG.gateway.get("token_source", "env")).lower() == "env"      # the example settings read a variable
    monkeypatch.setenv(CFG.gateway.get("token_env_var", "DATABRICKS_TOKEN"), "test-token")

    def answer(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, headers={"content-type": content_type}, content=body)

    async def go() -> CallResult:
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
        client = AsyncAnthropic(base_url="http://gateway.invalid", auth_token="x", max_retries=0, http_client=http)
        try:
            return await execute_call(client, CFG, {"model": "m", "max_tokens": 16,
                                                    "messages": [{"role": "user", "content": "hi"}]}, streaming=True)
        finally:
            await client.close()
    return asyncio.run(go())


@pytest.mark.parametrize("body, content_type", [
    (b"", "text/event-stream"),
    (b'{"ok": true}', "application/json"),
    (b"<html>bad gateway</html>", "text/html"),
])
def test_r92_a_stream_with_no_message_is_sent_again(monkeypatch, body, content_type):
    res = _streamed(monkeypatch, body, content_type)
    assert res.outcome == "transient"
    assert "before any message" in res.error["message"]
    assert res.http_status == 200 and res.done_at is not None


def test_r92_a_whole_stream_still_counts(monkeypatch):
    res = _streamed(monkeypatch, WHOLE_STREAM, "text/event-stream")
    assert res.outcome == "ok" and res.text == "hello" and res.stop_reason == "end_turn"
    assert res.input_tokens == 7 and res.output_tokens == 3


# ------------------------------------------------------------ database layer (R89, R90)

class FakeCursor:
    rowcount = 1

    async def fetchone(self) -> dict:
        return {"ok": 1}

    async def fetchall(self) -> list[dict]:
        return [{"ok": 1}]


class FakeConn:
    """A pooled connection. `fails` is raised by the next statement; `dies` says whether that ends the session."""

    def __init__(self, fails: Exception | None = None, dies: bool = False) -> None:
        self.fails, self.dies = fails, dies
        self.closed = False
        self.close_calls = 0
        self.statements: list[str] = []

    async def execute(self, sql: str, params=None) -> FakeCursor:
        self.statements.append(sql)
        if self.fails is not None:
            e, self.fails = self.fails, None
            if self.dies:
                self.closed = True
            raise e
        return FakeCursor()

    async def set_autocommit(self, value: bool) -> None:
        pass

    async def close(self) -> None:
        self.close_calls += 1
        self.closed = True


async def _no_sleep(_seconds: float) -> None:
    return None


def _pool(monkeypatch, idle: list[FakeConn]) -> tuple[Db, list[FakeConn]]:
    monkeypatch.setattr(db_module.asyncio, "sleep", _no_sleep)
    db = Db(CFG)
    db._free = list(idle)
    db._open = set(idle)
    made: list[FakeConn] = []

    async def connect(autocommit: bool = True) -> FakeConn:
        made.append(FakeConn())
        return made[-1]
    monkeypatch.setattr(db, "connect", connect)
    return db, made


def test_r89_dead_idle_connections_do_not_use_up_the_retries(monkeypatch):
    # Five sessions the server ended: the objects still look open, and the first statement on each would fail.
    idle = [FakeConn(psycopg.OperationalError("server closed the connection unexpectedly"), dies=True) for _ in range(5)]
    db, made = _pool(monkeypatch, idle)
    assert asyncio.run(db.fetchone("SELECT 1")) == {"ok": 1}
    assert len(made) == 1                                   # the retry connected afresh
    assert sum(len(c.statements) for c in idle) == 1        # only one dead connection was tried
    assert all(c.close_calls >= 1 for c in idle)
    assert db._free == made and db._open == set(made)


def test_r89_a_shutdown_reported_by_the_server_empties_the_pool_too(monkeypatch):
    # The error names the cause (57P01) even where the connection object does not yet say it is closed.
    idle = [FakeConn() for _ in range(3)] + [FakeConn(psycopg.errors.AdminShutdown("terminating connection"))]
    db, made = _pool(monkeypatch, idle)
    assert asyncio.run(db.fetchone("SELECT 1")) == {"ok": 1}
    assert len(made) == 1 and all(c.closed for c in idle)


def test_r89_a_deadlock_leaves_the_pool_alone(monkeypatch):
    # A deadlock is an OperationalError on a connection that is fine. The idle ones stay.
    idle = [FakeConn() for _ in range(3)] + [FakeConn(psycopg.errors.DeadlockDetected("deadlock detected"))]
    db, made = _pool(monkeypatch, idle)
    assert asyncio.run(db.fetchone("SELECT 1")) == {"ok": 1}
    assert made == []
    assert [c.closed for c in idle] == [False, False, False, True]      # as before: only the one that failed
    assert len(db._free) == 3


def _connects(monkeypatch, conninfo) -> list[dict]:
    """Db.connect with the credentials lookup replaced by `conninfo` and the connection by a fake."""
    seen: list[dict] = []

    async def fake_connect(cls, **kwargs) -> FakeConn:
        seen.append(kwargs)
        return FakeConn()
    monkeypatch.setattr(db_module.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(db_module, "postgres_conninfo", conninfo)
    monkeypatch.setattr(db_module.PromptAckConnection, "connect", classmethod(fake_connect))
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", classmethod(fake_connect))
    return seen


def test_r90_a_failed_token_fetch_is_tried_again(monkeypatch):
    calls = {"n": 0}

    def conninfo(cfg) -> dict:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("invalid_client: token endpoint answered 503")
        if calls["n"] == 2:
            raise ConnectionError("token endpoint not reachable")
        return {"host": "db.invalid", "password": "tok"}
    seen = _connects(monkeypatch, conninfo)
    conn = asyncio.run(Db(CFG).connect())
    assert isinstance(conn, FakeConn) and calls["n"] == 3
    assert len(seen) == 1 and seen[0]["host"] == "db.invalid" and seen[0]["password"] == "tok"


def test_r90_a_token_fetch_that_keeps_failing_is_the_database_being_away(monkeypatch):
    def conninfo(cfg) -> dict:
        raise ValueError("invalid_client")
    seen = _connects(monkeypatch, conninfo)
    with pytest.raises(DatabaseUnavailable) as caught:
        asyncio.run(Db(CFG).connect())
    assert seen == [] and isinstance(caught.value.__cause__, ValueError)


# ------------------------------------------------------------ worker (R86, R87)

def test_r87_nul_characters_are_dropped():
    parsed = json.loads('{"na\\u0000me": "a\\u0000b", "rows": [["x\\u0000", 1, null, true]], "n": 2.5}')
    clean = _no_nul(parsed)
    assert clean == {"name": "ab", "rows": [["x", 1, None, True]], "n": 2.5}
    assert "\\u0000" not in json.dumps(clean)
    assert _no_nul("a\x00b") == "ab" and _no_nul("plain") == "plain" and _no_nul(None) is None


def _bare_worker() -> Worker:
    w = object.__new__(Worker)          # no gateway client, no database
    w.cfg = CFG
    w.worker_id = "test-worker"
    w._inflight = {}
    w._wake = asyncio.Event()
    return w


TASK = {"task_id": 11, "job_id": "job_1", "node_id": "n1", "model": "m", "kind": "call"}


def test_r87_a_reply_that_could_not_be_recorded_keeps_its_tokens():
    w = _bare_worker()
    reply = CallResult(outcome="ok", http_status=200, text="the reply", stop_reason="end_turn", input_tokens=1200,
                       output_tokens=340, cache_read=50, cache_write=60, request_id="req_9")
    recorded: list[tuple] = []

    async def call(task: dict):
        return reply, {"a": 1}, "off"

    async def record_in_lane(task, reservation_id, res, parsed, thinking) -> None:
        raise psycopg.errors.UntranslatableCharacter("unsupported Unicode escape sequence")

    async def record(task, reservation_id, res, parsed, thinking) -> None:
        recorded.append((reservation_id, res, parsed, thinking))
    w._call, w._record_in_lane, w._record = call, record_in_lane, record
    asyncio.run(w._run(TASK, 77))

    (reservation_id, res, parsed, thinking), = recorded
    assert reservation_id == 77 and parsed is None and thinking == "off"
    assert res.outcome == "permanent" and res.error["call_outcome"] == "ok"
    assert res.error["message"].startswith("worker error: UntranslatableCharacter")
    assert (res.input_tokens, res.output_tokens, res.cache_read, res.cache_write) == (1200, 340, 50, 60)
    assert res.request_id == "req_9" and res.counted_input == 1260
    assert reply.outcome == "ok" and reply.error is None        # the reply itself is not altered


def test_r87_a_call_that_was_never_made_is_recorded_as_before():
    w = _bare_worker()
    recorded: list[tuple] = []

    async def call(task: dict):
        raise KeyError("step n1 is not in the job's flow")

    async def record(task, reservation_id, res, parsed, thinking) -> None:
        recorded.append((res, parsed, thinking))
    w._call, w._record = call, record
    asyncio.run(w._run(TASK, 77))

    (res, parsed, thinking), = recorded
    assert res.outcome == "permanent" and res.error["message"].startswith("worker error: KeyError")
    assert res.output_tokens == 0 and res.input_tokens == 0 and parsed is None and thinking is None
    assert res.sent_at is not None and res.sent_at == res.done_at


def test_r86_returning_a_call_releases_what_waited_for_it():
    # Only that the statement is sent, for this task, in the same transaction and after the task's own update.
    # What it does in Postgres is not covered here.
    w = _bare_worker()
    conn = FakeConn()

    class FakeDb:
        async def tx(self, fn):
            return await fn(conn)
    w.db = FakeDb()
    sent: list[tuple] = []

    class Row(FakeCursor):
        async def fetchone(self) -> dict:
            return {"task_id": 11, "job_id": "job_x", "node_id": "n1", "model": "sonnet", "counted_output": 5, "counted_input": 7}

    async def execute(sql: str, params=None) -> FakeCursor:
        sent.append((sql, params))
        return Row()
    conn.execute = execute
    asyncio.run(w._return_to_queue(TASK, 77, "cancelled"))

    assert sent[0][0].startswith("UPDATE tasks t SET state = CASE") and "RETURNING" in sent[0][0]
    # the screens are told the call is no longer in flight (review of 2026-12-13)
    assert sent[1][0].startswith("INSERT INTO events") and sent[1][1][0] == "task_recovered" and sent[1][1][3] == 11
    assert sent[2][0] == worker_module._RELEASE_BEHIND_CANCELLED + " AND g.task_id = %s" and sent[2][1] == (11,)
    assert "w.state = 'waiting'" in sent[2][0] and "g.state = 'cancelled'" in sent[2][0]
