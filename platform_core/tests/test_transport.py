from io import BytesIO
import socket
import ssl
import unittest
from datetime import datetime, timedelta, timezone
from platform_core.storage import SQLiteStore
from platform_core.provider_control import ProviderControl
from unittest.mock import patch

from platform_core.ingestion import ProviderError, RetryableProviderError
from platform_core.transport import (
    Endpoint, HTTPSGet, Throttled, TransportDenied, resolve_public,
)
from platform_core.sec_provider import SECSubmissions, submissions_request

E = Endpoint("data.sec.gov", "/submissions/CIK0000320193.json")
A = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, ("8.8.8.8", 443))
RAW = b'{"cik":"320193","filings":{"recent":{}}}'


class Response:
    def __init__(self, raw=RAW, status=200, headers=None):
        self.status = status
        self.stream = BytesIO(raw)
        self.headers = {"Content-Type": "application/json"} if headers is None else headers

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def read1(self, count):
        return self.stream.read(count)


class Connection:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.closed = False

    def request(self, method, path, headers):
        self.calls.append((method, path, headers))

    def getresponse(self):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def close(self):
        self.closed = True


class TransportTests(unittest.TestCase):
    def client(self, response, addresses=(A,), **kw):
        conn = Connection(response)
        args = dict(user_agent="Test fixture", resolver=lambda host: addresses,
                    connection_factory=lambda *a, **k: conn)
        return HTTPSGet([E], **(args | kw)), conn

    def test_success_and_cleanup(self):
        client, conn = self.client(Response())
        self.assertEqual(client.get(E, max_bytes=len(RAW)), RAW)
        self.assertEqual(conn.calls[0][:2], ("GET", E.path))
        self.assertEqual(conn.calls[0][2]["Accept-Encoding"], "identity")
        self.assertTrue(conn.closed)

    def test_unapproved_endpoint_no_io(self):
        client, conn = self.client(Response())
        with self.assertRaises(TransportDenied):
            client.get(Endpoint(E.host, "/other"), max_bytes=100)
        self.assertEqual(conn.calls, [])

    def test_endpoint_validation(self):
        for host in ("127.0.0.1", "evil@data.sec.gov", "data.sec.gov:443", "data.sec.gov."):
            with self.subTest(host=host), self.assertRaises(ValueError):
                Endpoint(host, E.path)
        for path in ("//evil", "/a/../b", "/a?token=x", "/%2f", "/a#b", "/a/"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                Endpoint(E.host, path)

    def test_nonpublic_dns_rejected_before_connection(self):
        for value in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1", "224.0.0.1"):
            addr = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, (value, 443))
            client, conn = self.client(Response(), addresses=(A, addr))
            with self.subTest(value=value), self.assertRaises(TransportDenied):
                client.get(E, max_bytes=100)
            self.assertFalse(conn.calls)

    def test_dns_resolver_validates_all_answers(self):
        with patch("socket.getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 443)),
        ]), self.assertRaises(TransportDenied):
            resolve_public(E.host)

    def test_ipv6_mapped_address_rejected(self):
        addr = (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, ("::ffff:8.8.8.8", 443, 0, 0))
        client, conn = self.client(Response(), addresses=(addr,))
        with self.assertRaises(TransportDenied):
            client.get(E, max_bytes=100)
        self.assertFalse(conn.calls)

    def test_redirects_not_followed(self):
        client, conn = self.client(Response(status=302))
        with self.assertRaises(TransportDenied):
            client.get(E, max_bytes=100)
        self.assertEqual(len(conn.calls), 1)
        self.assertTrue(conn.closed)

    def test_access_restrictions_not_retryable(self):
        for status in (403, 429):
            client, conn = self.client(Response(status=status))
            with self.assertRaises(Throttled):
                client.get(E, max_bytes=100)
            self.assertTrue(conn.closed)
        self.assertFalse(issubclass(Throttled, RetryableProviderError))

    def test_transient_failures(self):
        for response in (Response(status=503), TimeoutError(), OSError()):
            client, conn = self.client(response)
            with self.assertRaises(RetryableProviderError):
                client.get(E, max_bytes=100)
            self.assertTrue(conn.closed)

    def test_tls_error_fail_closed(self):
        client, conn = self.client(ssl.SSLCertVerificationError("bad cert"))
        with self.assertRaises(TransportDenied):
            client.get(E, max_bytes=100)
        self.assertTrue(conn.closed)

    def test_size_and_framing(self):
        for headers in (
            {"Content-Type":"application/json", "Content-Length":"999"},
            {"Content-Type":"application/json", "Content-Length":"1, 2"},
            {"Content-Type":"application/json", "Content-Encoding":"gzip"},
            {"Content-Type":"application/json", "Content-Length":"1", "Transfer-Encoding":"chunked"},
            {"Content-Type":"text/html"},
        ):
            client, conn = self.client(Response(headers=headers))
            with self.subTest(headers=headers), self.assertRaises(TransportDenied):
                client.get(E, max_bytes=100)
            self.assertTrue(conn.closed)

    def test_oversize_without_length(self):
        client, conn = self.client(Response())
        with self.assertRaises(TransportDenied):
            client.get(E, max_bytes=1)

    def test_truncated_response(self):
        client, conn = self.client(Response(headers={
            "Content-Type":"application/json", "Content-Length":str(len(RAW)+1)}))
        with self.assertRaises(RetryableProviderError):
            client.get(E, max_bytes=100)

    def test_response_budget(self):
        ticks = iter([0, 31])
        client, conn = self.client(Response(), monotonic=lambda: next(ticks))
        with self.assertRaises(RetryableProviderError):
            client.get(E, max_bytes=100)

    def test_retry_after_halts(self):
        client, conn = self.client(Response(status=503, headers={"Retry-After":"10"}))
        with self.assertRaises(Throttled):
            client.get(E, max_bytes=100)

    def test_invalid_configuration(self):
        for agent in ("", "a\r\nAuthorization: secret"):
            with self.assertRaises(ValueError):
                HTTPSGet([E], user_agent=agent)


