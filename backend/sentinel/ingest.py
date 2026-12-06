"""Document ingestion: parse → chunk → embed → graph (HippoRAG OpenIE) → synonyms → ready.

Each stage is resumable and recorded in the document's timeline (WeKnora's parsing timeline). Work runs
inside a time budget, so a Vercel function never hits its limit: a document left half-way is picked up by
the next ``tick`` (the web app calls it while anything is processing). A row lease stops two requests
from working on one document at once; it works through the Supabase transaction pooler, which session
advisory locks do not.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Dict, List, Optional

from . import audit, chunker, db, kbs, openie
from .config import get_settings
from .embeddings import Embedder, EmbeddingUnavailable

log = logging.getLogger("sentinel.ingest")
LEASE_S = 75
EMBED_BATCH = 64
GRAPH_BATCH = 16
STAGES = ["queued", "chunk", "embed", "graph", "synonyms", "ready"]


class Budget:
    def __init__(self, seconds: Optional[float]) -> None:
        self.t0 = time.time()
        self.limit = seconds if seconds and seconds > 0 else None

    def left(self) -> bool:
        return self.limit is None or time.time() - self.t0 < self.limit

    def used(self) -> float:
        return time.time() - self.t0


def create_document(kb_id: str, title: str, source_type: str, content: str, pages: int, size: int,
                    user_id: Optional[str], source_url: Optional[str] = None, tags: Optional[List[str]] = None,
                    conn=None) -> Dict[str, Any]:
    h = hashlib.sha256(content.encode()).hexdigest()
    dup = db.one("SELECT id, title FROM documents WHERE kb_id = %s AND content_hash = %s", (kb_id, h), conn)
    if dup:
        raise ValueError(f"this knowledge base already has the same content as '{dup['title']}'")
    return db.one(
        "INSERT INTO documents (kb_id, title, source_type, source_url, size_bytes, content_hash, content, pages, "
        "created_by, tags, timeline) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb) "
        "RETURNING id::text, title, status, stage",
        (kb_id, title[:300], source_type, source_url, size, h, content, pages, user_id, tags or [],
         json.dumps([{"stage": "parse", "ms": 0, "detail": f"{len(content):,} characters"
                                                                + (f", {pages} pages" if pages else "")}])), conn)


def _timeline(doc_id: str, stage: str, ms: int, detail: str) -> None:
    db.execute("UPDATE documents SET timeline = timeline || %s::jsonb, updated_at = now() WHERE id = %s",
               (json.dumps([{"stage": stage, "ms": ms, "detail": detail}]), doc_id))


def _set(doc_id: str, **fields: Any) -> None:
    cols = ", ".join(f"{k} = %({k})s" for k in fields)
    db.execute(f"UPDATE documents SET {cols}, updated_at = now() WHERE id = %(id)s", {**fields, "id": doc_id})


def _claim(doc_id: str) -> bool:
    return db.execute(
        "UPDATE documents SET lease_until = now() + make_interval(secs => %s) "
        "WHERE id = %s AND status IN ('pending', 'processing') AND (lease_until IS NULL OR lease_until < now())",
        (LEASE_S, doc_id)) == 1


def _release(doc_id: str) -> None:
    db.execute("UPDATE documents SET lease_until = NULL WHERE id = %s", (doc_id,))


def process(doc_id: str, budget: Optional[Budget] = None) -> Dict[str, Any]:
    """Advance one document as far as the budget allows. Returns its status and stage."""
    budget = budget or Budget(get_settings().ingest_budget_s)
    if not _claim(doc_id):
        return status(doc_id)
    try:
        doc = db.one("SELECT d.id::text, d.kb_id::text, d.title, d.content, d.stage, kb.settings, kb.kind "
                     "FROM documents d JOIN knowledge_bases kb ON kb.id = d.kb_id WHERE d.id = %s", (doc_id,))
        if doc is None:
            return {"status": "missing"}
        cfg = kbs.merged(doc["settings"])
        _set(doc_id, status="processing")
        stage = doc["stage"] if doc["stage"] in STAGES else "queued"
        if stage == "queued":
            _chunk(doc, cfg)
            stage = "embed"
        if stage == "chunk":
            stage = "embed"
        if stage == "embed":
            if not _embed(doc_id, budget):
                return status(doc_id)
            stage = "graph" if cfg["graph_enabled"] else "ready"
            _set(doc_id, stage=stage)
        if stage == "graph":
            if not _graph(doc, budget):
                return status(doc_id)
            stage = "synonyms"
            _set(doc_id, stage=stage)
        if stage == "synonyms":
            if not synonyms(doc["kb_id"], cfg["retrieval"]["synonym_threshold"], budget):
                return status(doc_id)
            stage = "ready"
        if stage == "ready":
            _set(doc_id, stage="ready", status="ready", error=None)
            db.execute("UPDATE knowledge_bases SET updated_at = now() WHERE id = %s", (doc["kb_id"],))
        return status(doc_id)
    except EmbeddingUnavailable as exc:
        _set(doc_id, status="failed", error=f"Embedding failed: {exc}. Retry from the document menu.")
        return status(doc_id)
    except Exception as exc:  # noqa: BLE001 — record, never leave a document spinning
        log.exception("processing %s failed", doc_id)
        _set(doc_id, status="failed", error=f"Processing failed ({type(exc).__name__}). Retry from the document menu.")
        return status(doc_id)
    finally:
        _release(doc_id)


def status(doc_id: str) -> Dict[str, Any]:
    r = db.one("SELECT id::text, status, stage, error, progress FROM documents WHERE id = %s", (doc_id,))
    return r or {"status": "missing"}


def _chunk(doc: Dict[str, Any], cfg: Dict[str, Any]) -> None:
    t0 = time.time()
    pieces = chunker.split(doc["content"], cfg["chunk_size"], cfg["chunk_overlap"], cfg["parent_child"])
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE document_id = %s", (doc["id"],))
        n = 0
        for i, p in enumerate(pieces):
            title = f"{doc['title']} › {p.title}" if p.title else doc["title"]
            if cfg["parent_child"]:
                pid = db.scalar("INSERT INTO chunks (kb_id, document_id, ord, chunk_type, title, content, start_char, "
                                "end_char) VALUES (%s, %s, %s, 'parent', %s, %s, %s, %s) RETURNING id::text",
                                (doc["kb_id"], doc["id"], i * 1000, title, p.content, p.start, p.end), c)
                rows = [(doc["kb_id"], doc["id"], i * 1000 + j + 1, pid, title, ch.content, ch.start, ch.end)
                        for j, ch in enumerate(p.children)]
                db.many("INSERT INTO chunks (kb_id, document_id, ord, chunk_type, parent_id, title, content, start_char, "
                        "end_char) VALUES (%s, %s, %s, 'text', %s, %s, %s, %s, %s)", rows, c)
                n += len(rows)
            else:
                c.execute("INSERT INTO chunks (kb_id, document_id, ord, chunk_type, title, content, start_char, end_char) "
                          "VALUES (%s, %s, %s, 'text', %s, %s, %s, %s)",
                          (doc["kb_id"], doc["id"], i, title, p.content, p.start, p.end))
                n += 1
        c.execute("UPDATE documents SET stage = 'embed', progress = %s::jsonb WHERE id = %s",
                  (json.dumps({"chunks": n, "embedded": 0}), doc["id"]))
    _timeline(doc["id"], "chunk", int((time.time() - t0) * 1000),
              f"{n} chunks ({cfg['chunk_size']} chars, overlap {cfg['chunk_overlap']}"
              + (", parent-child" if cfg["parent_child"] else "") + ")")


def _embed(doc_id: str, budget: Budget) -> bool:
    emb = Embedder()
    t0 = time.time()
    done = 0
    while True:
        todo = db.rows("SELECT id::text, title, content FROM chunks WHERE document_id = %s AND chunk_type = 'text' "
                       "AND (embedding IS NULL OR embed_model IS DISTINCT FROM %s) ORDER BY ord LIMIT %s",
                       (doc_id, emb.signature, EMBED_BATCH))
        if not todo:
            break
        if done and not budget.left():
            _timeline(doc_id, "embed", int((time.time() - t0) * 1000), f"{done} chunks this request; continuing")
            return False
        vecs = emb.embed([f"{r['title']}\n{r['content']}" for r in todo])
        db.many("UPDATE chunks SET embedding = %s::vector, embed_model = %s WHERE id = %s",
                [(db.vec(v), emb.signature, r["id"]) for r, v in zip(todo, vecs)])
        done += len(todo)
        db.execute("UPDATE documents SET progress = jsonb_set(progress, '{embedded}', "
                   "to_jsonb(coalesce((progress->>'embedded')::int, 0) + %s)) WHERE id = %s", (len(todo), doc_id))
    _timeline(doc_id, "embed", int((time.time() - t0) * 1000), f"{done} vectors · {emb.signature}")
    return True


def _entity_ids(kb_id: str, names: List[str], conn) -> Dict[str, str]:
    """Upsert entity nodes; returns norm → id."""
    out: Dict[str, str] = {}
    for name in names:
        norm = openie.normalize(name)
        if not norm:
            continue
        r = db.one("INSERT INTO entities (kb_id, name, norm) VALUES (%s, %s, %s) "
                   "ON CONFLICT (kb_id, norm) DO UPDATE SET name = entities.name RETURNING id::text",
                   (kb_id, name[:200], norm[:200]), conn)
        out[norm] = r["id"]
    return out


def _graph(doc: Dict[str, Any], budget: Budget) -> bool:
    t0 = time.time()
    n_chunks = n_facts = 0
    sources: Dict[str, int] = {}
    while True:
        todo = db.rows("SELECT id::text, title, content FROM chunks WHERE document_id = %s AND chunk_type = 'text' "
                       "AND NOT graph_done ORDER BY ord LIMIT %s", (doc["id"], GRAPH_BATCH))
        if not todo:
            break
        if n_chunks and not budget.left():
            _timeline(doc["id"], "graph", int((time.time() - t0) * 1000), f"{n_chunks} passages; continuing")
            return False
        for ch in todo:
            ie = openie.extract(ch["content"], ch["title"])
            sources[ie["source"]] = sources.get(ie["source"], 0) + 1
            with db.tx() as c:
                ids = _entity_ids(doc["kb_id"], ie["entities"] + [x for t in ie["triples"] for x in (t[0], t[2])], c)
                db.many("INSERT INTO entity_mentions (entity_id, chunk_id, kb_id) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        [(eid, ch["id"], doc["kb_id"]) for eid in set(ids.values())], c)
                facts = []
                for s, p, o in ie["triples"]:
                    sid, oid = ids.get(openie.normalize(s)), ids.get(openie.normalize(o))
                    if sid and oid and sid != oid:
                        facts.append((doc["kb_id"], ch["id"], sid, p, oid, f"{s} {p} {o}", ie["source"]))
                db.many("INSERT INTO facts (kb_id, chunk_id, subject_id, predicate, object_id, text, source) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s)", facts, c)
                c.execute("UPDATE chunks SET graph_done = true WHERE id = %s", (ch["id"],))
            n_chunks += 1
            n_facts += len(facts)
    _embed_graph(doc["kb_id"])
    _timeline(doc["id"], "graph", int((time.time() - t0) * 1000),
              f"{n_chunks} passages → {n_facts} facts (" + ", ".join(f"{k}: {v}" for k, v in sources.items()) + ")")
    return True


def _embed_graph(kb_id: str) -> None:
    emb = Embedder()
    for table, col in (("entities", "name"), ("facts", "text")):
        while True:
            todo = db.rows(f"SELECT id::text, {col} AS t FROM {table} WHERE kb_id = %s AND "
                           f"(embedding IS NULL OR embed_model IS DISTINCT FROM %s) LIMIT 256", (kb_id, emb.signature))
            if not todo:
                break
            vecs = emb.embed([r["t"] for r in todo])
            db.many(f"UPDATE {table} SET embedding = %s::vector, embed_model = %s WHERE id = %s",
                    [(db.vec(v), emb.signature, r["id"]) for r, v in zip(todo, vecs)])


def synonyms(kb_id: str, threshold: float, budget: Optional[Budget] = None) -> bool:
    """HippoRAG 2 synonymy edges: each new entity is linked to its nearest entities above the threshold."""
    sig = Embedder().signature
    while True:
        todo = db.rows("SELECT id::text FROM entities WHERE kb_id = %s AND NOT synonyms_done AND embed_model = %s "
                       "LIMIT 100", (kb_id, sig))
        if not todo:
            return True
        if budget is not None and not budget.left():
            return False
        with db.tx() as c:
            for e in todo:
                near = db.rows(
                    "SELECT n.id::text, 1 - (n.embedding <=> e.embedding) AS sim FROM entities e, entities n "
                    "WHERE e.id = %s AND n.kb_id = e.kb_id AND n.id <> e.id AND n.embed_model = e.embed_model "
                    "ORDER BY n.embedding <=> e.embedding LIMIT 10", (e["id"],), c)
                pairs = [(kb_id, e["id"], n["id"], float(n["sim"])) for n in near if n["sim"] >= threshold]
                pairs += [(kb_id, b, a, s) for k, a, b, s in pairs]
                db.many("INSERT INTO synonym_edges (kb_id, a_id, b_id, score) VALUES (%s, %s, %s, %s) "
                        "ON CONFLICT (a_id, b_id) DO UPDATE SET score = EXCLUDED.score", pairs, c)
                c.execute("UPDATE entities SET synonyms_done = true WHERE id = %s", (e["id"],))


def tick(budget_s: Optional[float] = None, kb_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """Advance pending documents until the budget runs out. Called by the web app and by the seeder."""
    budget = Budget(budget_s if budget_s is not None else get_settings().ingest_budget_s)
    advanced = 0
    while budget.left():
        sql = ("SELECT id::text FROM documents WHERE status IN ('pending', 'processing') "
               "AND (lease_until IS NULL OR lease_until < now())")
        params: List[Any] = []
        if kb_ids is not None:
            sql += " AND kb_id::text = ANY(%s)"
            params.append(kb_ids)
        nxt = db.one(sql + " ORDER BY updated_at LIMIT 1", params)
        if not nxt:
            break
        before = status(nxt["id"])
        after = process(nxt["id"], budget)
        advanced += 1
        if after.get("status") in ("pending", "processing") and after.get("stage") == before.get("stage") \
                and not budget.left():
            break
    pending = db.scalar("SELECT count(*) FROM documents WHERE status IN ('pending', 'processing')"
                        + (" AND kb_id::text = ANY(%s)" if kb_ids is not None else ""),
                        [kb_ids] if kb_ids is not None else None)
    return {"advanced": advanced, "pending": int(pending or 0), "seconds": round(budget.used(), 2)}


def reprocess(doc_id: str, actor: str) -> Dict[str, Any]:
    with db.tx() as c:
        c.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))
        c.execute("UPDATE documents SET status = 'pending', stage = 'queued', error = NULL, progress = '{}'::jsonb, "
                  "lease_until = NULL, timeline = '[]'::jsonb, updated_at = now() WHERE id = %s", (doc_id,))
        audit.log(actor, "document.reprocess", doc_id, conn=c)
    prune_graph()
    return status(doc_id)


def prune_graph() -> None:
    """Entities no passage mentions any more are removed (their facts went with their chunks)."""
    db.execute("DELETE FROM entities e WHERE NOT EXISTS (SELECT 1 FROM entity_mentions m WHERE m.entity_id = e.id)")
