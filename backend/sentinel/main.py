"""Sentinel Echo API (FastAPI). Served by one Vercel Python function (api/index.py) or uvicorn locally."""
from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import access, audit, db, ingest, kbs, llm, netguard, parsing, pipeline, retrieval, security, seed
from .access import User
from .config import get_settings
from .embeddings import Embedder
from .retrieval import graph as rgraph

log = logging.getLogger("sentinel")
app = FastAPI(title="Sentinel Echo API", version="1.0.0", docs_url="/api/docs", openapi_url="/api/openapi.json")

_ready = False
_ready_lock = threading.Lock()


def ensure_ready() -> None:
    global _ready
    if _ready:
        return
    with _ready_lock:
        if _ready:
            return
        db.migrate()
        if get_settings().auto_seed and not seed.seeded():
            seed.seed()
        _ready = True


@app.exception_handler(db.DatabaseUnavailable)
def _db_down(_: Request, exc: db.DatabaseUnavailable) -> JSONResponse:
    return JSONResponse({"detail": f"Database unavailable: {exc}."}, status_code=503)


@app.middleware("http")
async def _headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    return response


# ---- auth -------------------------------------------------------------------------------------

def _user_from_id(uid: str) -> Optional[User]:
    r = db.one("SELECT id::text, username, display_name, role, disabled FROM users WHERE id = %s", (uid,))
    if not r or r["disabled"]:
        return None
    return User(r["id"], r["username"], r["display_name"], r["role"])


def current_user(request: Request) -> User:
    ensure_ready()
    key = request.headers.get("x-api-key")
    if key:
        r = db.one("UPDATE api_keys SET last_used = now() WHERE key_hash = %s RETURNING user_id::text, scope",
                   (security.hash_api_key(key),))
        u = _user_from_id(r["user_id"]) if r else None
        if not u:
            raise HTTPException(401, "invalid API key")
        if r["scope"] == "read" and request.method not in ("GET", "HEAD") and not request.url.path.startswith(
                ("/api/v1/search", "/api/search")):
            raise HTTPException(403, "this API key is read-only")
        return u
    token = request.cookies.get(security.COOKIE) or ""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:]
    data = security.read_token(token) if token else None
    u = _user_from_id(data["u"]) if data else None
    if not u:
        raise HTTPException(401, "sign in first")
    return u


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "administrators only")
    return user


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


@app.get("/api/health")
def health() -> Dict[str, Any]:
    s = get_settings()
    out: Dict[str, Any] = {"ok": True, "env": s.app_env, "models": models_status()}
    try:
        ensure_ready()
        out["database"] = "ok"
        out["pending_documents"] = int(db.scalar("SELECT count(*) FROM documents WHERE status IN ('pending','processing')"))
    except db.DatabaseUnavailable as exc:
        out.update(ok=False, database=str(exc))
    return out


@app.get("/api/auth/demo")
def demo() -> Dict[str, Any]:
    ensure_ready()
    return {"accounts": seed.demo_logins()}


@app.post("/api/auth/login")
def login(body: Login, response: Response) -> Dict[str, Any]:
    ensure_ready()
    r = db.one("SELECT id::text, username, display_name, role, password_hash, disabled, "
               "locked_until > now() AS locked FROM users WHERE username = %s", (body.username.strip().lower(),))
    if r and r["locked"]:
        raise HTTPException(429, "too many failed attempts; try again in a few minutes")
    if not r or r["disabled"] or not security.verify_password(body.password, r["password_hash"]):
        if r:
            db.execute("UPDATE users SET failed_logins = failed_logins + 1, locked_until = CASE WHEN failed_logins + 1 >= %s "
                       "THEN now() + make_interval(mins => %s) END WHERE id = %s",
                       (security.LOCK_AFTER, security.LOCK_MINUTES, r["id"]))
        audit.log(body.username[:80], "auth.failed")
        raise HTTPException(401, "wrong username or password")
    db.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = %s", (r["id"],))
    token = security.make_token(r["id"], r["role"])
    response.set_cookie(security.COOKIE, token, httponly=True, secure=get_settings().cookie_secure, samesite="lax",
                        max_age=security.SESSION_TTL_S, path="/")
    audit.log(r["username"], "auth.login")
    return {"user": {k: r[k] for k in ("id", "username", "display_name", "role")}}


@app.post("/api/auth/logout")
def logout(response: Response) -> Dict[str, bool]:
    response.delete_cookie(security.COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: User = Depends(current_user)) -> Dict[str, Any]:
    return {"user": user.__dict__}


# ---- knowledge bases ---------------------------------------------------------------------------------

class KBIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=600)
    kind: str = Field(default="document", pattern="^(document|faq)$")
    visibility: str = Field(default="restricted", pattern="^(workspace|restricted)$")
    settings: Dict[str, Any] = Field(default_factory=dict)


class KBPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    description: Optional[str] = Field(default=None, max_length=600)
    visibility: Optional[str] = Field(default=None, pattern="^(workspace|restricted)$")
    settings: Optional[Dict[str, Any]] = None


