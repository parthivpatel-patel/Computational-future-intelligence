from datetime import datetime,timezone
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest

from platform_core.report_api import Credential,ReportApplication,token_digest
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)
TOKEN="a"*43
SCREEN="b"*43
RESEARCH="d"*43


class ApiTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db"
        with SQLiteStore(self.path) as db:
            source=db.add_source(source_id="fixture",reference="synthetic://fixture",
                raw=b"candidate",text="candidate",parser_version="utf8-v1",
                available_at=T,recorded_at=T)
            e=db.add_evidence(source_version_id=source.version_id,start=0,end=9,
                quote="candidate",categories=["fixture"],recorded_at=T)
            event=db.propose_event(category="fixture",evidence_ids=[e.evidence_id],recorded_at=T)
            db.add_relation(subject=event.event_id,predicate="related",object="issuer:fixture",
                polarity="supports",evidence_id=e.evidence_id,recorded_at=T)
            self.event=event.event_id
            from platform_core.research_book import ResearchBook,HypothesisManifest
            from platform_core.hypothesis_screen import BASELINE
            from platform_core.model_gateway import ResearchGrant
            grant=ResearchGrant(BASELINE,event.event_id,(e.evidence_id,),("issuer:fixture",),"fixture")
            book=ResearchBook(db,clock=lambda:T)
            manifest=HypothesisManifest(grant,("related",),T,T)
            book.register("pending",manifest)
            book.register("completed",manifest)
            book.execute("completed")
            book.review("completed",disposition="reviewed",reviewer_reference="fixture")
        self.opens=0
        def factory():
            self.opens+=1
            return SQLiteStore(self.path)
        self.app=ReportApplication(factory,[
            Credential(token_digest(TOKEN),frozenset(["report:read"])),
            Credential(token_digest(SCREEN),frozenset(["screen:read"])),
            Credential(token_digest(RESEARCH),frozenset(["research:read"]))])
        self.query=dict(event_id=self.event,holdings=[dict(holding_id="a",entity="issuer:fixture")],
            predicates=["related"],cutoff=T.isoformat(),effective_at=T.isoformat())

    def call(self,query=None,*,path="/v1/report",token=TOKEN,raw=None,**overrides):
        if raw is None:
            raw=json.dumps(self.query if query is None else query).encode()
        environ={"PATH_INFO":path,"QUERY_STRING":"","REQUEST_METHOD":"POST",
                 "CONTENT_TYPE":"application/json","CONTENT_LENGTH":str(len(raw)),
                 "HTTP_AUTHORIZATION":"Bearer "+token,"wsgi.input":BytesIO(raw)}
        environ.update(overrides)
        statuses=[]
        output=b"".join(self.app(environ,lambda status,headers:statuses.append((status,dict(headers)))))
        return statuses[0],json.loads(output)

    def test_report(self):
        (status,headers),body=self.call()
        self.assertEqual(status,"200 OK")
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertEqual(body["result"]["candidates"][0]["holding_id"],"a")
        self.assertEqual(body["result"]["lineage"][0]["quote"],"candidate")

    def test_screen_scope_and_baseline(self):
        query={k:v for k,v in self.query.items() if k!="event_id"}|dict(event_ids=[self.event],baseline=[])
        (status,_),body=self.call(query,path="/v1/screen",token=SCREEN)
        self.assertEqual(status,"200 OK")
        self.assertEqual(body["result"]["findings"][0]["baseline_status"],"not_in_supplied_baseline")
        (status,_),_=self.call(query,path="/v1/screen",token=TOKEN)
        self.assertEqual(status,"403 Forbidden")

    def test_auth_before_database_access(self):
        for token in ("wrong","c"*43,SCREEN):
            (status,_),body=self.call(token=token)
            self.assertEqual(status,"403 Forbidden")
            self.assertNotIn(token,repr(body))
        self.assertEqual(self.opens,0)

    def test_invalid_body_before_database_access(self):
        for raw in (b'{"x":1,"x":2}',b'{"x":NaN}',b'not json'):
            (status,_),_=self.call(raw=raw)
            self.assertEqual(status,"400 Bad Request")
        (status,_),_=self.call(CONTENT_LENGTH="999999")
        self.assertEqual(status,"413 Payload Too Large")
        (status,_),_=self.call(HTTP_TRANSFER_ENCODING="chunked")
        self.assertEqual(status,"415 Unsupported Media Type")
        self.assertEqual(self.opens,0)

    def test_budget_validation(self):
        (status,_),_=self.call(self.query|{"max_edges":101})
        self.assertEqual(status,"400 Bad Request")
        self.assertEqual(self.opens,0)

    def test_query_unavailable(self):
        (status,_),body=self.call(self.query|{"event_id":"event:"+"0"*64})
        self.assertEqual(status,"422 Unprocessable Entity")
        self.assertEqual(body,{"error":"query_unavailable"})

    def test_method_and_route(self):
        (status,_),_=self.call(REQUEST_METHOD="GET")
        self.assertEqual(status,"405 Method Not Allowed")
        (status,_),_=self.call(path="/admin")
        self.assertEqual(status,"404 Not Found")
        self.assertEqual(self.opens,0)

    def test_duplicate_credentials_rejected(self):
        c=Credential(token_digest(TOKEN),frozenset(["report:read"]))
        with self.assertRaises(ValueError):
            ReportApplication(lambda:None,[c,c])


    def test_research_pending_and_recorded_results(self):
        (status,headers),body=self.call({"run_id":"pending"},path="/v1/research",token=RESEARCH)
        self.assertEqual(status,"200 OK")
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertEqual(body["result"]["status"],"pending")
        self.assertIsNone(body["result"]["result"])
        self.assertIsNone(body["result"]["review"])
        (status,_),body=self.call({"run_id":"completed"},path="/v1/research",token=RESEARCH)
        self.assertEqual(status,"200 OK")
        result=body["result"]
        self.assertEqual(result["status"],"recorded")
        self.assertFalse(result["publication_authorized"])
        self.assertEqual(result["review"]["result_sha256"],result["result_sha256"])
        self.assertEqual(result["manifest"]["grant"]["event_id"],self.event)
        self.assertTrue(result["result"]["complete"])

    def test_research_read_scope_and_exact_query(self):
        for token in (TOKEN,SCREEN):
            (status,_),_=self.call({"run_id":"completed"},path="/v1/research",token=token)
            self.assertEqual(status,"403 Forbidden")
        (status,_),_=self.call(token=RESEARCH)
        self.assertEqual(status,"403 Forbidden")
        for query in ({"run_id":"completed","execute":True},{"run_id":"bad id"},{"run_id":1},{}):
            (status,_),_=self.call(query,path="/v1/research",token=RESEARCH)
            self.assertEqual(status,"400 Bad Request")
        self.assertEqual(self.opens,0)
        (status,_),body=self.call({"run_id":"unknown"},path="/v1/research",token=RESEARCH)
        self.assertEqual(status,"404 Not Found")
        self.assertEqual(body,{"error":"research_run_not_found"})


if __name__=="__main__":
    unittest.main()
