"""WeKnora's chunk search, on Postgres: vector (pgvector), keyword (BM25 over Postgres full-text search) and
weighted reciprocal rank fusion.

Every query is restricted to the knowledge bases in ``kb_ids``, which come from ``access.readable_kbs``:
hidden chunks never enter scoring. Only chunks of documents that finished processing (and FAQ entries)
are searched.
"""
from __future__ import annotations

import math
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from .. import db

SEARCHABLE = ("c.kb_id = ANY(%(kb)s::uuid[]) AND c.chunk_type IN ('text', 'faq') "
              "AND (c.document_id IS NULL OR EXISTS (SELECT 1 FROM documents d WHERE d.id = c.document_id "
              "AND d.status = 'ready'))")
COLS = ("c.id::text AS id, c.document_id::text AS document_id, c.kb_id::text AS kb_id, c.title, c.content, "
        "c.chunk_type, c.parent_id::text AS parent_id, c.ord, c.metadata, c.start_char, c.end_char")
_POS = re.compile(r"'((?:[^']|'')+)':([0-9A-D,]+)")

_stats_cache: Dict[Tuple, Dict[str, Any]] = {}
_lock = threading.Lock()


def vector_search(kb_ids: List[str], qvec: List[float], signature: str, top_k: int,
                  threshold: float = 0.0) -> List[Dict[str, Any]]:
    if not kb_ids:
        return []
    out = db.rows(
        f"SELECT {COLS}, 1 - (c.embedding <=> %(q)s::vector) AS score FROM chunks c "
        f"WHERE {SEARCHABLE} AND c.embed_model = %(sig)s ORDER BY c.embedding <=> %(q)s::vector LIMIT %(k)s",
        {"kb": kb_ids, "q": db.vec(qvec), "sig": signature, "k": top_k})
    return [r for r in out if r["score"] >= threshold]


def query_lexemes(query: str) -> List[str]:
    """The query as Postgres' English stemmer sees it (stop words removed), in order."""
    r = db.one("SELECT to_tsvector('english', %s)::text AS v", (query,))
    found = []
    for m in _POS.finditer(r["v"] if r else ""):
        positions = [int(re.sub(r"[A-D]", "", p) or 0) for p in m.group(2).split(",")]
        found.append((min(positions), m.group(1).replace("''", "'")))
    return [lex for _, lex in sorted(found)]


def _tsquery(lexemes: List[str], op: str = " | ") -> str:
    return op.join("'" + lex.replace("'", "''") + "'" for lex in lexemes)


def _stats(kb_ids: List[str], lexemes: List[str]) -> Dict[str, Any]:
    version = db.one("SELECT count(*) AS n, max(updated_at)::text AS t FROM knowledge_bases WHERE id = ANY(%s::uuid[])",
                     (kb_ids,))
    key = (tuple(sorted(kb_ids)), version["t"], version["n"])
    with _lock:
        cached = _stats_cache.get(key)
    missing = [lx for lx in lexemes if not cached or lx not in cached["df"]]
    if cached and not missing:
        return cached
    filters = ", ".join(f"count(*) FILTER (WHERE c.tsv @@ %(t{i})s::tsquery) AS df{i}" for i in range(len(missing)))
    params: Dict[str, Any] = {"kb": kb_ids, **{f"t{i}": _tsquery([lx]) for i, lx in enumerate(missing)}}
    r = db.one(f"SELECT count(*) AS n, coalesce(avg(length(c.tsv)), 1) AS avgdl"
               f"{', ' + filters if filters else ''} FROM chunks c WHERE {SEARCHABLE}", params)
    stats = cached or {"n": int(r["n"]), "avgdl": float(r["avgdl"]), "df": {}}
    stats["n"], stats["avgdl"] = int(r["n"]), float(r["avgdl"])
    for i, lx in enumerate(missing):
        stats["df"][lx] = int(r[f"df{i}"])
    with _lock:
        if len(_stats_cache) > 256:
            _stats_cache.clear()
        _stats_cache[key] = stats
    return stats


def keyword_search(kb_ids: List[str], query: str, top_k: int, k1: float = 1.2, b: float = 0.75,
                   lexemes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """BM25 (k1 = 1.2, b = 0.75) on Postgres full-text search: the GIN index finds candidates, term
    frequencies come from each chunk's tsvector, document frequencies from the same scope."""
    lexemes = lexemes if lexemes is not None else query_lexemes(query)
    if not kb_ids or not lexemes:
        return []
    stats = _stats(kb_ids, lexemes)
    cands = db.rows(
        f"SELECT {COLS}, c.tsv::text AS tsv, length(c.tsv) AS dl FROM chunks c "
        f"WHERE {SEARCHABLE} AND c.tsv @@ %(q)s::tsquery ORDER BY ts_rank(c.tsv, %(q)s::tsquery) DESC LIMIT 600",
        {"kb": kb_ids, "q": _tsquery(lexemes)})
    n, avgdl = max(stats["n"], 1), max(stats["avgdl"], 1.0)
    wanted = set(lexemes)
    for c in cands:
        tf = {m.group(1).replace("''", "'"): len(m.group(2).split(",")) for m in _POS.finditer(c.pop("tsv"))}
        dl = c.pop("dl") or 1
        score = 0.0
        for lx in wanted:
            f = tf.get(lx, 0)
            if not f:
                continue
            df = stats["df"].get(lx, 0)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            score += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / avgdl))
        c["score"] = score
        c["matched"] = sorted(wanted & set(tf))
    cands.sort(key=lambda c: -c["score"])
    return cands[:top_k]


def rrf(rankings: List[Tuple[List[Dict[str, Any]], float, str]], k: int = 60) -> List[Dict[str, Any]]:
    """Weighted reciprocal rank fusion (WeKnora: rrf_k, rrf_vector_weight, rrf_keyword_weight)."""
    fused: Dict[str, Dict[str, Any]] = {}
    for hits, weight, name in rankings:
        for rank, h in enumerate(hits):
            cur = fused.setdefault(h["id"], {**{k2: v for k2, v in h.items() if k2 not in ("score", "matched")},
                                             "scores": dict(h.get("scores") or {}), "score": 0.0})
            cur["score"] += weight / (k + rank + 1)
            cur["scores"][name] = round(float(h["score"]), 4)
            cur["scores"][f"{name}_rank"] = rank + 1
            if h.get("matched"):
                cur["matched"] = h["matched"]
    return sorted(fused.values(), key=lambda h: -h["score"])
