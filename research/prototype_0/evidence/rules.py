"""Transparent, precision-first rules that select candidate evidence sentences.

The rules identify sentence *types* (an event report, a financial figure, a
legal claim, a policy action, an effective date). They do not decide whether
the statement is true, whether two documents describe the same event, or
whether any holding is exposed.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from . import RULES_VERSION
from .annotate import DATE, MONEY, TIME, EntityMatcher, annotate
from .documents import SourceDocument
from .segment import SectionIndex, sentences

INCIDENT_TERMS = r"(?:outages?|incident|disruption|crash(?:es|ed)?|cyberattack|breach|cancellations?)"
CATEGORY_RULES: dict[str, re.Pattern[str]] = {
    # A reported occurrence: a past-tense action next to an incident term, or
    # an explicit "On <date>, <actor> <verb>ed" construction.
    "event_report": re.compile(
        rf"\b(?:released|resulted in|experienced|disrupted|occurred|reverted|affected|impacted|caused)\b.{{0,160}}\b{INCIDENT_TERMS}\b"
        rf"|\b{INCIDENT_TERMS}\b.{{0,160}}\b(?:released|resulted in|experienced|disrupted|occurred|reverted|affected|impacted|caused|causing)\b"
        rf"|^On (?:{DATE.pattern}),\s.{{0,120}}?\b\w+ed\b",
        re.IGNORECASE,
    ),
    "causal_attribution": re.compile(
        r"\b\w+-caused\b|\bcaused by\b|\bresult(?:ing|ed)? (?:from|in)\b|\bas a result of\b|\bdue to\b|\bdriven by\b|\battributable to\b",
        re.IGNORECASE,
    ),
    "legal_claim": re.compile(
        r"\bfiled (?:a|an)\s+(?:[\w-]+\s+){0,3}(?:complaint|lawsuit|suit|action|motion)\b|\bclass actions?\b|\blawsuits?\b"
        r"|\blegal (?:claims|proceedings)\b|\balleging\b|\bseek(?:s|ing)\s+(?:[\w-]+\s+){0,3}damages\b|\bmotion to dismiss\b"
        r"|\bconsolidated and stayed\b",
        re.IGNORECASE,
    ),
    "financial_figure": MONEY,
    "policy_determination": re.compile(
        r"\b(?:has|have|had) determined to\b|\bdetermination to\b|\bdetermined to (?:increase|modify|exclude|add|impose|maintain)\b",
        re.IGNORECASE,
    ),
    "policy_proposal": re.compile(r"\bpropos(?:e|es|ed|ing)\b", re.IGNORECASE),
    # Organization-to-organization links. Generic mentions of "suppliers" or
    # "customers" without a named counterparty still need review.
    "relationship": re.compile(
        r"\bwholly[- ]owned subsidiary\b|\bsubsidiar(?:y|ies) of\b|\bsuppl(?:ier|ies|ied) (?:to|by)\b"
        r"|\b(?:our|its) (?:largest |major )?customers? include\b|\bjoint venture with\b",
        re.IGNORECASE,
    ),
    # A statement pinned to a clock time is timeline evidence whatever its verb.
    "timestamped_statement": TIME,
    "effective_date": re.compile(
        rf"(?:\b(?:effective|applicable|retroactive)\b.{{0,300}}\b(?:on or after|through|beginning)\b.{{0,120}}(?:{DATE.pattern})"
        rf"|^DATES:)",
        re.IGNORECASE | re.DOTALL,
    ),
}
# Sentences that only restate filing furniture are never evidence.
BOILERPLATE = re.compile(
    r"par value|Check the appropriate box|Indicate by check mark|Securities registered pursuant|"
    r"Commission File Number|IRS Employer|^Date of Report",
    re.IGNORECASE,
)
MAX_QUOTE = 1200


def claim_id(document: SourceDocument, start: int, end: int) -> str:
    """Stable for one span of one text layer, regardless of which extractor found it."""
    key = f"{document.source_sha256}:{document.text_sha256}:{start}:{end}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def make_claim(
    document: SourceDocument,
    start: int,
    end: int,
    categories: list[str],
    extractor: str,
    sections: SectionIndex,
    matcher: EntityMatcher | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    quote = document.text[start:end]
    section = sections.at(start)
    record = {
        "claim_id": claim_id(document, start, end),
        "document_id": document.document_id,
        "claim_type": "document_assertion",
        "categories": sorted(set(categories)),
        "quote": quote,
        "locator": {
            "start": start,
            "end": end,
            "page": document.page_at(start),
            "section": section["heading"] if section else None,
            "section_kind": section["kind"] if section else None,
        },
        **annotate(quote, start, section["kind"] if section else None, matcher),
        "extractors": [extractor],
        "review_state": "candidate",
        "source": document.provenance(),
    }
    if extra:
        record.update(extra)
    return record


def classify(quote: str) -> list[str]:
    if BOILERPLATE.search(quote):
        return []
    return sorted(name for name, pattern in CATEGORY_RULES.items() if pattern.search(quote))


def extract(document: SourceDocument, matcher: EntityMatcher | None = None) -> dict[str, Any]:
    sections = SectionIndex(document.text)
    claims = []
    skipped_long = 0
    spans = sentences(document.text, document.scope)
    for span in spans:
        quote = document.text[span.start:span.end]
        categories = classify(quote)
        if not categories:
            continue
        if len(quote) > MAX_QUOTE:
            skipped_long += 1
            continue
        claims.append(make_claim(document, span.start, span.end, categories, RULES_VERSION, sections, matcher))
    return {"claims": claims, "sentence_count": len(spans), "skipped_long_spans": skipped_long}
