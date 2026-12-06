"""Embeddings: any OpenAI-compatible /embeddings endpoint, or a local hashing encoder when no key is set.

The local encoder is lexical (words, word pairs, character 4-grams hashed into 384 signed buckets). It
needs no network and no key, so the whole product runs offline, but it does not understand meaning:
the evaluation reports it as such. Each vector is stored with the encoder's signature, and searches
only compare vectors of the same signature.
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import List, Sequence

import httpx
import numpy as np

from .config import get_settings

HASH_DIM = 384
_WORD = re.compile(r"[a-z0-9][a-z0-9\-]*")


class EmbeddingUnavailable(RuntimeError):
    pass


def _bucket(feature: str) -> tuple[int, float]:
    d = hashlib.blake2b(feature.encode(), digest_size=8).digest()
    return int.from_bytes(d[:4], "big") % HASH_DIM, (1.0 if d[4] & 1 else -1.0)


def hashing_embedding(text: str) -> List[float]:
    v = np.zeros(HASH_DIM)
    words = _WORD.findall(text.lower())
    feats: List[tuple[str, float]] = [(w, 1.0) for w in words]
    feats += [(f"{a}_{b}", 0.7) for a, b in zip(words, words[1:])]
    for w in words:
        if len(w) > 5:
            feats += [(f"#{w[i:i + 4]}", 0.25) for i in range(len(w) - 3)]
    for f, weight in feats:
        i, sign = _bucket(f)
        v[i] += sign * weight
    n = np.linalg.norm(v)
    return (v / n).tolist() if n else v.tolist()


class Embedder:
    def __init__(self) -> None:
        self.s = get_settings()

    @property
    def remote(self) -> bool:
        return self.s.embeddings_configured

    @property
    def signature(self) -> str:
        if not self.remote:
            return f"hashing-v1:{HASH_DIM}"
        return f"{self.s.embedding_model}:{self.s.embedding_dim or 'auto'}"

    @property
    def semantic(self) -> bool:
        return self.remote

    def embed(self, texts: Sequence[str]) -> List[List[float]]:
        if not texts:
            return []
        if not self.remote:
            return [hashing_embedding(t) for t in texts]
        out: List[List[float]] = []
        for i in range(0, len(texts), 64):
            out.extend(self._remote([t[:8000] for t in texts[i:i + 64]]))
        return out

    def embed_one(self, text: str) -> List[float]:
        return self.embed([text])[0]

    def _remote(self, batch: List[str]) -> List[List[float]]:
        body = {"model": self.s.embedding_model, "input": batch}
        if self.s.embedding_dim:
            body["dimensions"] = self.s.embedding_dim
        url = self.s.embedding_base_url.rstrip("/") + "/embeddings"
        last = ""
        for attempt in range(3):
            try:
                r = httpx.post(url, json=body, timeout=30,
                               headers={"Authorization": f"Bearer {self.s.embedding_api_key}"})
                if r.status_code in (429, 500, 502, 503, 504):
                    last = f"HTTP {r.status_code}"
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if r.status_code >= 400:
                    raise EmbeddingUnavailable(f"embedding service answered HTTP {r.status_code}")
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                vecs = [d["embedding"] for d in data]
                if len(vecs) != len(batch):
                    raise EmbeddingUnavailable("embedding service returned the wrong number of vectors")
                return vecs
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last = type(exc).__name__
                time.sleep(1.0 * (attempt + 1))
        raise EmbeddingUnavailable(f"embedding service failed ({last})")


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    x, y = np.asarray(a), np.asarray(b)
    d = float(np.linalg.norm(x) * np.linalg.norm(y))
    return float(x @ y / d) if d else 0.0
