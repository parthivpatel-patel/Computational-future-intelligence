"""Small, offline trust-core reference implementation.

Records are assertions, not verified facts. All offsets use Unicode code points
in the exact supplied text layer. No provider SDK or research module is imported.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re

SCHEMA_VERSION = 1


def _required(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonempty text")
    return value


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("an offset-aware datetime is required")
    return value.astimezone(timezone.utc)


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _id(kind, *parts):
    payload = json.dumps([SCHEMA_VERSION, kind, *parts], ensure_ascii=False,
                         separators=(",", ":"), allow_nan=False)
    return f"{kind}:{_hash(payload.encode('utf-8'))}"


def _categories(values):
    if isinstance(values, str):
        raise ValueError("categories must be a collection")
    items = tuple(values)
    if not items or any(not isinstance(x, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\\.[a-z][a-z0-9_]*)*", x) for x in items):
        raise ValueError("invalid category")
    return tuple(sorted(set(items)))


@dataclass(frozen=True)
class SourceVersion:
    version_id: str
    source_id: str
    reference: str
    raw: bytes
    text: str
    raw_sha256: str
    text_sha256: str
    parser_version: str
    available_at: datetime
    recorded_at: datetime


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    source_version_id: str
    start: int
    end: int
    quote: str
    categories: tuple[str, ...]
    recorded_at: datetime
    state: str = "candidate"


@dataclass(frozen=True)
class EventProposal:
    event_id: str
    category: str
    evidence_ids: tuple[str, ...]
    recorded_at: datetime
    occurred_at: datetime | None = None
    state: str = "proposed"


class Ledger:
    """In-memory, single-writer reference store; not a production database.

    IDs identify immutable content. Conflicting re-registration is rejected.
    Recording time is explicit, so replay never uses evidence created later.
    """
    def __init__(self):
        self._sources = {}
        self._evidence = {}
        self._events = {}

    @staticmethod
    def _put(records, key, value):
        old = records.get(key)
        if old is not None and old != value:
            raise ValueError("immutable record conflict")
        records[key] = value
        return value

    def add_source(self, *, source_id, reference, raw, text, parser_version,
                   available_at, recorded_at):
        for value, name in ((source_id, "source_id"), (reference, "reference"),
                            (parser_version, "parser_version")):
            _required(value, name)
        if not isinstance(raw, bytes) or not raw:
            raise ValueError("original bytes required")
        _required(text, "text")
        available, recorded = _utc(available_at), _utc(recorded_at)
        if recorded < available:
            raise ValueError("recorded_at precedes availability")
        raw_hash, text_hash = _hash(raw), _hash(text.encode("utf-8"))
        version = _id("source", source_id, raw_hash, text_hash, parser_version)
        record = SourceVersion(version, source_id, reference, raw, text,
                               raw_hash, text_hash, parser_version, available, recorded)
        return self._put(self._sources, version, record)

    def add_evidence(self, *, source_version_id, start, end, quote, categories,
                     recorded_at):
        source = self._sources.get(source_version_id)
        if source is None:
            raise ValueError("unknown source version")
        if type(start) is not int or type(end) is not int or not (
                0 <= start < end <= len(source.text)):
            raise ValueError("invalid text span")
        _required(quote, "quote")
        if source.text[start:end] != quote:
            raise ValueError("quote does not match source span")
        recorded = _utc(recorded_at)
        if recorded < source.recorded_at:
            raise ValueError("evidence predates source registration")
        tags = _categories(categories)
        eid = _id("evidence", source_version_id, start, end)
        record = Evidence(eid, source_version_id, start, end, quote, tags, recorded)
        return self._put(self._evidence, eid, record)

    def propose_event(self, *, category, evidence_ids, recorded_at, occurred_at=None):
        category, = _categories((category,))
        if isinstance(evidence_ids, str):
            raise ValueError("evidence_ids must be a collection")
        ids = tuple(sorted(set(evidence_ids)))
        if not ids:
            raise ValueError("event requires evidence")
        recorded = _utc(recorded_at)
        for eid in ids:
            evidence = self._evidence.get(eid)
            if evidence is None or evidence.recorded_at > recorded:
                raise ValueError("evidence unavailable at event recording time")
        occurred = None if occurred_at is None else _utc(occurred_at)
        eid = _id("event", category, ids, None if occurred is None else occurred.isoformat())
        record = EventProposal(eid, category, ids, recorded, occurred)
        return self._put(self._events, eid, record)

    def sources_as_of(self, cutoff):
        cutoff = _utc(cutoff)
        return tuple(v for _, v in sorted(self._sources.items())
                     if v.recorded_at <= cutoff and v.available_at <= cutoff)

    def evidence_as_of(self, cutoff):
        cutoff = _utc(cutoff)
        return tuple(v for _, v in sorted(self._evidence.items())
                     if v.recorded_at <= cutoff)

    def events_as_of(self, cutoff):
        cutoff = _utc(cutoff)
        return tuple(v for _, v in sorted(self._events.items())
                     if v.recorded_at <= cutoff)
