from datetime import datetime, timedelta, timezone, date
from dataclasses import replace
import json
import unittest

from platform_core.ingestion import Grant, Ingestor, Limits, UTF8Parser
from platform_core.provider_control import ProviderControl
from platform_core.sec_provider import SECSubmissions, submissions_request
from platform_core.sec_filings import normalize_submissions
from platform_core.storage import SQLiteStore

T = datetime(2026, 1, 2, tzinfo=timezone.utc)
R = submissions_request(320193)
RECENT = {"accessionNumber":["0000320193-26-000001"],
          "filingDate":["2026-01-01"],"reportDate":[""],
          "acceptanceDateTime":["2026-01-01T14:00:00Z"],
          "form":["8-K"],"primaryDocument":["example.htm"]}
DATA = {"cik":"320193","name":"Synthetic issuer","tickers":["FIXTURE"],
        "exchanges":["Synthetic exchange"],"filings":{"recent":RECENT,
        "files":[{"name":"historical.json"}]}}


def ingest(db, data):
    class Transport:
        def get(self, endpoint, *, max_bytes):
            return json.dumps(data).encode()
    control = ProviderControl(db, clock=lambda:T, wait_seconds=0)
    provider = SECSubmissions([320193], user_agent="Fixture contact@example.invalid",
                              control=control, transport_factory=lambda *a, **k:Transport())
    receipt = Ingestor(db, [provider], UTF8Parser(), [Grant(*R.identity,"fixture")],
                       limits=Limits(minimum_interval=0), clock=lambda:T).ingest(R)
    if receipt.status != "stored":
        raise AssertionError(receipt)
    return db.source_version(receipt.version_id)


class FilingTests(unittest.TestCase):
    def test_index_and_point_in_time(self):
        with SQLiteStore(":memory:") as db:
            source = ingest(db, DATA)
            result = normalize_submissions(source, cutoff=T)
            self.assertEqual(result.cik, 320193)
            self.assertTrue(result.has_additional_history)
            self.assertEqual(result.current_tickers, ("FIXTURE",))
            row, = result.filings
            self.assertEqual(row.filing_date, date(2026,1,1))
            self.assertIsNone(row.report_date)
            self.assertEqual(row.accepted_at.hour, 14)
            self.assertEqual(row.recorded_at, T)
            self.assertEqual(row.source_version_id, source.version_id)
            with self.assertRaises(ValueError):
                normalize_submissions(source, cutoff=T-timedelta(seconds=1))

    def test_column_length_and_missing_column(self):
        for recent in (RECENT | {"form":[]},
                       {k:v for k,v in RECENT.items() if k != "form"}):
            with self.subTest(recent=recent), SQLiteStore(":memory:") as db:
                source = ingest(db, DATA | {"filings":{"recent":recent,"files":[]}})
                with self.assertRaises(ValueError):
                    normalize_submissions(source, cutoff=T)

    def test_invalid_row(self):
        for changes in ({"accessionNumber":["invalid"]},
                        {"acceptanceDateTime":["2026-01-01T14:00:00"]},
                        {"primaryDocument":["../private"]},
                        {"filingDate":["2026-99-01"]}):
            with self.subTest(changes=changes), SQLiteStore(":memory:") as db:
                source = ingest(db, DATA | {"filings":{"recent":RECENT | changes,"files":[]}})
                with self.assertRaises(ValueError):
                    normalize_submissions(source, cutoff=T)

    def test_duplicate_accession(self):
        with SQLiteStore(":memory:") as db:
            source = ingest(db, DATA | {"filings":{"recent":{k:v*2 for k,v in RECENT.items()},
                                                   "files":[]}})
            with self.assertRaises(ValueError):
                normalize_submissions(source, cutoff=T)

    def test_tampered_source_rejected(self):
        with SQLiteStore(":memory:") as db:
            source = ingest(db, DATA)
            with self.assertRaises(ValueError):
                normalize_submissions(replace(source, text="altered"), cutoff=T)

    def test_empty_recent(self):
        with SQLiteStore(":memory:") as db:
            source = ingest(db, DATA | {"filings":{"recent":{k:[] for k in RECENT},
                                                  "files":[]}})
            index = normalize_submissions(source, cutoff=T)
            self.assertEqual(index.filings, ())
            self.assertFalse(index.has_additional_history)


if __name__ == "__main__":
    unittest.main()
