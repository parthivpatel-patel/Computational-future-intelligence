from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import unittest

from platform_core.storage import SQLiteStore
from platform_core.observations import normalize_fred, normalize_equity, select_vintage

T = datetime(2026,1,10,12,0,tzinfo=timezone.utc)
DAY = date(2026,1,5)
FRED = {"units":"lin","output_type":1,"count":2,"offset":0,"limit":100,
        "realtime_start":"2026-01-01","realtime_end":"2026-01-10",
        "observations":[
            {"date":"2025-12-01","realtime_start":"2026-01-01",
             "realtime_end":"2026-01-05","value":"2.10"},
            {"date":"2025-12-01","realtime_start":"2026-01-06",
             "realtime_end":"2026-01-10","value":"2.20"}]}
BAR = {"t":"2026-01-10T11:58:00Z","o":100.1,"h":102,"l":99,"c":101.2,
       "v":100,"n":10,"vw":100.5}
BARS = {"symbol":"FIXTURE","bars":[BAR],"next_page_token":None}


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.db = SQLiteStore(":memory:")
        self.addCleanup(self.db.close)

    def source(self, obj, *, equity=False, recorded=T, reference=None, key=None):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        provider = "alpaca.bars" if equity else "fred.observations"
        default_key = "FIXTURE:1Min:iex:raw" if equity else "FIXTURE"
        default_ref = ("https://data.alpaca.markets/v2/stocks/FIXTURE/bars" if equity
                       else "https://api.stlouisfed.org/fred/series/observations")
        return self.db.add_source(source_id=json.dumps([provider,key or default_key],
                                  separators=(",",":")), reference=reference or default_ref,
                                  raw=raw,text=raw.decode(),parser_version="utf8-v1",
                                  available_at=recorded,recorded_at=recorded)

    def test_fred_vintage_selection(self):
        page = normalize_fred(self.source(FRED),cutoff=T)
        self.assertTrue(page.complete)
        old, = select_vintage([page],vintage_date=DAY,cutoff=T)
        revised, = select_vintage([page],vintage_date=date(2026,1,6),cutoff=T)
        self.assertEqual(old.value, Decimal("2.10"))
        self.assertEqual(revised.value, Decimal("2.20"))
        self.assertEqual(old.source_version_id,page.source_version_id)

    def test_missing_not_imputed(self):
        rows = [FRED["observations"][0] | {"value":"."}]
        page = normalize_fred(self.source(FRED | {"observations":rows,"count":1}),cutoff=T)
        row, = select_vintage([page],vintage_date=DAY,cutoff=T)
        self.assertIsNone(row.value)

    def test_partial_page_visible(self):
        page = normalize_fred(self.source(FRED | {"count":3,"limit":2}),cutoff=T)
        self.assertFalse(page.complete)

    def test_conflicting_vintage_fails(self):
        a = normalize_fred(self.source(FRED),cutoff=T)
        rows = [FRED["observations"][0] | {"value":"9.99"}]
        b = normalize_fred(self.source(FRED | {"observations":rows,"count":1}),cutoff=T)
        with self.assertRaises(ValueError):
            select_vintage([a,b],vintage_date=DAY,cutoff=T)

    def test_no_lookahead(self):
        source = self.source(FRED)
        with self.assertRaises(ValueError):
            normalize_fred(source,cutoff=T-timedelta(seconds=1))
        page = normalize_fred(source,cutoff=T)
        with self.assertRaises(ValueError):
            select_vintage([page],vintage_date=DAY,cutoff=T-timedelta(seconds=1))
        with self.assertRaises(ValueError):
            select_vintage([page],vintage_date=date(2026,1,11),cutoff=T)

    def test_fred_invalid_values(self):
        for value in ("NaN","1e999",None,3.14):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_fred(self.source(FRED | {"count":1,"observations":[
                    FRED["observations"][0] | {"value":value}]}),cutoff=T)

    def test_invalid_vintage_and_pagination(self):
        for data in (FRED | {"count":3}, FRED | {"units":"pch"},
                     FRED | {"observations":[FRED["observations"][0]]*2},
                     FRED | {"count":1,"observations":[FRED["observations"][0] |
                              {"realtime_end":"2025-01-01"}]}):
            with self.subTest(data=data),self.assertRaises(ValueError):
                normalize_fred(self.source(data),cutoff=T)

    def test_equity_exact_decimal_and_provenance(self):
        page = normalize_equity(self.source(BARS,equity=True),cutoff=T)
        bar, = page.bars
        self.assertEqual(bar.open,Decimal("100.1"))
        self.assertEqual(bar.end,bar.start+timedelta(minutes=1))
        self.assertEqual((bar.feed,bar.adjustment),("iex","raw"))
        self.assertEqual(bar.source_version_id,page.source_version_id)
        self.assertTrue(self.db.check_integrity())

    def test_equity_pagination(self):
        page = normalize_equity(self.source(BARS | {"next_page_token":"opaque"},equity=True),cutoff=T)
        self.assertEqual(page.next_page_token,"opaque")

    def test_equity_invalid_bar(self):
        for changes in ({"h":90},{"l":0},{"v":-1},{"n":True},{"o":"100"},
                        {"t":"2026-01-10T12:00:00Z"},{"t":"2026-01-10T11:58:00"},
                        {"t":"2026-01-10T11:58:00.0000001Z"}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                normalize_equity(self.source(BARS | {"bars":[BAR | changes]},equity=True),cutoff=T)

    def test_equity_duplicate_and_mismatched_symbol(self):
        for data in (BARS | {"bars":[BAR,BAR]}, BARS | {"symbol":"WRONG"}):
            with self.assertRaises(ValueError):
                normalize_equity(self.source(data,equity=True),cutoff=T)

    def test_unsupported_feed_and_adjustment(self):
        for key in ("FIXTURE:1Min:sip:raw","FIXTURE:1Min:iex:split","FIXTURE:1Day:iex:raw"):
            with self.assertRaises(ValueError):
                normalize_equity(self.source(BARS,equity=True,key=key),cutoff=T)

    def test_tampered_and_wrong_endpoint(self):
        source = self.source(BARS,equity=True)
        with self.assertRaises(ValueError):
            normalize_equity(replace(source,text="tampered"),cutoff=T)
        with self.assertRaises(ValueError):
            normalize_fred(self.source(FRED,reference="https://example.invalid"),cutoff=T)

    def test_duplicate_json_keys(self):
        with self.assertRaises(ValueError):
            normalize_fred(self.source(b'{"units":"lin","units":"lin"}'),cutoff=T)


if __name__ == "__main__":
    unittest.main()
