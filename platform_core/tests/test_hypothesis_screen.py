from datetime import datetime,timezone
from dataclasses import replace
import json
import unittest

from platform_core.storage import SQLiteStore
from platform_core.model_gateway import Gateway,ModelSpec,ResearchGrant
from platform_core.hypothesis_screen import BASELINE,graph_baseline,screen_hypotheses

T=datetime(2026,1,1,tzinfo=timezone.utc)


class HypothesisTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        raw=b"event relation dispute"
        s=self.db.add_source(source_id="fixture",reference="synthetic://fixture",
            raw=raw,text=raw.decode(),parser_version="utf8-v1",available_at=T,recorded_at=T)
        def evidence(start,end,quote):
            return self.db.add_evidence(source_version_id=s.version_id,start=start,end=end,
                quote=quote,categories=["fixture"],recorded_at=T)
        self.e=evidence(0,5,"event")
        self.r=evidence(6,14,"relation")
        self.d=evidence(15,22,"dispute")
        self.event=self.db.propose_event(category="fixture",evidence_ids=[self.e.evidence_id],
            recorded_at=T)
        self.grant=ResearchGrant(BASELINE,self.event.event_id,
            (self.e.evidence_id,self.r.evidence_id),("issuer:fixture","contract:fixture"),"fixture")
        self.edge("supports",self.r.evidence_id)

    def edge(self,polarity,eid):
        self.db.add_relation(subject=self.event.event_id,predicate="related",
            object="issuer:fixture",polarity=polarity,evidence_id=eid,recorded_at=T)

    def screen(self,gateway,grant=None):
        return screen_hypotheses(self.db,gateway,grant or self.grant,
            predicates=["related"],cutoff=T,effective_at=T)

    def baseline(self,grant=None):
        return graph_baseline(self.db,grant or self.grant,predicates=["related"],
            cutoff=T,effective_at=T)

    def test_real_rules_baseline(self):
        r=self.screen(self.baseline())
        self.assertEqual(r.receipt.status,"candidate")
        self.assertEqual(r.challenges[0].status,"matching_candidate_path")
        self.assertEqual(r.unmatched_targets,("contract:fixture",))
        self.assertFalse(r.publication_authorized)
        self.assertFalse(r.receipt.verified)

    def test_disputes_preserved_even_outside_model_grant(self):
        self.edge("disputes",self.d.evidence_id)
        r=self.screen(self.baseline())
        self.assertTrue(r.challenges[0].returned_disputes)
        self.assertEqual(r.challenges[0].status,"matching_contested_path")

    def test_missing_authorized_path_evidence_abstains(self):
        g=replace(self.grant,evidence_ids=(self.e.evidence_id,))
        r=self.screen(self.baseline(g),g)
        self.assertEqual(r.receipt.status,"abstained")

    def test_citation_valid_but_no_matching_path(self):
        model=ModelSpec("fixture.local","1","local")
        grant=replace(self.grant,model=model)
        output=json.dumps({"hypotheses":[{"target":"issuer:fixture",
            "statement":"Candidate hypothesis","evidence_ids":[self.e.evidence_id]}]}).encode()
        r=self.screen(Gateway({model:lambda raw:output}),grant)
        self.assertEqual(r.receipt.status,"candidate")
        self.assertEqual(r.challenges[0].status,"no_matching_returned_path")

    def test_invalid_citation_never_challenged(self):
        model=ModelSpec("fixture.local","1","local")
        grant=replace(self.grant,model=model)
        output=json.dumps({"hypotheses":[{"target":"issuer:fixture",
            "statement":"Candidate hypothesis","evidence_ids":[self.d.evidence_id]}]}).encode()
        r=self.screen(Gateway({model:lambda raw:output}),grant)
        self.assertEqual(r.receipt.status,"rejected")
        self.assertFalse(r.challenges)


    def test_workflow_candidate_remains_review_only(self):
        from platform_core.hypothesis_screen import run_hypothesis_research
        self.edge("disputes",self.d.evidence_id)
        gateway=self.baseline()
        result=run_hypothesis_research(self.db,gateway,self.grant,
            predicates=["related"],cutoff=T,effective_at=T)
        self.assertTrue(result.complete)
        self.assertFalse(result.publication_authorized)
        self.assertEqual(gateway.calls,1)
        rows={s.step_id:json.loads(s.output_json) for s in result.steps}
        self.assertEqual(rows["hypothesize"]["status"],"candidate")
        self.assertEqual(rows["challenge"]["challenges"][0]["status"],
                         "matching_contested_path")
        self.assertEqual(rows["challenge"]["unmatched_targets"],["contract:fixture"])
        self.assertEqual(rows["validate"]["status"],"requires_independent_review")
        self.assertFalse(rows["validate"]["semantic_truth_verified"])
        self.assertFalse(rows["validate"]["live_signal_authorized"])

    def test_workflow_abstention_is_not_a_verified_result(self):
        from platform_core.hypothesis_screen import run_hypothesis_research
        grant=replace(self.grant,evidence_ids=(self.e.evidence_id,))
        result=run_hypothesis_research(self.db,self.baseline(grant),grant,
            predicates=["related"],cutoff=T,effective_at=T)
        rows={s.step_id:json.loads(s.output_json) for s in result.steps}
        self.assertEqual(rows["hypothesize"]["status"],"abstained")
        self.assertEqual(rows["challenge"]["challenges"],[])
        self.assertEqual(rows["validate"]["status"],"no_candidate_for_review")
        self.assertFalse(result.publication_authorized)

    def test_workflow_rejected_evidence_preserves_receipt(self):
        from platform_core.hypothesis_screen import run_hypothesis_research
        model=ModelSpec("fixture.local","1","local")
        grant=replace(self.grant,model=model)
        output=json.dumps({"hypotheses":[{"target":"issuer:fixture",
            "statement":"Candidate","evidence_ids":[self.d.evidence_id]}]}).encode()
        result=run_hypothesis_research(self.db,Gateway({model:lambda raw:output}),grant,
            predicates=["related"],cutoff=T,effective_at=T)
        rows={s.step_id:json.loads(s.output_json) for s in result.steps}
        self.assertEqual(rows["hypothesize"]["status"],"rejected")
        self.assertEqual(rows["hypothesize"]["reason"],"invalid_output_schema")
        self.assertEqual(rows["challenge"]["challenges"],[])
        self.assertEqual(rows["validate"]["candidate_count"],0)


if __name__=="__main__":
    unittest.main()
