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


if __name__=="__main__":
    unittest.main()
