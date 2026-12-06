"""HippoRAG 2 retrieval, mapped onto the knowledge-base store (WeKnora's ``entity_search`` stage).

Graph: entity (phrase) nodes and passage nodes. Edges: entity–entity for every fact triple (weight =
number of facts), entity–entity synonymy edges (embedding similarity ≥ threshold), entity–passage for
every mention. Retrieval, as in HippoRAG 2:

1. query-to-fact linking: the facts closest to the query embedding;
2. recognition memory: a chat model keeps the facts that matter (without one, the top ``link_top_k``);
3. seed weights: each kept fact adds its score to its subject and object, divided by the number of
   passages that mention the entity; passage nodes get ``passage_node_weight`` × min-max dense scores;
4. Personalized PageRank (damping 0.5) over the graph; passages are ranked by their PageRank mass.
With no fact linked, it falls back to the dense ranking, as HippoRAG 2 does.
The graph is loaded only for the knowledge bases the caller may read.
"""
from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import sparse

from .. import db, llm
from .core import COLS, SEARCHABLE

_cache: Dict[Tuple, "Graph"] = {}
_lock = threading.Lock()


class Graph:
    def __init__(self, entity_ids: List[str], passage_ids: List[str], adj: sparse.csr_matrix,
                 passages_per_entity: np.ndarray) -> None:
        self.entity_ids, self.passage_ids = entity_ids, passage_ids
        self.e_index = {e: i for i, e in enumerate(entity_ids)}
        self.p_index = {p: i for i, p in enumerate(passage_ids)}
        self.adj = adj
        self.passages_per_entity = passages_per_entity
        deg = np.asarray(adj.sum(axis=1)).ravel()
        self.inv_deg = np.divide(1.0, deg, out=np.zeros_like(deg), where=deg > 0)
        self.dangling = deg == 0
        self.adj_t = adj.T.tocsr()

    @property
    def size(self) -> Dict[str, int]:
        return {"entities": len(self.entity_ids), "passages": len(self.passage_ids), "edges": int(self.adj.nnz)}


def load(kb_ids: List[str]) -> Graph:
    v = db.one("SELECT count(*) AS n, max(updated_at)::text AS t, "
               "(SELECT count(*) FROM synonym_edges WHERE kb_id = ANY(%(kb)s::uuid[])) AS s "
               "FROM knowledge_bases WHERE id = ANY(%(kb)s::uuid[])", {"kb": kb_ids})
    key = (tuple(sorted(kb_ids)), v["t"], v["n"], v["s"])
    with _lock:
        if key in _cache:
            return _cache[key]
    passages = [r["id"] for r in db.rows(
        f"SELECT c.id::text AS id FROM chunks c WHERE {SEARCHABLE} AND c.chunk_type = 'text' ORDER BY c.id", {"kb": kb_ids})]
    p_index = {p: i for i, p in enumerate(passages)}
    mentions = [m for m in db.rows("SELECT entity_id::text AS e, chunk_id::text AS c FROM entity_mentions "
                                   "WHERE kb_id = ANY(%s::uuid[])", (kb_ids,)) if m["c"] in p_index]
    entities = sorted({m["e"] for m in mentions})
    e_index = {e: i for i, e in enumerate(entities)}
    E, P = len(entities), len(passages)
    ri: List[int] = []
    ci: List[int] = []
    w: List[float] = []
    per_entity = np.zeros(E)
    for m in mentions:
        a, b = e_index[m["e"]], E + p_index[m["c"]]
        ri += [a, b]; ci += [b, a]; w += [1.0, 1.0]
        per_entity[a] += 1
    for f in db.rows("SELECT subject_id::text AS s, object_id::text AS o, count(*) AS n FROM facts "
                     "WHERE kb_id = ANY(%s::uuid[]) GROUP BY 1, 2", (kb_ids,)):
        if f["s"] in e_index and f["o"] in e_index:
            a, b = e_index[f["s"]], e_index[f["o"]]
            ri += [a, b]; ci += [b, a]; w += [float(f["n"])] * 2
    for s in db.rows("SELECT a_id::text AS a, b_id::text AS b, score FROM synonym_edges WHERE kb_id = ANY(%s::uuid[])",
                     (kb_ids,)):
        if s["a"] in e_index and s["b"] in e_index:
            ri.append(e_index[s["a"]]); ci.append(e_index[s["b"]]); w.append(float(s["score"]))
    adj = sparse.coo_matrix((w, (ri, ci)), shape=(E + P, E + P)).tocsr()
    g = Graph(entities, passages, adj, per_entity)
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = g
    return g


def ppr(g: Graph, reset: np.ndarray, damping: float = 0.5, iters: int = 80) -> np.ndarray:
    if reset.sum() <= 0:
        return np.zeros_like(reset)
    r = reset / reset.sum()
    p = r.copy()
    for _ in range(iters):
        nxt = (1 - damping) * r + damping * (g.adj_t @ (p * g.inv_deg)) + damping * p[g.dangling].sum() * r
        if np.abs(nxt - p).sum() < 1e-10:
            return nxt
        p = nxt
    return p


RECOGNITION = """You filter facts for a question, as HippoRAG 2's recognition memory does.
Keep only the facts that help answer the question. Reply with JSON only: {"keep": [fact numbers]}"""


