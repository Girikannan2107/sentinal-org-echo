"""The chat pipeline, stage by stage as in WeKnora (internal/application/service/chat_pipeline):

load_history → query_understand → chunk_search (+ entity_search, HippoRAG 2) → chunk_rerank → chunk_merge
→ filter_top_k → into_chat_message → chat_completion_stream

Each stage is timed and returned as the answer's trace. Without a chat model the last stage writes an
extractive answer from the retrieved passages, with the same numbered citations; with too little
evidence it says so instead of guessing. Citation numbers in a model's answer are checked against the
passages it was given, and numbers that point nowhere are removed.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, Iterator, List, Optional

from . import db, llm, retrieval
from .retrieval import rerank as rr

CONTEXT_PASSAGES = 6
MIN_COVERAGE = 0.34
ANSWER_SYSTEM = ("You answer questions for an organisation using only the numbered passages provided. Cite every "
                 "claim with its passage number in square brackets, like [2]. If the passages do not contain the "
                 "answer, say that the knowledge base does not say. Be concise.")
REWRITE_SYSTEM = ("Rewrite the user's last question so it can be understood without the conversation. Keep names "
                  "and numbers. Reply with the rewritten question only.")
_FOLLOW_UP = re.compile(r"\b(it|its|they|them|their|this|that|these|those|he|she|his|her|there|then)\b", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")


def _stage(trace: List[Dict], name: str, t0: float, **detail: Any) -> Dict[str, Any]:
    item = {"stage": name, "ms": int((time.time() - t0) * 1000), **detail}
    trace.append(item)
    return item


def load_history(session_id: str, limit: int = 6) -> List[Dict[str, str]]:
    rows = db.rows("SELECT role, content FROM messages WHERE session_id = %s ORDER BY created_at DESC LIMIT %s",
                   (session_id, limit))
    return list(reversed(rows))


def query_understand(query: str, history: List[Dict[str, str]]) -> tuple[str, str]:
    previous = [m["content"] for m in history if m["role"] == "user"]
    if not previous:
        return query, "first question"
    follow_up = bool(_FOLLOW_UP.search(query)) or len(query.split()) <= 4
    if not follow_up:
        return query, "stands alone"
    if llm.configured():
        try:
            convo = "\n".join(f"{m['role']}: {m['content'][:400]}" for m in history[-4:])
            out = llm.complete(REWRITE_SYSTEM, f"{convo}\nuser: {query}", max_tokens=80).strip().strip('"')
            if 3 <= len(out) <= 400:
                return out, "rewritten by the chat model"
        except llm.LLMUnavailable:
            pass
    return f"{query} ({previous[-1]})", "follow-up: the previous question added as context"


def _lexeme_sets(texts: List[str]) -> List[set]:
    if not texts:
        return []
    rows = db.rows("SELECT ord, to_tsvector('english', t)::text AS v FROM unnest(%s::text[]) WITH ORDINALITY AS u(t, ord) "
                   "ORDER BY ord", (texts,))
    return [set(m.group(1) for m in re.finditer(r"'((?:[^']|'')+)':", r["v"])) for r in rows]


def chunk_merge(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """WeKnora merge: neighbouring chunks of one document are joined; child chunks give their parent's text;
    FAQ hits carry their answer."""
    parents = {r["id"]: r for r in db.rows(
        "SELECT id::text, content FROM chunks WHERE id = ANY(%s::uuid[])",
        ([h["parent_id"] for h in hits if h.get("parent_id")],))} if any(h.get("parent_id") for h in hits) else {}
    merged: List[Dict[str, Any]] = []
    seen_parent = set()
    for h in hits:
        h = dict(h)
        if h.get("parent_id") and h["parent_id"] in parents:
            if h["parent_id"] in seen_parent:
                continue
            seen_parent.add(h["parent_id"])
            h["content"] = parents[h["parent_id"]]["content"]
            h["expanded"] = "parent"
        if h["chunk_type"] == "faq":
            h["answer"] = (h.get("metadata") or {}).get("answer", "")
        joined = False
        for m in merged:
            if (m.get("document_id") and m["document_id"] == h.get("document_id") and not h.get("expanded")
                    and abs(m["ord"] - h["ord"]) == 1 and m["chunk_type"] == "text"):
                first, second = (m, h) if m["ord"] < h["ord"] else (h, m)
                m["content"] = _join(first["content"], second["content"])
                m["ord"] = min(m["ord"], h["ord"])
                m["merged"] = m.get("merged", 1) + 1
                joined = True
                break
        if not joined:
            merged.append(h)
    return merged


def _join(a: str, b: str) -> str:
    for size in range(min(len(a), len(b), 200), 10, -1):  # drop the overlap the chunker added
        if a.endswith(b[:size]):
            return a + b[size:]
    return a + "\n" + b


def _doc_titles(hits: List[Dict[str, Any]]) -> Dict[str, str]:
    ids = list({h["document_id"] for h in hits if h.get("document_id")})
    if not ids:
        return {}
    return {r["id"]: r["title"] for r in db.rows("SELECT id::text, title FROM documents WHERE id = ANY(%s::uuid[])", (ids,))}


def references(passages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    titles = _doc_titles(passages)
    return [{"n": i + 1, "chunk_id": p["id"], "document_id": p.get("document_id"), "kb_id": p["kb_id"],
             "document": titles.get(p.get("document_id"), "FAQ" if p["chunk_type"] == "faq" else ""),
             "title": p["title"], "content": p["content"], "answer": p.get("answer"), "type": p["chunk_type"],
             "scores": p.get("scores", {}), "score": round(float(p["score"]), 5)} for i, p in enumerate(passages)]


def into_chat_message(query: str, refs: List[Dict[str, Any]]) -> str:
    blocks = []
    for r in refs:
        body = r["content"] + (f"\nAnswer: {r['answer']}" if r.get("answer") else "")
        blocks.append(f"[{r['n']}] {r['document']} — {r['title']}\n{body}")
    return f"Question: {query}\n\nPassages:\n" + llm.as_document("\n\n".join(blocks), "passages")


def validate_citations(text: str, n: int) -> tuple[str, int]:
    removed = 0

    def fix(m: re.Match) -> str:
        nonlocal removed
        nums = [x.strip() for x in m.group(1).split(",")]
        ok = [x for x in nums if x.isdigit() and 1 <= int(x) <= n]
        removed += len(nums) - len(ok)
        return f"[{', '.join(ok)}]" if ok else ""

    return re.sub(r"\[(\d+(?:\s*,\s*\d+)*)\]", fix, text), removed


def extractive_answer(query: str, refs: List[Dict[str, Any]]) -> tuple[str, str]:
    """No chat model: the best sentences from the passages, each with its citation."""
    q = _lexeme_sets([query])[0] if refs else set()
    if not refs or not q:
        return ("The selected knowledge bases do not say anything about this.", "no evidence")
    faq = next((r for r in refs[:2] if r["type"] == "faq" and r.get("answer")), None)
    if faq:
        fq = _lexeme_sets([faq["content"]])[0]
        if len(q & fq) / len(q) >= 0.6:
            return f"{faq['answer']} [{faq['n']}]", "FAQ answer"
    sentences = []
    for r in refs:
        for s in _SENT.split(r["content"]):
            s = s.strip(" -*>#|")
            if 25 <= len(s) <= 400 and "SAMPLE DATA" not in s:
                sentences.append((r["n"], s))
    if not sentences:
        return ("The selected knowledge bases do not say anything about this.", "no evidence")
    lex = _lexeme_sets([s for _, s in sentences])
    scored = []
    for i, ((n, s), lx) in enumerate(zip(sentences, lex)):
        overlap = len(q & lx) / len(q)
        scored.append((overlap + 0.15 / (n + 1), -i, n, s, overlap))
    scored.sort(reverse=True)
    best = scored[0][4]
    covered = set().union(*(lx for lx in lex)) & q
    if best < MIN_COVERAGE and len(covered) / len(q) < 0.5:
        return ("The selected knowledge bases do not have enough evidence to answer this. The closest passages "
                "are listed below.", "not enough evidence")
    picked = [x for x in scored[:3] if x[4] >= max(MIN_COVERAGE / 2, best / 2)]
    picked.sort(key=lambda x: -x[1])
    return " ".join(f"{s.rstrip('.')}. [{n}]" for _, _, n, s, _ in picked), "extractive (no chat model)"


def run(user_id: str, session_id: str, query: str, kb_ids: List[str], mode: str) -> Iterator[Dict[str, Any]]:
    """Yields events: stage, references, delta, done. ``kb_ids`` are already limited to readable bases."""
    trace: List[Dict[str, Any]] = []
    t0 = time.time()
    history = load_history(session_id)
    yield {"type": "stage", **_stage(trace, "load_history", t0, count=len(history))}

    t0 = time.time()
    search_query, how = query_understand(query, history)
    yield {"type": "stage", **_stage(trace, "query_understand", t0, detail=how, query=search_query)}

    t0 = time.time()
    res = retrieval.search(kb_ids, search_query, mode, top_k=30)
    for item in res["trace"]:
        trace.append(item)
        yield {"type": "stage", **item}

    t0 = time.time()
    cfg = retrieval.retrieval_config()
    hits, how = rr.rerank(search_query, res["hits"], int(cfg["rerank_top_k"]))
    yield {"type": "stage", **_stage(trace, "chunk_rerank", t0, count=len(hits), detail=how)}

    t0 = time.time()
    merged = chunk_merge(hits)
    yield {"type": "stage", **_stage(trace, "chunk_merge", t0, count=len(merged))}

    t0 = time.time()
    passages = merged[:CONTEXT_PASSAGES]
    refs = references(passages)
    yield {"type": "stage", **_stage(trace, "filter_top_k", t0, count=len(refs))}
    yield {"type": "references", "references": refs}

    t0 = time.time()
    answer = ""
    if llm.configured() and refs:
        prompt = into_chat_message(query if search_query == query else f"{query}\n(Meaning: {search_query})", refs)
        _stage(trace, "into_chat_message", t0, count=len(refs))
        t0 = time.time()
        try:
            for delta in llm.stream(ANSWER_SYSTEM, prompt):
                answer += delta
                yield {"type": "delta", "text": delta}
            answer, removed = validate_citations(answer, len(refs))
            how = f"chat model ({removed} invalid citations removed)" if removed else "chat model"
        except llm.LLMUnavailable as exc:
            answer, how = extractive_answer(search_query, refs)
            how = f"{how}; chat model failed: {exc}"
            yield {"type": "delta", "text": answer}
    else:
        answer, how = extractive_answer(search_query, refs)
        for word in re.split(r"(\s+)", answer):
            if word:
                yield {"type": "delta", "text": word}
    _stage(trace, "chat_completion_stream", t0, detail=how)
    msg = db.one("INSERT INTO messages (session_id, role, content, refs, trace) VALUES (%s, 'assistant', %s, %s::jsonb, %s::jsonb) "
                 "RETURNING id::text, created_at", (session_id, answer, json.dumps(refs, default=str), json.dumps(trace, default=str)))
    db.execute("UPDATE sessions SET updated_at = now() WHERE id = %s", (session_id,))
    yield {"type": "done", "message_id": msg["id"], "answer": answer, "trace": trace, "mode": mode}
