"""Read-only market metadata and quoted-price snapshots.

No orders, account access, credentials, trading recommendations or contract
equivalence inference. Prices are provider observations, not forecasts.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import json
import re

from .contracts import SourceVersion, build_source, _utc
from .ingestion import Payload, ProviderError, Request
from .provider_control import ProviderControl
from .supervised_transport import SupervisedHTTPSGet
from .transport import Endpoint, Throttled

NORMALIZER_VERSION = "prediction-snapshot-v1"


def _endpoint(provider, key):
    if provider == "kalshi.market":
        if not isinstance(key, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,199}", key):
            raise ValueError("invalid Kalshi ticker")
        return Endpoint("external-api.kalshi.com", "/trade-api/v2/markets/" + key)
    if provider == "polymarket.market":
        if not isinstance(key, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", key):
            raise ValueError("invalid Polymarket market id")
        return Endpoint("gamma-api.polymarket.com", "/markets/" + key)
    raise ValueError("unknown prediction market provider")


def market_request(provider, key):
    return Request(provider, key, _endpoint(provider, key).url)


def _unique_object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate JSON key")
        out[k] = v
    return out


def _reject_constant(value):
    raise ValueError("nonfinite JSON number")


def _json(value):
    return json.loads(value, object_pairs_hook=_unique_object,
                      parse_float=Decimal, parse_constant=_reject_constant)


def _text(value, *, optional=False):
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 100000:
        raise ValueError("invalid contract text")
    return value


def _price(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|1)(?:\.[0-9]{1,12})?", value):
        raise ValueError("invalid decimal price")
    result = Decimal(value)
    if not Decimal(0) <= result <= Decimal(1):
        raise ValueError("price out of range")
    return result


def _timestamp(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("invalid timestamp")
    # Python 3.10 does not accept trailing Z in fromisoformat.
    return _utc(datetime.fromisoformat(value.removesuffix("Z") + "+00:00"
               if value.endswith("Z") else value))


@dataclass(frozen=True)
class OutcomePrice:
    label: str
    reported_price: Decimal | None = None
    bid: Decimal | None = None
    ask: Decimal | None = None


@dataclass(frozen=True)
class MarketSnapshot:
    provider: str
    market_id: str
    event_or_condition_id: str
    title: str
    rules: tuple[str, ...]
    resolution_source: str | None
    status: str | None
    active: bool | None
    closed: bool | None
    closes_or_ends_at: datetime | None
    provider_updated_at: datetime | None
    outcomes: tuple[OutcomePrice, ...]
    source_version_id: str
    recorded_at: datetime
    normalizer_version: str = NORMALIZER_VERSION


def _array(value):
    # Gamma documents these arrays as JSON-encoded strings.
    if not isinstance(value, str):
        raise ValueError("expected encoded array")
    result = _json(value)
    if not isinstance(result, list):
        raise ValueError("invalid array")
    return result


def _bool(value):
    if value is None or type(value) is bool:
        return value
    raise ValueError("invalid status flag")


def _decode(provider, key, raw):
    obj = _json(raw.decode("utf-8", errors="strict"))
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    if provider == "kalshi.market":
        m = obj.get("market")
        if not isinstance(m, dict) or m.get("ticker") != key or m.get("market_type") != "binary":
            raise ValueError("market identity or type mismatch")
        bid, ask = _price(m.get("yes_bid_dollars")), _price(m.get("yes_ask_dollars"))
        nb, na = _price(m.get("no_bid_dollars")), _price(m.get("no_ask_dollars"))
        return dict(event_or_condition_id=_text(m.get("event_ticker")),
                    title=_text(m.get("title")),
                    rules=tuple(v for v in (_text(m.get("rules_primary"), optional=True),
                                           _text(m.get("rules_secondary"), optional=True)) if v is not None),
                    resolution_source=None, status=_text(m.get("status"), optional=True),
                    active=None, closed=None, closes_or_ends_at=_timestamp(m.get("close_time")),
                    provider_updated_at=_timestamp(m.get("updated_time")),
                    outcomes=(OutcomePrice("Yes", _price(m.get("last_price_dollars")), bid, ask),
                              OutcomePrice("No", None, nb, na)))
    if provider != "polymarket.market" or obj.get("id") != key:
        raise ValueError("market identity mismatch")
    labels = _array(obj.get("outcomes"))
    if len(labels) != 2 or len(set(_text(x) for x in labels)) != 2:
        raise ValueError("expected two distinct outcomes")
    prices = obj.get("outcomePrices")
    values = [None, None] if prices in (None, "") else _array(prices)
    if len(values) != len(labels):
        raise ValueError("outcome price length mismatch")
    condition = obj.get("conditionId")
    if not isinstance(condition, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", condition):
        raise ValueError("invalid condition identifier")
    description = _text(obj.get("description"), optional=True)
    return dict(event_or_condition_id=condition, title=_text(obj.get("question")),
                rules=() if description is None else (description,),
                resolution_source=_text(obj.get("resolutionSource"), optional=True),
                status=None, active=_bool(obj.get("active")), closed=_bool(obj.get("closed")),
                closes_or_ends_at=_timestamp(obj.get("endDate")),
                provider_updated_at=_timestamp(obj.get("updatedAt")),
                outcomes=tuple(OutcomePrice(label, _price(value)) for label, value in zip(labels, values)))


def normalize_market(source, *, cutoff):
    """Reconstruct an immutable source-linked snapshot without look-ahead.

    The source is the first stored content version, not every subsequent
    identical observation. Acquisition journal retains repeated observations.
    """
    if type(source) is not SourceVersion:
        raise ValueError("expected SourceVersion")
    rebuilt = build_source(source_id=source.source_id, reference=source.reference,
                           raw=source.raw, text=source.text, parser_version=source.parser_version,
                           available_at=source.available_at, recorded_at=source.recorded_at)
    if rebuilt != source or source.recorded_at > _utc(cutoff):
        raise ValueError("invalid or unavailable source")
    provider, key = _json(source.source_id)
    if source.reference != market_request(provider, key).reference:
        raise ValueError("source endpoint mismatch")
    if source.parser_version != "utf8-v1" or source.text != source.raw.decode("utf-8"):
        raise ValueError("unexpected text layer")
    fields = _decode(provider, key, source.raw)
    return MarketSnapshot(provider=provider, market_id=key,
                          source_version_id=source.version_id,
                          recorded_at=source.recorded_at, **fields)


class PredictionMarketProvider:
    """Configured public read-only endpoints with shared durable permits."""
    def __init__(self, provider, keys, *, user_agent, control,
                 transport_factory=SupervisedHTTPSGet):
        if not isinstance(control, ProviderControl):
            raise ValueError("shared durable provider control required")
        self.name = provider
        self.control = control
        self.requests = {key: market_request(provider, key) for key in keys}
        if not self.requests:
            raise ValueError("at least one market identifier required")
        self.endpoints = {key: _endpoint(provider, key) for key in self.requests}
        self.transport = transport_factory(tuple(self.endpoints.values()), user_agent=user_agent)
        self.scope = provider.split(".")[0]

    def fetch(self, request, *, max_bytes):
        expected = self.requests.get(request.key)
        if expected is None or request.identity != expected.identity:
            raise ProviderError("unconfigured market request")
        permit = self.control.acquire(self.scope)
        try:
            raw = self.transport.get(self.endpoints[request.key], max_bytes=max_bytes)
        except Throttled:
            self.control.finish(permit, suspend=True)
            raise
        except ProviderError:
            self.control.finish(permit)
            raise
        else:
            self.control.finish(permit)
        try:
            _decode(self.name, request.key, raw)
        except (ValueError, TypeError, RecursionError):
            raise ProviderError("invalid market payload") from None
        return Payload(raw)
