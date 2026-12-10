from datetime import datetime, timedelta, timezone, date
from decimal import Decimal
import unittest

from platform_core.authenticated import Plan
from platform_core.market_quality import assemble_pages, align_latest
from platform_core.observations import EconomicObservation,EconomicPage,EquityPage

T=datetime(2026,1,10,tzinfo=timezone.utc)
P=Plan("fred.observations","FIXTURE","2026-01-01","2026-01-10",limit=1)
A=Plan("alpaca.bars","FIXTURE","2026-01-01T00:00:00Z","2026-01-02T00:00:00Z")


def fred(plan, count=2):
    sid="source:"+str(plan.offset)
    row=EconomicObservation(plan.symbol,date(2025,12,1),date(2026,1,1),
                            date(2026,1,10),Decimal(plan.offset),sid,T)
    return plan,EconomicPage(plan.symbol,count,plan.offset,plan.limit,(row,),sid,T)


class QualityTests(unittest.TestCase):
    def test_complete_economic_pages(self):
        result=assemble_pages(P,fred)
        self.assertTrue(result.complete)
        self.assertEqual([p.offset for p in result.plans],[0,1])

    def test_budget_and_missing(self):
        result=assemble_pages(P,fred,max_pages=1)
        self.assertFalse(result.complete)
        self.assertEqual(result.continuation.offset,1)
        result=assemble_pages(P,lambda p:fred(p) if p.offset==0 else None)
        self.assertEqual(result.reason,"page_unavailable")

    def test_count_drift(self):
        with self.assertRaises(ValueError):
            assemble_pages(P,lambda p:fred(p,2+p.offset))

    def test_cycle_detected(self):
        def page(p):
            token="b" if p.page_token=="a" else "a"
            return p,EquityPage(p.symbol,(),token,"source:"+str(p.page_token),T)
        result=assemble_pages(A,page)
        self.assertFalse(result.complete)
        self.assertEqual(result.reason,"pagination_cycle")

    def test_alignment_no_future_or_imputation(self):
        result=align_latest([("macro",T-timedelta(days=1),"s1",1),
            ("macro",T+timedelta(seconds=1),"future",2),
            ("equity",T,"s2",3)],cutoff=T,maximum_age=timedelta(hours=1))
        self.assertEqual([(r.key,r.value,r.fresh) for r in result],
                         [("equity",3,True),("macro",1,False)])

    def test_older_conflict_is_order_independent(self):
        observations=[("a",T,"latest",3),("a",T-timedelta(seconds=1),"old1",1),
                      ("a",T-timedelta(seconds=1),"old2",2)]
        for rows in (observations,list(reversed(observations))):
            with self.assertRaises(ValueError):
                align_latest(rows,cutoff=T,maximum_age=timedelta(seconds=1))

    def test_conflict(self):
        with self.assertRaises(ValueError):
            align_latest([("a",T,"s1",1),("a",T,"s2",2)],cutoff=T,
                         maximum_age=timedelta(seconds=1))


if __name__ == "__main__":
    unittest.main()
