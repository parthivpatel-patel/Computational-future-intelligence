from datetime import datetime,timezone
from decimal import Decimal,localcontext
import unittest

from platform_core.exposure import Holding,candidate_exposures
from platform_core.scenarios import LinearPosition,Shock,evaluate_scenario
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)
D=Decimal


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        s=self.db.add_source(source_id="fixture",reference="synthetic://fixture",
            raw=b"candidate",text="candidate",parser_version="utf8-v1",available_at=T,recorded_at=T)
        self.e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=9,
            quote="candidate",categories=["fixture"],recorded_at=T)
        self.event=self.db.propose_event(category="fixture",evidence_ids=[self.e.evidence_id],
            recorded_at=T)
        self.holdings=[Holding("long","security:a"),Holding("short","security:b"),
                       Holding("other","security:c")]
        for h in self.holdings[:2]:
            self.edge(h.entity)
        self.positions=[LinearPosition("long",D("1000"),"USD"),
            LinearPosition("short",D("-500"),"USD"),LinearPosition("other",D("200"),"USD")]

    def edge(self,target,polarity="supports"):
        self.db.add_relation(subject=self.event.event_id,predicate="related",object=target,
            polarity=polarity,evidence_id=self.e.evidence_id,recorded_at=T)

    def report(self,**changes):
        return candidate_exposures(self.db,self.event.event_id,self.holdings,
            predicates=["related"],cutoff=T,effective_at=T,**changes)

    def evaluate(self,shocks,**changes):
        args=dict(report=self.report(),positions=self.positions,shocks=shocks,currency="USD")
        return evaluate_scenario(**(args|changes))

    def test_signed_conditional_pnl_and_unmodeled(self):
        r=self.evaluate([Shock("long",D("-0.1"),"assumption-a"),
                         Shock("short",D("-0.2"),"assumption-b")])
        self.assertEqual(r.included_conditional_pnl,D("0"))
        self.assertEqual(r.included_gross_exposure,D("1500"))
        self.assertEqual(r.total_gross_exposure,D("1700"))
        self.assertEqual(r.unmodeled_holding_ids,("other",))
        self.assertFalse(r.all_supplied_positions_modeled)

    def test_missing_is_not_zero_shock(self):
        r=self.evaluate([])
        self.assertEqual(r.lines,())
        self.assertEqual(len(r.unmodeled_holding_ids),3)
        self.assertEqual(r.included_gross_exposure,D(0))

    def test_disputes_and_incomplete_preserved(self):
        self.edge("security:a","disputes")
        r=self.evaluate([Shock("long",D("0.05"),"fixture")])
        self.assertTrue(r.lines[0].returned_disputes)
        r=self.evaluate([],report=self.report(max_edges=1))
        self.assertTrue(r.graph_incomplete)

    def test_invalid_or_unlinked_shocks(self):
        for shocks in ([Shock("other",D("0.1"),"fixture")],
                       [Shock("long",D("0.1"),"fixture")]*2):
            with self.assertRaises(ValueError):
                self.evaluate(shocks)

    def test_exact_decimal_under_external_context(self):
        with localcontext() as ctx:
            ctx.prec=2
            r=self.evaluate([Shock("long",D("0.123456"),"fixture")])
        self.assertEqual(r.included_conditional_pnl,D("123.456000"))

    def test_missing_and_mixed_currency_positions(self):
        with self.assertRaises(ValueError):
            self.evaluate([],positions=self.positions[:2])
        with self.assertRaises(ValueError):
            self.evaluate([],positions=self.positions[:2]+[LinearPosition("other",D(1),"EUR")])

    def test_invalid_values(self):
        for value in (1.0,D("NaN"),D("Infinity"),D("11"),D("-1.01")):
            with self.assertRaises(ValueError):
                Shock("long",value,"fixture")


if __name__=="__main__":
    unittest.main()