class FakeTransport:
    def __init__(self, result=RAW):
        self.result = result
        self.calls = []

    def get(self, endpoint, *, max_bytes):
        self.calls.append(endpoint)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class SECTests(unittest.TestCase):
    def setUp(self):
        self.db = SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        self.ticks = 0.0
        self.waits = []
        def sleep(delay):
            self.waits.append(delay)
            self.ticks += delay
        self.control = ProviderControl(self.db, clock=lambda:
            datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=self.ticks),
            monotonic=lambda: self.ticks, sleep=sleep)

    def provider(self, transport):
        return SECSubmissions([320193], user_agent="Test Org contact@example.invalid",
            control=self.control, transport_factory=lambda *a, **k: transport)

    def test_exact_official_endpoint(self):
        t = FakeTransport()
        p = self.provider(t)
        self.assertEqual(p.fetch(submissions_request(320193), max_bytes=100).raw, RAW)
        self.assertEqual(t.calls, [E])

    def test_unconfigured_cik(self):
        t = FakeTransport()
        p = self.provider(t)
        with self.assertRaises(ProviderError):
            p.fetch(submissions_request(1), max_bytes=100)
        self.assertFalse(t.calls)

    def test_invalid_identity(self):
        t = FakeTransport(b'{"cik":1,"filings":{"recent":{}}}')
        with self.assertRaises(ProviderError):
            self.provider(t).fetch(submissions_request(320193), max_bytes=100)

    def test_pause_on_rate_restriction(self):
        t = FakeTransport(Throttled("restricted"))
        p = self.provider(t)
        for _ in range(2):
            with self.assertRaises(Throttled):
                p.fetch(submissions_request(320193), max_bytes=100)
        self.assertEqual(len(t.calls), 1)

    def test_provider_rate_limit(self):
        p = self.provider(FakeTransport())
        for _ in range(2):
            p.fetch(submissions_request(320193), max_bytes=100)
        # Compare canonical persisted clock instants, not a binary float sum.
        state = self.control.state("sec")
        self.assertGreaterEqual(datetime.fromisoformat(state["changed_at"]),
                                datetime(2026, 1, 1, 0, 0, 1, tzinfo=timezone.utc))
        self.assertAlmostEqual(sum(self.waits), 1.0, places=6)

    def test_missing_contact(self):
        with self.assertRaises(ValueError):
            SECSubmissions([320193], user_agent="anonymous", control=self.control)


if __name__ == "__main__":
    unittest.main()
