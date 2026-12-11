from datetime import datetime,timedelta,timezone
import json
import unittest
from platform_core.storage import SQLiteStore
from platform_core.event_study import EventStudyPlan
from platform_core.event_research import run_event_research

T=datetime(2026,1,2,15,0,tzinfo=timezone.utc)
M=timedelta(minutes=1)
C=T+10*M


class EventResearchTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        s=self.db.add_source(source_id="event",reference="synthetic://event",
            raw=b"event",text="event",parser_version="utf8-v1",available_at=T,recorded_at=T)
        e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=5,
            quote="event",categories=["fixture"],recorded_at=T)
        event=self.db.propose_event(category="fixture",evidence_ids=[e.evidence_id],
            recorded_at=T,occurred_at=T)
        self.plan=EventStudyPlan(event.event_id,"ASSET","BENCH",20,2,2)
        self.a=self.save("ASSET")
        self.b=self.save("BENCH")

    def save(self,symbol):
        rows=[]
        for i in range(-45,3):
            price=100+(i%3)
            rows.append(dict(t=(T+(i-1)*M).isoformat(),o=price,h=price,l=price,c=price,v=10))
        raw=json.dumps(dict(symbol=symbol,bars=rows,next_page_token=None)).encode()
        return self.db.add_source(source_id=json.dumps(["alpaca.bars",symbol+":1Min:iex:raw"],
            separators=(",",":")),reference="https://data.alpaca.markets/v2/stocks/"+symbol+"/bars",
            raw=raw,text=raw.decode(),parser_version="utf8-v1",available_at=C,recorded_at=C).version_id

    def run_research(self,**changes):
        args=dict(plan=self.plan,asset_sources=[self.a],benchmark_sources=[self.b],
                  alternative_minutes=[25,30],cutoff=C)
        return run_event_research(self.db,**(args|changes))

    def test_real_pipeline_on_synthetic_sources(self):
        r=self.run_research()
        self.assertTrue(r.complete)
        self.assertFalse(r.publication_authorized)
        challenge=json.loads(r.steps[3].output_json)
        self.assertEqual(challenge["computed_count"],3)
        self.assertTrue(challenge["direction_consistent"])
        validation=json.loads(r.steps[4].output_json)
        self.assertEqual(validation["status"],"requires_independent_review")
        self.assertFalse(validation["causal_claim_authorized"])
        self.assertEqual(r,self.run_research())

    def test_missing_sensitivity_window_visible(self):
        r=self.run_research(alternative_minutes=[390])
        self.assertTrue(r.complete)
        challenge=json.loads(r.steps[3].output_json)
        self.assertFalse(challenge["all_windows_available"])
        self.assertIsNone(challenge["direction_consistent"])

    def test_future_event_blocks_workflow(self):
        r=self.run_research(cutoff=T-M)
        self.assertFalse(r.complete)
        self.assertEqual(r.steps[0].status,"abstained")
        self.assertEqual(r.steps[-1].status,"blocked")

    def test_invalid_alternative_windows(self):
        for values in ([],[20],[25,25],[True],[391]):
            with self.assertRaises(ValueError):
                self.run_research(alternative_minutes=values)


if __name__=="__main__":
    unittest.main()
