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
            db.execute("DROP TABLE IF EXISTS extraction_batches")
            db.execute("DROP TABLE research_reviews")
            db.execute("DROP TABLE research_runs")
            db.execute("PRAGMA user_version=6")
        with SQLiteStore(self.path) as db:
            self.book(db).register("run",self.manifest)
            self.assertTrue(db.check_integrity())


class HypothesisBookTests(unittest.TestCase):
    def setUp(self):
        from platform_core.hypothesis_screen import BASELINE
        from platform_core.model_gateway import ResearchGrant
        from platform_core.research_book import HypothesisManifest
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"hypotheses.db"
        with SQLiteStore(self.path) as db:
            raw=b"event relation"
            s=db.add_source(source_id="fixture",reference="synthetic://fixture",
                raw=raw,text=raw.decode(),parser_version="utf8-v1",available_at=T,recorded_at=T)
            e=db.add_evidence(source_version_id=s.version_id,start=0,end=5,
                quote="event",categories=["fixture"],recorded_at=T)
            rel=db.add_evidence(source_version_id=s.version_id,start=6,end=14,
                quote="relation",categories=["fixture"],recorded_at=T)
            event=db.propose_event(category="fixture",evidence_ids=[e.evidence_id],recorded_at=T)
            db.add_relation(subject=event.event_id,predicate="related",
                object="issuer:fixture",polarity="supports",evidence_id=rel.evidence_id,recorded_at=T)
            grant=ResearchGrant(BASELINE,event.event_id,(e.evidence_id,rel.evidence_id),
                ("issuer:fixture",),"fixture")
            self.manifest=HypothesisManifest(grant,("related",),T,T)

    def book(self,db):
        return ResearchBook(db,clock=lambda:C)

    def test_baseline_restart_reproduce_and_review(self):
        with SQLiteStore(self.path) as db:
            self.assertIsNone(self.book(db).register("hypothesis",self.manifest).completed_at)
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            run=b.execute("hypothesis")
            result=json.loads(run.result_json)
            self.assertTrue(result["complete"])
            self.assertFalse(result["publication_authorized"])
            receipt=json.loads(result["steps"][1]["output_json"])
            self.assertEqual(receipt["status"],"candidate")
            self.assertFalse(receipt["verified"])
            self.assertEqual(len(receipt["input_sha256"]),64)
            self.assertEqual(len(receipt["output_sha256"]),64)
            self.assertTrue(b.reproduce("hypothesis"))
            self.assertEqual(b.execute("hypothesis"),run)
            self.assertEqual(b.review("hypothesis",disposition="reviewed",
                reviewer_reference="fixture")["result_sha256"],run.result_sha256)
            self.assertTrue(db.check_integrity())
        with SQLiteStore(self.path) as db:
            self.assertEqual(self.book(db).get("hypothesis"),run)

    def test_nonbaseline_requires_explicit_gateway_and_does_not_reinvoke(self):
        from platform_core.model_gateway import Gateway,ModelSpec
        model=ModelSpec("fixture.local","1","local")
        m=replace(self.manifest,grant=replace(self.manifest.grant,model=model))
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register("custom",m)
            with self.assertRaises(ValueError):
                b.execute("custom")
            self.assertIsNone(b.get("custom").completed_at)
            gateway=Gateway({model:lambda raw:b'{"hypotheses":[]}'},max_calls=1)
            run=b.execute("custom",gateway=gateway)
            self.assertEqual(gateway.calls,1)
            self.assertEqual(b.execute("custom",gateway=gateway),run)
            self.assertEqual(gateway.calls,1)
            self.assertEqual(json.loads(json.loads(run.result_json)["steps"][1]["output_json"])["status"],"abstained")
            with self.assertRaises(ValueError):
                b.reproduce("custom")

    def test_scope_immutable_and_external_disabled(self):
        from platform_core.model_gateway import ModelSpec
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register("hypothesis",self.manifest)
            with self.assertRaises(ValueError):
                b.register("hypothesis",replace(self.manifest,predicates=("different",)))
            with self.assertRaises(ValueError):
                b.register("missing",replace(self.manifest,grant=replace(
                    self.manifest.grant,evidence_ids=self.manifest.grant.evidence_ids[1:])))
            with self.assertRaises(ValueError):
                replace(self.manifest,grant=replace(self.manifest.grant,
                    model=ModelSpec("fixture.external","1","external")))

    def test_result_digest_corruption_detected(self):
        with SQLiteStore(self.path) as db:
            b=self.book(db)
            b.register("hypothesis",self.manifest)
            b.execute("hypothesis")
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE research_runs SET result_sha256='bad'")
        with SQLiteStore(self.path) as db:
            with self.assertRaises(StorageError):
                self.book(db).get("hypothesis")


if __name__=="__main__":
    unittest.main()
