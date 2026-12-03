"""Contract tests for exhaustive span/category scoring; fictional fixtures only."""
import copy
import unittest

from benchmark import evaluate
from test_score import Document


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.doc = Document()
        self.docs = {"d": self.doc}
        self.catalog = {"sources":[{"id":"d","case_id":"test_family"}]}
        self.manifest = {"documents":[{**self.doc.provenance(),"claims":1}]}
        self.claim = {"claim_id":"c","document_id":"d","claim_type":"document_assertion",
                      "quote":self.doc.text[:25],"source":self.doc.provenance(),
                      "locator":{"start":0,"end":25,"page":None},
                      "categories":["event_report"],"qualifiers":[],"dates":[],"amounts":[],
                      "times":[],"entities":[],"review_state":"candidate"}
        self.gold = {"schema_version":1,"release_status":"reviewed",
                     "public_development_families":["dev_family"],
                     "windows":[{"window_id":"w","document_id":"d",
                                 "start":0,"end":25,"quote":self.doc.text[:25],
                                 "source":self.doc.provenance(),
                                 "review":{"reviewer":"test-a","second_reviewer":"test-b",
                                           "decision":"approved","coverage":"exhaustive",
                                           "adjudication":"fixture only"},
                                 "labels":[{"start":0,"end":25,"quote":self.doc.text[:25],
                                            "categories":["event_report"]}]}]}

    def run_score(self, claims=None):
        return evaluate(self.gold,[self.claim] if claims is None else claims,
                        self.manifest,self.docs,self.catalog)

    def test_exact_match(self):
        self.assertEqual(self.run_score()["metrics"]["f1"],1)

    def test_extra_category(self):
        self.claim["categories"].append("relationship")
        self.assertEqual(self.run_score()["metrics"],{"tp":1,"fp":1,"fn":0,
                         "precision":.5,"recall":1.0,"f1":2/3})

    def test_missing_prediction(self):
        self.manifest["documents"][0]["claims"]=0
        self.assertEqual(self.run_score([])["metrics"]["fn"],1)
        self.assertIsNone(self.run_score([])["metrics"]["precision"])

    def test_empty_gold_complete_negative(self):
        self.gold["windows"][0]["labels"]=[]
        self.assertEqual(self.run_score()["metrics"]["fp"],1)

    def test_missing_export(self):
        with self.assertRaises(ValueError):
            self.run_score([])

    def test_no_human_review(self):
        self.gold["windows"][0]["review"]["second_reviewer"]="test-a"
        with self.assertRaises(ValueError):
            self.run_score()

    def test_draft_labels_blocked(self):
        self.gold["release_status"]="draft"
        with self.assertRaises(ValueError):
            self.run_score()

    def test_public_family_leakage(self):
        self.gold["public_development_families"].append("test_family")
        with self.assertRaises(ValueError):
            self.run_score()

    def test_stale_gold(self):
        self.gold["windows"][0]["source"]["text_sha256"]="bad"
        with self.assertRaises(ValueError):
            self.run_score()

    def test_duplicate_label(self):
        self.gold["windows"][0]["labels"] *= 2
        with self.assertRaises(ValueError):
            self.run_score()

    def test_duplicate_prediction(self):
        self.manifest["documents"][0]["claims"]=2
        self.assertIsNone(self.run_score([self.claim,self.claim])["metrics"])

    def test_forged_quote(self):
        self.claim["quote"]="fabricated"
        self.assertFalse(self.run_score()["valid_run"])
        self.assertIsNone(self.run_score()["metrics"])

    def test_overlap(self):
        other=copy.deepcopy(self.gold["windows"][0])
        other["window_id"]="another"
        self.gold["windows"].append(other)
        with self.assertRaises(ValueError):
            self.run_score()

    def test_non_exact_span_is_not_match(self):
        self.claim["locator"]["end"]=24
        self.claim["quote"]=self.doc.text[:24]
        result=self.run_score()["metrics"]
        self.assertEqual((result["tp"],result["fp"],result["fn"]),(0,1,1))


if __name__ == "__main__":
    unittest.main()