KB_LIST = """
SELECT kb.id::text, kb.name, kb.description, kb.kind, kb.visibility, kb.sample, kb.settings, kb.updated_at,
       u.display_name AS owner,
       (SELECT count(*) FROM documents d WHERE d.kb_id = kb.id) AS documents,
       (SELECT count(*) FROM documents d WHERE d.kb_id = kb.id AND d.status IN ('pending','processing')) AS processing,
       (SELECT count(*) FROM documents d WHERE d.kb_id = kb.id AND d.status = 'failed') AS failed,
       (SELECT count(*) FROM chunks c WHERE c.kb_id = kb.id AND c.chunk_type IN ('text','faq')) AS chunks,
       (SELECT count(*) FROM entities e WHERE e.kb_id = kb.id) AS entities,
       (SELECT count(*) FROM facts f WHERE f.kb_id = kb.id) AS facts
FROM knowledge_bases kb LEFT JOIN users u ON u.id = kb.owner_id
WHERE kb.id = ANY(%s::uuid[]) ORDER BY kb.kind, kb.visibility DESC, kb.name
"""


def _kb_or_404(user: User, kb_id: str, write: bool = False) -> Dict[str, Any]:
    if not access.can_read(user, kb_id):
        raise HTTPException(404, "knowledge base not found")
    if write and not access.can_write(user, kb_id):
        raise HTTPException(403, "you can read this knowledge base but not change it")
    kb = db.one("SELECT id::text, name, kind, settings, visibility FROM knowledge_bases WHERE id = %s", (kb_id,))
    if not kb:
        raise HTTPException(404, "knowledge base not found")
    return kb


@app.get("/api/kbs")
def list_kbs(user: User = Depends(current_user)) -> Dict[str, Any]:
    ids = access.readable_kbs(user)
    out = db.rows(KB_LIST, (ids,))
    for kb in out:
        kb["writable"] = access.can_write(user, kb["id"])
        kb["settings"] = kbs.merged(kb["settings"])
    return {"knowledge_bases": out}


