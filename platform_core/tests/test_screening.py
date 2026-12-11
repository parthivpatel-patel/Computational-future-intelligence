from datetime import datetime, timedelta, timezone
import unittest

from platform_core.exposure import Holding
from platform_core.screening import BaselinePair, screen_portfolio
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        s=self.db.add_source(source_id="fixture",reference="synthetic://fixture",
            raw=b"event relationship",text="event relationship",parser_version="utf8-v1",
            available_at=T,recorded_at=T)
        self.e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=18,
            quote="event relationship",categories=["fixture"],recorded_at=T)
        self.events=[self.db.propose_event(category=c,evidence_ids=[self.e.evidence_id],
                    recorded_at=T).event_id for c in ("a","b")]
        self.holdings=[Holding("stock","issuer:fixture"),Holding("contract","contract:fixture")]
        for event,holding in zip(self.events,self.holdings):
            self.db.add_relation(subject=event,predicate="related",object=holding.entity,
                polarity="supports",evidence_id=self.e.evidence_id,recorded_at=T)

    def run_screen(self,**changes):
        args=dict(predicates=["related"],cutoff=T,effective_at=T)
        return screen_portfolio(self.db,self.events,self.holdings,**(args|changes))

    def test_baseline_distinction(self):
        r=self.run_screen(baseline=[BaselinePair(self.events[0],"stock")])
        self.assertEqual([f.baseline_status for f in r.findings],
                         ["in_baseline","not_in_supplied_baseline"])
        self.assertEqual([f.minimum_hops for f in r.findings],[1,1])
        self.assertFalse(r.incomplete)

    def test_unspecified_baseline_not_assumed_empty(self):
        self.assertTrue(all(f.baseline_status=="baseline_unspecified"
                            for f in self.run_screen().findings))
        self.assertTrue(all(f.baseline_status=="not_in_supplied_baseline"
                            for f in self.run_screen(baseline=[]).findings))

    def test_shared_budget_and_priority(self):
        r=self.run_screen(max_edges=1)
        self.assertTrue(r.incomplete)
        self.assertEqual(r.unprocessed_event_ids,(self.events[1],))
        self.assertEqual(len(r.reports),1)
        self.assertIn("shared_budget",r.reasons)

    def test_shared_evidence_budget(self):
        r=self.run_screen(max_evidence=1)
        self.assertEqual(r.unprocessed_event_ids,(self.events[1],))
        self.assertTrue(r.incomplete)

    def test_disputes_retained(self):
        self.db.add_relation(subject=self.events[0],predicate="related",
            object=self.holdings[0].entity,polarity="disputes",
            evidence_id=self.e.evidence_id,recorded_at=T)
        self.assertTrue(self.run_screen().findings[0].returned_disputes)

    def test_future_event_rejected_before_budget_skip(self):
        future=self.db.propose_event(category="future",evidence_ids=[self.e.evidence_id],
            recorded_at=T+timedelta(days=1)).event_id
        with self.assertRaises(ValueError):
            screen_portfolio(self.db,[self.events[0],future],self.holdings,
                predicates=["related"],cutoff=T,effective_at=T,max_edges=1)

    def test_invalid_baseline(self):
        for baseline in ([BaselinePair(self.events[0],"unknown")],
                         [BaselinePair(self.events[0],"stock")]*2):
            with self.assertRaises(ValueError):
                self.run_screen(baseline=baseline)

    def test_invalid_budget(self):
        with self.assertRaises(ValueError):
            self.run_screen(max_paths=True)


if __name__=="__main__":
    unittest.main()
