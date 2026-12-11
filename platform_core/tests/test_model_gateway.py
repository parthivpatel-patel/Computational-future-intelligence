from datetime import datetime,timedelta,timezone
from dataclasses import replace
import json
import unittest

from platform_core.model_gateway import (Gateway,GatewayError,ModelSpec,
    ResearchGrant,ModelAbstention)
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        text="event candidate and private unrelated text"
        s=self.db.add_source(source_id="fixture",reference="synthetic://private",
            raw=text.encode(),text=text,parser_version="utf8-v1",available_at=T,recorded_at=T)
        self.e=self.db.add_evidence(source_version_id=s.version_id,start=0,end=15,
            quote="event candidate",categories=["fixture"],recorded_at=T)
        self.future=self.db.add_evidence(source_version_id=s.version_id,start=20,end=len(text),
            quote=text[20:],categories=["fixture"],recorded_at=T+timedelta(days=1))
        event=self.db.propose_event(category="fixture",evidence_ids=[self.e.evidence_id],
            recorded_at=T)
        self.model=ModelSpec("fixture.local","1","local")
        self.grant=ResearchGrant(self.model,event.event_id,(self.e.evidence_id,),
            ("issuer:fixture",),"fixture-approval")
        self.row=dict(target="issuer:fixture",statement="Investigate a candidate link",
                      evidence_ids=[self.e.evidence_id])

    def output(self,row=None):
        return json.dumps({"hypotheses":[self.row if row is None else row]}).encode()

    def test_exact_scope_and_candidate_receipt(self):
        seen=[]
        def adapter(raw):
            seen.append(raw)
            return self.output()
        g=Gateway({self.model:adapter})
        r=g.propose(self.db,self.grant,cutoff=T)
        self.assertEqual(r.status,"candidate")
        self.assertFalse(r.verified)
        self.assertEqual(len(r.input_sha256),64)
        self.assertEqual(len(r.output_sha256),64)
        self.assertNotIn(b"private unrelated",seen[0])
        self.assertNotIn(b"synthetic://private",seen[0])
        self.assertEqual(r.hypotheses[0].evidence_ids,(self.e.evidence_id,))

    def test_external_denied_before_call(self):
        model=ModelSpec("fixture.external","1","external")
        g=Gateway({model:lambda raw:self.fail("external call")})
        with self.assertRaises(GatewayError):
            g.propose(self.db,replace(self.grant,model=model),cutoff=T)
        self.assertEqual(g.calls,0)

    def test_future_evidence_denied(self):
        g=Gateway({self.model:lambda raw:self.fail("unexpected call")})
        with self.assertRaises(ValueError):
            g.propose(self.db,replace(self.grant,evidence_ids=(
                self.e.evidence_id,self.future.evidence_id)),cutoff=T)
        self.assertEqual(g.calls,0)

    def test_unknown_citations_and_targets_rejected(self):
        for row in (self.row|{"evidence_ids":["evidence:"+"0"*64]},
                    self.row|{"target":"issuer:other"},
                    self.row|{"confidence":0.99}):
            g=Gateway({self.model:lambda raw:self.output(row)})
            r=g.propose(self.db,self.grant,cutoff=T)
            self.assertEqual(r.status,"rejected")
            self.assertFalse(r.hypotheses)

    def test_output_bounds_and_duplicate_keys(self):
        for output in (b"x"*1000,b'{"hypotheses":[],"hypotheses":[]}',b'not json'):
            g=Gateway({self.model:lambda raw:output},max_output_bytes=100)
            self.assertEqual(g.propose(self.db,self.grant,cutoff=T).status,"rejected")

    def test_call_and_input_budgets(self):
        g=Gateway({self.model:lambda raw:self.output()},max_calls=1)
        g.propose(self.db,self.grant,cutoff=T)
        with self.assertRaises(GatewayError):
            g.propose(self.db,self.grant,cutoff=T)
        g=Gateway({self.model:lambda raw:self.fail("unexpected call")},max_input_bytes=10)
        with self.assertRaises(GatewayError):
            g.propose(self.db,self.grant,cutoff=T)
        self.assertEqual(g.calls,0)

    def test_abstention_and_unexpected_failure(self):
        def abstain(raw):
            raise ModelAbstention("private exception")
        g=Gateway({self.model:abstain})
        self.assertEqual(g.propose(self.db,self.grant,cutoff=T).reason,"adapter_abstained")
        g=Gateway({self.model:lambda raw: b'{"hypotheses":[]}'})
        self.assertEqual(g.propose(self.db,self.grant,cutoff=T).status,"abstained")
        def fail(raw):
            raise RuntimeError("fixture")
        g=Gateway({self.model:fail})
        with self.assertRaises(RuntimeError):
            g.propose(self.db,self.grant,cutoff=T)
        self.assertEqual(g.calls,1)

    def test_event_evidence_must_be_authorized(self):
        g=Gateway({self.model:lambda raw:self.fail("unexpected call")})
        with self.assertRaises(ValueError):
            g.propose(self.db,replace(self.grant,evidence_ids=(self.future.evidence_id,)),cutoff=T)


if __name__=="__main__":
    unittest.main()