@app.post("/api/kbs")
def create_kb(body: KBIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    if user.role == "viewer":
        raise HTTPException(403, "viewers cannot create knowledge bases")
    try:
        settings = kbs.validate(body.settings)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    kid = db.scalar("INSERT INTO knowledge_bases (name, description, kind, visibility, owner_id, settings) "
                    "VALUES (%s, %s, %s, %s, %s, %s::jsonb) RETURNING id::text",
                    (body.name.strip(), body.description.strip(), body.kind, body.visibility, user.id, json.dumps(settings)))
    audit.log(user.username, "kb.create", kid, {"name": body.name, "kind": body.kind, "visibility": body.visibility})
    return {"id": kid}


@app.get("/api/kbs/{kb_id}")
def get_kb(kb_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    _kb_or_404(user, kb_id)
    kb = db.rows(KB_LIST, ([kb_id],))[0]
    kb["settings"] = kbs.merged(kb["settings"])
    kb["writable"] = access.can_write(user, kb_id)
    kb["members"] = db.rows("SELECT u.id::text, u.username, u.display_name, m.permission FROM kb_members m "
                            "JOIN users u ON u.id = m.user_id WHERE m.kb_id = %s ORDER BY u.username", (kb_id,))
    return kb


@app.patch("/api/kbs/{kb_id}")
def patch_kb(kb_id: str, body: KBPatch, user: User = Depends(current_user)) -> Dict[str, Any]:
    _kb_or_404(user, kb_id, write=True)
    fields: Dict[str, Any] = {}
    if body.name is not None:
        fields["name"] = body.name.strip()
    if body.description is not None:
        fields["description"] = body.description.strip()
    if body.visibility is not None:
        fields["visibility"] = body.visibility
    if body.settings is not None:
        try:
            clean = kbs.validate(body.settings)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        current = db.scalar("SELECT settings FROM knowledge_bases WHERE id = %s", (kb_id,)) or {}
        if "retrieval" in clean:
            clean["retrieval"] = {**current.get("retrieval", {}), **clean["retrieval"]}
        fields["settings"] = json.dumps({**current, **clean})
    if not fields:
        return {"ok": True}
    cols = ", ".join(f"{k} = %({k})s" + ("::jsonb" if k == "settings" else "") for k in fields)
    db.execute(f"UPDATE knowledge_bases SET {cols}, updated_at = now() WHERE id = %(id)s", {**fields, "id": kb_id})
    audit.log(user.username, "kb.update", kb_id, {k: v for k, v in fields.items() if k != "settings"} |
              ({"settings": body.settings} if body.settings is not None else {}))
    return {"ok": True}


@app.delete("/api/kbs/{kb_id}")
def delete_kb(kb_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    kb = _kb_or_404(user, kb_id, write=True)
    db.execute("DELETE FROM knowledge_bases WHERE id = %s", (kb_id,))
    audit.log(user.username, "kb.delete", kb_id, {"name": kb["name"]})
    return {"ok": True}


class Members(BaseModel):
    members: List[Dict[str, str]]


@app.put("/api/kbs/{kb_id}/members")
def set_members(kb_id: str, body: Members, user: User = Depends(current_user)) -> Dict[str, Any]:
    _kb_or_404(user, kb_id, write=True)
    clean = []
    for m in body.members:
        if m.get("permission") not in ("read", "write") or not m.get("user_id"):
            raise HTTPException(422, "each member needs user_id and permission read or write")
        clean.append((kb_id, m["user_id"], m["permission"]))
    with db.tx() as c:
        c.execute("DELETE FROM kb_members WHERE kb_id = %s", (kb_id,))
        db.many("INSERT INTO kb_members (kb_id, user_id, permission) VALUES (%s, %s, %s)", clean, c)
        audit.log(user.username, "kb.members", kb_id, {"members": len(clean)}, conn=c)
    return {"ok": True}


@app.get("/api/users/directory")
def directory(user: User = Depends(current_user)) -> Dict[str, Any]:
    return {"users": db.rows("SELECT id::text, username, display_name, role FROM users WHERE NOT disabled ORDER BY username")}


# ---- documents -------------------------------------------------------------------------------------

DOC_COLS = ("d.id::text, d.kb_id::text, d.title, d.source_type, d.source_url, d.size_bytes, d.pages, d.status, d.stage, "
            "d.error, d.progress, d.tags, d.created_at, d.updated_at, u.display_name AS created_by, "
            "(SELECT count(*) FROM chunks c WHERE c.document_id = d.id AND c.chunk_type = 'text') AS chunks")


def _doc_or_404(user: User, doc_id: str, write: bool = False) -> Dict[str, Any]:
    d = db.one("SELECT id::text, kb_id::text, title FROM documents WHERE id = %s", (doc_id,))
    if not d or not access.can_read(user, d["kb_id"]):
        raise HTTPException(404, "document not found")
    if write and not access.can_write(user, d["kb_id"]):
        raise HTTPException(403, "you can read this document but not change it")
    return d


@app.get("/api/kbs/{kb_id}/documents")
def list_documents(kb_id: str, q: str = "", user: User = Depends(current_user)) -> Dict[str, Any]:
    _kb_or_404(user, kb_id)
    rows = db.rows(f"SELECT {DOC_COLS} FROM documents d LEFT JOIN users u ON u.id = d.created_by WHERE d.kb_id = %s "
                   "AND (%s = '' OR d.title ILIKE '%%' || %s || '%%') ORDER BY d.created_at DESC, d.title", (kb_id, q, q))
    return {"documents": rows}


def _after_create(doc: Dict[str, Any], user: User) -> Dict[str, Any]:
    audit.log(user.username, "document.create", doc["id"], {"title": doc["title"]})
    status = ingest.process(doc["id"])
    return {**doc, **status}


@app.post("/api/kbs/{kb_id}/documents")
async def upload(kb_id: str, file: UploadFile = File(...), user: User = Depends(current_user)) -> Dict[str, Any]:
    kb = _kb_or_404(user, kb_id, write=True)
    if kb["kind"] != "document":
        raise HTTPException(422, "this is an FAQ base: add entries on its FAQ tab")
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"the file is larger than {get_settings().max_upload_mb} MB")
    name = (file.filename or "upload").rsplit("/", 1)[-1][:200]
    try:
        text, pages = parsing.parse(name, data)
        doc = ingest.create_document(kb_id, name, parsing.kind_of(name), text, pages, len(data), user.id)
    except (parsing.ParseError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from None
    return _after_create(doc, user)


class TextIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=20, max_length=500_000)


@app.post("/api/kbs/{kb_id}/documents/text")
def add_text(kb_id: str, body: TextIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    kb = _kb_or_404(user, kb_id, write=True)
    if kb["kind"] != "document":
        raise HTTPException(422, "this is an FAQ base: add entries on its FAQ tab")
    try:
        doc = ingest.create_document(kb_id, body.title.strip(), "text", body.content, 0, len(body.content.encode()), user.id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return _after_create(doc, user)


class URLIn(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


@app.post("/api/kbs/{kb_id}/documents/url")
def add_url(kb_id: str, body: URLIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    _kb_or_404(user, kb_id, write=True)
    try:
        final, data, ctype = netguard.fetch(body.url.strip())
        kind = "pdf" if "pdf" in ctype else "html" if ("html" in ctype or not ctype) else "txt"
        text, pages = parsing.parse(f"page.{kind}", data)
        title = final.split("//", 1)[-1][:200]
        doc = ingest.create_document(kb_id, title, "url", text, pages, len(data), user.id, source_url=final)
    except (netguard.BlockedURL, parsing.ParseError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from None
    return _after_create(doc, user)


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    _doc_or_404(user, doc_id)
    d = db.one(f"SELECT {DOC_COLS}, d.timeline, left(d.content, 20000) AS content FROM documents d "
               "LEFT JOIN users u ON u.id = d.created_by WHERE d.id = %s", (doc_id,))
    d["writable"] = access.can_write(user, d["kb_id"])
    return d


@app.get("/api/documents/{doc_id}/chunks")
def document_chunks(doc_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    _doc_or_404(user, doc_id)
    return {"chunks": db.rows(
        "SELECT c.id::text, c.ord, c.chunk_type, c.parent_id::text, c.title, c.content, c.start_char, c.end_char, "
        "c.revision, c.embed_model, (SELECT count(*) FROM facts f WHERE f.chunk_id = c.id) AS facts "
        "FROM chunks c WHERE c.document_id = %s ORDER BY c.ord", (doc_id,))}


class ChunkEdit(BaseModel):
    content: str = Field(min_length=5, max_length=20000)


@app.patch("/api/chunks/{chunk_id}")
def edit_chunk(chunk_id: str, body: ChunkEdit, user: User = Depends(current_user)) -> Dict[str, Any]:
    c = db.one("SELECT id::text, kb_id::text, document_id::text, content, revision, title FROM chunks WHERE id = %s", (chunk_id,))
    if not c or not access.can_read(user, c["kb_id"]):
        raise HTTPException(404, "chunk not found")
    if not access.can_write(user, c["kb_id"]):
        raise HTTPException(403, "you can read this chunk but not change it")
    emb = Embedder()
    vec = emb.embed_one(f"{c['title']}\n{body.content}")
    with db.tx() as t:
        t.execute("INSERT INTO chunk_revisions (chunk_id, revision, content, edited_by) VALUES (%s, %s, %s, %s)",
                  (chunk_id, c["revision"], c["content"], user.id))
        t.execute("DELETE FROM facts WHERE chunk_id = %s", (chunk_id,))
        t.execute("DELETE FROM entity_mentions WHERE chunk_id = %s", (chunk_id,))
        t.execute("UPDATE chunks SET content = %s, revision = revision + 1, embedding = %s::vector, embed_model = %s, "
                  "graph_done = false WHERE id = %s", (body.content, db.vec(vec), emb.signature, chunk_id))
        if c["document_id"]:
            t.execute("UPDATE documents SET status = 'processing', stage = 'graph', updated_at = now() WHERE id = %s "
                      "AND status = 'ready'", (c["document_id"],))
        audit.log(user.username, "chunk.edit", chunk_id, {"revision": c["revision"] + 1}, conn=t)
    ingest.prune_graph()
    if c["document_id"]:
        ingest.process(c["document_id"])
    return {"ok": True, "revision": c["revision"] + 1}


@app.get("/api/chunks/{chunk_id}/revisions")
def chunk_revisions(chunk_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    c = db.one("SELECT kb_id::text FROM chunks WHERE id = %s", (chunk_id,))
    if not c or not access.can_read(user, c["kb_id"]):
        raise HTTPException(404, "chunk not found")
    return {"revisions": db.rows("SELECT r.revision, r.content, r.edited_at, u.display_name AS edited_by FROM chunk_revisions r "
                                 "LEFT JOIN users u ON u.id = r.edited_by WHERE r.chunk_id = %s ORDER BY r.revision DESC",
                                 (chunk_id,))}


@app.post("/api/documents/{doc_id}/reprocess")
def reprocess(doc_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    _doc_or_404(user, doc_id, write=True)
    ingest.reprocess(doc_id, user.username)
    return ingest.process(doc_id)


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    d = _doc_or_404(user, doc_id, write=True)
    with db.tx() as c:
        c.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
        c.execute("UPDATE knowledge_bases SET updated_at = now() WHERE id = %s", (d["kb_id"],))
        audit.log(user.username, "document.delete", doc_id, {"title": d["title"]}, conn=c)
    ingest.prune_graph()
    return {"ok": True}


@app.post("/api/jobs/tick")
def tick(user: User = Depends(current_user)) -> Dict[str, Any]:
    """Advance documents still processing in the knowledge bases this user can read (the web app calls this)."""
    return ingest.tick(kb_ids=access.readable_kbs(user))


@app.get("/api/jobs")
def jobs(user: User = Depends(current_user)) -> Dict[str, Any]:
    ids = access.readable_kbs(user)
    rows = db.rows(f"SELECT {DOC_COLS}, kb.name AS kb_name, d.timeline FROM documents d JOIN knowledge_bases kb ON kb.id = d.kb_id "
                   "LEFT JOIN users u ON u.id = d.created_by WHERE d.kb_id = ANY(%s::uuid[]) "
                   "ORDER BY (d.status = 'ready'), d.updated_at DESC LIMIT 200", (ids,))
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("pending", "processing", "ready", "failed")}
    return {"documents": rows, "counts": counts}


# ---- FAQ ------------------------------------------------------------------------------------------

class FAQIn(BaseModel):
    question: str = Field(min_length=5, max_length=500)
    answer: str = Field(min_length=2, max_length=5000)
    source: str = Field(default="", max_length=300)


@app.get("/api/kbs/{kb_id}/faq")
def list_faq(kb_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    _kb_or_404(user, kb_id)
    return {"entries": db.rows("SELECT id::text, content AS question, metadata->>'answer' AS answer, "
                               "metadata->>'source' AS source, revision, created_at FROM chunks "
                               "WHERE kb_id = %s AND chunk_type = 'faq' ORDER BY created_at", (kb_id,))}


@app.post("/api/kbs/{kb_id}/faq")
def add_faq(kb_id: str, body: FAQIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    kb = _kb_or_404(user, kb_id, write=True)
    if kb["kind"] != "faq":
        raise HTTPException(422, "FAQ entries belong in an FAQ base")
    emb = Embedder()
    cid = db.scalar("INSERT INTO chunks (kb_id, chunk_type, title, content, metadata, embedding, embed_model) "
                    "VALUES (%s, 'faq', 'FAQ', %s, %s::jsonb, %s::vector, %s) RETURNING id::text",
                    (kb_id, body.question.strip(), json.dumps({"answer": body.answer.strip(), "source": body.source.strip()}),
                     db.vec(emb.embed_one(body.question)), emb.signature))
    db.execute("UPDATE knowledge_bases SET updated_at = now() WHERE id = %s", (kb_id,))
    audit.log(user.username, "faq.create", cid, {"question": body.question[:120]})
    return {"id": cid}


@app.patch("/api/faq/{entry_id}")
def edit_faq(entry_id: str, body: FAQIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    c = db.one("SELECT kb_id::text, content FROM chunks WHERE id = %s AND chunk_type = 'faq'", (entry_id,))
    if not c or not access.can_read(user, c["kb_id"]):
        raise HTTPException(404, "entry not found")
    if not access.can_write(user, c["kb_id"]):
        raise HTTPException(403, "read only")
    emb = Embedder()
    with db.tx() as t:
        t.execute("INSERT INTO chunk_revisions (chunk_id, revision, content, edited_by) "
                  "SELECT id, revision, content || E'\\n→ ' || coalesce(metadata->>'answer', ''), %s FROM chunks WHERE id = %s",
                  (user.id, entry_id))
        t.execute("UPDATE chunks SET content = %s, metadata = %s::jsonb, embedding = %s::vector, embed_model = %s, "
                  "revision = revision + 1 WHERE id = %s",
                  (body.question.strip(), json.dumps({"answer": body.answer.strip(), "source": body.source.strip()}),
                   db.vec(emb.embed_one(body.question)), emb.signature, entry_id))
        audit.log(user.username, "faq.update", entry_id, conn=t)
    return {"ok": True}


@app.delete("/api/faq/{entry_id}")
def delete_faq(entry_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    c = db.one("SELECT kb_id::text FROM chunks WHERE id = %s AND chunk_type = 'faq'", (entry_id,))
    if not c or not access.can_read(user, c["kb_id"]):
        raise HTTPException(404, "entry not found")
    if not access.can_write(user, c["kb_id"]):
        raise HTTPException(403, "read only")
    db.execute("DELETE FROM chunks WHERE id = %s", (entry_id,))
    audit.log(user.username, "faq.delete", entry_id)
    return {"ok": True}


# ---- search (Retrieval Lab and API) ----------------------------------------------------------------

class SearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    kb_ids: Optional[List[str]] = None
    mode: str = "hybrid_graph"
    top_k: int = Field(default=8, ge=1, le=50)


def _search(user: User, body: SearchIn) -> Dict[str, Any]:
    ids = access.readable_kbs(user, body.kb_ids)
    try:
        res = retrieval.search(ids, body.query, body.mode, body.top_k)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    titles = pipeline._doc_titles(res["hits"])
    for h in res["hits"]:
        h["document"] = titles.get(h.get("document_id"), "FAQ" if h["chunk_type"] == "faq" else "")
        h.pop("metadata", None) if h["chunk_type"] != "faq" else None
    res["kb_ids"] = ids
    return res


@app.post("/api/search")
def search(body: SearchIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    return _search(user, body)


@app.post("/api/v1/search")
def api_search(body: SearchIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    """Programmatic search with an API key (X-API-Key): same scope as the key's owner."""
    res = _search(user, body)
    return {"mode": res["mode"], "results": [{k: h.get(k) for k in ("rank", "document", "title", "content", "score",
                                                                       "scores", "chunk_type", "kb_id", "document_id")}
                                             for h in res["hits"]]}


@app.post("/api/search/compare")
def compare(body: SearchIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    out = {}
    for mode in retrieval.MODES:
        out[mode] = _search(user, SearchIn(query=body.query, kb_ids=body.kb_ids, mode=mode, top_k=body.top_k))
    return {"query": body.query, "results": out}


# ---- chat -----------------------------------------------------------------------------------------

class SessionIn(BaseModel):
    kb_ids: List[str] = Field(default_factory=list)
    mode: str = "hybrid_graph"
    title: Optional[str] = Field(default=None, max_length=120)


def _session_or_404(user: User, sid: str) -> Dict[str, Any]:
    s = db.one("SELECT id::text, title, kb_ids::text[] AS kb_ids, mode, forked_from::text, created_at, updated_at "
               "FROM sessions WHERE id = %s AND user_id = %s", (sid, user.id))
    if not s:
        raise HTTPException(404, "conversation not found")
    return s


@app.get("/api/sessions")
def list_sessions(user: User = Depends(current_user)) -> Dict[str, Any]:
    return {"sessions": db.rows("SELECT id::text, title, mode, kb_ids::text[] AS kb_ids, forked_from::text, updated_at "
                                "FROM sessions WHERE user_id = %s ORDER BY updated_at DESC LIMIT 100", (user.id,))}


@app.post("/api/sessions")
def create_session(body: SessionIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    if body.mode not in retrieval.MODES:
        raise HTTPException(422, "unknown retrieval mode")
    ids = access.readable_kbs(user, body.kb_ids or None)
    sid = db.scalar("INSERT INTO sessions (user_id, title, kb_ids, mode) VALUES (%s, %s, %s::uuid[], %s) RETURNING id::text",
                    (user.id, body.title or "New chat", ids if body.kb_ids else [], body.mode))
    return {"id": sid}


@app.get("/api/sessions/{sid}")
def get_session(sid: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    s = _session_or_404(user, sid)
    s["messages"] = db.rows("SELECT id::text, role, content, refs, trace, feedback, created_at FROM messages "
                            "WHERE session_id = %s ORDER BY created_at", (sid,))
    return s


@app.patch("/api/sessions/{sid}")
def patch_session(sid: str, body: SessionIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    _session_or_404(user, sid)
    if body.mode not in retrieval.MODES:
        raise HTTPException(422, "unknown retrieval mode")
    ids = access.readable_kbs(user, body.kb_ids) if body.kb_ids else []
    db.execute("UPDATE sessions SET kb_ids = %s::uuid[], mode = %s, title = coalesce(%s, title), updated_at = now() "
               "WHERE id = %s", (ids, body.mode, body.title, sid))
    return {"ok": True}


@app.delete("/api/sessions/{sid}")
def delete_session(sid: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    _session_or_404(user, sid)
    db.execute("DELETE FROM sessions WHERE id = %s", (sid,))
    return {"ok": True}


class Ask(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


@app.post("/api/sessions/{sid}/chat")
def chat(sid: str, body: Ask, user: User = Depends(current_user)) -> StreamingResponse:
    s = _session_or_404(user, sid)
    ids = access.readable_kbs(user, s["kb_ids"] or None)  # re-checked on every question
    db.execute("INSERT INTO messages (session_id, role, content) VALUES (%s, 'user', %s)", (sid, body.query))
    if s["title"] == "New chat":
        db.execute("UPDATE sessions SET title = %s WHERE id = %s", (body.query[:80], sid))

    def events():
        try:
            for ev in pipeline.run(user.id, sid, body.query, ids, s["mode"]):
                yield f"data: {json.dumps(ev, default=str)}\n\n"
        except Exception as exc:  # noqa: BLE001 — tell the browser, never leave it hanging
            log.exception("chat failed")
            msg = str(exc) if isinstance(exc, db.DatabaseUnavailable) else type(exc).__name__
            yield f"data: {json.dumps({'type': 'error', 'detail': f'The answer failed ({msg}).'})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class ForkIn(BaseModel):
    message_id: str


@app.post("/api/sessions/{sid}/fork")
def fork(sid: str, body: ForkIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    """A new conversation with the messages up to and including ``message_id`` (WeKnora fork/rewind)."""
    s = _session_or_404(user, sid)
    cut = db.one("SELECT created_at FROM messages WHERE id = %s AND session_id = %s", (body.message_id, sid))
    if not cut:
        raise HTTPException(404, "message not found")
    with db.tx() as c:
        new = db.scalar("INSERT INTO sessions (user_id, title, kb_ids, mode, forked_from) "
                        "SELECT user_id, 'Fork · ' || left(title, 70), kb_ids, mode, id FROM sessions WHERE id = %s RETURNING id::text",
                        (sid,), c)
        c.execute("INSERT INTO messages (session_id, role, content, refs, trace, created_at) SELECT %s, role, content, refs, "
                  "trace, created_at FROM messages WHERE session_id = %s AND created_at <= %s ORDER BY created_at",
                  (new, sid, cut["created_at"]))
    return {"id": new, "forked_from": s["id"]}


class Feedback(BaseModel):
    value: int = Field(ge=-1, le=1)


@app.post("/api/messages/{mid}/feedback")
def feedback(mid: str, body: Feedback, user: User = Depends(current_user)) -> Dict[str, Any]:
    n = db.execute("UPDATE messages m SET feedback = %s FROM sessions s WHERE m.id = %s AND s.id = m.session_id "
                   "AND s.user_id = %s AND m.role = 'assistant'", (body.value or None, mid, user.id))
    if not n:
        raise HTTPException(404, "message not found")
    return {"ok": True}


# ---- knowledge graph (HippoRAG) -------------------------------------------------------------------

@app.get("/api/graph/overview")
def graph_overview(kb_id: Optional[str] = None, user: User = Depends(current_user)) -> Dict[str, Any]:
    ids = access.readable_kbs(user, [kb_id] if kb_id else None)
    stats = db.one("SELECT (SELECT count(*) FROM entities WHERE kb_id = ANY(%(k)s::uuid[])) AS entities, "
                   "(SELECT count(*) FROM facts WHERE kb_id = ANY(%(k)s::uuid[])) AS facts, "
                   "(SELECT count(*) FROM synonym_edges WHERE kb_id = ANY(%(k)s::uuid[])) AS synonym_edges, "
                   "(SELECT count(*) FROM entity_mentions WHERE kb_id = ANY(%(k)s::uuid[])) AS mentions, "
                   "(SELECT count(*) FILTER (WHERE source = 'llm') FROM facts WHERE kb_id = ANY(%(k)s::uuid[])) AS llm_facts",
                   {"k": ids})
    top = db.rows("SELECT e.id::text, e.name, e.kb_id::text, count(DISTINCT m.chunk_id) AS passages, "
                  "(SELECT count(*) FROM facts f WHERE f.subject_id = e.id OR f.object_id = e.id) AS facts "
                  "FROM entities e JOIN entity_mentions m ON m.entity_id = e.id WHERE e.kb_id = ANY(%s::uuid[]) "
                  "GROUP BY e.id ORDER BY count(DISTINCT m.chunk_id) DESC, e.name LIMIT 40", (ids,))
    return {"stats": stats, "top_entities": top}


@app.get("/api/graph/entities")
def graph_entities(q: str = "", kb_id: Optional[str] = None, user: User = Depends(current_user)) -> Dict[str, Any]:
    ids = access.readable_kbs(user, [kb_id] if kb_id else None)
    return {"entities": db.rows("SELECT id::text, name, kb_id::text FROM entities WHERE kb_id = ANY(%s::uuid[]) "
                                "AND name ILIKE '%%' || %s || '%%' ORDER BY length(name), name LIMIT 30", (ids, q.strip()))}


@app.get("/api/graph/entities/{entity_id}")
def graph_entity(entity_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    e = rgraph.entity_page(access.readable_kbs(user), entity_id)
    if not e:
        raise HTTPException(404, "entity not found")
    return e


@app.get("/api/graph/subgraph")
def subgraph(entity_id: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    """The entity, its neighbours through facts and synonyms (one hop), for the graph view."""
    ids = access.readable_kbs(user)
    centre = db.one("SELECT id::text, name FROM entities WHERE id = %s AND kb_id = ANY(%s::uuid[])", (entity_id, ids))
    if not centre:
        raise HTTPException(404, "entity not found")
    edges = db.rows("SELECT subject_id::text AS source, object_id::text AS target, predicate AS label, 'fact' AS kind "
                    "FROM facts WHERE (subject_id = %(e)s OR object_id = %(e)s) AND kb_id = ANY(%(k)s::uuid[]) "
                    "UNION ALL SELECT a_id::text, b_id::text, round(score::numeric, 2)::text, 'synonym' FROM synonym_edges "
                    "WHERE a_id = %(e)s AND kb_id = ANY(%(k)s::uuid[]) LIMIT 40", {"e": entity_id, "k": ids})
    node_ids = list({centre["id"], *[e["source"] for e in edges], *[e["target"] for e in edges]})
    nodes = db.rows("SELECT id::text, name FROM entities WHERE id = ANY(%s::uuid[]) AND kb_id = ANY(%s::uuid[])", (node_ids, ids))
    keep = {n["id"] for n in nodes}
    return {"centre": centre["id"], "nodes": nodes, "edges": [e for e in edges if e["source"] in keep and e["target"] in keep]}


# ---- evaluation -----------------------------------------------------------------------------------

@app.get("/api/eval/runs")
def eval_runs(user: User = Depends(current_user)) -> Dict[str, Any]:
    return {"runs": db.rows("SELECT id::text, created_at, actor, dataset, results FROM eval_runs ORDER BY created_at DESC LIMIT 20")}


@app.post("/api/eval/run")
def eval_run(user: User = Depends(admin_user)) -> Dict[str, Any]:
    from . import evaluate

    results = evaluate.run_all()
    rid = db.scalar("INSERT INTO eval_runs (actor, dataset, results) VALUES (%s, %s, %s::jsonb) RETURNING id::text",
                    (user.username, "SAMPLE hub questions", json.dumps(results, default=str)))
    audit.log(user.username, "eval.run", rid, {"leaks": results["leaks"]["leaks"]})
    return {"id": rid, "results": results}


# ---- admin ----------------------------------------------------------------------------------------

def models_status() -> Dict[str, Any]:
    s = get_settings()
    emb = Embedder()
    return {
        "chat": {"configured": s.llm_configured, "model": s.llm_model if s.llm_configured else None,
                 "fallback": "extractive answers, rule-based OpenIE"},
        "embedding": {"configured": s.embeddings_configured, "signature": emb.signature, "semantic": emb.semantic},
        "rerank": {"configured": s.rerank_configured, "model": s.rerank_model if s.rerank_configured else None},
    }


@app.get("/api/admin/models")
def admin_models(user: User = Depends(current_user)) -> Dict[str, Any]:
    return models_status()


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9._-]+$")
    display_name: str = Field(min_length=2, max_length=120)
    role: str = Field(pattern="^(admin|editor|viewer)$")
    password: str = Field(min_length=10, max_length=200)


class UserPatch(BaseModel):
    role: Optional[str] = Field(default=None, pattern="^(admin|editor|viewer)$")
    disabled: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=10, max_length=200)


@app.get("/api/admin/users")
def admin_users(user: User = Depends(admin_user)) -> Dict[str, Any]:
    return {"users": db.rows(
        "SELECT u.id::text, u.username, u.display_name, u.role, u.disabled, u.demo, u.created_at, "
        "(SELECT count(*) FROM kb_members m WHERE m.user_id = u.id) AS memberships FROM users u ORDER BY u.created_at")}


@app.post("/api/admin/users")
def admin_create_user(body: UserIn, user: User = Depends(admin_user)) -> Dict[str, Any]:
    if db.one("SELECT 1 FROM users WHERE username = %s", (body.username,)):
        raise HTTPException(409, "that username is taken")
    uid = db.scalar("INSERT INTO users (username, display_name, password_hash, role) VALUES (%s, %s, %s, %s) RETURNING id::text",
                    (body.username, body.display_name, security.hash_password(body.password), body.role))
    audit.log(user.username, "user.create", uid, {"username": body.username, "role": body.role})
    return {"id": uid}


@app.patch("/api/admin/users/{uid}")
def admin_patch_user(uid: str, body: UserPatch, user: User = Depends(admin_user)) -> Dict[str, Any]:
    target = db.one("SELECT id::text, username, demo FROM users WHERE id = %s", (uid,))
    if not target:
        raise HTTPException(404, "user not found")
    if target["demo"]:
        raise HTTPException(409, "demo accounts listed on the sign-in page are protected")
    if uid == user.id and (body.disabled or (body.role and body.role != "admin")):
        raise HTTPException(409, "you cannot disable yourself or remove your own admin role")
    if body.role:
        db.execute("UPDATE users SET role = %s WHERE id = %s", (body.role, uid))
    if body.disabled is not None:
        db.execute("UPDATE users SET disabled = %s WHERE id = %s", (body.disabled, uid))
    if body.password:
        db.execute("UPDATE users SET password_hash = %s WHERE id = %s", (security.hash_password(body.password), uid))
    audit.log(user.username, "user.update", uid, {"role": body.role, "disabled": body.disabled,
                                                  "password_reset": bool(body.password)})
    return {"ok": True}


@app.get("/api/admin/audit")
def admin_audit(offset: int = 0, user: User = Depends(admin_user)) -> Dict[str, Any]:
    return {"entries": audit.recent(200, max(0, offset)), "chain": audit.verify()}


@app.get("/api/admin/settings")
def get_admin_settings(user: User = Depends(current_user)) -> Dict[str, Any]:
    return {"retrieval": retrieval.retrieval_config(), "defaults": kbs.DEFAULTS["retrieval"]}


@app.put("/api/admin/settings")
def put_admin_settings(body: Dict[str, Any], user: User = Depends(admin_user)) -> Dict[str, Any]:
    try:
        clean = kbs.validate({"retrieval": body.get("retrieval", {})})["retrieval"]
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    merged = {**retrieval.retrieval_config(), **clean}
    db.execute("INSERT INTO app_settings (key, value) VALUES ('retrieval', %s::jsonb) "
               "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (json.dumps(merged),))
    audit.log(user.username, "settings.update", "retrieval", clean)
    return {"retrieval": merged}


# ---- API keys ---------------------------------------------------------------------------------------

class KeyIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    scope: str = Field(default="read", pattern="^(read|write)$")


@app.get("/api/keys")
def list_keys(user: User = Depends(current_user)) -> Dict[str, Any]:
    return {"keys": db.rows("SELECT id::text, name, prefix, scope, last_used, created_at FROM api_keys WHERE user_id = %s "
                            "ORDER BY created_at DESC", (user.id,))}


@app.post("/api/keys")
def create_key(body: KeyIn, user: User = Depends(current_user)) -> Dict[str, Any]:
    if body.scope == "write" and user.role == "viewer":
        raise HTTPException(403, "viewers can only create read keys")
    key, prefix, h = security.new_api_key()
    kid = db.scalar("INSERT INTO api_keys (user_id, name, prefix, key_hash, scope) VALUES (%s, %s, %s, %s, %s) RETURNING id::text",
                    (user.id, body.name, prefix, h, body.scope))
    audit.log(user.username, "apikey.create", kid, {"name": body.name, "scope": body.scope})
    return {"id": kid, "key": key, "note": "Shown once. Only a hash is stored."}


@app.delete("/api/keys/{kid}")
def delete_key(kid: str, user: User = Depends(current_user)) -> Dict[str, Any]:
    if not db.execute("DELETE FROM api_keys WHERE id = %s AND user_id = %s", (kid, user.id)):
        raise HTTPException(404, "key not found")
    audit.log(user.username, "apikey.delete", kid)
    return {"ok": True}
