"""Knowledge-base settings (WeKnora's per-base parsing, chunking and retrieval settings) with defaults."""
from __future__ import annotations

import copy
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    "chunk_size": 512,           # WeKnora DefaultChunkSize
    "chunk_overlap": 80,         # WeKnora DefaultChunkOverlap
    "parent_child": False,       # search small child chunks, answer from their parent
    "graph_enabled": True,       # build the HippoRAG 2 graph for this base
    "retrieval": {
        "vector_top_k": 50,          # WeKnora EmbeddingTopK
        "keyword_top_k": 50,
        "vector_threshold": 0.15,    # WeKnora VectorThreshold
        "rrf_k": 60,                 # WeKnora RRFK
        "rrf_vector_weight": 0.7,    # WeKnora RRFVectorWeight
        "rrf_keyword_weight": 0.3,   # WeKnora RRFKeywordWeight
        "rerank_top_k": 10,          # WeKnora RerankTopK
        "link_top_k": 5,             # HippoRAG 2: facts used to seed the graph
        "ppr_damping": 0.5,          # HippoRAG 2 damping
        "passage_node_weight": 0.05, # HippoRAG 2 weight of dense scores on passage nodes
        "synonym_threshold": 0.8,    # HippoRAG 2 synonymy edge threshold
        "graph_weight": 0.5,         # weight of the graph ranking when fused with hybrid
    },
}

LIMITS = {"chunk_size": (100, 8000), "chunk_overlap": (0, 2000)}


def merged(settings: Dict[str, Any] | None) -> Dict[str, Any]:
    out = copy.deepcopy(DEFAULTS)
    for k, v in (settings or {}).items():
        if k == "retrieval" and isinstance(v, dict):
            out["retrieval"].update({rk: rv for rk, rv in v.items() if rk in DEFAULTS["retrieval"]})
        elif k in DEFAULTS:
            out[k] = v
    return out


def validate(patch: Dict[str, Any]) -> Dict[str, Any]:
    """Keep known keys with sane types and ranges; raises ValueError with a readable message."""
    clean: Dict[str, Any] = {}
    for k, v in patch.items():
        if k in ("chunk_size", "chunk_overlap"):
            lo, hi = LIMITS[k]
            if not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"{k} must be a whole number from {lo} to {hi}")
            clean[k] = v
        elif k in ("parent_child", "graph_enabled"):
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be true or false")
            clean[k] = v
        elif k == "retrieval" and isinstance(v, dict):
            r = {}
            for rk, rv in v.items():
                if rk not in DEFAULTS["retrieval"]:
                    raise ValueError(f"unknown retrieval setting '{rk}'")
                if not isinstance(rv, (int, float)) or isinstance(rv, bool) or rv < 0:
                    raise ValueError(f"{rk} must be a non-negative number")
                if rk.endswith("top_k") and not 1 <= rv <= 200:
                    raise ValueError(f"{rk} must be from 1 to 200")
                if rk in ("ppr_damping", "synonym_threshold", "vector_threshold") and rv > 1:
                    raise ValueError(f"{rk} must be from 0 to 1")
                r[rk] = rv
            clean["retrieval"] = r
        else:
            raise ValueError(f"unknown setting '{k}'")
    if clean.get("chunk_overlap", 0) and clean.get("chunk_size") and clean["chunk_overlap"] * 2 > clean["chunk_size"]:
        raise ValueError("chunk_overlap must be at most half of chunk_size")
    return clean
