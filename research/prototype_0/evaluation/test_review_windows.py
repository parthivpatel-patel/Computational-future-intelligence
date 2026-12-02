import unittest
from review_windows import windows
from test_score import Document

class ReviewWindowsTests(unittest.TestCase):
    def test_complete_source_coverage(self):
        d=Document()
        d.text=("A sentence. Another sentence.\n"*100)
        d.scope=(5,len(d.text)-7)
        w=windows(d,250)
        self.assertEqual("".join(x["quote"] for x in w),d.text[5:-7])
        self.assertEqual(w[0]["start"],5)
        self.assertEqual(w[-1]["end"],len(d.text)-7)
        self.assertTrue(all(a["end"]==b["start"] for a,b in zip(w,w[1:])))
        self.assertTrue(all(not x["labels"] and x["review"]["decision"]=="pending" for x in w))
        self.assertEqual(w,windows(d,250))

    def test_invalid_window(self):
        with self.assertRaises(ValueError):
            windows(Document(),0)
