"""Deterministic field extraction from a verified quote.

Both extractors (rules and LLM) only choose spans. Dates, times, amounts,
qualifiers and entity mentions are always computed here from the exact source
characters, so a model cannot introduce a number or a date that is not in the
quote.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

MONTHS = {
    name: number for number, name in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"], start=1)
}
MONTH_NAMES = "|".join(name.capitalize() for name in MONTHS)
DATE = re.compile(rf"\b({MONTH_NAMES})\s+(\d{{1,2}}),\s+(\d{{4}})\b")
# "July 19" without a year: kept, but never normalized to a full date.
PARTIAL_DATE = re.compile(rf"\b({MONTH_NAMES})\s+(\d{{1,2}})\b(?!,\s+\d{{4}})")
TIME = re.compile(
    r"\b(\d{1,2}):(\d{2})\s*(a\.m\.|p\.m\.)?\s*"
    r"(UTC|GMT|EST|EDT|ET|eastern standard time|eastern daylight time|eastern time)\b",
    re.IGNORECASE,
)
MONEY = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:\s+(thousand|million|billion|trillion))?\b")
PERCENT = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:percent\b|%)")
TABLE_SCALE = re.compile(r"\(\s*in (thousands|millions|billions)\b", re.IGNORECASE)
SCALE = {None: 1, "thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}

QUALIFIERS = {
    "negated": re.compile(r"\b(?:not|no|never|neither|nor|without)\b", re.I),
    "estimated": re.compile(r"\bestimat\w*", re.I),
    "approximate": re.compile(r"\b(?:approximately|about|around|roughly|nearly)\b", re.I),
    "lower_bound": re.compile(r"\b(?:at least|no less than|more than|in excess of)\b", re.I),
    "forward_looking": re.compile(r"\b(?:will|expects?|expected|anticipat\w+|intends?|plans?|believes?|may|could|might|would|should)\b", re.I),
    "conditional": re.compile(r"\b(?:if|unless|subject to|provided that|in the event)\b", re.I),
    "alleged": re.compile(r"\b(?:alleg\w+|purported\w*|claims? against|pursuing legal claims|seek(?:s|ing)? (?:\w+ ){0,3}damages)\b", re.I),
    "proposed": re.compile(r"\bpropos\w+", re.I),
    "retroactive": re.compile(r"\bretroactiv\w+", re.I),
}
TZ_OFFSETS = {"utc": 0, "gmt": 0, "est": -5, "eastern standard time": -5, "edt": -4, "eastern daylight time": -4}


def _us_dst(moment: datetime) -> bool:
    """U.S. daylight saving time (rules in force since 2007), for a local wall time."""
    year = moment.year
    march = date(year, 3, 1)
    start = march + timedelta(days=(6 - march.weekday()) % 7 + 7)      # second Sunday
    november = date(year, 11, 1)
    end = november + timedelta(days=(6 - november.weekday()) % 7)      # first Sunday
    local = moment.replace(tzinfo=None)
    return datetime(year, 3, start.day, 2) <= local < datetime(year, 11, end.day, 2)


def dates(text: str, base: int = 0) -> list[dict[str, Any]]:
    found = []
    for match in DATE.finditer(text):
        month, day, year = MONTHS[match.group(1).lower()], int(match.group(2)), int(match.group(3))
        try:
            value = date(year, month, day).isoformat()
        except ValueError:
            value = None
        found.append({"text": match.group(0), "start": base + match.start(), "end": base + match.end(),
                      "value": value, "precision": "day" if value else "invalid"})
    for match in PARTIAL_DATE.finditer(text):
        if any(d["start"] - base <= match.start() < d["end"] - base for d in found):
            continue
        found.append({"text": match.group(0), "start": base + match.start(), "end": base + match.end(),
                      "value": None, "precision": "month_day_without_year"})
    return sorted(found, key=lambda item: item["start"])


def times(text: str, sentence_dates: list[dict[str, Any]], base: int = 0) -> list[dict[str, Any]]:
    """Normalize clock times; pair with the sentence's only full date, if any.

    A time zone label that contradicts the calendar (e.g. "eastern daylight
    time" on January 1) is reported and left unresolved rather than guessed.
    """
    full = {d["value"] for d in sentence_dates if d["value"]}
    day = date.fromisoformat(full.pop()) if len(full) == 1 else None
    found = []
    for match in TIME.finditer(text):
        hour, minute = int(match.group(1)), int(match.group(2))
        meridiem = (match.group(3) or "").lower()
        if meridiem == "p.m." and hour != 12:
            hour += 12
        elif meridiem == "a.m." and hour == 12:
            hour = 0
        label = match.group(4).lower()
        item: dict[str, Any] = {
            "text": match.group(0), "start": base + match.start(), "end": base + match.end(),
            "local_time": f"{hour:02d}:{minute:02d}", "tz_label": match.group(4),
            "date": day.isoformat() if day else None, "timestamp": None, "warnings": [],
        }
        if hour > 23 or minute > 59:
            item["warnings"].append("invalid_clock_time")
            found.append(item)
            continue
        if day is None:
            item["warnings"].append("no_unique_full_date_in_sentence")
        else:
            wall = datetime(day.year, day.month, day.day, hour, minute)
            if label in {"et", "eastern time"}:
                offset = -4 if _us_dst(wall) else -5
                item["warnings"].append("offset_inferred_from_calendar")
            else:
                offset = TZ_OFFSETS[label]
                if label != "utc" and label != "gmt" and (offset == -4) != _us_dst(wall):
                    item["warnings"].append("tz_label_contradicts_calendar")
                    item["candidates"] = [
                        wall.replace(tzinfo=timezone(timedelta(hours=h))).isoformat() for h in (-5, -4)
                    ]
                    offset = None
            if offset is not None:
                item["timestamp"] = wall.replace(tzinfo=timezone(timedelta(hours=offset))).isoformat()
        found.append(item)
    return found


def amounts(text: str, base: int = 0) -> list[dict[str, Any]]:
    """Dollar amounts and percentages as written.

    A table caption such as "(in thousands)" is reported on each amount but
    never applied: whether a given figure sits under that caption needs the
    table layout, which flattened text does not preserve.
    """
    found = []
    table_scale = TABLE_SCALE.search(text)
    for match in MONEY.finditer(text):
        number = match.group(1).replace(",", "")
        scale = (match.group(2) or "").lower() or None
        value = float(number) * SCALE[scale]
        item = {"text": match.group(0), "start": base + match.start(), "end": base + match.end(),
                "currency": "USD", "value": int(value) if value.is_integer() else value}
        if table_scale and scale is None:
            item["warnings"] = [f"table_caption_in_{table_scale.group(1).lower()}_not_applied"]
        found.append(item)
    for match in PERCENT.finditer(text):
        found.append({"text": match.group(0), "start": base + match.start(), "end": base + match.end(),
                      "unit": "percent", "value": float(match.group(1))})
    return sorted(found, key=lambda item: item["start"])


def qualifiers(text: str, section_kind: str | None = None) -> list[str]:
    found = {name for name, pattern in QUALIFIERS.items() if pattern.search(text)}
    if section_kind in {"risk_factors", "forward_looking"}:
        found.add("general_risk_context")
    return sorted(found)


class EntityMatcher:
    """Match registry names and aliases; never resolve by fuzzy similarity.

    A surface form shared by several registry entries (a bare "CrowdStrike"
    may be the registrant or its operating subsidiary) is reported as
    ambiguous with every candidate instead of choosing one.
    """

    def __init__(self, registry: list[dict[str, Any]]) -> None:
        forms: dict[str, list[tuple[str, str]]] = {}
        for entity in registry:
            forms.setdefault(entity["legal_name"], []).append((entity["entity_id"], "exact_legal_name"))
            for alias in entity.get("aliases", []):
                forms.setdefault(alias["text"], []).append((entity["entity_id"], alias["kind"]))
        # Longest forms first so "CrowdStrike Holdings, Inc." wins over "CrowdStrike".
        self.forms = sorted(forms.items(), key=lambda item: -len(item[0]))
        self.patterns = [
            (re.compile(r"(?<![\w-])" + re.escape(form) + r"(?![\w])"), candidates)
            for form, candidates in self.forms
        ]

    def find(self, text: str, base: int = 0) -> list[dict[str, Any]]:
        taken: list[tuple[int, int]] = []
        found = []
        for pattern, candidates in self.patterns:
            for match in pattern.finditer(text):
                if any(s < match.end() and match.start() < e for s, e in taken):
                    continue
                taken.append((match.start(), match.end()))
                ids = sorted({entity_id for entity_id, _ in candidates})
                kinds = sorted({kind for _, kind in candidates})
                found.append({
                    "text": match.group(0), "start": base + match.start(), "end": base + match.end(),
                    "entity_id": ids[0] if len(ids) == 1 else None,
                    "candidates": ids,
                    "match": "ambiguous" if len(ids) > 1 else kinds[0],
                })
        return sorted(found, key=lambda item: item["start"])


def annotate(quote: str, start: int, section_kind: str | None, matcher: EntityMatcher | None) -> dict[str, Any]:
    sentence_dates = dates(quote, start)
    return {
        "qualifiers": qualifiers(quote, section_kind),
        "dates": sentence_dates,
        "times": times(quote, sentence_dates, start),
        "amounts": amounts(quote, start),
        "entities": matcher.find(quote, start) if matcher else [],
    }
