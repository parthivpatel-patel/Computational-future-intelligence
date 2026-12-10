from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from platform_core.ingestion import Grant, Ingestor, Limits, LocalFileProvider, Request, UTF8Parser
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)


class ReportTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        self.db=self.root/"store.db"
        self.query=self.root/"query.json"

    def run_cli(self):
        return subprocess.run([sys.executable,"-m","platform_core.report_cli",
                               "--database",str(self.db),"--query",str(self.query)],
                              capture_output=True,text=True,timeout=15)

    def seed(self):
        raw=b"synthetic event; synthetic relationship"
        source_file=self.root/"source.txt"
        source_file.write_bytes(raw)
        req=Request("fixture.local","1","synthetic://source")
        with SQLiteStore(self.db) as db:
            receipt=Ingestor(db,[LocalFileProvider(req.provider,{req.key:source_file})],
                UTF8Parser(),[Grant(*req.identity,"fixture")],
                limits=Limits(minimum_interval=0),clock=lambda:T).ingest(req)
            self.assertEqual(receipt.status,"stored")
            evidence=db.add_evidence(source_version_id=receipt.version_id,start=0,end=len(raw),
                     quote=raw.decode(),categories=["fixture"],recorded_at=T)
            event=db.propose_event(category="fixture",evidence_ids=[evidence.evidence_id],
                                   recorded_at=T)
            db.add_relation(subject=event.event_id,predicate="related_to",
                object="issuer:fixture",polarity="supports",evidence_id=evidence.evidence_id,
                recorded_at=T)
            db.add_relation(subject="issuer:fixture",predicate="related_to",
                object="contract:fixture",polarity="supports",evidence_id=evidence.evidence_id,
                recorded_at=T)
            self.assertTrue(db.check_integrity())
        return dict(event_id=event.event_id,holdings=[
            {"holding_id":"a","entity":"issuer:fixture"},
            {"holding_id":"b","entity":"contract:fixture"},
            {"holding_id":"c","entity":"issuer:unmatched"}],
            predicates=["related_to"],cutoff=T.isoformat(),effective_at=T.isoformat())

    def test_end_to_end_persistent_report(self):
        query=self.seed()
        self.query.write_text(json.dumps(query))
        run=self.run_cli()
        self.assertEqual(run.returncode,0,run.stderr)
        report=json.loads(run.stdout)
        self.assertEqual(report["kind"],"candidate_relationship_report")
        result=report["result"]
        self.assertEqual([p["holding_id"] for p in result["candidates"]],["a","b"])
        self.assertEqual(result["unmatched_holding_ids"],["c"])
        self.assertEqual(result["lineage"][0]["quote"],"synthetic event; synthetic relationship")
        self.assertFalse(result["incomplete"])

    def test_explicit_truncation(self):
        self.query.write_text(json.dumps(self.seed()|{"max_depth":3,"max_paths":1}))
        run=self.run_cli()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertTrue(json.loads(run.stdout)["result"]["incomplete"])

    def test_missing_database_not_created(self):
        self.query.write_text(json.dumps(dict(event_id="event:"+"a"*64,
            holdings=[{"holding_id":"a","entity":"issuer:fixture"}],
            predicates=["related_to"],cutoff=T.isoformat(),effective_at=T.isoformat())))
        result=self.run_cli()
        self.assertEqual(result.returncode,2)
        self.assertFalse(self.db.exists())

    def test_invalid_input_does_not_echo_values(self):
        self.query.write_text('{"private-value":1,"private-value":2}')
        result=self.run_cli()
        self.assertEqual(result.returncode,2)
        self.assertNotIn("private-value",result.stderr)
        self.assertEqual(result.stdout,"")


if __name__=="__main__":
    unittest.main()
