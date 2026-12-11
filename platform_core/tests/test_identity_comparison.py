from dataclasses import replace
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
import unittest

from platform_core.storage import SQLiteStore
from platform_core.identity import resolve_identity
from platform_core.contract_comparison import ComparisonReview,compare_quotes
from platform_core.prediction_markets import market_request

T=datetime(2026,1,1,tzinfo=timezone.utc)
END="2026-02-01T00:00:00Z"


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        s=self.db.add_source(source_id="fixture",reference="synthetic://fixture",
            raw=b"identity",text="identity",parser_version="utf8-v1",
            available_at=T,recorded_at=T)
        self.e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=8,
            quote="identity",categories=["identity"],recorded_at=T)

    def edge(self,target,**changes):
        args=dict(subject="alias.ticker:FIXTURE",predicate="identity.maps_to",
            object=target,polarity="supports",evidence_id=self.e.evidence_id,recorded_at=T)
        self.db.add_relation(**(args|changes))

    def resolve(self,**changes):
        args=dict(cutoff=T,effective_at=T)
        return resolve_identity(self.db,"alias.ticker:FIXTURE",**(args|changes))

    def test_unique(self):
        self.edge("security:fixture")
        r=self.resolve()
        self.assertEqual((r.status,r.canonical),("candidate_mapping","security:fixture"))
        self.assertEqual(len(r.claims),1)

    def test_ambiguous_and_truncated(self):
        self.edge("security:a")
        self.edge("security:b")
        self.assertEqual(self.resolve().status,"ambiguous")
        self.assertEqual(self.resolve(limit=1).status,"incomplete")

    def test_disputed(self):
        self.edge("issuer:a")
        self.edge("issuer:a",polarity="disputes")
        self.assertEqual(self.resolve().status,"contested")

    def test_future_and_expired(self):
        self.edge("issuer:a",recorded_at=T+timedelta(days=1))
        self.edge("issuer:b",valid_until=T)
        self.assertEqual(self.resolve().status,"unresolved")

    def test_no_recursive_alias(self):
        self.edge("alias.ticker:OTHER")
        self.assertEqual(self.resolve().status,"invalid_mapping")


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        self.k={"market":{"ticker":"FIXTURE","market_type":"binary",
            "event_ticker":"FIXTURE","title":"Synthetic question","rules_primary":"Synthetic rule",
            "status":"active","close_time":END,"last_price_dollars":"0.4200"}}
        self.p={"id":"123","conditionId":"0x"+"a"*64,"question":"Synthetic question",
            "description":"Synthetic rule","active":True,"closed":False,"endDate":END,
            "outcomes":'["No","Yes"]',"outcomePrices":'["0.60","0.40"]'}
        self.left=self.save("kalshi.market","FIXTURE",self.k)
        self.right=self.save("polymarket.market","123",self.p)
        self.review=ComparisonReview(self.left.version_id,self.right.version_id,"Yes","Yes",
            "fixture-review",T)

    def save(self,provider,key,obj,recorded=T):
        req=market_request(provider,key)
        raw=json.dumps(obj).encode()
        return self.db.add_source(source_id=json.dumps([provider,key],separators=(",",":")),
            reference=req.reference,raw=raw,text=raw.decode(),parser_version="utf8-v1",
            available_at=recorded,recorded_at=recorded)

    def compare(self,review=None,**changes):
        args=dict(cutoff=T,maximum_age=timedelta(minutes=1),maximum_skew=timedelta(seconds=1))
        return compare_quotes(self.db,review or self.review,**(args|changes))

    def test_decimal_difference_and_outcome_order(self):
        r=self.compare()
        self.assertEqual(r.difference,Decimal("0.0200"))
        self.assertEqual(r.absolute_difference,Decimal("0.0200"))
        self.assertEqual(r.measure,"reported_price_difference")

    def test_missing_price_no_imputation(self):
        with self.assertRaises(ValueError):
            self.compare(replace(self.review,left_outcome="No"))

    def test_review_cutoff_and_age(self):
        with self.assertRaises(ValueError):
            self.compare(replace(self.review,reviewed_at=T+timedelta(seconds=1)))
        with self.assertRaises(ValueError):
            self.compare(cutoff=T+timedelta(minutes=2))

    def test_review_bound_to_recording(self):
        newer=self.save("polymarket.market","123",self.p|{"outcomePrices":'["0.55","0.45"]'},
                        T+timedelta(seconds=2))
        r=replace(self.review,right_source_id=newer.version_id)
        with self.assertRaises(ValueError):
            self.compare(r,cutoff=T+timedelta(seconds=2))
        with self.assertRaises(ValueError):
            self.compare(replace(r,reviewed_at=T+timedelta(seconds=2)),
                         cutoff=T+timedelta(seconds=2))

    def test_missing_rules_or_closed_rejected(self):
        for change in ({"description":""},{"closed":True},{"endDate":"2025-01-01T00:00:00Z"}):
            s=self.save("polymarket.market","123",self.p|change)
            with self.assertRaises(ValueError):
                self.compare(replace(self.review,right_source_id=s.version_id))


if __name__=="__main__":
    unittest.main()
