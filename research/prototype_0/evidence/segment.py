"""Sentence spans and section labels over the normalized text layer."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

# A single newline separates HTML blocks; a blank line separates PDF pages,
# which a sentence may legitimately cross.
HARD_BREAK = re.compile(r"(?<!\n)\n(?!\n)")
BOUNDARY = re.compile(
    r"(?<=[.!?])[\"'\N{RIGHT DOUBLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK})]?\s+"
    r"(?=[\"(\[\N{LEFT DOUBLE QUOTATION MARK}\N{BULLET}" + chr(0xF0B7) + r"A-Z0-9])"
)
ABBREVIATIONS = {
    "inc.", "corp.", "co.", "ltd.", "llc.", "no.", "nos.", "u.s.", "u.s.c.", "c.f.r.", "a.m.", "p.m.",
    "e.g.", "i.e.", "mr.", "ms.", "mrs.", "dr.", "st.", "sec.", "vol.", "vs.", "v.", "etc.", "fig.",
    "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.", "sept.", "sep.", "oct.", "nov.", "dec.",
    "l.p.", "n.a.", "s.a.", "ph.d.", "approx.", "art.", "para.", "seq.",
}
MAX_SPAN = 1200
BULLETS = set("\N{BULLET}\N{BLACK CIRCLE}\N{BLACK SMALL SQUARE}\N{WHITE BULLET}\N{MIDDLE DOT}\N{BULLET OPERATOR}") | {chr(0xF0B7)}

SECTION_PATTERNS = [
    # 10-K / 8-K item headings, in either case, e.g. "Item 1A. Risk Factors", "ITEM 3. LEGAL PROCEEDINGS".
    re.compile(r"\b(?:Item|ITEM)\s+\d{1,2}[A-C]?\.(?:\d{2})?\s+[A-Z][A-Za-z'\N{RIGHT SINGLE QUOTATION MARK},&\- ]{2,80}?(?=\.|\s{2}|\n|\s+\d|$| [A-Z][a-z]+ [a-z])"),
    re.compile(r"(?m)^(?:Forward-Looking Statements|Risk Factors|SIGNATURES|Notes to Consolidated Financial Statements)\b"),
    # Federal Register preamble captions.
    re.compile(r"\b(?:AGENCY|ACTION|SUMMARY|DATES|ADDRESSES|FOR FURTHER INFORMATION CONTACT|SUPPLEMENTARY INFORMATION):"),
    re.compile(r"\bAnnex(?: [A-Z])?\b(?=\s+(?:Effective|1\.))"),
]
SECTION_KINDS = [
    ("risk_factors", re.compile(r"risk factors", re.I)),
    ("forward_looking", re.compile(r"forward-looking", re.I)),
    ("legal_proceedings", re.compile(r"legal proceedings", re.I)),
    ("financial_statements", re.compile(r"financial statements|notes to consolidated", re.I)),
    ("mdna", re.compile(r"management.s discussion", re.I)),
    ("dates", re.compile(r"^DATES$")),
    ("summary", re.compile(r"^SUMMARY$")),
    ("annex", re.compile(r"^Annex")),
    ("other_events", re.compile(r"other events|regulation fd", re.I)),
    ("signatures", re.compile(r"^SIGNATURES")),
]


@dataclass(frozen=True)
class Span:
    start: int
    end: int


def _is_abbreviation(text: str, boundary: int) -> bool:
    token_start = max(text.rfind(" ", 0, boundary), text.rfind("\n", 0, boundary)) + 1
    token = text[token_start:boundary].lstrip("(\"'").lower()
    # Single capital initials ("J. Smith") and listed abbreviations.
    return token in ABBREVIATIONS or bool(re.fullmatch(r"[a-z]\.", token))


def _split_long(text: str, start: int, end: int) -> list[Span]:
    """Split run-on spans (annex lists, tables) at semicolons."""
    if end - start <= MAX_SPAN:
        return [Span(start, end)]
    spans = []
    cursor = start
    for match in re.finditer(r";\s+", text[start:end]):
        cut = start + match.start() + 1
        if cut - cursor >= 40:
            spans.append(Span(cursor, cut))
            cursor = start + match.end()
    spans.append(Span(cursor, end))
    return spans


def sentences(text: str, scope: tuple[int, int] | None = None) -> list[Span]:
    """Return sentence spans whose offsets index directly into ``text``."""
    lo, hi = scope or (0, len(text))
    spans: list[Span] = []
    block_start = lo
    breaks = [m.start() for m in HARD_BREAK.finditer(text, lo, hi)] + [hi]
    for block_end in breaks:
        cursor = block_start
        for match in BOUNDARY.finditer(text, block_start, block_end):
            boundary = match.start()
            if _is_abbreviation(text, boundary):
                continue
            # Keep a closing quote or parenthesis with its sentence.
            cut = boundary + len(match.group(0).rstrip()) if match.group(0).strip() else boundary
            spans.extend(_split_long(text, cursor, cut))
            cursor = match.end()
        spans.extend(_split_long(text, cursor, block_end))
        block_start = block_end + 1
    cleaned = []
    for span in spans:
        start, end = span.start, span.end
        while start < end and (text[start].isspace() or text[start] in BULLETS):
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if end > start:
            cleaned.append(Span(start, end))
    return cleaned


class SectionIndex:
    """Map an offset to the most recent heading before it."""

    def __init__(self, text: str) -> None:
        found = {}
        for pattern in SECTION_PATTERNS:
            for match in pattern.finditer(text):
                found[match.start()] = re.sub(r"\s+", " ", match.group(0)).strip().rstrip(":")
        self.starts = sorted(found)
        self.labels = [found[start] for start in self.starts]

    def at(self, offset: int) -> dict[str, str] | None:
        index = bisect_right(self.starts, offset) - 1
        if index < 0:
            return None
        label = self.labels[index]
        kind = next((name for name, pattern in SECTION_KINDS if pattern.search(label)), "other")
        return {"heading": label, "kind": kind}
