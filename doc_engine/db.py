"""Postgres access: a small async pool that reads the password at connect time and reconnects.

Lakebase credentials can be short-lived tokens used as the password, so every new connection
asks for it again. Broken connections are dropped and the operation is retried on a fresh one.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import ROOT, Section, effective_out_capacity, postgres_conninfo


class DatabaseUnavailable(RuntimeError):
    """The database could not be reached, or an operation kept failing, after the retries here."""

log = logging.getLogger("doc_engine.db")

REQUIRED_TABLES = ["flows", "flow_folders", "flow_versions", "documents", "jobs", "job_steps", "tasks", "quota",
                   "reservations", "profiles", "calls", "events", "cache_warm", "workers", "quota_minutes"]

__all__ = ["Db", "Jsonb", "sync_models", "apply_schema", "reset_schema", "missing_tables"]


def schema_name(cfg: Section) -> str:
    """The schema the engine keeps its tables in. Empty: the connection's default (public)."""
    name = str(os.environ.get("DOC_ENGINE_PG_SCHEMA") or cfg.postgres.get("schema") or "").strip()
    if name and not name.replace("_", "").isalnum():
        raise RuntimeError(f"the schema name {name!r} may hold only letters, digits and underscores")
    return name


QUICKACK = getattr(socket, "TCP_QUICKACK", None)      # Linux only


class PromptAckConnection(psycopg.AsyncConnection):
    """Acknowledges what the database sends at once.

    A reply larger than one network packet can otherwise stall for about 200 ms: the sending side holds the last
    part of it until the first part is acknowledged, and the receiving side delays that acknowledgement in case
    it has something to send with it. The admission reply (a whole task) is such a reply. The operating system
    drops back to delayed acknowledgements by itself, so the request is repeated before every statement."""

    _ack_sock: socket.socket | None = None

    def prompt_ack(self) -> None:
        if QUICKACK is None or self.closed:
            return
        try:
            if self._ack_sock is None:
                self._ack_sock = socket.socket(fileno=os.dup(self.fileno()))
            self._ack_sock.setsockopt(socket.IPPROTO_TCP, QUICKACK, 1)
        except Exception:      # never let this get in the way of a statement
            pass

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self.prompt_ack()
        return await super().execute(*args, **kwargs)

    async def close(self) -> None:
        if self._ack_sock is not None:
            try:
                self._ack_sock.close()
            except OSError:
                pass
            self._ack_sock = None
        await super().close()


def _session_ended(conn: psycopg.AsyncConnection, e: BaseException) -> bool:
    """True when the error means the session is gone, not that one statement failed.

    A deadlock or a serialization failure is an OperationalError too, on a connection that is fine: the rest
    of the pool must not be thrown away for those. Class 57P is the server ending the session (shutdown,
    crash, idle timeout)."""
    return bool(conn.closed) or str(getattr(e, "sqlstate", None) or "").startswith("57P")


class Db:
    def __init__(self, cfg: Section) -> None:
        self.cfg = cfg
        self.pool_size = int(cfg.postgres.get("pool_size", 16))
        self.prompt_ack = bool(cfg.postgres.get("prompt_ack", True))
        self._free: list[psycopg.AsyncConnection] = []
        self._sem = asyncio.Semaphore(self.pool_size)
        self._open: set[psycopg.AsyncConnection] = set()

    async def connect(self, autocommit: bool = True) -> psycopg.AsyncConnection:
        delay = 0.5
        last: Exception | None = None
        for attempt in range(6):
            try:
                # The password can be a token fetched over the network (password_source databricks_oauth), and
                # that fetch fails in its own ways: ValueError, OSError and others. To the caller it is the
                # same as a database that cannot be reached, so it is tried again and ends the same way.
                try:
                    info = postgres_conninfo(self.cfg)
                except Exception as e:
                    last = e
                    log.warning("could not get the Postgres credentials (attempt %d): %s: %s",
                                attempt + 1, type(e).__name__, str(e).strip())
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 8)
                    continue
                cls = PromptAckConnection if self.prompt_ack else psycopg.AsyncConnection
                conn = await cls.connect(**info, autocommit=True, row_factory=dict_row, connect_timeout=15)
                if schema_name(self.cfg):
                    await conn.execute(f'SET search_path TO "{schema_name(self.cfg)}"')
                await conn.set_autocommit(autocommit)
                return conn
            except psycopg.OperationalError as e:  # includes auth failures after a token refresh
                last = e
                log.warning("postgres connect failed (attempt %d): %s", attempt + 1, str(e).strip())
                await asyncio.sleep(delay)
                delay = min(delay * 2, 8)
        raise DatabaseUnavailable(f"could not connect to Postgres after retries: {last}") from last

    @asynccontextmanager
    async def conn(self) -> AsyncIterator[psycopg.AsyncConnection]:
        async with self._sem:
            conn = None
            while self._free:
                c = self._free.pop()
                if not c.closed:
                    conn = c
                    break
            if conn is None:
                conn = await self.connect()
                self._open.add(conn)
            try:
                yield conn
            except (psycopg.OperationalError, psycopg.InterfaceError) as e:
                lost = _session_ended(conn, e)       # asked before the connection is closed here
                await self._discard(conn)
                if lost:
                    # A session ended by the server (restart, failover, idle timeout) rarely ends alone, and
                    # an idle connection only shows it when it is next used. Left in the pool, each dead one
                    # costs a retry of Db.run, which then gives up while a new connection would have worked.
                    idle = self._free[:]
                    self._free.clear()
                    for c in idle:
                        await self._discard(c)
                raise
            except BaseException:
                # leave no transaction open on a pooled connection
                if not conn.closed and conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    try:
                        await conn.rollback()
                    except Exception:
                        await self._discard(conn)
                        raise
                self._free.append(conn)
                raise
            else:
                if conn.closed:
                    await self._discard(conn)
                else:
                    self._free.append(conn)

    async def _discard(self, conn: psycopg.AsyncConnection) -> None:
        self._open.discard(conn)
        try:
            await conn.close()
        except Exception:
            pass

    async def run(self, fn: Callable[[psycopg.AsyncConnection], Awaitable[Any]], retries: int = 3) -> Any:
        """Runs fn(conn), retrying on a lost connection or a serialization/deadlock failure."""
        last: Exception | None = None
        for attempt in range(retries):
            try:
                async with self.conn() as conn:
                    return await fn(conn)
            except (psycopg.OperationalError, psycopg.InterfaceError,
                    psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure) as e:
                last = e
                log.warning("database operation failed (attempt %d): %s", attempt + 1, str(e).strip())
                await asyncio.sleep(0.2 * (attempt + 1))
        raise DatabaseUnavailable(f"database operation failed after {retries} attempts: {last}")

    async def tx(self, fn: Callable[[psycopg.AsyncConnection], Awaitable[Any]], retries: int = 3) -> Any:
        """Runs fn(conn) inside one transaction."""
        async def wrapped(conn: psycopg.AsyncConnection) -> Any:
            # Pipeline mode: statements are sent together and the database is waited for only where a result
            # is read. A transaction of ten statements then costs two or three round trips instead of twelve,
            # which matters as soon as the database is a few milliseconds away: rows stay locked for less time.
            async with conn.pipeline(), conn.transaction():
                return await fn(conn)
        return await self.run(wrapped, retries)

    async def fetch(self, sql: str, params: Any = None) -> list[dict]:
        async def go(conn: psycopg.AsyncConnection) -> list[dict]:
            cur = await conn.execute(sql, params)
            return await cur.fetchall()
        return await self.run(go)

    async def fetchone(self, sql: str, params: Any = None) -> dict | None:
        async def go(conn: psycopg.AsyncConnection) -> dict | None:
            cur = await conn.execute(sql, params)
            return await cur.fetchone()
        return await self.run(go)

    async def execute(self, sql: str, params: Any = None) -> int:
        async def go(conn: psycopg.AsyncConnection) -> int:
            cur = await conn.execute(sql, params)
            return cur.rowcount
        return await self.run(go)

    async def close(self) -> None:
        for c in list(self._open):
            await self._discard(c)
        self._free.clear()


