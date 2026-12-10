"""SEC public company submissions JSON adapter; no filing credentials.

An operator must supply a genuine organization/contact User-Agent and explicit
ingestion grants. This adapter is read-only and never submits EDGAR filings.
"""
import json
import re
import time

from .ingestion import Payload, ProviderError, Request
from .transport import Endpoint, HTTPSGet, Throttled


def submissions_request(cik):
    if type(cik) is not int or not 1 <= cik <= 9_999_999_999:
        raise ValueError("invalid CIK")
    key = f"{cik:010d}"
    return Request("sec.submissions", key,
                   Endpoint("data.sec.gov", f"/submissions/CIK{key}.json").url)


class SECSubmissions:
    name = "sec.submissions"

    def __init__(self, ciks, *, user_agent, transport_factory=HTTPSGet,
                 monotonic=time.monotonic, sleep=time.sleep):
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
        self.monotonic = monotonic
        self.sleep = sleep
        self._previous = None
        self._halted = False

    def fetch(self, request, *, max_bytes):
        expected = self.requests.get(request.key)
        if expected is None or request.identity != expected.identity:
            raise ProviderError("unconfigured SEC submission request")
        if self._halted:
            raise Throttled("SEC adapter suspended; operator review required")
        # Conservative single-worker cap, including retries.
        if self._previous is not None:
            wait = 1.0 - (self.monotonic() - self._previous)
            if wait > 0:
                self.sleep(wait)
        self._previous = self.monotonic()
        try:
            raw = self.transport.get(self.endpoints[request.key], max_bytes=max_bytes)
        except Throttled:
            self._halted = True
            raise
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
