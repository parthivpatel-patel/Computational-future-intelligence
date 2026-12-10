from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from platform_core.ingestion import Grant, Ingestor, Limits, ProviderError, UTF8Parser
from platform_core.prediction_markets import (
    PredictionMarketProvider, market_request, normalize_market,
)
from platform_core.provider_control import ProviderControl
from platform_core.storage import SQLiteStore
from platform_core.transport import Throttled

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
K = market_request("kalshi.market", "FIXTURE-1")
P = market_request("polymarket.market", "123")
KDATA = {"market": {"ticker":"FIXTURE-1","market_type":"binary",
    "event_ticker":"FIXTURE","title":"Synthetic economic event",
    "status":"active","rules_primary":"Synthetic rule A",
    "rules_secondary":"Synthetic rule B","close_time":"2026-02-01T00:00:00Z",
    "yes_bid_dollars":"0.4100","yes_ask_dollars":"0.4300",
    "last_price_dollars":"0.4200","no_bid_dollars":"0.5700",
    "no_ask_dollars":"0.5900"}}
PDATA = {"id":"123","conditionId":"0x"+"a"*64,"question":"Synthetic event",
    "description":"Synthetic resolution terms","resolutionSource":"Fixture agency",
    "endDate":"2026-02-01T00:00:00Z","active":True,"closed":False,
    "outcomes":"[\"No\", \"Yes\"]","outcomePrices":"[\"0.6000\", \"0.4000\"]"}


class Transport:
    def __init__(self, raw):
        self.raw = raw
        self.calls = []

    def get(self, endpoint, *, max_bytes):
        self.calls.append(endpoint.url)
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


class MarketTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "market.db"

    def acquire(self, db, request, data, *, grant=True):
        raw = data if isinstance(data, (bytes, Exception)) else json.dumps(data).encode()
        tr = Transport(raw)
        control = ProviderControl(db, clock=lambda:T, wait_seconds=0)
        provider = PredictionMarketProvider(request.provider, [request.key],
            user_agent="fixture", control=control, transport_factory=lambda *a, **k:tr)
        engine = Ingestor(db, [provider], UTF8Parser(),
            [Grant(*request.identity,"fixture-grant")] if grant else [],
            limits=Limits(minimum_interval=0), clock=lambda:T)
        return engine.ingest(request), tr

    def test_kalshi_snapshot_and_persistence(self):
        with SQLiteStore(self.path) as db:
            receipt, tr = self.acquire(db, K, KDATA)
            self.assertEqual(receipt.status, "stored")
            self.assertEqual(tr.calls, [K.reference])
        with SQLiteStore(self.path) as db:
            source = db.source_version(receipt.version_id)
            snap = normalize_market(source, cutoff=T)
            self.assertEqual(snap.outcomes[0].bid, Decimal("0.4100"))
            self.assertEqual(snap.outcomes[0].reported_price, Decimal("0.4200"))
            self.assertIsNone(snap.outcomes[1].reported_price)
            self.assertEqual(snap.rules, ("Synthetic rule A","Synthetic rule B"))
            self.assertEqual(snap.source_version_id, source.version_id)
            self.assertTrue(db.check_integrity())

    def test_polymarket_outcome_order(self):
        with SQLiteStore(self.path) as db:
            receipt, _ = self.acquire(db, P, PDATA)
            self.assertEqual(receipt.status, "stored")
            snap = normalize_market(db.source_version(receipt.version_id), cutoff=T)
            self.assertEqual([(o.label,o.reported_price) for o in snap.outcomes],
                             [("No",Decimal("0.6000")),("Yes",Decimal("0.4000"))])
            self.assertIsNone(snap.outcomes[1].bid)
            self.assertTrue(snap.active)

    def test_denied_before_io(self):
        with SQLiteStore(self.path) as db:
            receipt, tr = self.acquire(db, K, KDATA, grant=False)
            self.assertEqual(receipt.status, "rejected")
            self.assertFalse(tr.calls)
            self.assertIsNone(db.provider_control("kalshi"))

    def test_bad_identity_rejected(self):
        with SQLiteStore(self.path) as db:
            receipt, _ = self.acquire(db, P, PDATA | {"id":"456"})
            self.assertEqual(receipt.status, "failed")
            self.assertEqual(db.sources_as_of(T), ())

    def test_bad_prices_rejected(self):
        for value in ("1.1","NaN","-0.1",0.4,"1e-1"):
            with self.subTest(value=value), SQLiteStore(":memory:") as db:
                receipt, _ = self.acquire(db,K,{"market":KDATA["market"] |
                    {"yes_bid_dollars":value}})
                self.assertEqual(receipt.status,"failed")

    def test_unknown_prices_not_imputed(self):
        with SQLiteStore(self.path) as db:
            receipt, _ = self.acquire(db,P,PDATA | {"outcomePrices":None})
            snap = normalize_market(db.source_version(receipt.version_id), cutoff=T)
            self.assertTrue(all(o.reported_price is None for o in snap.outcomes))

    def test_bad_outcome_arrays(self):
        for changes in ({"outcomes":"[\"Yes\",\"Yes\"]"},
                        {"outcomePrices":"[\"0.4\"]"},
                        {"conditionId":"not-a-condition"},
                        {"active":"true"}):
            with self.subTest(changes=changes), SQLiteStore(":memory:") as db:
                receipt, _ = self.acquire(db,P,PDATA | changes)
                self.assertEqual(receipt.status,"failed")

    def test_duplicate_json_keys_rejected(self):
        with SQLiteStore(self.path) as db:
            receipt, _ = self.acquire(db,P,b'{"id":"123","id":"123"}')
            self.assertEqual(receipt.status,"failed")

    def test_cutoff_and_tampered_source(self):
        with SQLiteStore(self.path) as db:
            receipt, _ = self.acquire(db,K,KDATA)
            source = db.source_version(receipt.version_id)
            with self.assertRaises(ValueError):
                normalize_market(source, cutoff=T-timedelta(seconds=1))
            with self.assertRaises(ValueError):
                normalize_market(replace(source, text="altered"), cutoff=T)

    def test_restriction_persists(self):
        with SQLiteStore(self.path) as db:
            receipt, _ = self.acquire(db,K,Throttled("restriction"))
            self.assertEqual(receipt.status,"failed")
        with SQLiteStore(self.path) as db:
            receipt, tr = self.acquire(db,K,KDATA)
            self.assertEqual(receipt.status,"failed")
            self.assertFalse(tr.calls)

    def test_invalid_identifier(self):
        for provider,key in (("kalshi.market","../orders"),("polymarket.market","01"),
                             ("polymarket.market","1?x=2"),("other","1")):
            with self.subTest(provider=provider,key=key), self.assertRaises(ValueError):
                market_request(provider,key)


if __name__ == "__main__":
    unittest.main()
