"""Load original source bytes and convert them to an offset-stable text layer.

Every offset produced elsewhere in the package refers to the normalized text
returned here, and the SHA-256 of that text is recorded next to the SHA-256 of
the original bytes. Changing normalization therefore changes ``text_sha256``,
which makes stale offsets detectable rather than silently wrong.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Any

from . import PARSER_VERSION

BLOCK_TAGS = {
    "p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6",
    "table", "section", "article", "header", "footer", "title", "td", "th",
}
SKIPPED_TAGS = {"script", "style", "head", "ix:header"}
VOID_TAGS = {"br", "hr", "img", "meta", "link", "input", "col", "area", "base", "wbr"}
PAGE_FURNITURE = [
    re.compile(r"^VerDate "),                                   # GPO typesetting slug
    re.compile(r"Jkt \d+ PO \d+ Frm \d+"),
    re.compile(r"^\d{5,6} Federal Register / Vol\."),           # running header, page number first
    re.compile(r"^Federal Register / Vol\. .* / \w+( \d{5,6})?$"),
    re.compile(r"^\S+ on DSK\w+ with \w+$"),                    # GPO sidebar code
    re.compile(r"^\d{1,4}$"),                                   # bare page number
]
# Federal Register PDFs include the end of the preceding notice and the start of
# the next one. Each notice ends with this marker.
FR_DOC_MARKER = re.compile(r"\[FR Doc\.\s*(\d{4})\s*[-\u2010-\u2015]\s*(\d{5})\s+Filed[^\]]*\]")
FR_NUMBER_IN_URL = re.compile(r"/(\d{4})-(\d{5})\.pdf$")
BILLING_CODE = re.compile(r"\s*BILLING CODE [\w\u2010-\u2015-]+\s*")


@dataclass
class SourceDocument:
    document_id: str
    metadata: dict[str, Any]
    source_sha256: str
    text: str
    # (start, end, 1-based page number) for PDFs; empty for HTML.
    pages: list[tuple[int, int, int]] = field(default_factory=list)
    # Character range that belongs to this document. Federal Register PDFs
    # carry neighbouring notices that must not be attributed to this source.
    scope: tuple[int, int] | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def text_sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def page_at(self, offset: int) -> int | None:
        for start, end, number in self.pages:
            if start <= offset < end:
                return number
        return None

    def in_scope(self, start: int, end: int) -> bool:
        return self.scope is None or (self.scope[0] <= start and end <= self.scope[1])

    def provenance(self) -> dict[str, Any]:
        meta = self.metadata
        return {
            "document_id": self.document_id,
            "title": meta.get("title"),
            "publisher": meta.get("publisher"),
            "url": meta.get("url"),
            "filing_date": meta.get("filing_date") or meta.get("publication_date"),
            "accepted_at": meta.get("accepted_at"),
            "retrieved_at": meta.get("retrieved_at"),
            "source_sha256": self.source_sha256,
            "text_sha256": self.text_sha256,
            "parser_version": PARSER_VERSION,
            "rights_review": meta.get("rights_review", "unknown"),
        }


class _TextCollector(HTMLParser):
    """Collect visible text, starting a new line at block-level elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        # Open elements with a flag recording whether their content is invisible.
        self.stack: list[tuple[str, bool]] = []

    def _invisible(self) -> bool:
        return bool(self.stack) and self.stack[-1][1]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag in VOID_TAGS:
            return
        style = (dict(attrs).get("style") or "").replace(" ", "").lower()
        hidden = tag in SKIPPED_TAGS or "display:none" in style
        self.stack.append((tag, hidden or self._invisible()))

    def handle_endtag(self, tag: str) -> None:
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        # Tolerate unclosed children: pop back to the matching element.
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data: str) -> None:
        # Source newlines inside an element are ordinary whitespace in HTML.
        if not self._invisible():
            self.parts.append(re.sub(r"\s+", " ", data))


