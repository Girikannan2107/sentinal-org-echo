"""Open information extraction for the HippoRAG 2 graph: named entities and (subject, predicate, object)
triples per passage.

With a chat model: one JSON call per passage (HippoRAG's NER + triple extraction folded into one prompt);
the reply is validated (shape, sizes, and every subject/object must occur in the passage). Without one,
or when the reply is invalid: a rule-based extractor (proper names, CamelCase names, acronyms; triples
between consecutive entities of one sentence, with the words between them as the predicate). The rule
path is weaker; the evaluation reports which path built the graph.
"""
from __future__ import annotations

import re
from typing import Dict, List, Tuple

from . import llm

MAX_ENTITIES = 30
MAX_TRIPLES = 40
_SENT = re.compile(r"(?<=[.!?;])\s+|\n+")
_ENTITY = re.compile(
    r"\b(?:Dr\.|Mr\.|Ms\.|Mrs\.|Prof\.)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*"  # titled names
    r"|\b[A-Z][a-z]+[A-Z][A-Za-z]+\b"                                       # CamelCase (PayKirana)
    r"|\b[A-Z][A-Za-z]*(?:-[A-Z0-9][A-Za-z0-9]*)+\b"                         # NB-IoT, SF-12
    r"|\b[A-Z]{2,}[0-9]*s?\b"                                                # UPI, KYC, PHCs
    r"|\b[A-Z][a-z]+(?:\s+(?:of|de|and|&)?\s*[A-Z][a-z0-9]+)+\b"            # Seed Fund, Arun Prakash
    r"|\b(?:Cohort|Phase|Round|Batch)\s+\d+\b"
)
_COMMON = set("""The This That These Those A An And But Or If When While After Before During We Our You Your It Its
They Their He She His Her I My Me Us Them What Which Who Why How Where There Here Yes No Not Also Then So Each Every
Owner Ask Note Notes Update Summary Decision Decisions Action Actions Risk Risks Next Status Date Subject From To
January February March April May June July August September October November December Monday Tuesday Wednesday
Thursday Friday Saturday Sunday SAMPLE DATA
With Without For In On At By Of Into From Over Under About After Than Because Since Until Only Both All Some Any Most
Many More Less None Other Another New Old First Second Third Last One Two Three Four Five Six Seven Eight Nine Ten
Eleven Twelve Twenty Hundred Thousand Lakh Crore Problem Root Cause Fix Goal Goals Pilot Team Founder Founders Mentor
Mentors Firmware Contact Lesson Lessons Agenda Attendees Outcome Outcomes Background Context Result Results Plan Plans
Total Yes Okay Thanks Hi Hello Please Good Great""".split())
# A word right after these marks starts a clause ("Root cause: Battery ..."), so its capital proves nothing.
_CLAUSE_START = re.compile(r"(?:^|[:(\[—–]|\s-)\s*$")
_PRED_STOP = re.compile(r"^[\s,:;()\-–—]+|[\s,:;()\-–—]+$")


def normalize(name: str) -> str:
    n = re.sub(r"\s+", " ", name.strip().strip(".,;:()[]\"'")).lower()
    return n[:-1] if len(n) > 4 and n.endswith("s") and not n.endswith("ss") else n


def _entities(sentence: str) -> List[Tuple[int, int, str]]:
    out = []
    for m in _ENTITY.finditer(sentence):
        name = m.group(0).strip()
        first = name.split()[0]
        if first in _COMMON and " " in name:
            name = name.split(" ", 1)[1]
        if name in _COMMON or len(name) < 2:
            continue
        out.append((m.start(), m.end(), name))
    taken = [(a, b) for a, b, _ in out]
    lead = len(sentence) - len(sentence.lstrip(" >*-#\t\"'"))
    for m in re.finditer(r"\b[A-Z][a-z]{2,}(?:'s)?\b", sentence):  # single names, not sentence-initial
        name = m.group(0).removesuffix("'s")
        if (m.start() <= lead or name in _COMMON or any(a <= m.start() < b for a, b in taken)
                or _CLAUSE_START.search(sentence[max(0, m.start() - 3):m.start()])):
            continue
        out.append((m.start(), m.start() + len(name), name))
    return sorted(out)


def heuristic(text: str) -> Dict[str, List]:
    ents: Dict[str, str] = {}
    triples: List[Tuple[str, str, str]] = []
    for sent in _SENT.split(text):
        found = _entities(sent)
        for _, _, name in found:
            ents.setdefault(normalize(name), name)
        for (a0, a1, a), (b0, b1, b) in zip(found, found[1:]):
            if normalize(a) == normalize(b):
                continue
            between = _PRED_STOP.sub("", sent[a1:b0]).strip()
            words = between.split()
            pred = " ".join(words[:6]).lower() if 0 < len(words) <= 8 else "related to"
            triples.append((a, pred, b))
            if len(triples) >= MAX_TRIPLES:
                break
    return {"entities": list(ents.values())[:MAX_ENTITIES], "triples": triples[:MAX_TRIPLES], "source": "heuristic"}


PROMPT = """Extract named entities and factual triples from the passage, as HippoRAG's OpenIE does.
Entities: people, organisations, products, places, programmes, technologies, policies, dates and amounts that matter.
Triples: [subject, predicate, object]; subject and object must be entities from your list, written exactly as in the passage.
Reply with JSON only: {"entities": ["..."], "triples": [["subject", "predicate", "object"]]}"""


def extract(text: str, title: str = "") -> Dict[str, List]:
    if llm.configured():
        try:
            data = llm.parse_json(llm.complete(PROMPT, llm.as_document(text[:6000], title), max_tokens=900,
                                               json_mode=True))
            checked = _validate(data, text)
            if checked:
                return checked
        except llm.LLMUnavailable:
            pass
    return heuristic(text)


def _validate(data, text: str):
    if not isinstance(data, dict) or not isinstance(data.get("entities"), list) or not isinstance(data.get("triples"), list):
        return None
    low = text.lower()
    ents = [e.strip() for e in data["entities"] if isinstance(e, str) and e.strip() and e.strip().lower() in low]
    triples = []
    for t in data["triples"]:
        if not (isinstance(t, list) and len(t) == 3 and all(isinstance(x, str) and x.strip() for x in t)):
            continue
        s, p, o = (x.strip() for x in t)
        if s.lower() in low and o.lower() in low and normalize(s) != normalize(o):
            triples.append((s, p[:80], o))
            for x in (s, o):
                if x not in ents:
                    ents.append(x)
    if not ents:
        return None
    return {"entities": ents[:MAX_ENTITIES], "triples": triples[:MAX_TRIPLES], "source": "llm"}
