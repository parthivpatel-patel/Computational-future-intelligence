"""Read-only HTTPS transport for trusted, fixed provider endpoints.

Direct connections: no environment proxies, redirects, arbitrary methods,
credentials or caller-supplied headers. DNS answers are checked and the
selected numeric address is pinned for the TCP connection, with the original
hostname retained for TLS SNI and certificate verification.
"""
from dataclasses import dataclass
import http.client
import ipaddress
import math
import re
import socket
import ssl
import time

from .ingestion import ProviderError, RetryableProviderError


class TransportDenied(ProviderError):
    pass


class Throttled(ProviderError):
    """Operator intervention required; do not retry automatically."""


def _hostname(value):
    if (not isinstance(value, str) or len(value) > 253
            or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", value)
            or any(len(label) > 63 or label.startswith("-") or label.endswith("-")
                   for label in value.split("."))):
        raise ValueError("invalid endpoint hostname")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return value
    raise ValueError("IP literal endpoints prohibited")


@dataclass(frozen=True)
class Endpoint:
    host: str
    path: str

    def __post_init__(self):
        _hostname(self.host)
        # Only literal ASCII paths, no queries, percent escapes or dot segments.
        if (not isinstance(self.path, str) or len(self.path) > 2048
                or not re.fullmatch(r"/[A-Za-z0-9._/-]+", self.path)
                or any(part in ("", ".", "..") for part in self.path[1:].split("/"))):
            raise ValueError("invalid endpoint path")

    @property
    def url(self):
        return "https://" + self.host + self.path


def _public_ip(value):
    ip = ipaddress.ip_address(value)
    # Reject transition/mapped addresses instead of trying to interpret them.
    if (not ip.is_global or ip.is_multicast or ip.is_reserved
            or ip.is_loopback or ip.is_link_local or ip.is_unspecified
            or getattr(ip, "ipv4_mapped", None) is not None
            or getattr(ip, "sixtofour", None) is not None
            or getattr(ip, "teredo", None) is not None
            or (ip.version == 6 and ip in ipaddress.ip_network("64:ff9b::/96"))):
        raise TransportDenied("nonpublic address")
    return ip


def resolve_public(host):
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM,
                                 proto=socket.IPPROTO_TCP)
    if not answers:
        raise RetryableProviderError("empty DNS result")
    addresses = []
    for family, kind, proto, _, sockaddr in answers:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise TransportDenied("unsupported address family")
        ip = _public_ip(sockaddr[0])
        if (family == socket.AF_INET) != (ip.version == 4):
            raise TransportDenied("address family mismatch")
        if sockaddr[1] != 443 or (family == socket.AF_INET6 and sockaddr[3] != 0):
            raise TransportDenied("unexpected socket address")
        addresses.append((family, kind, proto, sockaddr))
    return tuple(addresses)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, *, timeout, address):
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        super().__init__(host, port=443, timeout=timeout, context=context)
        self._address = address

    def connect(self):
        family, kind, proto, sockaddr = self._address
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(self.timeout)
            sock.connect(sockaddr)
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