def normalize_lines(raw: str) -> str:
    """Collapse whitespace within lines and drop empty lines.

    Characters are otherwise kept verbatim (curly quotes, dashes) so that quotes
    can be compared with the original rendering.
    """
    lines = []
    for line in raw.replace("\r", "\n").split("\n"):
        line = re.sub(r"[ \t\f\v\N{NO-BREAK SPACE}\N{THIN SPACE}\N{ZERO WIDTH SPACE}]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def html_to_text(data: bytes) -> str:
    collector = _TextCollector()
    collector.feed(data.decode("utf-8", errors="replace"))
    collector.close()
    return normalize_lines("".join(collector.parts))


def running_headers(page_texts: list[str], edge: int = 3) -> set[str]:
    """Short lines repeated at the top or bottom of many pages.

    Extraction order varies, so a running header may come out as the first or
    the last lines of a page; both edges are checked.
    """
    if len(page_texts) < 5:
        return set()
    counts: dict[str, int] = {}
    for page_text in page_texts:
        lines = normalize_lines(page_text).split("\n")
        for line in set(lines[:edge] + lines[-edge:]):
            if 0 < len(line) <= 80:
                counts[line] = counts.get(line, 0) + 1
    threshold = max(3, len(page_texts) // 5)
    return {line for line, count in counts.items() if count >= threshold}


def join_pdf_lines(page_text: str, headers: set[str] = frozenset()) -> str:
    """Join visually wrapped PDF lines into running text.

    A trailing hyphen is kept and joined without a space ("lithium-" + "ion").
    That preserves the source characters at the cost of occasional split words
    such as "consump-tion"; dictionary-based de-hyphenation is not attempted.
    Print furniture (running headers, typesetting slugs, bare page numbers) is
    dropped so it cannot split a sentence; the text hash records the result.
    """
    raw = normalize_lines(page_text).split("\n")
    edges = set(range(3)) | set(range(len(raw) - 3, len(raw)))
    lines = [
        line.strip() for index, line in enumerate(raw)
        if not any(pattern.search(line) for pattern in PAGE_FURNITURE)
        and not (index in edges and line in headers)
    ]
    out = ""
    for line in lines:
        if not out:
            out = line
        elif out.endswith("-") and not out.endswith(" -"):
            out += line
        else:
            out += " " + line
    return out


def assemble_pages(page_texts: list[str]) -> tuple[str, list[tuple[int, int, int]]]:
    """Concatenate pages with a blank line and record each page's offsets."""
    text = ""
    pages = []
    headers = running_headers(page_texts)
    for number, page_text in enumerate(page_texts, start=1):
        joined = join_pdf_lines(page_text, headers)
        if text:
            text += "\n\n"
        start = len(text)
        text += joined
        pages.append((start, len(text), number))
    return text, pages


def pdf_to_text(data: bytes) -> tuple[str, list[tuple[int, int, int]]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise RuntimeError("PDF parsing requires pypdf: pip install -r requirements-extract.txt") from exc
    # pypdf logs font-encoding notices for every symbol font; they are not errors.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    reader = PdfReader(BytesIO(data))
    return assemble_pages([page.extract_text() or "" for page in reader.pages])


def federal_register_scope(text: str, url: str | None) -> tuple[tuple[int, int] | None, list[str]]:
    """Locate the notice named in the URL among neighbouring notices."""
    match = FR_NUMBER_IN_URL.search(url or "")
    if not match:
        return None, []
    wanted = (match.group(1), match.group(2))
    markers = list(FR_DOC_MARKER.finditer(text))
    for index, marker in enumerate(markers):
        if (marker.group(1), marker.group(2)) == wanted:
            start = markers[index - 1].end() if index else 0
            billing = BILLING_CODE.match(text, start)
            if billing:
                start = billing.end()
            return (start, marker.end()), []
    return None, [f"Federal Register marker for {wanted[0]}-{wanted[1]} not found; whole file kept in scope"]


def load_document(path: Path, metadata: dict[str, Any] | None = None) -> SourceDocument:
    """Read a stored source file and its retrieval metadata."""
    data = path.read_bytes()
    if metadata is None:
        meta_path = path.with_name(path.name + ".metadata.json")
        metadata = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    digest = hashlib.sha256(data).hexdigest()
    warnings = []
    recorded = metadata.get("sha256")
    if recorded and recorded != digest:
        raise ValueError(f"{path.name}: bytes do not match the recorded SHA-256")
    if not recorded:
        warnings.append("No recorded SHA-256 in metadata; provenance relies on this run's digest")

    kind = metadata.get("format") or path.suffix.lstrip(".").lower()
    pages: list[tuple[int, int, int]] = []
    if kind == "pdf":
        text, pages = pdf_to_text(data)
    elif kind in {"html", "htm"}:
        text = html_to_text(data)
    else:
        raise ValueError(f"{path.name}: unsupported format {kind!r}")

    scope, scope_warnings = federal_register_scope(text, metadata.get("url")) if kind == "pdf" else (None, [])
    warnings.extend(scope_warnings)
    empty = [number for start, end, number in pages if start == end]
    if empty:
        warnings.append(f"{len(empty)} PDF page(s) produced no text (image-only pages need OCR): {empty[:10]}")
    return SourceDocument(
        document_id=metadata.get("id") or path.stem,
        metadata=metadata,
        source_sha256=digest,
        text=text,
        pages=pages,
        scope=scope,
        warnings=warnings,
    )


def discover(folder: Path) -> list[Path]:
    """Return source files that have a metadata sidecar, in a stable order."""
    return sorted(
        path for path in folder.iterdir()
        if path.suffix.lower() in {".html", ".htm", ".pdf"}
        and path.with_name(path.name + ".metadata.json").exists()
    )
