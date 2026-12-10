"""Validated, point-in-time projections of authorized economic and equity exports.

These are read-side adapters, not authenticated HTTP clients. An operator must
bind the response to the original nonsecret request metadata when importing.
Source identity and a response digest are not proof of provider authenticity.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import re

from .contracts import SourceVersion, build_source, _utc

NORMALIZER_VERSION = "observations-v1"


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("duplicate JSON key")
        obj[k] = v
    return obj


def _bad_constant(value):
    raise ValueError("nonfinite JSON number")


def _loads(value):
    return json.loads(value, object_pairs_hook=_unique, parse_float=Decimal,
                      parse_constant=_bad_constant)


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("invalid date")
    return date.fromisoformat(value)


def _time(value):
    if not isinstance(value, str):
        raise ValueError("invalid timestamp")
    # Reject submicrosecond precision rather than silently rounding timestamps.
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        raise ValueError("unsupported timestamp format")
    return _utc(datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value))


def _decimal(value, *, string=False):
    if string:
        if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]{1,30}(?:\.[0-9]{1,20})?", value):
            raise ValueError("invalid decimal string")
        value = Decimal(value)
    elif type(value) is int:
        value = Decimal(value)
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("invalid numeric value")
    if len(value.as_tuple().digits) > 50 or abs(value.as_tuple().exponent) > 50:
        raise ValueError("numeric precision exceeds limit")
    return value


def _integer(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63-1:
        raise ValueError("invalid integer")
    return value


def _validate_source(source, cutoff, provider):
    if type(source) is not SourceVersion:
        raise ValueError("expected SourceVersion")
    if source.recorded_at > _utc(cutoff) or build_source(
            source_id=source.source_id, reference=source.reference, raw=source.raw,
            text=source.text, parser_version=source.parser_version,
            available_at=source.available_at, recorded_at=source.recorded_at) != source:
        raise ValueError("invalid or unavailable source")
    if source.parser_version != "utf8-v1" or source.text != source.raw.decode("utf-8"):
        raise ValueError("unexpected text layer")
    identity = _loads(source.source_id)
    if (not isinstance(identity, list) or len(identity) != 2 or identity[0] != provider
            or not isinstance(identity[1], str)):
        raise ValueError("invalid source identity")
    payload = _loads(source.text)
    if not isinstance(payload, dict):
        raise ValueError("invalid response object")
    return identity[1], payload


@dataclass(frozen=True)
class EconomicObservation:
    series_id: str
    observation_date: date
    vintage_start: date
    vintage_end: date
    value: Decimal | None
    source_version_id: str
    recorded_at: datetime


@dataclass(frozen=True)
class EconomicPage:
    series_id: str
    count: int
    offset: int
    limit: int
    observations: tuple[EconomicObservation, ...]
    source_version_id: str
    recorded_at: datetime
    normalizer_version: str = NORMALIZER_VERSION

    @property
    def complete(self):
        return self.offset == 0 and len(self.observations) == self.count


def normalize_fred(source, *, cutoff):
    """FRED output_type=1, units=lin; explicit series binding from import key.

    No inferred intraday release timestamp. Missing values remain None.
    A paginated page never masquerades as a complete series.
    """
    key, obj = _validate_source(source, cutoff, "fred.observations")
    plan = None
    if key.startswith("plan:"):
        from .authenticated import Plan
        plan = Plan.from_key(key)
        if plan.provider != "fred.observations":
            raise ValueError("plan provider mismatch")
        key = plan.symbol
    if not re.fullmatch(r"[A-Za-z0-9_]{1,128}", key):
        raise ValueError("invalid FRED series ID")
    if source.reference != "https://api.stlouisfed.org/fred/series/observations":
        raise ValueError("unexpected FRED endpoint")
    if obj.get("units") != "lin" or type(obj.get("output_type")) is not int or obj["output_type"] != 1:
        raise ValueError("only linear output_type=1 supported")
    count, offset, limit = (_integer(obj.get(k), minimum=1 if k == "limit" else 0)
                            for k in ("count", "offset", "limit"))
    if plan is not None and (offset != plan.offset or limit != plan.limit
            or obj.get("realtime_start") != plan.start
            or obj.get("realtime_end") != plan.end):
        raise ValueError("FRED response does not match requested page")
    rows = obj.get("observations")
    if (not isinstance(rows, list) or len(rows) > limit or len(rows) > 100000
            or offset > count or len(rows) != min(limit, count-offset)):
        raise ValueError("invalid FRED pagination")
    start, end = _date(obj.get("realtime_start")), _date(obj.get("realtime_end"))
    if start > end:
        raise ValueError("invalid response vintage range")
    result = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid observation")
        day, first, last = (_date(row.get(k)) for k in ("date","realtime_start","realtime_end"))
        if not start <= first <= last <= end or (day, first, last) in seen:
            raise ValueError("invalid or duplicate vintage")
        seen.add((day, first, last))
        value = row.get("value")
        value = None if value == "." else _decimal(value, string=True)
        result.append(EconomicObservation(key, day, first, last, value,
                                          source.version_id, source.recorded_at))
    return EconomicPage(key, count, offset, limit, tuple(sorted(
        result, key=lambda r:(r.observation_date,r.vintage_start,r.vintage_end))),
        source.version_id, source.recorded_at)


def select_vintage(pages, *, vintage_date, cutoff):
    """Select values whose declared real-time interval contains vintage_date.

    Only pages recorded by cutoff are eligible. Overlapping contradictory
    values fail closed; no interpolation or substitution of later vintages.
    Completeness of the supplied pages is the caller's responsibility.
    """
    if type(vintage_date) is not date:
        raise ValueError("expected date-only vintage")
    cutoff = _utc(cutoff)
    if vintage_date > cutoff.date():
        raise ValueError("future vintage relative to UTC cutoff")
    result = {}
    for page in pages:
        if type(page) is not EconomicPage or page.recorded_at > cutoff:
            raise ValueError("unavailable page")
        for row in page.observations:
            if row.recorded_at > cutoff or row.series_id != page.series_id:
                raise ValueError("invalid observation provenance")
            if row.vintage_start <= vintage_date <= row.vintage_end:
                key = (row.series_id, row.observation_date)
                old = result.get(key)
                if old is not None and old.value != row.value:
                    raise ValueError("conflicting vintage observations")
                if old is None or (row.recorded_at,row.source_version_id) < (
                        old.recorded_at,old.source_version_id):
                    result[key] = row
    return tuple(result[k] for k in sorted(result))


@dataclass(frozen=True)
class EquityBar:
    symbol: str
    start: datetime
    end: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    trade_count: int | None
    vwap: Decimal | None
    feed: str
    adjustment: str
    source_version_id: str
    recorded_at: datetime


@dataclass(frozen=True)
class EquityPage:
    symbol: str
    bars: tuple[EquityBar, ...]
    next_page_token: str | None
    source_version_id: str
    recorded_at: datetime
    normalizer_version: str = NORMALIZER_VERSION


def normalize_equity(source, *, cutoff):
    """Alpaca single-symbol 1Min raw IEX bars from an authorized import.

    Import key is SYMBOL:1Min:iex:raw. The response itself does not certify
    feed, timeframe or adjustment; caller must preserve the original request.
    No consolidated-market coverage or stable security identifier is implied.
    """
    key, obj = _validate_source(source, cutoff, "alpaca.bars")
    plan = None
    if key.startswith("plan:"):
        from .authenticated import Plan
        plan = Plan.from_key(key)
        if plan.provider != "alpaca.bars":
            raise ValueError("plan provider mismatch")
        key = plan.symbol + ":1Min:iex:raw"
    parts = key.split(":")
    if (len(parts) != 4 or parts[1:] != ["1Min","iex","raw"]
            or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,15}", parts[0])):
        raise ValueError("unsupported equity import identity")
    symbol = parts[0]
    if source.reference != "https://data.alpaca.markets/v2/stocks/"+symbol+"/bars":
        raise ValueError("unexpected equity endpoint")
    if obj.get("symbol") != symbol:
        raise ValueError("symbol mismatch")
    rows = obj.get("bars")
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("invalid bar collection")
    if plan is not None and len(rows) > plan.limit:
        raise ValueError("bar page exceeds requested limit")
    token = obj.get("next_page_token")
    if token is not None and (not isinstance(token, str) or not token or len(token)>4096):
        raise ValueError("invalid continuation token")
    result = []
    previous = None
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid equity bar")
        start = _time(row.get("t"))
        end = start + timedelta(minutes=1)
        if start.second or start.microsecond or end > source.recorded_at or (
                previous is not None and start <= previous):
            raise ValueError("incomplete, unordered or duplicate bar")
        if plan is not None and not _time(plan.start) <= start <= _time(plan.end):
            raise ValueError("bar outside requested interval")
        previous = start
        o,h,l,c = (_decimal(row.get(k)) for k in ("o","h","l","c"))
        if l <= 0 or not l <= min(o,c) <= max(o,c) <= h:
            raise ValueError("invalid OHLC relationship")
        volume = _integer(row.get("v"))
        n = None if row.get("n") is None else _integer(row["n"])
        vw = None if row.get("vw") is None else _decimal(row["vw"])
        if vw is not None and vw <= 0:
            raise ValueError("invalid VWAP")
        result.append(EquityBar(symbol,start,end,o,h,l,c,volume,n,vw,
                                "iex","raw",source.version_id,source.recorded_at))
    return EquityPage(symbol,tuple(result),token,source.version_id,source.recorded_at)
