"""Compare two independent window annotations without silently resolving disagreements."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from benchmark import categories, metrics
from score import index_unique


def label_set(window):
    if window.get("review", {}).get("coverage") != "exhaustive":
        raise ValueError("Each individual review must attest exhaustive coverage")
    reviewer = window["review"].get("reviewer")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Reviewer identifier is required")
    if window["review"].get("decision") != "submitted":
        raise ValueError("Individual reviews must be submitted, not approved")
    start, end, text = window["start"], window["end"], window["quote"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end or len(text) != end-start:
        raise ValueError("Invalid window bounds")
    labels = set()
    for label in window["labels"]:
        lo, hi = label["start"], label["end"]
        if type(lo) is not int or type(hi) is not int or not start <= lo < hi <= end:
            raise ValueError("Invalid label bounds")
        if label["quote"] != text[lo-start:hi-start]:
            raise ValueError("Label does not match window source")
        for category in categories(label["categories"]):
            item = (lo,hi,category)
            if item in labels:
                raise ValueError("Duplicate annotation")
            labels.add(item)
    return reviewer.strip(), labels


def compare(first, second):
    for review in (first,second):
        if review.get("schema_version") != 1 or review.get("release_status") != "individual_review":
            raise ValueError("Expected individual review files")
    left = index_unique(first["windows"], "window_id")
    right = index_unique(second["windows"], "window_id")
    if not left or set(left) != set(right):
        raise ValueError("Reviews must cover identical nonempty window sets")
    if set(first["public_development_families"]) != set(second["public_development_families"]):
        raise ValueError("Development family lists differ")
    pairs = []
    totals = [0,0,0]
    reviewers = set()
    for ident in sorted(left):
        a,b = left[ident],right[ident]
        for key in ("document_id","start","end","quote","source"):
            if a[key] != b[key]:
                raise ValueError(f"Window identity differs: {ident}, {key}")
        ra,la = label_set(a)
        rb,lb = label_set(b)
        if ra.casefold() == rb.casefold():
            raise ValueError("Independent reviewer identifiers must differ")
        reviewers.add((ra,rb))
        common = la & lb
        only_a = la-lb
        only_b = lb-la
        totals[0] += len(common)
        totals[1] += len(only_a)
        totals[2] += len(only_b)
        pairs.append({"window_id":ident,"document_id":a["document_id"],
                      "reviewer_a":ra,"reviewer_b":rb,
                      "agreed":[list(x) for x in sorted(common)],
                      "only_a":[list(x) for x in sorted(only_a)],
                      "only_b":[list(x) for x in sorted(only_b)],
                      "decision":"pending_adjudication"})
    if len(reviewers) != 1:
        raise ValueError("Each input must have one consistent reviewer")
    tp,only_a,only_b=totals
    return {"schema_version":1,"release_status":"pending_adjudication",
            "matching":"exact_span_category",
            "reviewers":list(next(iter(reviewers))),
            "agreement":{"common":tp,"only_a":only_a,"only_b":only_b,
                         "positive_agreement_f1":metrics(tp,only_a,only_b)["f1"],
                         "windows_with_disagreement":sum(bool(x["only_a"] or x["only_b"]) for x in pairs),
                         "total_windows":len(pairs)},
            "windows":pairs,
            "notice":"Agreement is not proof of correctness. No labels have been approved."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--first",type=Path,required=True)
    p.add_argument("--second",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    try:
        raw=[a.first.read_bytes(),a.second.read_bytes()]
        result=compare(*(json.loads(x) for x in raw))
        result["input_sha256"]=[hashlib.sha256(x).hexdigest() for x in raw]
        a.output.parent.mkdir(parents=True,exist_ok=True)
        with a.output.open("x",encoding="utf-8") as handle:
            json.dump(result,handle,indent=2,ensure_ascii=False,allow_nan=False)
            handle.write("\n")
        print(json.dumps(result["agreement"],sort_keys=True))
        return 0
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        p.error(str(exc))


if __name__=="__main__":
    raise SystemExit(main())
