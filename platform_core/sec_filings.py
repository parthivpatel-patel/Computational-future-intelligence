"""Point-in-time normalization of SEC submissions metadata, not filing text.

Acceptance timestamps and ticker associations are provider-reported metadata,
not verified first public availability or historical ticker mappings.
"""
from dataclasses import dataclass
from datetime import date, datetime
import json
import re

from .contracts import SourceVersion, build_source, _utc
from .sec_provider import submissions_request

NORMALIZER_VERSION = "sec-filings-v1"
_COLUMNS = ("accessionNumber", "filingDate", "reportDate",
            "acceptanceDateTime", "form", "primaryDocument")


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _bad_constant(value):
    raise ValueError("nonfinite JSON constant")


def _loads(value):
    return json.loads(value, object_pairs_hook=_unique, parse_constant=_bad_constant)


def _date(value, *, optional=False):
    if optional and value in ("", None):
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("invalid filing date")
    return date.fromisoformat(value)


def _time(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("invalid acceptance timestamp")
    return _utc(datetime.fromisoformat(value[:-1] + "+00:00"
                if value.endswith("Z") else value))


def _label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("invalid metadata label")
    return value


@dataclass(frozen=True)
class Filing:
    cik: int
    accession: str
    form: str
    filing_date: date
    report_date: date | None
    accepted_at: datetime | None
    primary_document: str | None
    source_version_id: str
    recorded_at: datetime


@dataclass(frozen=True)
class FilingIndex:
    cik: int
    issuer_name: str
    current_tickers: tuple[str, ...]
    current_exchanges: tuple[str, ...]
    filings: tuple[Filing, ...]
    has_additional_history: bool
    source_version_id: str
    recorded_at: datetime
    normalizer_version: str = NORMALIZER_VERSION


def normalize_submissions(source, *, cutoff):
    if type(source) is not SourceVersion:
        raise ValueError("expected SourceVersion")
    if source.recorded_at > _utc(cutoff) or build_source(
            source_id=source.source_id, reference=source.reference,
            raw=source.raw, text=source.text, parser_version=source.parser_version,
            available_at=source.available_at, recorded_at=source.recorded_at) != source:
        raise ValueError("invalid or unavailable source")
    identity = _loads(source.source_id)
    if (not isinstance(identity, list) or len(identity) != 2
            or identity[0] != "sec.submissions"
            or not isinstance(identity[1], str)
            or not re.fullmatch(r"[0-9]{10}", identity[1])):
        raise ValueError("invalid SEC source identity")
    cik = int(identity[1])
    if source.reference != submissions_request(cik).reference:
        raise ValueError("unexpected source endpoint")
    if source.parser_version != "utf8-v1" or source.text != source.raw.decode("utf-8"):
        raise ValueError("unexpected text layer")
    obj = _loads(source.text)
    if (not isinstance(obj, dict) or type(obj.get("cik")) not in (str, int)
            or str(obj["cik"]).lstrip("0") != str(cik)):
        raise ValueError("CIK mismatch")
    filing_group = obj.get("filings")
    if not isinstance(filing_group, dict):
        raise ValueError("missing filing group")
    recent = filing_group.get("recent")
    additional = filing_group.get("files")
    if not isinstance(recent, dict) or not isinstance(additional, list):
        raise ValueError("invalid filing collections")
    columns = [recent.get(name) for name in _COLUMNS]
    if any(not isinstance(column, list) for column in columns):
        raise ValueError("missing required filing columns")
    lengths = {len(column) for column in columns}
    if len(lengths) != 1 or len(columns[0]) > 100000:
        raise ValueError("invalid filing column lengths")
    result = []
    seen = set()
    for accession, filed, report, accepted, form, primary in zip(*columns):
        if (not isinstance(accession, str)
                or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession)
                or accession in seen):
            raise ValueError("invalid or duplicate accession")
        seen.add(accession)
        if primary in ("", None):
            primary = None
        elif (not isinstance(primary, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}", primary)):
            raise ValueError("invalid primary document filename")
        result.append(Filing(cik, accession, _label(form), _date(filed),
                             _date(report, optional=True), _time(accepted), primary,
                             source.version_id, source.recorded_at))
    tickers, exchanges = obj.get("tickers"), obj.get("exchanges")
    if not isinstance(tickers, list) or not isinstance(exchanges, list):
        raise ValueError("invalid issuer metadata")
    # The arrays are not used as a historical security identity mapping.
    return FilingIndex(cik, _label(obj.get("name")), tuple(map(_label, tickers)),
                       tuple(map(_label, exchanges)),
                       tuple(sorted(result, key=lambda row: row.accession)),
                       bool(additional), source.version_id, source.recorded_at)
