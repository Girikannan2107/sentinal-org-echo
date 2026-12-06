"""Postgres access with psycopg 3: a tiny connection pool, helpers, migrations.

Works with the Supabase transaction pooler (port 6543): prepared statements are switched off
(``prepare_threshold=None``), which PgBouncer in transaction mode needs, and each request holds a
connection only while it runs.
"""
from __future__ import annotations

import os
import queue
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence

import psycopg
from psycopg.rows import dict_row

from .config import get_settings

MIGRATIONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "migrations")
POOL_SIZE = int(os.environ.get("DB_POOL_SIZE", "4") or 4)

_pool: "queue.LifoQueue[psycopg.Connection]" = queue.LifoQueue()
_created = 0
_lock = threading.Lock()


class DatabaseUnavailable(RuntimeError):
    """Raised with a safe, fixed message: never the connection string."""


_HINTS = (
    (("max client", "too many connections", "remaining connection slots", "too many clients"),
     "the database connection limit is used up. On Supabase use the Transaction pooler URI (port 6543)"),
    (("password authentication failed", "tenant or user not found", "authentication failed"),
     "the database rejected the user name or password in DATABASE_URL"),
    (("could not translate host name", "name or service not known", "no such host", "temporary failure in name"),
     "the database host name in DATABASE_URL cannot be found"),
    (("timeout", "timed out"), "the database did not answer in time (paused project, or wrong host or port)"),
    (("connection refused",), "the database refused the connection (wrong port, or not running)"),
    (('extension "vector"', "type \"vector\" does not exist"),
     "the pgvector extension is missing: run CREATE EXTENSION vector (Supabase: Database → Extensions)"),
)


def hint(exc: BaseException) -> str:
    text = str(exc).lower()
    for needles, msg in _HINTS:
        if any(n in text for n in needles):
            return msg
    return "the database could not be reached"


def _connect() -> psycopg.Connection:
    url = get_settings().database_url
    if not url:
        raise DatabaseUnavailable("DATABASE_URL is not set")
    try:
        return psycopg.connect(url, autocommit=True, prepare_threshold=None, row_factory=dict_row,
                               connect_timeout=int(os.environ.get("DB_CONNECT_TIMEOUT", "10") or 10))
    except psycopg.Error as exc:
        raise DatabaseUnavailable(hint(exc)) from None


@contextmanager
def connection() -> Iterator[psycopg.Connection]:
    global _created
    conn: Optional[psycopg.Connection] = None
    try:
        conn = _pool.get_nowait()
    except queue.Empty:
        with _lock:
            _created += 1
        conn = _connect()
    broken = False
    try:
        yield conn
    except psycopg.OperationalError:
        broken = True
        raise
    finally:
        if broken or conn.closed or conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            with _lock:
                _created -= 1
        elif _pool.qsize() < POOL_SIZE:
            _pool.put(conn)
        else:
            conn.close()
            with _lock:
                _created -= 1


@contextmanager
def tx() -> Iterator[psycopg.Connection]:
    """A transaction: commits on success, rolls back on error."""
    with connection() as conn:
        with conn.transaction():
            yield conn


def rows(sql: str, params: Any = None, conn: Optional[psycopg.Connection] = None) -> List[Dict[str, Any]]:
    if conn is not None:
        return conn.execute(sql, params).fetchall()
    with connection() as c:
        return c.execute(sql, params).fetchall()


def one(sql: str, params: Any = None, conn: Optional[psycopg.Connection] = None) -> Optional[Dict[str, Any]]:
    r = rows(sql, params, conn)
    return r[0] if r else None


def scalar(sql: str, params: Any = None, conn: Optional[psycopg.Connection] = None) -> Any:
    r = one(sql, params, conn)
    return next(iter(r.values())) if r else None


def execute(sql: str, params: Any = None, conn: Optional[psycopg.Connection] = None) -> int:
    if conn is not None:
        return conn.execute(sql, params).rowcount
    with connection() as c:
        return c.execute(sql, params).rowcount


def many(sql: str, seq: Sequence[Any], conn: Optional[psycopg.Connection] = None) -> None:
    if not seq:
        return
    if conn is not None:
        with conn.cursor() as cur:
            cur.executemany(sql, seq)
        return
    with tx() as c:
        with c.cursor() as cur:
            cur.executemany(sql, seq)


def vec(v: Sequence[float]) -> str:
    """pgvector text literal; used as %s::vector."""
    return "[" + ",".join(f"{x:.6g}" for x in v) + "]"


def parse_vec(s: Any) -> List[float]:
    if s is None:
        return []
    if isinstance(s, (list, tuple)):
        return [float(x) for x in s]
    return [float(x) for x in str(s).strip("[]").split(",") if x]


def migrate() -> List[str]:
    """Apply migrations/*.sql in order under an advisory lock; returns the ones applied now."""
    applied: List[str] = []
    with connection() as conn:
        with conn.transaction():  # a transaction-scoped lock works through the Supabase transaction pooler
            conn.execute("SELECT pg_advisory_xact_lock(727211)")
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                         "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
            done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
            for name in sorted(f for f in os.listdir(MIGRATIONS) if f.endswith(".sql")):
                if name in done:
                    continue
                conn.execute(open(os.path.join(MIGRATIONS, name), encoding="utf-8").read())
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (name,))
                applied.append(name)
    return applied


def reset_pool() -> None:
    while True:
        try:
            _pool.get_nowait().close()
        except queue.Empty:
            return
