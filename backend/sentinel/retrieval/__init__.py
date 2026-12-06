"""One search entry point for the chat pipeline, the Retrieval Lab, the API and the evaluation.

Modes:
* ``vector``       — pgvector cosine (WeKnora vector retriever)
* ``keyword``      — BM25 over Postgres full-text search (WeKnora keyword retriever)
* ``hybrid``       — weighted RRF of both (WeKnora default)
* ``graph``        — HippoRAG 2 (fact linking + Personalized PageRank)
* ``hybrid_graph`` — RRF of hybrid and graph (this project's default: WeKnora's chunk_search + entity_search)

Fusion weights follow WeKnora (vector 0.7, keyword 0.3) when the embedder is semantic. With the local
lexical encoder the weights are swapped (keyword 0.7), because lexical vectors add noise rather than
meaning; the benchmark in docs/BENCHMARK.md shows why.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .. import db, kbs
from ..embeddings import Embedder, EmbeddingUnavailable
from . import core, graph

MODES = ("vector", "keyword", "hybrid", "graph", "hybrid_graph")


def retrieval_config() -> Dict[str, Any]:
    row = db.one("SELECT value FROM app_settings WHERE key = 'retrieval'")
    cfg = dict(kbs.DEFAULTS["retrieval"])
    if row:
        cfg.update({k: v for k, v in row["value"].items() if k in cfg})
    return cfg


def search(kb_ids: List[str], query: str, mode: str = "hybrid_graph", top_k: int = 10,
           cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if mode not in MODES:
        raise ValueError(f"unknown retrieval mode '{mode}'")
    cfg = {**retrieval_config(), **(cfg or {})}
    trace: List[Dict[str, Any]] = []
    t_all = time.time()
    emb = Embedder()
    qvec = None
    vec_hits: List[Dict[str, Any]] = []
    kw_hits: List[Dict[str, Any]] = []
    note = ""
    if mode in ("vector", "hybrid", "graph", "hybrid_graph"):
        t0 = time.time()
        try:
            qvec = emb.embed_one(query)
            vec_hits = core.vector_search(kb_ids, qvec, emb.signature, int(cfg["vector_top_k"]),
                                          float(cfg["vector_threshold"]) if mode == "vector" else 0.0)
            trace.append({"stage": "vector_search", "ms": _ms(t0), "count": len(vec_hits), "detail": emb.signature})
        except EmbeddingUnavailable as exc:
            note = f"vector search off: {exc}"
            trace.append({"stage": "vector_search", "ms": _ms(t0), "count": 0, "detail": note})
    if mode in ("keyword", "hybrid", "hybrid_graph"):
        t0 = time.time()
        lex = core.query_lexemes(query)
        kw_hits = core.keyword_search(kb_ids, query, int(cfg["keyword_top_k"]), lexemes=lex)
        trace.append({"stage": "keyword_search", "ms": _ms(t0), "count": len(kw_hits),
                      "detail": "BM25 on " + (", ".join(lex[:8]) or "no terms")})

    semantic = emb.semantic
    wv, wk = ((float(cfg["rrf_vector_weight"]), float(cfg["rrf_keyword_weight"])) if semantic
              else (float(cfg["rrf_keyword_weight"]), float(cfg["rrf_vector_weight"])))
    k = int(cfg["rrf_k"])
    if mode == "vector":
        hits = core.rrf([(vec_hits, 1.0, "vector")], k)
    elif mode == "keyword":
        hits = core.rrf([(kw_hits, 1.0, "keyword")], k)
    else:
        hybrid = core.rrf([(vec_hits, wv, "vector"), (kw_hits, wk, "keyword")], k)
        if mode == "hybrid":
            hits = hybrid
            trace.append({"stage": "fusion", "ms": 0, "count": len(hits),
                          "detail": f"RRF k={k}, vector {wv} / keyword {wk}"})
        else:
            t0 = time.time()
            g_hits, info = graph.retrieve(kb_ids, query, qvec, emb.signature, cfg, vec_hits,
                                          max(int(cfg["vector_top_k"]), top_k))
            trace.append({"stage": "entity_search", "ms": _ms(t0), "count": len(g_hits),
                          "detail": info.get("note") or info.get("linking", ""), "facts": info.get("facts", []),
                          "graph": info.get("graph")})
            if mode == "graph":
                hits = core.rrf([(g_hits, 1.0, "graph")], k)
            else:
                gw = float(cfg["graph_weight"])
                for h in hybrid:  # keep the component scores of the hybrid list visible
                    h["score_hybrid"] = h["score"]
                hits = core.rrf([(hybrid, 1.0 - gw, "hybrid"), (g_hits, gw, "graph")], k)
                trace.append({"stage": "fusion", "ms": 0, "count": len(hits),
                              "detail": f"RRF k={k}: hybrid {1 - gw:.2f} (vector {wv} / keyword {wk}) + graph {gw:.2f}"})
    for i, h in enumerate(hits):
        h["rank"] = i + 1
    return {"mode": mode, "hits": hits[:top_k], "candidates": len(hits), "trace": trace, "note": note,
            "ms": _ms(t_all), "embedder": emb.signature}


def _ms(t0: float) -> int:
    return int((time.time() - t0) * 1000)
