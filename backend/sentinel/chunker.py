"""Chunking, following WeKnora's splitter (internal/infrastructure/chunker):

* defaults: 512 characters per chunk, 80 characters of overlap;
* separators in priority order, applied recursively only to pieces still too large:
  paragraph, line, sentence end, space;
* protected blocks are never cut: fenced code and Markdown tables stay whole;
* heading-aware: each chunk carries its heading path ("Kickoff › Risks") as its title;
* optional parent-child: small child chunks are searched, their larger parent is given to the model.
Every chunk keeps its character offsets in the document.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

DEFAULT_SIZE = 512
DEFAULT_OVERLAP = 80
SEPARATORS = ["\n\n", "\n", "。", ". ", "? ", "! ", "; ", " "]
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$", re.M)
_PROTECTED = re.compile(r"```.*?```|(?:^\|.*\|[ \t]*\n?)+", re.S | re.M)


@dataclass
class Chunk:
    content: str
    start: int
    end: int
    title: str = ""
    children: List["Chunk"] = field(default_factory=list)


def _sections(text: str) -> List[Tuple[str, int, int]]:
    """(heading path, start, end) for each run of text under one heading."""
    marks = [(m.start(), len(m.group(1)), m.group(2).strip()) for m in _HEADING.finditer(text)]
    out: List[Tuple[str, int, int]] = []
    path: List[Tuple[int, str]] = []
    prev_start, prev_title = 0, ""
    for pos, level, name in marks:
        if pos > prev_start:
            out.append((prev_title, prev_start, pos))
        path = [p for p in path if p[0] < level] + [(level, name)]
        prev_start, prev_title = pos, " › ".join(n for _, n in path)
    out.append((prev_title, prev_start, len(text)))
    return [s for s in out if text[s[1]:s[2]].strip()]


def _split(text: str, base: int, size: int, seps: List[str]) -> List[Tuple[int, int]]:
    """Spans (absolute offsets) no longer than size where possible, cut at the highest-priority separator."""
    if len(text) <= size:
        return [(base, base + len(text))]
    for i, sep in enumerate(seps):
        if sep not in text:
            continue
        spans, pos = [], 0
        for part in text.split(sep):
            end = pos + len(part) + len(sep)
            piece = text[pos:min(end, len(text))]
            if piece:
                if len(piece) > size:
                    spans.extend(_split(piece, base + pos, size, seps[i + 1:]))
                else:
                    spans.append((base + pos, base + pos + len(piece)))
            pos = end
        return spans
    return [(base + i, base + min(i + size, len(text))) for i in range(0, len(text), size)]


def _units(text: str, start: int, end: int, size: int) -> List[Tuple[int, int]]:
    units: List[Tuple[int, int]] = []
    pos = start
    for m in _PROTECTED.finditer(text, start, end):
        if m.start() > pos:
            units += _split(text[pos:m.start()], pos, size, SEPARATORS)
        if m.end() - m.start() > size * 4:  # a huge block: keep rows/lines whole
            units += _split(text[m.start():m.end()], m.start(), size, ["\n"])
        else:
            units.append((m.start(), m.end()))
        pos = m.end()
    if pos < end:
        units += _split(text[pos:end], pos, size, SEPARATORS)
    return units


def _merge(text: str, units: List[Tuple[int, int]], size: int, overlap: int, title: str) -> List[Chunk]:
    chunks: List[Chunk] = []
    cur: List[Tuple[int, int]] = []

    def flush() -> None:
        if not cur:
            return
        s, e = cur[0][0], cur[-1][1]
        body = text[s:e].strip()
        if body:
            chunks.append(Chunk(body, s, e, title))

    for u in units:
        length = (cur[-1][1] - cur[0][0]) if cur else 0
        if cur and length + (u[1] - u[0]) > size:
            flush()
            tail: List[Tuple[int, int]] = []
            for t in reversed(cur):  # carry the last units that fit in the overlap
                if sum(b - a for a, b in tail) + (t[1] - t[0]) > overlap:
                    break
                tail.insert(0, t)
            cur = tail
        cur.append(u)
    flush()
    return chunks


def split(text: str, size: int = DEFAULT_SIZE, overlap: int = DEFAULT_OVERLAP,
          parent_child: bool = False, parent_size: Optional[int] = None) -> List[Chunk]:
    size = max(100, min(int(size), 8000))
    overlap = max(0, min(int(overlap), size // 2))
    out: List[Chunk] = []
    for title, s, e in _sections(text):
        if not parent_child:
            out += _merge(text, _units(text, s, e, size), size, overlap, title)
            continue
        psize = parent_size or size * 4
        for parent in _merge(text, _units(text, s, e, psize), psize, 0, title):
            parent.children = _merge(text, _units(text, parent.start, parent.end, size), size, size // 5, title)
            out.append(parent)
    return out
