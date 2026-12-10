from datetime import datetime,timedelta,timezone
import unittest

from platform_core.storage import SQLiteStore
from platform_core.temporal_graph import event_context

T=datetime(2026,1,1,tzinfo=timezone.utc)
L=T+timedelta(days=1)


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        self.source=self.db.add_source(source_id="fixture",reference="synthetic://event",
            raw=b"event claim and relation claim",text="event claim and relation claim",
            parser_version="utf8-v1",available_at=T,recorded_at=T)
        self.e1=self.db.add_evidence(source_version_id=self.source.version_id,start=0,end=11,
            quote="event claim",categories=["event"],recorded_at=T)
        self.e2=self.db.add_evidence(source_version_id=self.source.version_id,start=16,end=30,
            quote="relation claim",categories=["relation"],recorded_at=T)
        self.event=self.db.propose_event(category="operations",evidence_ids=[self.e1.evidence_id],
                                         recorded_at=T)
    def relation(self, **changes):
        args=dict(subject=self.event.event_id,predicate="affects",object="issuer:fixture",
                  polarity="supports",evidence_id=self.e2.evidence_id,recorded_at=T)
        return self.db.add_relation(**(args|changes))

    def test_event_context_provenance(self):
        claim=self.relation()
        result=event_context(self.db,self.event.event_id,cutoff=T)
        self.assertEqual(result.event,self.event)
        self.assertEqual(result.graph.claims,(claim,))
        self.assertEqual([e.quote for e in result.lineage],["event claim","relation claim"])
        self.assertTrue(all(e.raw_sha256==self.source.raw_sha256 for e in result.lineage))
        self.assertFalse(result.lineage_truncated)
        self.assertTrue(self.db.check_integrity())

    def test_reserved_nodes_reject_missing_or_future(self):
        for node in ("event:missing","source:missing","evidence:missing"):
            with self.subTest(node=node),self.assertRaises(ValueError):
                self.relation(object=node)
        future=self.db.propose_event(category="future",evidence_ids=[self.e1.evidence_id],
                                     recorded_at=L)
        with self.assertRaises(ValueError):
            self.relation(object=future.event_id)

    def test_asof_and_lineage_budget(self):
        self.relation(recorded_at=L)
        with self.assertRaises(ValueError):
            event_context(self.db,self.event.event_id,cutoff=T-timedelta(seconds=1))
        result=event_context(self.db,self.event.event_id,cutoff=T)
        self.assertEqual(result.graph.claims,())
        self.assertEqual(len(result.lineage),1)
        result=event_context(self.db,self.event.event_id,cutoff=L,max_evidence=1)
        self.assertTrue(result.lineage_truncated)
        self.assertEqual(len(result.graph.claims),1)


if __name__=="__main__":
    unittest.main()
