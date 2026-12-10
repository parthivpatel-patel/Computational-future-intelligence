"""Fixed read-only FRED and Alpaca plans. Never persist credential values.

Environment variables are read only in the supervised network child in
normal operation. Trusted deployment code controls configuration and grants.
No trading endpoint, generic credential header, or arbitrary query is exposed.
"""
from dataclasses import asdict, dataclass, replace
from datetime import date
import json
import os
import re
from urllib.parse import urlencode, quote

from .ingestion import Payload, ProviderError, Request
from .provider_control import ProviderControl
from .supervised_transport import SupervisedHTTPSGet
from .transport import Endpoint, Throttled, TransportDenied


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid date")
    return date.fromisoformat(value)


@dataclass(frozen=True)
class Plan:
    provider: str
    symbol: str
    start: str
    end: str
    limit: int = 1000
    offset: int = 0
    page_token: str | None = None

    def __post_init__(self):
        if type(self.limit) is not int or not 1 <= self.limit <= 1000:
            raise ValueError("invalid page limit")
        if type(self.offset) is not int or not 0 <= self.offset <= 10**8:
            raise ValueError("invalid offset")
        if self.provider == "fred.observations":
            if not isinstance(self.symbol, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,128}", self.symbol):
                raise ValueError("invalid series ID")
            if _date(self.start) > _date(self.end) or self.page_token is not None:
                raise ValueError("invalid vintage range or token")
        elif self.provider == "alpaca.bars":
            from .observations import _time
            if not isinstance(self.symbol, str) or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,15}", self.symbol):
                raise ValueError("invalid equity symbol")
            if _time(self.start) >= _time(self.end) or self.offset != 0:
                raise ValueError("invalid time range or offset")
            if self.page_token is not None and (not isinstance(self.page_token, str)
                    or not re.fullmatch(r"[A-Za-z0-9_+/=-]{1,512}", self.page_token)):
                raise ValueError("unsupported page token")
        else:
            raise ValueError("unsupported provider")

    @property
    def endpoint(self):
        if self.provider == "fred.observations":
            return Endpoint("api.stlouisfed.org", "/fred/series/observations")
        return Endpoint("data.alpaca.markets", "/v2/stocks/"+self.symbol+"/bars")

    @property
    def key(self):
        return "plan:" + json.dumps(asdict(self), sort_keys=True, separators=(",",":"))

    @classmethod
    def from_key(cls, key):
        if not isinstance(key, str) or not key.startswith("plan:") or len(key)>2048:
            raise ValueError("invalid plan key")
        plan = cls(**json.loads(key[5:]))
        if plan.key != key:
            raise ValueError("noncanonical plan")
        return plan

    @property
    def request(self):
        return Request(self.provider, self.key, self.endpoint.url)

    def params(self):
        if self.provider == "fred.observations":
            return dict(series_id=self.symbol,realtime_start=self.start,
                        realtime_end=self.end,units="lin",output_type=1,
                        file_type="json",limit=self.limit,offset=self.offset,
                        sort_order="asc")
        params = dict(start=self.start,end=self.end,timeframe="1Min",
                      feed="iex",adjustment="raw",limit=self.limit,sort="asc")
        if self.page_token is not None:
            params["page_token"] = self.page_token
        return params


def _secret(env, name):
    value = env.get(name)
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_+/=-]{8,256}", value):
        raise TransportDenied("missing or invalid provider credential")
    return value


def authenticated_get(transport, plan, *, max_bytes, env=None):
    """Internal child operation. Fixed host + path + query/header policy."""
    if type(plan) is not Plan or plan.endpoint not in transport.endpoints:
        raise TransportDenied("plan not allowlisted")
    env = os.environ if env is None else env
    params, headers = plan.params(), {}
    if plan.provider == "fred.observations":
        secret = _secret(env,"FRED_API_KEY")
        params["api_key"] = secret
        secrets = [secret]
    else:
        key = _secret(env,"APCA_API_KEY_ID")
        secret = _secret(env,"APCA_API_SECRET_KEY")
        headers = {"APCA-API-KEY-ID":key,"APCA-API-SECRET-KEY":secret}
        secrets = [key,secret]
    raw = transport._get(plan.endpoint, plan.endpoint.path+"?"+urlencode(params),
                         headers,max_bytes=max_bytes)
    # Reject exact and URL-encoded credential echoes before storage.
    # This is not a general DLP system for arbitrary transformations.
    if any(v.encode() in raw or quote(v,safe="").encode() in raw for v in secrets):
        raise TransportDenied("credential echo in response")
    return raw


class AuthenticatedProvider:
    def __init__(self, plans, *, user_agent, control, transport_factory=SupervisedHTTPSGet):
        plans = tuple(plans)
        if not plans or any(type(p) is not Plan for p in plans):
            raise ValueError("explicit plans required")
        if len({p.provider for p in plans}) != 1 or len({p.key for p in plans}) != len(plans):
            raise ValueError("mixed or duplicate plans")
        if not isinstance(control, ProviderControl):
            raise ValueError("durable provider control required")
        self.name = plans[0].provider
        self.plans = {p.key:p for p in plans}
        self.control = control
        self.scope = self.name.split(".")[0]
        self.transport = transport_factory([p.endpoint for p in plans], user_agent=user_agent)

    def fetch(self, request, *, max_bytes):
        plan = self.plans.get(request.key)
        if plan is None or request.identity != plan.request.identity:
            raise ProviderError("unconfigured acquisition plan")
        permit = self.control.acquire(self.scope)
        try:
            raw = self.transport._run(plan.endpoint,max_bytes=max_bytes,plan=plan.key)
        except Throttled:
            self.control.finish(permit,suspend=True)
            raise
        except ProviderError:
            self.control.finish(permit)
            raise
        else:
            self.control.finish(permit)
        # Validate full page before storage, using temporary source at a
        # current clock instant; final persisted recording time is assigned
        # by Ingestor. No provider-reported date can backdate acquisition.
        from .contracts import build_source
        from .observations import normalize_fred, normalize_equity
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        try:
            source = build_source(source_id=json.dumps([self.name,plan.key],
                separators=(",",":")),reference=plan.endpoint.url,raw=raw,
                text=raw.decode("utf-8"),parser_version="utf8-v1",
                available_at=now,recorded_at=now)
            (normalize_fred if self.name=="fred.observations" else normalize_equity)(
                source,cutoff=now)
        except (ValueError, TypeError, RecursionError):
            raise ProviderError("invalid authenticated response") from None
        return Payload(raw)


def next_plan(plan, page):
    """Explicit bounded pagination primitive; each new plan needs its own grant."""
    from .observations import EconomicPage, EquityPage
    if type(plan) is not Plan:
        raise ValueError("invalid plan")
    if plan.provider == "fred.observations" and type(page) is EconomicPage:
        if page.series_id != plan.symbol or page.offset != plan.offset or page.limit != plan.limit:
            raise ValueError("page mismatch")
        offset = page.offset + len(page.observations)
        return None if offset >= page.count else replace(plan,offset=offset)
    if plan.provider == "alpaca.bars" and type(page) is EquityPage:
        if page.symbol != plan.symbol:
            raise ValueError("page mismatch")
        if page.next_page_token is None:
            return None
        if page.next_page_token == plan.page_token:
            raise ValueError("pagination did not advance")
        return replace(plan,page_token=page.next_page_token)
    raise ValueError("unsupported page")
