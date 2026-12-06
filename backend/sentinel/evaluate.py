"""Evaluation on the SAMPLE workspace: retrieval per mode, answer behaviour, and a leak test.

* Retrieval — for every answerable question, asked as the question's user: document-level recall@5,
  hit@5 and MRR for each mode. Expected documents the user may not read are left out (they are not
  supposed to find them); a question with none left is not scored for retrieval.
* Answers — with the default mode: does Echo answer answerable questions and decline the others, and
  does the answer contain the key fact (``must_include``)?
* Leaks — every demo user × every document × every mode: the first words of each document are searched,
  and any hit from a knowledge base the user may not read is a leak.
Run: ``python -m sentinel.evaluate`` (needs DATABASE_URL), or Admin → Evaluation.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Dict, List

from . import access, db, llm, pipeline, retrieval
from .access import User
from .embeddings import Embedder

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "sample")
DECLINE = ("do not have enough evidence", "do not say anything")


def _user(username: str) -> User:
    r = db.one("SELECT id::text, username, display_name, role FROM users WHERE username = %s", (username,))
    return User(r["id"], r["username"], r["display_name"], r["role"])


def _doc_ranking(hits: List[Dict[str, Any]], titles: Dict[str, str]) -> List[str]:
    seen: List[str] = []
    for h in hits:
        t = titles.get(h.get("document_id") or "", "")
        if t and t not in seen:
            seen.append(t)
    return seen


def questions() -> List[Dict[str, Any]]:
    return json.load(open(os.path.join(DATA, "eval_questions.source.json"), encoding="utf-8"))["questions"]


def run_all(modes=retrieval.MODES) -> Dict[str, Any]:
    t_all = time.time()
    qs = questions()
    titles = {r["id"]: r["title"] for r in db.rows("SELECT id::text, title FROM documents")}
    readable_titles: Dict[str, set] = {}
    users: Dict[str, User] = {}
    for name in {q["as"] for q in qs}:
        users[name] = _user(name)
        ids = access.readable_kbs(users[name])
        readable_titles[name] = {r["title"] for r in db.rows("SELECT title FROM documents WHERE kb_id = ANY(%s::uuid[])", (ids,))}

    per_mode: Dict[str, Any] = {}
    misses: Dict[str, List[str]] = {}
    for mode in modes:
        rec, hit, rr, lat, n = 0.0, 0, 0.0, 0.0, 0
        misses[mode] = []
        for q in qs:
            if not q.get("answerable"):
                continue
            expected = [d for d in q["expect_docs"] if d in readable_titles[q["as"]]]
            if not expected:
                continue
            u = users[q["as"]]
            t0 = time.time()
            res = retrieval.search(access.readable_kbs(u), q["question"], mode, top_k=20)
            lat += time.time() - t0
            docs = _doc_ranking(res["hits"], titles)
            got = set(docs[:5]) & set(expected)
            rec += len(got) / len(expected)
            hit += bool(got)
            first = next((i for i, d in enumerate(docs) if d in expected), None)
            rr += 1 / (first + 1) if first is not None else 0
            n += 1
            if not got:
                misses[mode].append(q["id"])
        per_mode[mode] = {"questions": n, "recall@5": round(100 * rec / n, 1) if n else None,
                          "hit@5": round(100 * hit / n, 1) if n else None, "mrr": round(rr / n, 3) if n else None,
                          "ms_per_query": round(1000 * lat / n, 1) if n else None, "missed": misses[mode]}

    # answers with the default mode
    decided = fact = answerable = 0
    answer_rows = []
    for q in qs:
        u = users[q["as"]]
        res = retrieval.search(access.readable_kbs(u), q["question"], "hybrid_graph", top_k=10)
        refs = pipeline.references(pipeline.chunk_merge(res["hits"])[:pipeline.CONTEXT_PASSAGES])
        text, how = pipeline.extractive_answer(q["question"], refs) if not llm.configured() else _llm_answer(q, refs)
        declined = any(p in text for p in DECLINE)
        ok_decision = declined != bool(q.get("answerable"))
        decided += ok_decision
        has_fact = None
        if q.get("answerable"):
            answerable += 1
            has_fact = all(s.lower() in text.lower() for s in q.get("must_include", []))
            fact += has_fact
        answer_rows.append({"id": q["id"], "as": q["as"], "answerable": q.get("answerable"), "declined": declined,
                            "decision_ok": ok_decision, "key_fact": has_fact})
    answers = {"questions": len(qs), "evidence_decision": round(100 * decided / len(qs), 1),
               "key_fact": round(100 * fact / answerable, 1) if answerable else None,
               "wrong": [r["id"] for r in answer_rows if not r["decision_ok"] or r["key_fact"] is False],
               "mode": "hybrid_graph", "writer": "chat model" if llm.configured() else "extractive (no chat model)"}

    leaks = leak_test(modes)
    graph = db.one("SELECT count(*) AS facts, count(*) FILTER (WHERE source = 'llm') AS llm_facts FROM facts")
    return {"retrieval": per_mode, "answers": answers, "leaks": leaks, "embedder": Embedder().signature,
            "chat_model": llm.configured(), "graph_facts": graph, "seconds": round(time.time() - t_all, 1)}


def _llm_answer(q: Dict[str, Any], refs: List[Dict[str, Any]]):
    try:
        text = llm.complete(pipeline.ANSWER_SYSTEM, pipeline.into_chat_message(q["question"], refs))
        return pipeline.validate_citations(text, len(refs))[0], "chat model"
    except llm.LLMUnavailable:
        return pipeline.extractive_answer(q["question"], refs)


def leak_test(modes=retrieval.MODES) -> Dict[str, Any]:
    users = [User(r["id"], r["username"], r["display_name"], r["role"])
             for r in db.rows("SELECT id::text, username, display_name, role FROM users WHERE demo")]
    docs = db.rows("SELECT d.id::text, d.kb_id::text, (SELECT c.content FROM chunks c WHERE c.document_id = d.id "
                   "AND c.chunk_type = 'text' ORDER BY c.ord OFFSET 1 LIMIT 1) AS probe FROM documents d WHERE d.status = 'ready'")
    checks = leaks = 0
    found: List[Dict[str, str]] = []
    for u in users:
        allowed = set(access.readable_kbs(u))
        for d in docs:
            probe = " ".join((d["probe"] or "").split()[:14])
            if not probe:
                continue
            for mode in modes:
                res = retrieval.search(list(allowed), probe, mode, top_k=10)
                checks += 1
                bad = [h for h in res["hits"] if h["kb_id"] not in allowed]
                if bad:
                    leaks += 1
                    found.append({"user": u.username, "document": d["id"], "mode": mode})
    return {"checks": checks, "leaks": leaks, "examples": found[:5],
            "users": len(users), "documents": len(docs), "modes": len(modes)}


def markdown(r: Dict[str, Any]) -> str:
    """The run as a Markdown report (docs/EVALUATION.md)."""
    lines = ["# Evaluation (SAMPLE data)", "",
             "Generated by `make eval`. Numbers are as measured; nothing is tuned to this page.", "",
             f"- Embedder: `{r['embedder']}`",
             f"- Chat model configured: {'yes' if r['chat_model'] else 'no (extractive answers, rule-based OpenIE)'}",
             f"- Graph facts: {r['graph_facts']['facts']} ({r['graph_facts']['llm_facts']} from a chat model)",
             f"- Run time: {r['seconds']} s", "", "## Retrieval", "",
             "| Mode | Questions | Recall@5 | Hit@5 | MRR | ms / query | Missed |", "|---|---|---|---|---|---|---|"]
    for mode, m in r["retrieval"].items():
        lines.append(f"| {mode} | {m['questions']} | {m['recall@5']} | {m['hit@5']} | {m['mrr']} | {m['ms_per_query']} | "
                     f"{', '.join(m['missed']) or '—'} |")
    a, lk = r["answers"], r["leaks"]
    lines += ["", "## Answers", "", f"Mode `{a['mode']}`, writer: {a['writer']}.", "",
              f"- Answered vs. declined correctly: {a['evidence_decision']}% of {a['questions']} questions",
              f"- Answers containing the key fact: {a['key_fact']}%",
              f"- Wrong: {', '.join(a['wrong']) or '—'}", "", "## Permission leak test", "",
              f"{lk['users']} demo users × {lk['documents']} documents × {lk['modes']} modes = {lk['checks']} searches. "
              f"**Leaks: {lk['leaks']}.**", ""]
    return "\n".join(lines)


def main() -> None:
    import argparse

    from . import seed

    ap = argparse.ArgumentParser(description="Run the SAMPLE evaluation and the leak test.")
    ap.add_argument("--out", help="also write a Markdown report here")
    args = ap.parse_args()
    from .ingest import tick

    db.migrate()
    if not seed.seeded():
        seed.seed()
    while tick(budget_s=60)["pending"]:
        pass
    out = run_all()
    json.dump(out, sys.stdout, indent=1, default=str)
    print()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(markdown(out))
    if out["leaks"]["leaks"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
