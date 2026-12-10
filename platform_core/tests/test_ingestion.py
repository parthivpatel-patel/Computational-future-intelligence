from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import tempfile
import unittest

from platform_core.ingestion import (
    Grant, IngestionError, Ingestor, Limits, LocalFileProvider, Payload,
    ProviderError, Request, RetryableProviderError, UTF8Parser,
)
from platform_core.storage import SQLiteStore

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
R = Request("fixture.sec", "one", "synthetic://one")
G = Grant(R.provider, R.key, R.reference, "fixture-approval")
RAW = b"Example filing."


class FakeTime:
    def __init__(self):
        self.elapsed = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.elapsed += seconds

    def monotonic(self):
        return self.elapsed

    def clock(self):
        return T + timedelta(seconds=self.elapsed)


class FakeProvider:
    name = R.provider

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def fetch(self, request, *, max_bytes):
        self.calls.append((request, max_bytes))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "source.db"
        self.store = SQLiteStore(self.path)
        self.addCleanup(self.store.close)
        self.time = FakeTime()

    def coordinator(self, provider, **changes):
        opts = dict(grants=[G], limits=Limits(), clock=self.time.clock,
                    monotonic=self.time.monotonic, sleep=self.time.sleep)
        return Ingestor(self.store, [provider], UTF8Parser(), **(opts | changes))

    def test_store_exact_bytes_and_provenance(self):
        p = FakeProvider(Payload(RAW))
        receipt = self.coordinator(p).ingest(R)
        self.assertEqual(receipt.status, "stored")
        self.assertEqual(receipt.approval_ref, G.approval_ref)
        saved, = self.store.sources_as_of(T)
        self.assertEqual(saved.raw, RAW)
        self.assertEqual(saved.reference, R.reference)
        self.assertEqual(saved.text, RAW.decode())
        self.assertEqual(saved.raw_sha256, hashlib.sha256(RAW).hexdigest())
        self.assertEqual(saved.version_id, receipt.version_id)

    def test_denied_before_fetch(self):
        p = FakeProvider()
        r = self.coordinator(p, grants=[]).ingest(R)
        self.assertEqual((r.status, r.attempts), ("rejected", 0))
        self.assertEqual(p.calls, [])

    def test_reference_is_bound_to_grant(self):
        p = FakeProvider()
        r = self.coordinator(p).ingest(Request(R.provider, R.key, "synthetic://other"))
        self.assertEqual(r.reason, "acquisition_not_approved")
        self.assertFalse(p.calls)

    def test_unregistered_provider(self):
        engine = Ingestor(self.store, [], UTF8Parser(), [G])
        self.assertEqual(engine.ingest(R).reason, "provider_not_registered")

    def test_duplicate_after_restart(self):
        one = self.coordinator(FakeProvider(Payload(RAW))).ingest(R)
        self.time.elapsed = 10
        with SQLiteStore(self.path) as other:
            engine = Ingestor(other, [FakeProvider(Payload(RAW))], UTF8Parser(),
                              [G], clock=self.time.clock)
            two = engine.ingest(R)
        self.assertEqual(two.status, "duplicate")
        self.assertEqual(one.version_id, two.version_id)
        self.assertEqual(len(self.store.sources_as_of(self.time.clock())), 1)
        self.assertEqual(self.store.source_version(one.version_id).recorded_at, T)

    def test_changed_bytes_new_version(self):
        engine = self.coordinator(FakeProvider(Payload(RAW), Payload(b"Revision")))
        a, b = engine.ingest_batch([R, R])
        self.assertEqual((a.status, b.status), ("stored", "stored"))
        self.assertNotEqual(a.version_id, b.version_id)
        self.assertEqual(len(self.store.sources_as_of(self.time.clock())), 2)

    def test_backfill_not_visible_before_recording(self):
        engine = self.coordinator(FakeProvider(Payload(RAW, T-timedelta(days=1))))
        result = engine.ingest(R)
        self.assertEqual(result.status, "stored")
        self.assertEqual(self.store.sources_as_of(T-timedelta(seconds=1)), ())

    def test_future_availability_rejected(self):
        result = self.coordinator(FakeProvider(Payload(RAW, T+timedelta(days=1)))).ingest(R)
        self.assertEqual(result.reason, "invalid_source_or_text")
        self.assertEqual(self.store.sources_as_of(T), ())

    def test_digest_pin(self):
        r = Request(R.provider, R.key, R.reference, hashlib.sha256(RAW).hexdigest())
        engine = self.coordinator(FakeProvider(Payload(b"wrong"), Payload(RAW)))
        self.assertEqual(engine.ingest(r).reason, "digest_mismatch")
        self.assertEqual(engine.ingest(r).status, "stored")

    def test_payload_bounds(self):
        engine = self.coordinator(FakeProvider(Payload(b""), Payload(b"12345")),
                                  limits=Limits(max_bytes=4))
        self.assertEqual([engine.ingest(R).reason for _ in range(2)],
                         ["payload_size", "payload_size"])

    def test_text_bounds(self):
        engine = self.coordinator(FakeProvider(Payload(RAW)), limits=Limits(max_text_chars=2))
        self.assertEqual(engine.ingest(R).reason, "text_size_or_type")

    def test_invalid_utf8(self):
        result = self.coordinator(FakeProvider(Payload(bytes([255])))).ingest(R)
        self.assertEqual(result.reason, "invalid_source_or_text")

    def test_invalid_payload(self):
        self.assertEqual(self.coordinator(FakeProvider("bad")).ingest(R).reason,
                         "invalid_payload")

    def test_retry_and_pacing(self):
        p = FakeProvider(RetryableProviderError(), RetryableProviderError(), Payload(RAW))
        engine = self.coordinator(p, limits=Limits(minimum_interval=1,
                                  initial_backoff=0.25, maximum_backoff=0.5))
        result = engine.ingest(R)
        self.assertEqual((result.status, result.attempts), ("stored", 3))
        self.assertEqual(self.time.sleeps, [0.25, 0.75, 0.5, 0.5])
        self.assertEqual(result.observed_at, T+timedelta(seconds=2))

    def test_retry_exhaustion_and_batch_isolation(self):
        p = FakeProvider(RetryableProviderError(), RetryableProviderError(), Payload(RAW))
        engine = self.coordinator(p, limits=Limits(max_attempts=2))
        a, b = engine.ingest_batch([R, R])
        self.assertEqual((a.reason, a.attempts, b.status), ("retry_exhausted", 2, "stored"))

    def test_permanent_error_no_retry(self):
        p = FakeProvider(ProviderError("private path"))
        result = self.coordinator(p).ingest(R)
        self.assertEqual((result.reason, result.attempts), ("provider_failure", 1))
        self.assertNotIn("private path", repr(result))

    def test_unexpected_error_propagates(self):
        with self.assertRaises(RuntimeError):
            self.coordinator(FakeProvider(RuntimeError("bug"))).ingest(R)

    def test_batch_limit_before_fetch(self):
        p = FakeProvider()
        engine = self.coordinator(p, limits=Limits(max_batch=1))
        with self.assertRaises(IngestionError):
            engine.ingest_batch([R, R])
        with self.assertRaises(IngestionError):
            engine.ingest_batch([object()])
        self.assertFalse(p.calls)

    def test_local_provider_integration(self):
        path = Path(self.temp.name) / "filing.txt"
        path.write_bytes(RAW)
        provider = LocalFileProvider(R.provider, {R.key: path})
        receipt = self.coordinator(provider).ingest(R)
        self.assertEqual(receipt.status, "stored")
        self.assertTrue(self.store.check_integrity())

    def test_local_provider_missing_or_oversized(self):
        path = Path(self.temp.name) / "filing.txt"
        provider = LocalFileProvider(R.provider, {R.key: path})
        engine = self.coordinator(provider, limits=Limits(max_bytes=2))
        self.assertEqual(engine.ingest(R).reason, "provider_failure")
        path.write_bytes(RAW)
        self.assertEqual(engine.ingest(R).reason, "payload_size")

    def test_conflicting_reference_not_overwritten(self):
        alternate = Request(R.provider, R.key, "synthetic://alternate")
        grant = Grant(*alternate.identity, "alternate-approval")
        engine = self.coordinator(FakeProvider(Payload(RAW), Payload(RAW)), grants=[G, grant])
        first, second = engine.ingest_batch([R, alternate])
        self.assertEqual(second.reason, "source_conflict")
        self.assertEqual(self.store.source_version(first.version_id).reference, R.reference)

    def test_invalid_limits_and_requests(self):
        for kw in ({"max_batch": 0}, {"max_attempts": 21},
                   {"minimum_interval": float("nan")}, {"max_bytes": True},
                   {"initial_backoff": 3, "maximum_backoff": 1}):
            with self.subTest(kw=kw), self.assertRaises(IngestionError):
                Limits(**kw)
        with self.assertRaises(IngestionError):
            Request("bad/provider", "one", "ref")
        with self.assertRaises(IngestionError):
            Request(R.provider, R.key, R.reference, "bad")

    def test_duplicate_registration(self):
        p = FakeProvider()
        with self.assertRaises(IngestionError):
            Ingestor(self.store, [p, p], UTF8Parser(), [G])
        with self.assertRaises(IngestionError):
            Ingestor(self.store, [p], UTF8Parser(), [G, G])


if __name__ == "__main__":
    unittest.main()
