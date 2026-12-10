from datetime import datetime, timedelta, timezone
import unittest

from platform_core.storage import SQLiteStore
from platform_core.exposure import Holding, candidate_exposures

T = datetime(2026,1,1,tzinfo=timezone.utc)
L = T + timedelta(days=1)


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.db = SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        source = self.db.add_source(source_id="fixture",reference="synthetic://exposure",
            raw=b"event relation dispute",text="event relation dispute",parser_version="utf8-v1",
            available_at=T,recorded_at=T)
        self.e = self.db.add_evidence(source_version_id=source.version_id,
            start=0,end=5,quote="event",categories=["event"],recorded_at=T)
        self.r = self.db.add_evidence(source_version_id=source.version_id,
            start=6,end=14,quote="relation",categories=["relation"],recorded_at=T)
        self.d = self.db.add_evidence(source_version_id=source.version_id,
            start=15,end=22,quote="dispute",categories=["relation"],recorded_at=T)
        self.event = self.db.propose_event(category="operations",
            evidence_ids=[self.e.evidence_id],recorded_at=T)
        self.holdings = [Holding("equity","issuer:fixture"),
                         Holding("contract","contract:fixture"),
                         Holding("other","issuer:other")]

    def edge(self, subject, target, **changes):
        args = dict(subject=subject,predicate="related_to",object=target,
                    polarity="supports",evidence_id=self.r.evidence_id,recorded_at=T)
        return self.db.add_relation(**(args|changes))

    def query(self, **changes):
        args=dict(predicates=["related_to"],cutoff=T,effective_at=T)
        return candidate_exposures(self.db,self.event.event_id,self.holdings,
                                   **(args|changes))

    def test_cross_domain_candidate_paths(self):
        a=self.edge(self.event.event_id,"issuer:fixture")
        b=self.edge("issuer:fixture","contract:fixture")
        result=self.query()
        self.assertEqual([(p.holding_id,p.supporting) for p in result.candidates],
                         [("equity",(a,)),("contract",(a,b))])
        self.assertEqual(result.unmatched_holding_ids,("other",))
        self.assertEqual([x.quote for x in result.lineage],["event","relation"])
        self.assertFalse(result.incomplete)

    def test_disputed_path_preserved(self):
        self.edge(self.event.event_id,"issuer:fixture")
        dispute=self.edge(self.event.event_id,"issuer:fixture",polarity="disputes",
                          evidence_id=self.d.evidence_id)
        self.edge("issuer:fixture","contract:fixture")
        result=self.query()
        self.assertTrue(all(p.contested for p in result.candidates))
        self.assertTrue(all(dispute in p.disputes for p in result.candidates))
        self.assertIn("dispute",[x.quote for x in result.lineage])

    def test_dispute_only_not_expanded(self):
        self.edge(self.event.event_id,"issuer:fixture",polarity="disputes")
        self.edge("issuer:fixture","contract:fixture")
        self.assertFalse(self.query().candidates)

    def test_no_reverse_or_unapproved_predicate(self):
        self.edge("issuer:fixture",self.event.event_id)
        self.edge(self.event.event_id,"contract:fixture",predicate="other")
        self.assertFalse(self.query().candidates)

    def test_cutoffs(self):
        self.edge(self.event.event_id,"issuer:fixture",recorded_at=L)
        self.edge(self.event.event_id,"contract:fixture",valid_from=L)
        self.assertFalse(self.query().candidates)
        self.assertEqual(len(self.query(cutoff=L,effective_at=L).candidates),2)

    def test_cycle_and_depth(self):
        self.edge(self.event.event_id,"issuer:fixture")
        self.edge("issuer:fixture",self.event.event_id)
        self.edge("issuer:fixture","contract:fixture")
        self.assertEqual(len(self.query(max_depth=1).candidates),1)
        self.assertEqual(len(self.query().candidates),2)

    def test_edge_and_path_budgets(self):
        self.edge(self.event.event_id,"issuer:fixture")
        self.edge(self.event.event_id,"contract:fixture")
        self.assertIn("edge_budget",self.query(max_edges=1).reasons)
        self.assertIn("path_budget",self.query(max_paths=1).reasons)

    def test_lineage_budget_is_explicit(self):
        self.edge(self.event.event_id,"issuer:fixture")
        result=self.query(max_evidence=1)
        self.assertIn("evidence_budget",result.reasons)
        self.assertEqual(len(result.lineage),1)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            self.query(predicates=[])
        with self.assertRaises(ValueError):
            self.query(max_paths=True)
        with self.assertRaises(ValueError):
            Holding("x",self.event.event_id)
        with self.assertRaises(ValueError):
            candidate_exposures(self.db,self.event.event_id,[self.holdings[0]]*2,
                predicates=["related_to"],cutoff=T,effective_at=T)

    def test_future_event_rejected(self):
        with self.assertRaises(ValueError):
            self.query(cutoff=T-timedelta(seconds=1))


if __name__=="__main__":
    unittest.main()
