from datetime import datetime,timedelta,timezone
from decimal import Decimal
from dataclasses import replace
import unittest

from platform_core.forecast_evaluation import Target,Forecast,Resolution,evaluate_binary
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)
R=T+timedelta(days=1)
D=Decimal


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        s=self.db.add_source(source_id="fixture",reference="synthetic://resolution",
            raw=b"resolution",text="resolution",parser_version="utf8-v1",available_at=R,recorded_at=R)
        self.e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=10,
            quote="resolution",categories=["fixture"],recorded_at=R)
        self.targets=[Target("a","Fixture outcome A",T,R),Target("b","Fixture outcome B",T,R)]
        self.forecasts=[Forecast("a","m1",D(".8"),T),Forecast("b","m1",D(".2"),T),
                        Forecast("a","m2",D(".5"),T),Forecast("b","m2",D(".5"),T)]
        self.resolutions=[Resolution("a",1,R,self.e.evidence_id),Resolution("b",0,R,self.e.evidence_id)]

    def evaluate(self,**changes):
        args=dict(targets=self.targets,forecasts=self.forecasts,resolutions=self.resolutions,
                  model_ids=["m1","m2"],cutoff=R,bins=2)
        return evaluate_binary(self.db,**(args|changes))

    def test_exact_brier_on_paired_targets(self):
        r=self.evaluate()
        self.assertEqual(r.paired_target_ids,("a","b"))
        self.assertEqual([s.brier for s in r.scores],[D(".04"),D(".25")])
        self.assertEqual(r.scores[0].bins[0].observed_frequency,D(0))
        self.assertEqual(r.scores[0].bins[1].observed_frequency,D(1))

    def test_missing_coverage_excluded_for_all_models(self):
        r=self.evaluate(forecasts=self.forecasts[:-1])
        self.assertEqual(r.paired_target_ids,("a",))
        self.assertEqual(r.missing_forecast_target_ids,("b",))
        self.assertEqual([s.brier for s in r.scores],[D(".04"),D(".25")])

    def test_future_resolutions_no_score(self):
        r=self.evaluate(cutoff=T)
        self.assertEqual(r.unresolved_target_ids,("a","b"))
        self.assertTrue(all(s.brier is None for s in r.scores))

    def test_late_forecast_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(forecasts=[replace(self.forecasts[0],recorded_at=R)])

    def test_resolution_evidence_required(self):
        with self.assertRaises(ValueError):
            self.evaluate(resolutions=[replace(self.resolutions[0],evidence_id="evidence:"+"a"*64)])

    def test_early_resolution_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(resolutions=[replace(self.resolutions[0],recorded_at=T)])

    def test_duplicate_records_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(forecasts=self.forecasts+[self.forecasts[0]])
        with self.assertRaises(ValueError):
            self.evaluate(resolutions=self.resolutions+[self.resolutions[0]])

    def test_probability_and_calibration_boundary(self):
        for p in (1.0,D("NaN"),D("-0.1"),D("1.01")):
            with self.assertRaises(ValueError):
                Forecast("a","m1",p,T)
        r=self.evaluate(forecasts=[Forecast("a","m1",D(1),T),Forecast("a","m2",D(0),T)])
        self.assertEqual(r.scores[0].brier,D(0))
        self.assertEqual(r.scores[0].bins[-1].count,1)
        self.assertEqual(r.scores[1].brier,D(1))


if __name__=="__main__":
    unittest.main()