class HTTPSGet:
    """Exact endpoint allowlist and bounded per-response reads.

    Timeouts apply to socket operations. DNS and slow-drip response headers
    are not hard-deadline bounded by this synchronous standard-library client.
    A supervised worker is required for a strict end-to-end deadline.
    """
    def __init__(self, endpoints, *, user_agent, timeout=10.0,
                 response_budget=30.0, resolver=resolve_public,
                 connection_factory=_PinnedHTTPS, monotonic=time.monotonic):
        self.endpoints = frozenset(endpoints)
        if not self.endpoints or any(type(x) is not Endpoint for x in self.endpoints):
            raise ValueError("exact endpoint allowlist required")
        if (not isinstance(user_agent, str) or not 1 <= len(user_agent) <= 256
                or any(not 32 <= ord(c) <= 126 for c in user_agent)
                or not user_agent.strip()):
            raise ValueError("invalid user agent")
        for n in (timeout, response_budget):
            if type(n) not in (int, float) or not math.isfinite(n) or n <= 0:
                raise ValueError("invalid timeout")
        self.user_agent = user_agent
        self.timeout = timeout
        self.response_budget = response_budget
        self.resolver = resolver
        self.connection_factory = connection_factory
        self.monotonic = monotonic

    def get(self, endpoint, *, max_bytes):
        return self._get(endpoint, endpoint.path, {}, max_bytes=max_bytes)

    def _get(self, endpoint, target, authentication, *, max_bytes):
        # Private boundary: only trusted, provider-specific code may supply
        # query targets and authentication. Public get remains query-free.
        if type(endpoint) is not Endpoint or endpoint not in self.endpoints:
            raise TransportDenied("endpoint not allowlisted")
        if type(max_bytes) is not int or max_bytes < 1:
            raise ValueError("invalid byte limit")
        conn = None
        started = self.monotonic()
        try:
            addresses = self.resolver(endpoint.host)
            if not addresses:
                raise RetryableProviderError("empty DNS result")
            for family, _, _, addr in addresses:
                ip = _public_ip(addr[0])
                if (family not in (socket.AF_INET, socket.AF_INET6)
                        or (family == socket.AF_INET) != (ip.version == 4)
                        or addr[1] != 443
                        or (family == socket.AF_INET6 and addr[3] != 0)):
                    raise TransportDenied("unexpected resolved address")
            conn = self.connection_factory(endpoint.host, timeout=self.timeout,
                                           address=addresses[0])
            conn.request("GET", target, headers={
                "User-Agent": self.user_agent, "Accept": "application/json",
                "Accept-Encoding": "identity", "Connection": "close",
                **authentication,
            })
            response = conn.getresponse()
            if self.monotonic() - started >= self.response_budget:
                raise RetryableProviderError("response budget exceeded")
            status = response.status
            if status in (401, 403, 429) or (status == 503 and response.getheader("Retry-After") is not None):
                raise Throttled("provider access restriction or retry instruction")
            if status in (408, 500, 502, 503, 504):
                raise RetryableProviderError("transient HTTP failure")
            if status != 200:
                raise TransportDenied("unexpected HTTP status")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise TransportDenied("compressed response prohibited")
            if response.getheader("Transfer-Encoding") is not None:
                if response.getheader("Transfer-Encoding").lower() != "chunked":
                    raise TransportDenied("unsupported transfer encoding")
                if response.getheader("Content-Length") is not None:
                    raise TransportDenied("ambiguous response framing")
            content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise TransportDenied("unexpected content type")
            length = response.getheader("Content-Length")
            if length is not None and (not re.fullmatch(r"[0-9]{1,19}", length)
                                       or int(length) > max_bytes):
                raise TransportDenied("invalid or excessive content length")
            chunks = bytearray()
            while True:
                remaining = self.response_budget - (self.monotonic() - started)
                if remaining <= 0:
                    raise RetryableProviderError("response budget exceeded")
                # read1 bounds incremental reads, including the oversize probe.
                block = response.read1(min(65536, max_bytes + 1 - len(chunks)))
                if self.monotonic() - started >= self.response_budget:
                    raise RetryableProviderError("response budget exceeded")
                if not block:
                    break
                chunks.extend(block)
                if len(chunks) > max_bytes:
                    raise TransportDenied("response exceeds byte limit")
            if length is not None and len(chunks) != int(length):
                raise RetryableProviderError("incomplete response")
            if not chunks:
                raise TransportDenied("empty response")
            return bytes(chunks)
        except ssl.SSLError:
            raise TransportDenied("TLS verification or protocol failure") from None
        except (OSError, http.client.HTTPException):
            raise RetryableProviderError("network or HTTP protocol failure") from None
        finally:
            if conn is not None:
                conn.close()
