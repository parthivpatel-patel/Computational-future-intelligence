"""Offline contract tests using fictional text, not benchmark results."""
import copy
import json
import unittest
from pathlib import Path
from score import evaluate, digest


class Document:
    document_id = "d"
    text = "Issuer reports an outage. Cover page only."
    metadata = {"url": "https://example.invalid/source"}
    scope = (0, 25)

    def page_at(self, offset):
        return None

    def in_scope(self, start, end):
        return self.scope[0] <= start <= end <= self.scope[1]

    def provenance(self):
        return {"document_id": "d", "url": self.metadata["url"],
                "source_sha256": "a"*64, "text_sha256": digest(self.text),
                "parser_version": "test"}


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.doc = Document()
        self.docs = {"d": self.doc}
        self.manifest = {"documents": [{**self.doc.provenance(), "claims": 1}]}
        self.claim = {"claim_id": "c", "document_id": "d", "claim_type": "document_assertion",
                      "quote": self.doc.text[:25], "source": self.doc.provenance(),
                      "locator": {"start": 0, "end": 25, "page": None},
                      "categories": ["event_report"], "qualifiers": [], "dates": [], "amounts": [],
                      "times": [], "entities": [], "review_state": "candidate"}
        self.suite = {"schema_version": 1, "release_status": "draft",
                      "cases": [{"id": "p", "kind": "positive", "document_id": "d",
                                 "anchor": "reports an outage", "expect": {"categories": ["event_report"]}},
                                {"id": "n", "kind": "negative", "document_id": "d",
                                 "anchor": "Cover page", "outside_scope": True, "expect": {}}]}

    def score(self, claims=None):
        predictions = [self.claim] if claims is None else claims
        for entry in self.manifest["documents"]:
            entry["claims"] = sum(c.get("document_id") == entry["document_id"] for c in predictions)
        return evaluate(self.suite, predictions, self.manifest, self.docs)

    def test_valid(self):
        r = self.score()
        self.assertTrue(r["diagnostic_gate_passed"])
        self.assertFalse(r["production_certified"])

    def test_missing_manifest_cannot_pass_negative(self):
        self.manifest["documents"] = []
        r = self.score([])
        self.assertEqual(r["case_counts"]["negative"]["blocked"], 1)
        self.assertFalse(r["diagnostic_gate_passed"])

    def test_missing_document(self):
        self.docs = {}
        self.assertEqual(self.score([])["case_counts"]["positive"]["blocked"], 1)

    def test_wrong_hash(self):
        self.claim["source"]["source_sha256"] = "b"*64
        self.assertEqual(self.score()["integrity"]["invalid_reasons"], {"source_identity_mismatch": 1})

    def test_wrong_quote(self):
        self.claim["quote"] += " fabricated"
        self.assertEqual(self.score()["integrity"]["invalid_claims"], 1)

    def test_missing_anchor_blocks(self):
        self.suite["cases"][0]["anchor"] = "missing phrase"
        self.assertEqual(self.score()["case_counts"]["positive"]["blocked"], 1)

    def test_empty_predictions_not_perfect(self):
        r = self.score([])
        self.assertEqual(r["case_counts"]["positive"]["fail"], 1)
        self.assertIsNone(r["integrity"]["valid_quote_and_provenance_rate"])

    def test_outside_scope_output_fails(self):
        other = copy.deepcopy(self.claim)
        other.update(claim_id="outside", quote=self.doc.text[26:],
                     locator={"start": 26, "end": len(self.doc.text), "page": None})
        r = self.score([self.claim, other])
        self.assertEqual(r["case_counts"]["negative"]["fail"], 1)
        self.assertEqual(r["integrity"]["invalid_claims"], 1)

    def test_duplicate_output(self):
        self.assertEqual(self.score([self.claim, self.claim])["integrity"]["invalid_claims"], 2)

    def test_field_mismatch(self):
        self.claim["categories"] = []
        self.assertEqual(self.score()["case_counts"]["positive"]["fail"], 1)

    def test_amount_units_distinct(self):
        self.suite["cases"][0]["expect"] = {"usd": [25]}
        self.claim["amounts"] = [{"unit": "percent", "value": 25}]
        self.assertEqual(self.score()["case_counts"]["positive"]["fail"], 1)

    def test_ambiguous_candidate_not_resolved_identity(self):
        self.suite["cases"][0]["expect"] = {"entity_ids": ["a"]}
        self.claim["entities"] = [{"entity_id": None, "candidates": ["a", "b"],
                                   "match": "ambiguous", "text": "Example"}]
        self.assertEqual(self.score()["case_counts"]["positive"]["fail"], 1)

    def test_bad_manifest_hash(self):
        self.manifest["documents"][0]["text_sha256"] = "bad"
        self.assertEqual(self.score()["case_counts"]["negative"]["blocked"], 1)

    def test_incomplete_export_rejected(self):
        with self.assertRaises(ValueError):
            evaluate(self.suite, [], self.manifest, self.docs)

    def test_blank_claim_id(self):
        self.claim["claim_id"] = ""
        self.assertEqual(self.score()["integrity"]["invalid_claims"], 1)

    def test_catalogue(self):
        suite = json.loads((Path(__file__).parent / "cases.json").read_text())
        catalog = json.loads((Path(__file__).parent.parent / "real_documents" / "sources.json").read_text())
        ids = {x["id"] for x in catalog["sources"]}
        self.assertEqual(len(suite["cases"]), len({x["id"] for x in suite["cases"]}))
        self.assertTrue(all(x["document_id"] in ids for x in suite["cases"]))
        self.assertTrue(all(x["review_status"] == "pending_human_review" for x in suite["cases"]))


if __name__ == "__main__":
    unittest.main()
