"""Synthetic agreement fixtures; no real reviewer decisions."""
import copy
import unittest

from review_consensus import compare


class ConsensusTests(unittest.TestCase):
    def setUp(self):
        self.a={"schema_version":1,"release_status":"individual_review",
                "public_development_families":["development"],
                "windows":[{"window_id":"x","document_id":"fiction",
                            "start":4,"end":14,"quote":"0123456789",
                            "source":{"text_sha256":"fixture"},
                            "review":{"reviewer":"reviewer-a","coverage":"exhaustive","decision":"submitted"},
                            "labels":[{"start":4,"end":9,"quote":"01234","categories":["event_report"]}]}]}
        self.b=copy.deepcopy(self.a)
        self.b["windows"][0]["review"]["reviewer"]="reviewer-b"

    def test_agreement_is_not_approval(self):
        result=compare(self.a,self.b)
        self.assertEqual(result["agreement"]["positive_agreement_f1"],1.0)
        self.assertEqual(result["release_status"],"pending_adjudication")

    def test_disagreement(self):
        self.b["windows"][0]["labels"][0]["categories"].append("financial_figure")
        result=compare(self.a,self.b)
        self.assertEqual(result["agreement"]["positive_agreement_f1"],2/3)
        self.assertEqual(result["agreement"]["windows_with_disagreement"],1)

    def test_no_positive_labels(self):
        self.a["windows"][0]["labels"]=[]
        self.b["windows"][0]["labels"]=[]
        self.assertIsNone(compare(self.a,self.b)["agreement"]["positive_agreement_f1"])

    def test_missing_window(self):
        self.b["windows"]=[]
        with self.assertRaises(ValueError):
            compare(self.a,self.b)

    def test_same_reviewer(self):
        self.b["windows"][0]["review"]["reviewer"]=" REVIEWER-A "
        with self.assertRaises(ValueError):
            compare(self.a,self.b)

    def test_unreviewed(self):
        self.b["windows"][0]["review"]["coverage"]="unreviewed"
        with self.assertRaises(ValueError):
            compare(self.a,self.b)

    def test_mismatched_source(self):
        self.b["windows"][0]["source"]["text_sha256"]="different"
        with self.assertRaises(ValueError):
            compare(self.a,self.b)

    def test_bad_quote(self):
        self.b["windows"][0]["labels"][0]["quote"]="XXXXX"
        with self.assertRaises(ValueError):
            compare(self.a,self.b)
