"""SEC public company submissions JSON adapter; no filing credentials.

An operator must supply a genuine organization/contact User-Agent and explicit
ingestion grants. This adapter is read-only and never submits EDGAR filings.
"""
import json
import re

from .ingestion import Payload, ProviderError, Request
from .transport import Endpoint, Throttled
from .supervised_transport import SupervisedHTTPSGet
from .provider_control import ProviderControl


def submissions_request(cik):
    if type(cik) is not int or not 1 <= cik <= 9_999_999_999:
        raise ValueError("invalid CIK")
    key = f"{cik:010d}"
    return Request("sec.submissions", key,
                   Endpoint("data.sec.gov", f"/submissions/CIK{key}.json").url)


class SECSubmissions:
    name = "sec.submissions"

    def __init__(self, ciks, *, user_agent, control, transport_factory=SupervisedHTTPSGet):
        # Syntax check only; operator must supply real identifying information.
        if (not isinstance(user_agent, str) or not re.fullmatch(
                r"[ -~]+ [A-Za-z0-9.!#$%&'*+/=?^_{}|~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                user_agent)):
            raise ValueError("SEC requires an identifying organization and contact email")
        self.requests = {r.key: r for r in map(submissions_request, ciks)}
        if not self.requests:
            raise ValueError("at least one CIK required")
        self.endpoints = {key: Endpoint("data.sec.gov", f"/submissions/CIK{key}.json")
                          for key in self.requests}
        self.transport = transport_factory(tuple(self.endpoints.values()), user_agent=user_agent)
        if not isinstance(control, ProviderControl):
            raise ValueError("shared durable provider control required")
        self.control = control

    def fetch(self, request, *, max_bytes):
        expected = self.requests.get(request.key)
        if expected is None or request.identity != expected.identity:
            raise ProviderError("unconfigured SEC submission request")
        permit = self.control.acquire("sec")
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
        # Unexpected faults deliberately leave an active durable permit.
        try:
            obj = json.loads(raw.decode("utf-8", errors="strict"))
            if (not isinstance(obj, dict) or type(obj.get("cik")) not in (str, int)
                    or str(obj["cik"]).lstrip("0") != request.key.lstrip("0")
                    or not isinstance(obj.get("filings"), dict)
                    or not isinstance(obj["filings"].get("recent"), dict)):
                raise ValueError("submission shape mismatch")
        except (ValueError, RecursionError):
            raise ProviderError("invalid SEC submission payload") from None
        # Snapshot availability defaults to actual retrieval, not filing dates.
        return Payload(raw)
