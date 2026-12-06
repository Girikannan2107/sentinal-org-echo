"""Who may read or change which knowledge base. Decided in SQL, before any search, graph walk or model call.

Roles (workspace RBAC):
* admin  — every knowledge base; users, settings, audit.
* editor — creates knowledge bases; writes to the ones they own or were given write access to.
* viewer — reads; never writes.
A knowledge base is readable when it is workspace-visible, owned by the user, or shared with them
(kb_members). Every retrieval query takes the list returned here and filters ``kb_id = ANY(...)``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence

from . import db


@dataclass(frozen=True)
class User:
    id: str
    username: str
    display_name: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


READABLE = """
SELECT kb.id::text AS id FROM knowledge_bases kb
WHERE %(admin)s
   OR kb.visibility = 'workspace'
   OR kb.owner_id = %(uid)s::uuid
   OR EXISTS (SELECT 1 FROM kb_members m WHERE m.kb_id = kb.id AND m.user_id = %(uid)s::uuid)
"""

WRITABLE = """
SELECT kb.id::text AS id FROM knowledge_bases kb
WHERE %(admin)s
   OR (%(editor)s AND (kb.owner_id = %(uid)s::uuid OR EXISTS (
         SELECT 1 FROM kb_members m WHERE m.kb_id = kb.id AND m.user_id = %(uid)s::uuid AND m.permission = 'write')))
"""


def _params(user: User) -> dict:
    return {"admin": user.is_admin, "editor": user.role in ("admin", "editor"), "uid": user.id}


def readable_kbs(user: User, requested: Optional[Sequence[str]] = None) -> List[str]:
    """The knowledge bases this user may read, narrowed to ``requested`` when given (unknown ids drop out)."""
    sql = READABLE
    params = _params(user)
    if requested is not None:
        sql = f"SELECT id FROM ({READABLE}) r WHERE r.id = ANY(%(req)s::text[])"
        params["req"] = [str(x) for x in requested]
    return [r["id"] for r in db.rows(sql, params)]


def can_read(user: User, kb_id: str) -> bool:
    return bool(readable_kbs(user, [kb_id]))


def can_write(user: User, kb_id: str) -> bool:
    if user.role == "viewer":
        return False
    sql = f"SELECT id FROM ({WRITABLE}) w WHERE w.id = %(kb)s"
    return bool(db.rows(sql, {**_params(user), "kb": str(kb_id)}))
