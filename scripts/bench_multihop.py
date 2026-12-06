"""Passage-retrieval benchmark of Sentinel Echo on the multi-hop QA sets used by HippoRAG 2.

Datasets: MuSiQue, 2WikiMultiHopQA and HotpotQA, 1,000 questions each, with the corpora published by the
HippoRAG authors (``reproduce/dataset`` in https://github.com/OSU-NLP-Group/HippoRAG). Metric: passage
recall@k, the share of a question's gold passages in the top k, averaged over questions; gold passages are
chosen as in HippoRAG's ``main.py``. The protocol matches trivora's ``scripts/bench_multihop.py`` so the two
apps can be compared.

The app runs as it ships with no model keys: real ingestion (chunk → hashing embeddings → rule-based OpenIE)
into Postgres and the unchanged ``retrieval.search`` for every mode. Each passage is one document of one chunk
(chunk size 8,000). One function is swapped for speed: the synonym step, which issues one unindexed
nearest-neighbour query per entity, is computed for the whole knowledge base at once with NumPy. ``--check``
compares it with the original on a small corpus before every run: the edge sets must match except for pairs
scored exactly at the threshold, which float rounding puts on either side.

Needs a Postgres with pgvector in DATABASE_URL; the schema in that database is reset. Usage::

    DATABASE_URL=postgresql://.../soe_bench python scripts/bench_multihop.py \
        --data ../HippoRAG/reproduce/dataset --out docs/BENCHMARK_MULTIHOP.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Dict, List

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))
for k in ("LLM_API_KEY", "EMBEDDING_API_KEY", "RERANK_API_KEY"):  # the no-key product, on purpose
    os.environ[k] = ""
os.environ["AUTO_SEED_DEMO"] = "false"

from sentinel import db, ingest, kbs, retrieval  # noqa: E402

MODES = ("keyword", "vector", "hybrid", "graph", "hybrid_graph")
ORIGINAL_SYNONYMS = ingest.synonyms


def gold_passages(sample: Dict, name: str) -> List[str]:
    if "supporting_facts" in sample:
        titles = {t for t, _ in sample["supporting_facts"]}
        sep = "" if name.startswith("hotpotqa") else " "
        gold = [t + "\n" + sep.join(sents) for t, sents in sample["context"] if t in titles]
    else:
        gold = [p["title"] + "\n" + (p.get("text") or p["paragraph_text"])
                for p in sample["paragraphs"] if p.get("is_supporting", True)]
    return list(dict.fromkeys(gold))


def bulk_synonyms(kb_id: str, threshold: float, budget=None) -> bool:
    """Same edges as ``ingest.synonyms`` (each entity → its 10 nearest, kept if ≥ threshold, both directions)."""
    rows = db.rows("SELECT id::text, embedding::text AS e FROM entities WHERE kb_id = %s AND NOT synonyms_done "
                   "AND embedding IS NOT NULL", (kb_id,))
    alls = db.rows("SELECT id::text, embedding::text AS e FROM entities WHERE kb_id = %s AND embedding IS NOT NULL",
                   (kb_id,))
    if not rows:
        return True
    ids = [r["id"] for r in alls]
    m = np.array([db.parse_vec(r["e"]) for r in alls], dtype=np.float64)  # float64: matches pgvector at the threshold
    m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-12
    pos = {i: n for n, i in enumerate(ids)}
    pairs = {}
    todo = [pos[r["id"]] for r in rows]
    for s in range(0, len(todo), 1024):
        block = todo[s:s + 1024]
        sims = m[block] @ m.T
        sims[np.arange(len(block)), block] = -2  # not itself
        top = np.argpartition(-sims, min(10, sims.shape[1] - 1), axis=1)[:, :10]
        for r, a in enumerate(block):
            for b in top[r]:
                sim = float(sims[r, b])
                if sim >= threshold and b != a:
                    pairs[(ids[a], ids[b])] = sim
                    pairs[(ids[b], ids[a])] = sim
    db.many("INSERT INTO synonym_edges (kb_id, a_id, b_id, score) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (a_id, b_id) DO UPDATE SET score = EXCLUDED.score",
            [(kb_id, a, b, s) for (a, b), s in pairs.items()])
    db.execute("UPDATE entities SET synonyms_done = true WHERE kb_id = %s", (kb_id,))
    return True


def reset() -> None:
    db.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    db.reset_pool()
    db.migrate()


def make_kb(name: str) -> str:
    uid = db.scalar("INSERT INTO users (username, display_name, password_hash, role) VALUES (%s, %s, 'x', 'admin') "
                    "ON CONFLICT (username) DO UPDATE SET role = 'admin' RETURNING id::text", ("bench", "Benchmark"))
    settings = kbs.validate({"chunk_size": 8000, "chunk_overlap": 0})
    return db.scalar("INSERT INTO knowledge_bases (name, kind, visibility, owner_id, settings) "
                     "VALUES (%s, 'document', 'workspace', %s, %s::jsonb) RETURNING id::text",
                     (name, uid, json.dumps(settings)))


def index(name: str, corpus: List[Dict], synonyms) -> tuple[str, Dict[str, int]]:
    """Ingest every passage as one document; returns the KB id and document id → passage index."""
    kb = make_kb(name)
    doc_of: Dict[str, int] = {}
    seen: Dict[str, str] = {}
    for i, p in enumerate(corpus):
        text = p["title"] + "\n" + p["text"]
        if text in seen:  # duplicate passages share one document
            doc_of.setdefault(seen[text], i)
            continue
        d = ingest.create_document(kb, p["title"] or f"passage {i}", "txt", text, 0, len(text), None)
        seen[text] = d["id"]
        doc_of[d["id"]] = i
    ingest.synonyms = lambda *a, **k: True  # deferred: computed once below
    try:
        for doc_id in list(doc_of):
            st = ingest.process(doc_id, ingest.Budget(0))
            if st.get("status") != "ready":
                raise RuntimeError(f"document {doc_id} ended {st}")
    finally:
        ingest.synonyms = ORIGINAL_SYNONYMS
    thr = kbs.DEFAULTS["retrieval"]["synonym_threshold"]
    synonyms(kb, thr)
    return kb, doc_of


def check_equivalence(data: str) -> None:
    corpus = json.load(open(os.path.join(data, "musique_corpus.json")))[:300]
    reset()
    kb_a, _ = index("check-original", corpus, ORIGINAL_SYNONYMS)
    kb_b, _ = index("check-bulk", corpus, bulk_synonyms)

    def edges(kb):
        return {(r["a"], r["b"]): float(r["score"]) for r in db.rows(
            "SELECT ea.norm AS a, eb.norm AS b, s.score FROM synonym_edges s JOIN entities ea ON ea.id = s.a_id "
            "JOIN entities eb ON eb.id = s.b_id WHERE s.kb_id = %s", (kb,))}
    a, b = edges(kb_a), edges(kb_b)
    thr = kbs.DEFAULTS["retrieval"]["synonym_threshold"]
    diff = set(a) ^ set(b)
    # Hashing embeddings give exact ratios (often exactly 0.8); pgvector's float32 sums put those on either side
    # of the threshold. Any other difference fails the check.
    boundary = [e for e in diff if abs(a.get(e, b.get(e, 0)) - thr) < 1e-5]
    print(f"check: original {len(a)} synonym edges, bulk {len(b)}, differing {len(diff)}, "
          f"of which at the threshold (|score - {thr}| < 1e-5): {len(boundary)}", flush=True)
    if len(boundary) != len(diff):
        sys.exit("bulk synonyms differ from the original beyond threshold ties; not running the benchmark")


def run(data: str, name: str, limit: int) -> Dict:
    qs = json.load(open(os.path.join(data, f"{name}.json")))
    corpus = json.load(open(os.path.join(data, f"{name}_corpus.json")))
    if limit:
        qs = qs[:limit]
    reset()
    t0 = time.time()
    kb, doc_of = index(name, corpus, bulk_synonyms)
    build_s = time.time() - t0
    text_id = {p["title"] + "\n" + p["text"]: i for i, p in enumerate(corpus)}
    golds, missing = [], 0
    for q in qs:
        g = gold_passages(q, name)
        ids = {text_id[t] for t in g if t in text_id}
        missing += len(g) - len(ids)
        golds.append(ids)
    stats = db.one("SELECT (SELECT count(*) FROM entities) AS entities, (SELECT count(*) FROM facts) AS facts, "
                   "(SELECT count(*) FROM synonym_edges) AS synonym_edges")
    out = {"dataset": name, "questions": len(qs), "passages": len(corpus), "index_build_s": round(build_s, 1),
           "gold_passages_not_in_corpus": missing, **{k: int(v) for k, v in stats.items()}, "systems": {}}
    print(name, {k: v for k, v in out.items() if k != "systems"}, flush=True)
    for mode in MODES:
        r2, r5, t = [], [], time.time()
        for q, g in zip(qs, golds):
            hits = retrieval.search([kb], q["question"], mode, top_k=5)["hits"]
            ranked = list(dict.fromkeys(doc_of[h["document_id"]] for h in hits if h.get("document_id") in doc_of))
            r2.append(len(set(ranked[:2]) & g) / len(g) if g else 0.0)
            r5.append(len(set(ranked[:5]) & g) / len(g) if g else 0.0)
        out["systems"][mode] = {"recall@2": round(100 * float(np.mean(r2)), 1),
                                "recall@5": round(100 * float(np.mean(r5)), 1),
                                "ms_per_query": round(1000 * (time.time() - t) / len(qs), 1)}
        print(name, mode, out["systems"][mode], flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--datasets", default="musique,2wikimultihopqa,hotpotqa")
    ap.add_argument("--limit", type=int, default=0, help="questions per dataset (0 = all)")
    ap.add_argument("--out")
    ap.add_argument("--no-check", action="store_true")
    a = ap.parse_args()
    if not a.no_check:
        check_equivalence(a.data)
    report = {"protocol": "passage recall@k, HippoRAG 2 gold passages, no model keys", "runs": []}
    for name in a.datasets.split(","):
        report["runs"].append(run(a.data, name, a.limit))
        if a.out:
            json.dump(report, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
