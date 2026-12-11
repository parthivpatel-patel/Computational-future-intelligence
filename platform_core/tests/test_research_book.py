from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from platform_core.event_study import EventStudyPlan
from platform_core.research_book import Manifest,ResearchBook
from platform_core.storage import SQLiteStore,StorageError

T=datetime(2026,1,2,15,0,tzinfo=timezone.utc)
M=timedelta(minutes=1)
C=T+10*M


class ResearchBookTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"research.db"
        self.now=C
        with SQLiteStore(self.path) as db:
            s=db.add_source(source_id="event",reference="synthetic://event",
                raw=b"event",text="event",parser_version="utf8-v1",available_at=T,recorded_at=T)
            e=db.add_evidence(source_version_id=s.version_id,start=0,end=5,
                quote="event",categories=["fixture"],recorded_at=T)
            event=db.propose_event(category="fixture",evidence_ids=[e.evidence_id],
                recorded_at=T,occurred_at=T)
            ids=[]
            for symbol in ("ASSET","BENCH"):
                rows=[]
                for i in range(-45,3):
                    price=100+i%3
                    rows.append(dict(t=(T+(i-1)*M).isoformat(),o=price,h=price,l=price,c=price,v=10))
                raw=json.dumps(dict(symbol=symbol,bars=rows,next_page_token=None)).encode()
                ids.append(db.add_source(source_id=json.dumps(["alpaca.bars",symbol+":1Min:iex:raw"],
                    separators=(",",":")),reference="https://data.alpaca.markets/v2/stocks/"+symbol+"/bars",
                    raw=raw,text=raw.decode(),parser_version="utf8-v1",available_at=C,recorded_at=C).version_id)
            self.manifest=Manifest(EventStudyPlan(event.event_id,"ASSET","BENCH",20,2,2),
                (ids[0],),(ids[1],),(25,30),C)

    def book(self,db):
        return ResearchBook(db,clock=lambda:self.now)

    def test_restart_reproduction_and_review(self):
        with SQLiteStore(self.path) as db:
            self.assertIsNone(self.book(db).register("run",self.manifest).completed_at)
        self.now+=M
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            r=b.execute("run")
            self.assertTrue(json.loads(r.result_json)["complete"])
            self.assertFalse(json.loads(r.result_json)["publication_authorized"])
            self.assertTrue(b.reproduce("run"))
            self.assertEqual(b.execute("run"),r)
            review=b.review("run",disposition="reviewed",reviewer_reference="fixture-review")
            self.assertEqual(review["result_sha256"],r.result_sha256)
            self.assertTrue(db.check_integrity())
        with SQLiteStore(self.path) as db:
            self.assertEqual(self.book(db).review_record("run"),review)
            self.assertTrue(self.book(db).reproduce("run"))

    def test_immutable_manifest_and_review(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register("run",self.manifest)
            with self.assertRaises(ValueError):
                b.register("run",replace(self.manifest,alternative_minutes=(35,)))
            with self.assertRaises(ValueError):
                b.review("run",disposition="reviewed",reviewer_reference="fixture")
            b.execute("run")
            b.review("run",disposition="needs_revision",reviewer_reference="fixture")
            with self.assertRaises(ValueError):
                b.review("run",disposition="reviewed",reviewer_reference="fixture")

    def test_missing_window_not_approval(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register("run",replace(self.manifest,alternative_minutes=(390,)))
            result=json.loads(b.execute("run").result_json)
            self.assertFalse(json.loads(result["steps"][3]["output_json"])["all_windows_available"])
            self.assertFalse(result["publication_authorized"])

    def test_future_and_unavailable_source(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            with self.assertRaises(ValueError):
                b.register("run",replace(self.manifest,cutoff=C+M))
            with self.assertRaises(ValueError):
                b.register("run",replace(self.manifest,asset_sources=("source:"+"a"*64,)))

    def test_pending_on_failed_execution(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register("run",self.manifest)
            self.now-=M
            with self.assertRaises(ValueError):
                b.execute("run")
            self.assertIsNone(b.get("run").result_json)

    def test_result_corruption_detected(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register("run",self.manifest)
            b.execute("run")
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE research_runs SET result_sha256='bad'")
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                db.check_integrity()

    def test_v6_migration(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE research_reviews")
            db.execute("DROP TABLE research_runs")
            db.execute("PRAGMA user_version=6")
        with SQLiteStore(self.path) as db:
            self.book(db).register("run",self.manifest)
            self.assertTrue(db.check_integrity())


if __name__=="__main__":
    unittest.main()
