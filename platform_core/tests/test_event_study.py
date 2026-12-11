from dataclasses import replace
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
import unittest

from platform_core.event_study import EventStudyPlan,estimate_event_study
from platform_core.storage import SQLiteStore

T=datetime(2026,1,2,15,0,tzinfo=timezone.utc)
M=timedelta(minutes=1)
C=T+10*M


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        s=self.db.add_source(source_id="event",reference="synthetic://event",
            raw=b"event",text="event",parser_version="utf8-v1",available_at=T,recorded_at=T)
        e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=5,
            quote="event",categories=["fixture"],recorded_at=T)
        self.event=self.db.propose_event(category="fixture",evidence_ids=[e.evidence_id],
                                        recorded_at=T,occurred_at=T)
        self.plan=EventStudyPlan(self.event.event_id,"ASSET","BENCH",20,2,2)
        self.a=self.rows()
        self.b=self.rows()
        self.sa=self.save("ASSET",self.a)
        self.sb=self.save("BENCH",self.b)

    def rows(self):
        result=[]
        for i in range(-23,3):
            price=100+(i%3)
            result.append(dict(t=(T+(i-1)*M).isoformat(),o=price,h=price,l=price,c=price,v=10))
        return result

    def save(self,symbol,rows,recorded=C):
        raw=json.dumps(dict(symbol=symbol,bars=rows,next_page_token=None)).encode()
        return self.db.add_source(source_id=json.dumps(["alpaca.bars",symbol+":1Min:iex:raw"],
            separators=(",",":")),reference="https://data.alpaca.markets/v2/stocks/"+symbol+"/bars",
            raw=raw,text=raw.decode(),parser_version="utf8-v1",available_at=recorded,
            recorded_at=recorded).version_id

    def study(self,**changes):
        args=dict(plan=self.plan,asset_sources=[self.sa],benchmark_sources=[self.sb],cutoff=C)
        return estimate_event_study(self.db,**(args|changes))

    def test_identical_returns_zero_abnormal(self):
        r=self.study()
        self.assertEqual(r.beta,Decimal(1))
        self.assertEqual(r.intercept,Decimal(0))
        self.assertEqual(r.cumulative_abnormal_return,Decimal(0))
        self.assertEqual(len(r.estimation),20)
        self.assertEqual(r.estimation[-1].end,T-2*M)
        self.assertEqual(r.event_window[0].observation.end,T+M)
        self.assertEqual(r.event_window[0].observation.asset_sources,(self.sa,self.sa))

    def test_post_shock_not_used_to_fit(self):
        rows=[dict(row) for row in self.a]
        rows[-1].update(o=110,h=110,l=110,c=110)
        r=self.study(asset_sources=[self.save("ASSET",rows)])
        self.assertEqual(r.beta,Decimal(1))
        self.assertGreater(r.cumulative_abnormal_return,Decimal(0))

    def test_missing_window_rejected(self):
        with self.assertRaises(ValueError):
            self.study(asset_sources=[self.save("ASSET",self.a[:-1])])

    def test_conflicting_versions_rejected(self):
        rows=[dict(row) for row in self.a]
        rows[-1].update(o=110,h=110,l=110,c=110)
        with self.assertRaises(ValueError):
            self.study(asset_sources=[self.sa,self.save("ASSET",rows)])

    def test_future_source_and_window_rejected(self):
        with self.assertRaises(ValueError):
            self.study(cutoff=C-M)
        with self.assertRaises(ValueError):
            self.study(cutoff=T+M)

    def test_zero_benchmark_variation(self):
        rows=[dict(row,o=100,h=100,l=100,c=100) for row in self.b]
        with self.assertRaises(ValueError):
            self.study(benchmark_sources=[self.save("BENCH",rows)])

    def test_symbol_mismatch(self):
        with self.assertRaises(ValueError):
            self.study(benchmark_sources=[self.sa])

    def test_zero_volume_rejected(self):
        rows=[dict(row) for row in self.a]
        rows[-1]["v"]=0
        with self.assertRaises(ValueError):
            self.study(asset_sources=[self.save("ASSET",rows)])

    def test_bad_plan(self):
        for changes in ({"estimation_minutes":2},{"benchmark":"ASSET"},{"event_minutes":True}):
            with self.assertRaises(ValueError):
                replace(self.plan,**changes)


    def linked_impact(self,*,asset_sources=None,cutoff=C,additional_holdings=()):
        from platform_core.event_impact import EquityStudyInput,estimate_linked_impact
        from platform_core.exposure import Holding
        selection=EquityStudyInput(Holding("equity","issuer:fixture"),self.plan,
            (self.sa,) if asset_sources is None else asset_sources,(self.sb,))
        return estimate_linked_impact(self.db,self.event.event_id,(selection,),
            predicates=("related",),cutoff=cutoff,effective_at=T,
            additional_holdings=additional_holdings)

    def add_path(self,polarity="supports",recorded=T):
        return self.db.add_relation(subject=self.event.event_id,predicate="related",
            object="issuer:fixture",polarity=polarity,evidence_id=self.event.evidence_ids[0],
            recorded_at=recorded)

    def test_linked_impact_computed_and_prediction_graph_only(self):
        from platform_core.exposure import Holding
        self.add_path()
        self.db.add_relation(subject="issuer:fixture",predicate="related",
            object="contract:fixture",polarity="supports",
            evidence_id=self.event.evidence_ids[0],recorded_at=T)
        result=self.linked_impact(additional_holdings=(Holding("prediction","contract:fixture"),))
        self.assertTrue(result.complete)
        self.assertFalse(result.causal_claim_authorized)
        self.assertFalse(result.live_signal_authorized)
        self.assertEqual(len(result.equities),1)
        self.assertEqual(result.equities[0].path_status,"candidate_path")
        self.assertEqual(result.equities[0].study_status,"computed_descriptive")
        self.assertEqual(result.equities[0].study.cumulative_abnormal_return,Decimal(0))
        self.assertEqual({p.holding_id for p in result.exposure.candidates},{"equity","prediction"})

    def test_linked_impact_unmatched_not_zero(self):
        result=self.linked_impact()
        self.assertFalse(result.complete)
        self.assertEqual(result.equities[0].path_status,"no_returned_path")
        self.assertIsNone(result.equities[0].study)
        self.assertEqual(result.exposure.unmatched_holding_ids,("equity",))

    def test_linked_impact_contested_and_missing_bars(self):
        self.add_path()
        self.add_path("disputes")
        result=self.linked_impact(asset_sources=(self.save("ASSET",self.a[:-1]),))
        self.assertFalse(result.complete)
        self.assertEqual(result.equities[0].path_status,"contested_candidate")
        self.assertEqual(result.equities[0].study_status,"unavailable")
        self.assertIsNone(result.equities[0].study)
        self.assertTrue(result.exposure.candidates[0].contested)

    def test_linked_impact_future_graph_claim_not_visible(self):
        self.add_path(recorded=C+M)
        result=self.linked_impact()
        self.assertEqual(result.equities[0].path_status,"no_returned_path")
        self.assertIsNone(result.equities[0].study)

    def test_prediction_contract_not_treated_as_equity(self):
        from platform_core.event_impact import EquityStudyInput
        from platform_core.exposure import Holding
        with self.assertRaises(ValueError):
            EquityStudyInput(Holding("prediction","contract:fixture"),self.plan,
                (self.sa,),(self.sb,))


if __name__=="__main__":
    unittest.main()
