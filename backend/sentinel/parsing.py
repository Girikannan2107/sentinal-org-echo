"""Document readers (WeKnora's docreader formats that work without OCR): PDF, Word, PowerPoint, Excel,
CSV, Markdown, text, HTML, JSON and e-mail. Output is plain text with Markdown headings where the
source has structure, so the heading-aware chunker can keep sections together."""
from __future__ import annotations

import csv
import email
import io
import json
from email import policy
from typing import Tuple

MAX_PDF_PAGES = 500
TYPES = {"pdf", "docx", "pptx", "xlsx", "csv", "md", "markdown", "txt", "html", "htm", "json", "eml"}


class ParseError(ValueError):
    pass


def kind_of(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in TYPES:
        raise ParseError(f"'.{ext}' files are not supported. Supported: {', '.join(sorted(TYPES))}")
    return {"markdown": "md", "htm": "html"}.get(ext, ext)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def parse(filename: str, data: bytes) -> Tuple[str, int]:
    """Returns (text, pages). Raises ParseError with a message safe to show the user."""
    kind = kind_of(filename)
    try:
        text, pages = _PARSERS[kind](data)
    except ParseError:
        raise
    except Exception as exc:  # noqa: BLE001 — every library raises its own types
        raise ParseError(f"could not read this {kind.upper()} file ({type(exc).__name__})") from None
    text = text.replace("\x00", "").strip()
    if not text:
        raise ParseError("no text was found in this file (scanned images need OCR, which is not enabled)")
    return text, pages


def _pdf(data: bytes) -> Tuple[str, int]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    n = len(reader.pages)
    if n > MAX_PDF_PAGES:
        raise ParseError(f"this PDF has {n} pages; the limit is {MAX_PDF_PAGES}")
    parts = []
    for i, page in enumerate(reader.pages, 1):
        t = (page.extract_text() or "").strip()
        if t:
            parts.append(f"## Page {i}\n\n{t}")
    return "\n\n".join(parts), n


def _docx(data: bytes) -> Tuple[str, int]:
    import docx

    d = docx.Document(io.BytesIO(data))
    out = []
    for p in d.paragraphs:
        t = p.text.strip()
        if not t:
            continue
        style = (p.style.name or "").lower() if p.style is not None else ""
        if style.startswith("heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "2"
            out.append("#" * min(int(level) + 1, 6) + " " + t)
        else:
            out.append(t)
    for table in d.tables:
        out.append(_md_table([[c.text.strip() for c in row.cells] for row in table.rows]))
    return "\n\n".join(out), 0


def _pptx(data: bytes) -> Tuple[str, int]:
    from pptx import Presentation

    pres = Presentation(io.BytesIO(data))
    out = []
    for i, slide in enumerate(pres.slides, 1):
        texts = [sh.text_frame.text.strip() for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
        if texts:
            out.append(f"## Slide {i}\n\n" + "\n".join(texts))
    return "\n\n".join(out), len(pres.slides)


def _xlsx(data: bytes) -> Tuple[str, int]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = [["" if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(c.strip() for c in r)][:2000]
        if rows:
            out.append(f"## Sheet {ws.title}\n\n" + _md_table(rows))
    return "\n\n".join(out), len(wb.worksheets)


def _csv(data: bytes) -> Tuple[str, int]:
    rows = [r for r in csv.reader(io.StringIO(_decode(data))) if any(c.strip() for c in r)][:5000]
    return _md_table(rows), 0


def _md_table(rows) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [list(r) + [""] * (width - len(r)) for r in rows]
    clean = [[c.replace("|", "/").replace("\n", " ") for c in r] for r in rows]
    head = "| " + " | ".join(clean[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in clean[1:]]
    return "\n".join([head, sep, *body])


def _text(data: bytes) -> Tuple[str, int]:
    return _decode(data), 0


def _html(data: bytes) -> Tuple[str, int]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(_decode(data), "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
        tag.decompose()
    out = []
    title = soup.title.get_text(strip=True) if soup.title else ""
    if title:
        out.append(f"# {title}")
    for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "td"]):
        t = el.get_text(" ", strip=True)
        if not t:
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            out.append("#" * (int(el.name[1]) + 1) + " " + t)
        elif el.name == "li":
            out.append(f"- {t}")
        else:
            out.append(t)
    return "\n\n".join(out), 0


def _json(data: bytes) -> Tuple[str, int]:
    return json.dumps(json.loads(_decode(data)), indent=1, ensure_ascii=False), 0


def _eml(data: bytes) -> Tuple[str, int]:
    msg = email.message_from_bytes(data, policy=policy.default)
    head = "\n".join(f"{k}: {msg[k]}" for k in ("Subject", "From", "To", "Date") if msg[k])
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body is not None else ""
    if body is not None and body.get_content_type() == "text/html":
        text = _html(text.encode())[0]
    return f"{head}\n\n{text}", 0


_PARSERS = {"pdf": _pdf, "docx": _docx, "pptx": _pptx, "xlsx": _xlsx, "csv": _csv, "md": _text, "txt": _text,
            "html": _html, "json": _json, "eml": _eml}
