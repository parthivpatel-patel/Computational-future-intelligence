from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
import hashlib
import unittest

from platform_core.contracts import Ledger

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
TEXT = "Example operator reported an outage."


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.source = self.source_record()

    def source_record(self, **overrides):
        args = dict(source_id="synthetic:1", reference="synthetic://1",
                    raw=TEXT.encode(), text=TEXT, parser_version="fixture-v1",
                    available_at=T, recorded_at=T)
        return self.ledger.add_source(**(args | overrides))

    def evidence(self, **overrides):
        args = dict(source_version_id=self.source.version_id, start=0,
                    end=len(TEXT), quote=TEXT, categories=("event_report",),
                    recorded_at=T)
        return self.ledger.add_evidence(**(args | overrides))

    def event(self, **overrides):
        e = self.evidence()
        args = dict(category="operations.outage", evidence_ids=[e.evidence_id],
                    recorded_at=T, occurred_at=T)
        return self.ledger.propose_event(**(args | overrides))

    def test_hashes(self):
        self.assertEqual(self.source.raw_sha256, hashlib.sha256(TEXT.encode()).hexdigest())
        self.assertEqual(self.source.text_sha256, self.source.raw_sha256)

    def test_source_idempotency(self):
        self.assertEqual(self.source, self.source_record())

    def test_parser_version_changes_identity(self):
        self.assertNotEqual(self.source.version_id, self.source_record(
            parser_version="fixture-v2").version_id)

    def test_conflicting_metadata(self):
        with self.assertRaises(ValueError):
            self.source_record(reference="synthetic://other")

    def test_source_chronology(self):
        with self.assertRaises(ValueError):
            self.source_record(recorded_at=T - timedelta(seconds=1))

    def test_naive_time(self):
        with self.assertRaises(ValueError):
            self.source_record(recorded_at=T.replace(tzinfo=None))

    def test_exact_quote(self):
        with self.assertRaises(ValueError):
            self.evidence(quote="invented quote")

    def test_invalid_span(self):
        for start in (-1, True, 0.5, len(TEXT)):
            with self.subTest(start=start), self.assertRaises(ValueError):
                self.evidence(start=start)

    def test_missing_source(self):
        with self.assertRaises(ValueError):
            self.evidence(source_version_id="missing")

    def test_evidence_chronology(self):
        with self.assertRaises(ValueError):
            self.evidence(recorded_at=T - timedelta(seconds=1))

    def test_candidate_only(self):
        self.assertEqual(self.evidence().state, "candidate")
        self.assertEqual(self.event().state, "proposed")

    def test_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.source.text = "changed"

    def test_categories_canonical(self):
        a = self.evidence(categories=["event_report", "operations.outage"])
        b = self.evidence(categories=["operations.outage", "event_report", "event_report"])
        self.assertEqual(a, b)

    def test_invalid_categories(self):
        for tags in ([], "event_report", ["Bad Category"]):
            with self.subTest(tags=tags), self.assertRaises(ValueError):
                self.evidence(categories=tags)

    def test_conflicting_evidence(self):
        self.evidence()
        with self.assertRaises(ValueError):
            self.evidence(categories=["different"])

    def test_event_requires_evidence(self):
        for ids in ([], ["missing"]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.event(evidence_ids=ids)

    def test_event_deduplication(self):
        e = self.evidence()
        self.assertEqual(self.event(), self.event(evidence_ids=[e.evidence_id]*2))

    def test_event_cannot_reference_future_evidence(self):
        self.evidence(recorded_at=T + timedelta(hours=1))
        e = self.ledger.evidence_as_of(T + timedelta(hours=1))[0]
        with self.assertRaises(ValueError):
            self.ledger.propose_event(category="outage", evidence_ids=[e.evidence_id],
                                      recorded_at=T)

    def test_replay_cutoff(self):
        e = self.evidence(recorded_at=T + timedelta(hours=1))
        event = self.ledger.propose_event(category="outage", evidence_ids=[e.evidence_id],
                                         recorded_at=T + timedelta(hours=2))
        self.assertEqual(self.ledger.sources_as_of(T - timedelta(seconds=1)), ())
        self.assertEqual(self.ledger.evidence_as_of(T), ())
        self.assertEqual(self.ledger.events_as_of(T + timedelta(hours=1)), ())
        self.assertEqual(self.ledger.events_as_of(T + timedelta(hours=2)), (event,))

    def test_equivalent_timezones(self):
        self.assertEqual(self.source, self.source_record(recorded_at=T.astimezone(
            timezone(timedelta(hours=-5)))))

    def test_unicode_offsets(self):
        text = "A é 😀 Z"
        source = self.source_record(source_id="synthetic:unicode", raw=text.encode(), text=text)
        e = self.evidence(source_version_id=source.version_id, start=4, end=5, quote="😀")
        self.assertEqual(e.quote, "😀")


if __name__ == "__main__":
    unittest.main()