async def missing_tables(db: Db) -> list[str]:
    rows = await db.fetch("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
    have = {r["table_name"] for r in rows}
    return [t for t in REQUIRED_TABLES if t not in have]


async def apply_schema(db: Db) -> None:
    sql = (ROOT / "sql" / "001_schema.sql").read_text()
    async with db.conn() as conn:
        if schema_name(db.cfg):
            # Asked first: CREATE SCHEMA needs the right to create in the database even when the schema is
            # there already, and a role given only a schema made for it does not have that right.
            cur = await conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema_name(db.cfg),))
            if await cur.fetchone() is None:
                await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name(db.cfg)}"')
        await conn.execute(sql)  # no parameters: the whole script runs as one simple query


async def reset_schema(db: Db) -> None:
    sql = (ROOT / "sql" / "reset.sql").read_text()
    async with db.conn() as conn:
        await conn.execute(sql)


async def sync_models(db: Db, cfg: Section, prune: bool = True) -> None:
    """Copies each model's limits from configuration into its quota row. Ledger state is kept."""
    led = cfg.ledger
    margin = float(led.get("safety_margin_fraction", 0.05))
    for key, m in cfg.models.items():
        await db.execute(
            """INSERT INTO quota (model, gateway_name, itpm, otpm, qph, out_capacity, in_capacity, capacity_mode,
                                  bucket_measured, default_call_s, safety_margin, hold_s, learn, hold_max_s)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (model) DO UPDATE SET gateway_name = excluded.gateway_name, itpm = excluded.itpm,
                   otpm = excluded.otpm, qph = excluded.qph, out_capacity = excluded.out_capacity,
                   in_capacity = excluded.in_capacity, capacity_mode = excluded.capacity_mode,
                   bucket_measured = excluded.bucket_measured, default_call_s = excluded.default_call_s,
                   safety_margin = excluded.safety_margin, hold_s = excluded.hold_s, learn = excluded.learn,
                   hold_max_s = excluded.hold_max_s""",
            (key, m.gateway_name, float(m.itpm), float(m.otpm), float(m.get("qph", 0)),
             effective_out_capacity(cfg, key), float(m.itpm) * (1 - margin), str(led.get("capacity_mode", "fixed")).lower(),
             float(m.get("bucket_measured") or m.get("bucket_capacity_output") or m.otpm),
             float(led.get("default_call_s", 9)), margin, float(led.get("hold_on_429_s", 1)),
             bool(led.get("learn_estimates", True)), float(led.get("hold_on_429_max_s", 15))))
    if not prune:
        return
    # A model taken out of the settings leaves the quota panels once nothing of it is waiting or in flight.
    await db.execute(
        """DELETE FROM quota q WHERE NOT (q.model = ANY(%s))
           AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.model = q.model AND t.state IN ('waiting', 'ready', 'running'))
           AND NOT EXISTS (SELECT 1 FROM reservations r WHERE r.model = q.model AND r.released_at IS NULL)""",
        (list(cfg.models),))
