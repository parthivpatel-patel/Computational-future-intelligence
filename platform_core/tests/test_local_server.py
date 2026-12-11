from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from platform_core.local_server import create_server,credentials_from_env
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)
TOKEN="a"*43


class LocalServerTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"store.db"
        with SQLiteStore(self.path) as db:
            source=db.add_source(source_id="fixture",reference="synthetic://fixture",
                raw=b"event",text="event",parser_version="utf8-v1",available_at=T,recorded_at=T)
            e=db.add_evidence(source_version_id=source.version_id,start=0,end=5,
                quote="event",categories=["fixture"],recorded_at=T)
            event=db.propose_event(category="fixture",evidence_ids=[e.evidence_id],recorded_at=T)
            db.add_relation(subject=event.event_id,predicate="related",object="issuer:fixture",
                polarity="supports",evidence_id=e.evidence_id,recorded_at=T)
        self.query=dict(event_id=event.event_id,holdings=[dict(holding_id="a",entity="issuer:fixture")],
                        predicates=["related"],cutoff=T.isoformat(),effective_at=T.isoformat())
        self.credentials=credentials_from_env({"CFI_REPORT_TOKEN":TOKEN})

    def request(self,server,**overrides):
        worker=threading.Thread(target=server.handle_request,daemon=True)
        server.timeout=5
        worker.start()
        conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
        headers={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json"}|overrides
        try:
            conn.request("POST","/v1/report",body=json.dumps(self.query),headers=headers)
            response=conn.getresponse()
            return response.status,json.loads(response.read())
        finally:
            conn.close()
            worker.join(timeout=6)
            self.assertFalse(worker.is_alive())

    def test_actual_loopback_http_report(self):
        with create_server(self.path,credentials=self.credentials,port=0) as server:
            self.assertEqual(server.server_address[0],"127.0.0.1")
            status,body=self.request(server)
            self.assertEqual(status,200)
            self.assertEqual(body["result"]["candidates"][0]["holding_id"],"a")

    def test_wrong_host_and_token(self):
        with create_server(self.path,credentials=self.credentials,port=0) as server:
            status,body=self.request(server,Host="external.invalid")
            self.assertEqual(status,400)
            status,body=self.request(server,Authorization="Bearer "+"b"*43)
            self.assertEqual(status,403)

    def test_no_database_creation_and_required_credentials(self):
        with self.assertRaises(FileNotFoundError):
            create_server(self.path.with_name("missing.db"),credentials=self.credentials,port=0)
        self.assertFalse(self.path.with_name("missing.db").exists())
        with self.assertRaises(ValueError):
            credentials_from_env({})
        with self.assertRaises(ValueError):
            credentials_from_env({"CFI_REPORT_TOKEN":"short"})


    def test_research_credential_and_loopback_read(self):
        token="c"*43
        credentials=credentials_from_env({"CFI_RESEARCH_TOKEN":token})
        self.assertEqual(credentials[0].scopes,frozenset(["research:read"]))
        with create_server(self.path,credentials=credentials,port=0) as server:
            worker=threading.Thread(target=server.handle_request,daemon=True)
            server.timeout=5
            worker.start()
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
            try:
                conn.request("POST","/v1/research",body='{"run_id":"missing"}',
                    headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
                response=conn.getresponse()
                self.assertEqual(response.status,404)
                self.assertEqual(json.loads(response.read()),{"error":"research_run_not_found"})
            finally:
                conn.close()
                worker.join(timeout=6)
                self.assertFalse(worker.is_alive())


if __name__=="__main__":
    unittest.main()