def link_facts(kb_ids: List[str], query: str, qvec: List[float], signature: str, top_k: int) -> Tuple[List[Dict], str]:
    params = {"kb": kb_ids, "q": db.vec(qvec), "sig": signature}
    dense = db.rows(
        "SELECT f.id::text, f.text, f.subject_id::text AS s, f.object_id::text AS o, "
        "1 - (f.embedding <=> %(q)s::vector) AS score FROM facts f JOIN chunks c ON c.id = f.chunk_id "
        f"WHERE f.kb_id = ANY(%(kb)s::uuid[]) AND f.embed_model = %(sig)s AND {SEARCHABLE} "
        "ORDER BY f.embedding <=> %(q)s::vector LIMIT 20", params)
    cands = dense
    if not cands:
        return [], "no facts"
    if llm.configured():
        try:
            listing = "\n".join(f"{i + 1}. {c['text']}" for i, c in enumerate(cands))
            data = llm.parse_json(llm.complete(RECOGNITION, f"Question: {query}\n\nFacts:\n{llm.as_document(listing, 'facts')}",
                                               max_tokens=200, json_mode=True))
            keep = data.get("keep") if isinstance(data, dict) else None
            if isinstance(keep, list) and all(isinstance(i, int) and 1 <= i <= len(cands) for i in keep):
                return [cands[i - 1] for i in keep][:top_k], "recognition memory (chat model)"
        except llm.LLMUnavailable:
            pass
    return cands[:top_k], "top facts by similarity (no chat model)"


def retrieve(kb_ids: List[str], query: str, qvec: Optional[List[float]], signature: str, cfg: Dict[str, Any],
             dense_hits: List[Dict[str, Any]], top_k: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    info: Dict[str, Any] = {}
    if not kb_ids or qvec is None:
        return [], {"note": "no query vector"}
    g = load(kb_ids)
    info["graph"] = g.size
    if not g.passage_ids:
        return [], {**info, "note": "no graph for these knowledge bases yet"}
    facts, how = link_facts(kb_ids, query, qvec, signature, int(cfg["link_top_k"]))
    info["facts"] = [{"text": f["text"], "score": round(float(f["score"]), 3)} for f in facts]
    info["linking"] = how
    E = len(g.entity_ids)
    reset = np.zeros(E + len(g.passage_ids))
    for f in facts:
        for ent in (f["s"], f["o"]):
            i = g.e_index.get(ent)
            if i is not None:
                reset[i] += max(float(f["score"]), 0.0) / max(g.passages_per_entity[i], 1.0)
    dense = np.zeros(len(g.passage_ids))
    for h in dense_hits:
        j = g.p_index.get(h["id"])
        if j is not None:
            dense[j] = max(float(h["score"]), 0.0)
    if dense.max() > dense.min():
        dense = (dense - dense.min()) / (dense.max() - dense.min())
    reset[E:] = dense * float(cfg["passage_node_weight"])
    if reset[:E].sum() <= 0:
        info["note"] = "no fact linked: dense ranking (HippoRAG 2 fallback)"
        return [dict(h, score=float(h["score"])) for h in dense_hits[:top_k]], info
    scores = ppr(g, reset, float(cfg["ppr_damping"]))[E:]
    order = [int(i) for i in np.argsort(-scores)[:top_k] if scores[i] > 0]
    ids = [g.passage_ids[i] for i in order]
    found = {r["id"]: r for r in db.rows(f"SELECT {COLS} FROM chunks c WHERE c.id = ANY(%s::uuid[])", (ids,))}
    return [dict(found[g.passage_ids[i]], score=float(scores[i])) for i in order if g.passage_ids[i] in found], info


def entity_page(kb_ids: List[str], entity_id: str) -> Optional[Dict[str, Any]]:
    """An entity with its facts, synonyms and passages (graph explorer), within the caller's scope."""
    e = db.one("SELECT id::text, name, kb_id::text FROM entities WHERE id = %s AND kb_id = ANY(%s::uuid[])",
               (entity_id, kb_ids))
    if not e:
        return None
    e["facts"] = db.rows(
        "SELECT f.text, f.predicate, f.source, s.id::text AS subject_id, s.name AS subject, o.id::text AS object_id, "
        "o.name AS object, c.document_id::text AS document_id FROM facts f JOIN entities s ON s.id = f.subject_id "
        "JOIN entities o ON o.id = f.object_id JOIN chunks c ON c.id = f.chunk_id "
        "WHERE (f.subject_id = %s OR f.object_id = %s) AND f.kb_id = ANY(%s::uuid[]) LIMIT 60",
        (entity_id, entity_id, kb_ids))
    e["synonyms"] = db.rows("SELECT n.id::text, n.name, round(s.score::numeric, 3) AS score FROM synonym_edges s "
                            "JOIN entities n ON n.id = s.b_id WHERE s.a_id = %s ORDER BY s.score DESC LIMIT 10", (entity_id,))
    e["passages"] = db.rows(
        "SELECT c.id::text, c.title, left(c.content, 240) AS preview, c.document_id::text AS document_id "
        "FROM entity_mentions m JOIN chunks c ON c.id = m.chunk_id WHERE m.entity_id = %s LIMIT 20", (entity_id,))
    return e
