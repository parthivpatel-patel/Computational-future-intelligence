from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import sqlite3
import unittest

from platform_core.storage import SQLiteStore,StorageError
from platform_core.forecast_book import ForecastBook
from platform_core.forecast_evaluation import Target

T=datetime(2026,1,1,tzinfo=timezone.utc)
F=T+timedelta(days=1)
R=T+timedelta(days=2)
D=Decimal


class BookTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"book.db"
        self.now=T
        self.target=Target("fixture","Synthetic outcome",F,R)

    def book(self,db):
        return ForecastBook(db,clock=lambda:self.now)

    def evidence(self,db):
        s=db.add_source(source_id="fixture",reference="synthetic://resolution",
            raw=b"resolution",text="resolution",parser_version="utf8-v1",
            available_at=R,recorded_at=R)
        return db.add_evidence(source_version_id=s.version_id,start=0,end=10,
            quote="resolution",categories=["fixture"],recorded_at=R)

    def test_restart_and_matched_evaluation(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register(self.target)
            b.submit("fixture","m1",D(".8"))
            b.submit("fixture","m2",D(".5"))
        self.now=R
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.resolve("fixture",1,self.evidence(db).evidence_id)
            r=b.evaluate(["fixture"],model_ids=["m1","m2"],cutoff=R)
            self.assertEqual([s.brier for s in r.scores],[D(".04"),D(".25")])
            self.assertTrue(db.check_integrity())
            self.assertTrue(all(s.brier is None for s in b.evaluate(
                ["fixture"],model_ids=["m1","m2"],cutoff=T).scores))

    def test_late_target_and_forecast_rejected(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register(self.target)
            self.now=R
            with self.assertRaises(ValueError):
                b.register(Target("other","other",F,R))
            with self.assertRaises(ValueError):
                b.submit("fixture","m1",D(".5"))

    def test_immutable_and_idempotent(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            a=b.register(self.target)
            f=b.submit("fixture","m",D(".5"))
            self.now=R
            self.assertEqual(b.register(self.target),a)
            self.assertEqual(b.submit("fixture","m",D(".5")),f)
            with self.assertRaises(ValueError):
                b.submit("fixture","m",D(".6"))
            with self.assertRaises(ValueError):
                b.register(Target("fixture","changed",F,R))

    def test_resolution_boundary_and_immutability(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register(self.target)
            e=self.evidence(db)
            with self.assertRaises(ValueError):
                b.resolve("fixture",1,e.evidence_id)
            self.now=R
            first=b.resolve("fixture",1,e.evidence_id)
            self.assertEqual(b.resolve("fixture",1,e.evidence_id),first)
            with self.assertRaises(ValueError):
                b.resolve("fixture",0,e.evidence_id)

    def test_clock_regression_and_unavailable_target(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register(self.target)
            self.now=T-timedelta(seconds=1)
            with self.assertRaises(ValueError):
                b.submit("fixture","m",D(".5"))
            with self.assertRaises(ValueError):
                b.evaluate(["fixture"],model_ids=["m"],cutoff=self.now)

    def test_schema_v5_migration(self):
        with SQLiteStore(self.path):
            pass
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE IF EXISTS extraction_batches")
            for table in ("research_reviews","research_runs","forecast_resolutions","forecasts","forecast_targets"):
                db.execute("DROP TABLE "+table)
            db.execute("PRAGMA user_version=5")
        with SQLiteStore(self.path) as db:
            self.book(db).register(self.target)
            self.assertTrue(db.check_integrity())

    def test_corrupt_chronology_detected(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register(self.target)
            b.submit("fixture","m",D(".5"))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE forecasts SET recorded_at=?",(R.isoformat(timespec="microseconds"),))
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.check_integrity()


if __name__=="__main__":
    unittest.main()
