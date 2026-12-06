"""Rerank (WeKnora's chunk_rerank stage): a Jina/Cohere-style /rerank endpoint when configured.

Without a rerank model the fused order is kept unchanged: a heuristic reranker was measured to make
results worse (see docs/BENCHMARK.md), so none is applied.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

import httpx

from ..config import get_settings


def rerank(query: str, hits: List[Dict[str, Any]], top_k: int) -> Tuple[List[Dict[str, Any]], str]:
    s = get_settings()
    if not hits:
        return hits, "nothing to rerank"
    if not s.rerank_configured:
        return hits[:top_k], "kept fused order (no rerank model configured)"
    try:
        r = httpx.post(s.rerank_base_url.rstrip("/") + "/rerank", timeout=20,
                       headers={"Authorization": f"Bearer {s.rerank_api_key}"},
                       json={"model": s.rerank_model, "query": query, "top_n": top_k,
                             "documents": [h["content"][:2000] for h in hits]})
        r.raise_for_status()
        results = r.json().get("results", [])
        out = []
        for item in results:
            i = item.get("index")
            if isinstance(i, int) and 0 <= i < len(hits):
                h = dict(hits[i])
                h.setdefault("scores", {})["rerank"] = round(float(item.get("relevance_score", 0)), 4)
                out.append(h)
        if out:
            return out[:top_k], f"reranked by {s.rerank_model}"
        return hits[:top_k], "rerank reply was empty; kept fused order"
    except (httpx.HTTPError, ValueError, TypeError):
        return hits[:top_k], "rerank model failed; kept fused order"
