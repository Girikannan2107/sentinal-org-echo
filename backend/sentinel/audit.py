"""Append-only, hash-chained audit log. Each entry's hash covers the previous hash, so an edit breaks the chain."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

from . import db

GENESIS = "0" * 64


def _digest(prev: str, actor: str, action: str, target: str, detail: Dict[str, Any], at: str) -> str:
    payload = json.dumps([prev, actor, action, target, detail, at], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def log(actor: str, action: str, target: str = "", detail: Optional[Dict[str, Any]] = None, conn=None) -> None:
    detail = detail or {}

    def write(c) -> None:
        c.execute("SELECT pg_advisory_xact_lock(727212)")
        last = db.one("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1", conn=c)
        prev = last["hash"] if last else GENESIS
        at = db.scalar("SELECT now()::text", conn=c)
        h = _digest(prev, actor, action, target, detail, at)
        c.execute("INSERT INTO audit_log (at, actor, action, target, detail, prev_hash, hash) "
                  "VALUES (%s::timestamptz, %s, %s, %s, %s::jsonb, %s, %s)",
                  (at, actor, action, target, json.dumps(detail, default=str), prev, h))

    if conn is not None:
        write(conn)
    else:
        with db.tx() as c:
            write(c)


def verify() -> Dict[str, Any]:
    prev = GENESIS
    n = 0
    for r in db.rows("SELECT id, at::text AS at, actor, action, target, detail, prev_hash, hash FROM audit_log ORDER BY id"):
        if r["prev_hash"] != prev or _digest(prev, r["actor"], r["action"], r["target"], r["detail"], r["at"]) != r["hash"]:
            return {"ok": False, "entries": n, "broken_at": r["id"]}
        prev = r["hash"]
        n += 1
    return {"ok": True, "entries": n}


def recent(limit: int = 200, offset: int = 0) -> List[Dict[str, Any]]:
    return db.rows("SELECT id, at, actor, action, target, detail FROM audit_log ORDER BY id DESC LIMIT %s OFFSET %s",
                   (limit, offset))
