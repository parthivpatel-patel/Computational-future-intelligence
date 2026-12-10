from datetime import datetime,timedelta,timezone
from pathlib import Path
import tempfile
import unittest

from platform_core.storage import SQLiteStore
from platform_core.temporal_graph import traverse

T=datetime(2026,1,1,tzinfo=timezone.utc)
L=T+timedelta(days=1)
A,B,C="issuer:a","issuer:b","issuer:c"


class GraphTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"graph.db"
        self.db=SQLiteStore(self.path)
        self.addCleanup(self.db.close)
        s=self.db.add_source(source_id="fixture",reference="synthetic://graph",
            raw=b"fixture claim",text="fixture claim",parser_version="utf8-v1",
            available_at=T,recorded_at=T)
        self.e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=13,
            quote="fixture claim",categories=["relation"],recorded_at=T)

    def add(self,subject=A,object=B,**kwargs):
        args=dict(subject=subject,object=object,predicate="supplies",
                  polarity="supports",evidence_id=self.e.evidence_id,recorded_at=T)
        return self.db.add_relation(**(args|kwargs))

    def test_persistence_and_provenance(self):
        claim=self.add()
        with SQLiteStore(self.path) as other:
            self.assertEqual(other.relations_from(A,cutoff=T),(claim,))
            self.assertEqual(claim.evidence_id,self.e.evidence_id)
            self.assertTrue(other.check_integrity())

    def test_dual_time(self):
        claim=self.add(recorded_at=L,valid_from=T,valid_until=L)
        self.assertEqual(self.db.relations_from(A,cutoff=T,effective_at=T),())
        self.assertEqual(self.db.relations_from(A,cutoff=L,effective_at=T),(claim,))
        self.assertEqual(self.db.relations_from(A,cutoff=L,effective_at=L),())

    def test_unknown_or_future_evidence_rejected(self):
        with self.assertRaises(ValueError):
            self.add(evidence_id="missing")
        with self.assertRaises(ValueError):
            self.add(recorded_at=T-timedelta(seconds=1))

    def test_conflict_and_idempotency(self):
        self.assertEqual(self.add(),self.add())
        with self.assertRaises(ValueError):
            self.add(recorded_at=L)

    def test_cycle_and_depth(self):
        self.add(A,B)
        self.add(B,C)
        self.add(C,A)
        result=traverse(self.db,A,cutoff=T,max_depth=10)
        self.assertEqual(result.visited,(A,B,C))
        self.assertEqual(len(result.claims),3)
        self.assertFalse(result.truncated)
        self.assertEqual(len(traverse(self.db,A,cutoff=T,max_depth=1).claims),1)

    def test_disputed_relationship_not_expanded(self):
        self.add(A,B,polarity="disputes")
        self.add(B,C)
        result=traverse(self.db,A,cutoff=T)
        self.assertEqual(result.visited,(A,))
        self.assertEqual(len(result.claims),1)

    def test_budget_reports_truncation(self):
        self.add(A,B)
        self.add(A,C)
        result=traverse(self.db,A,cutoff=T,max_edges=1)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.claims),1)

    def test_transaction_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with self.db.transaction():
                self.add()
                raise RuntimeError("abort")
        self.assertEqual(self.db.relations_from(A,cutoff=T),())

    def test_invalid_claims(self):
        for kwargs in ({"subject":"no namespace"},{"predicate":"Bad"},
                       {"polarity":"fact"},{"valid_from":L,"valid_until":T}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.add(**kwargs)


if __name__=="__main__":
    unittest.main()
