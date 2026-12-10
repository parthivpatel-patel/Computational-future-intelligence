from datetime import datetime, timezone
import json
import unittest
from unittest.mock import patch
from platform_core.authenticated import Plan, authenticated_get, AuthenticatedProvider, next_plan
from platform_core.ingestion import Grant, Ingestor, Limits, UTF8Parser
from platform_core.observations import normalize_fred
from platform_core.provider_control import ProviderControl
from platform_core.storage import SQLiteStore
from platform_core.transport import TransportDenied, Throttled

T = datetime(2026,1,10,tzinfo=timezone.utc)
F = Plan("fred.observations","FIXTURE","2026-01-01","2026-01-10",limit=1)
A = Plan("alpaca.bars","FIXTURE","2026-01-01T00:00:00Z","2026-01-02T00:00:00Z")
DATA = {"units":"lin","output_type":1,"count":2,"offset":0,"limit":1,
        "realtime_start":"2026-01-01","realtime_end":"2026-01-10",
        "observations":[{"date":"2025-12-01","realtime_start":"2026-01-01",
                         "realtime_end":"2026-01-10","value":"1.2"}]}
RAW = json.dumps(DATA).encode()

class Transport:
    def __init__(self, endpoint, raw=RAW):
        self.endpoints = {endpoint}
        self.raw = raw
        self.calls = []
    def _get(self, endpoint,target,headers,*,max_bytes):
        self.calls.append((endpoint,target,headers))
        return self.raw
    def _run(self, endpoint,*,max_bytes,plan):
        self.calls.append((endpoint,plan))
        if isinstance(self.raw,Exception):
            raise self.raw
        return self.raw


class AuthTests(unittest.TestCase):
    def test_plan_identity(self):
        self.assertEqual(Plan.from_key(F.key),F)
        self.assertNotEqual(F.key,Plan("fred.observations","FIXTURE",F.start,F.end,1,1).key)
        self.assertNotIn("api_key",F.request.reference)
        with self.assertRaises(ValueError):
            Plan.from_key(F.key+" ")

    def test_fred_secret_query_only(self):
        tr = Transport(F.endpoint)
        self.assertEqual(authenticated_get(tr,F,max_bytes=1000,
            env={"FRED_API_KEY":"fixture123"}),RAW)
        self.assertIn("api_key=fixture123",tr.calls[0][1])
        self.assertEqual(tr.calls[0][2],{})
        self.assertNotIn("fixture123",F.key)

    def test_alpaca_headers_only(self):
        tr = Transport(A.endpoint)
        authenticated_get(tr,A,max_bytes=1000,env={
            "APCA_API_KEY_ID":"fixturekey","APCA_API_SECRET_KEY":"fixturesecret"})
        self.assertNotIn("fixturekey",tr.calls[0][1])
        self.assertEqual(tr.calls[0][2]["APCA-API-SECRET-KEY"],"fixturesecret")
        self.assertIn("feed=iex",tr.calls[0][1])

    def test_missing_secret_before_io(self):
        tr = Transport(F.endpoint)
        with self.assertRaises(TransportDenied):
            authenticated_get(tr,F,max_bytes=1000,env={})
        self.assertFalse(tr.calls)

    def test_echo_rejected(self):
        tr = Transport(F.endpoint,b'{"echo":"fixture123"}')
        with self.assertRaises(TransportDenied):
            authenticated_get(tr,F,max_bytes=1000,env={"FRED_API_KEY":"fixture123"})

    def test_invalid_plan(self):
        for args in (("fred.observations","a&key=x",F.start,F.end),
                     ("alpaca.bars","../orders",A.start,A.end)):
            with self.assertRaises(ValueError):
                Plan(*args)

    def test_end_to_end_journal_and_next_page(self):
        with SQLiteStore(":memory:") as db:
            tr=Transport(F.endpoint)
            p=AuthenticatedProvider([F],user_agent="fixture",control=ProviderControl(
                db,clock=lambda:T,wait_seconds=0),transport_factory=lambda *a,**k:tr)
            result=Ingestor(db,[p],UTF8Parser(),[Grant(*F.request.identity,"fixture")],
                limits=Limits(minimum_interval=0),clock=lambda:T).ingest(F.request)
            self.assertEqual(result.status,"stored")
            self.assertEqual(db.acquisition(result.journal_id)["source_key"],F.key)
            page=normalize_fred(db.source_version(result.version_id),cutoff=T)
            self.assertEqual(next_plan(F,page).offset,1)
            self.assertTrue(db.check_integrity())

    def test_wrong_page_rejected(self):
        with SQLiteStore(":memory:") as db:
            tr=Transport(F.endpoint,json.dumps(DATA | {"offset":1}).encode())
            p=AuthenticatedProvider([F],user_agent="fixture",control=ProviderControl(
                db,clock=lambda:T),transport_factory=lambda *a,**k:tr)
            with self.assertRaises(Exception) as error:
                p.fetch(F.request,max_bytes=1000)
            self.assertEqual(str(error.exception),"invalid authenticated response")


if __name__ == "__main__":
    unittest.main()
