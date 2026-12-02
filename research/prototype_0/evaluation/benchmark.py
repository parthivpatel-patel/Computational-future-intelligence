"""Evaluate exact span/category labels in exhaustively reviewed source windows.

The private benchmark is supplied by the caller. Public diagnostic cases are
not a substitute for exhaustive labels. No external service calls.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from score import audit, fraction, index_unique, load_documents, valid_provenance, ROOT, PROTOTYPE

CATEGORIES = frozenset({
    "event_report", "causal_attribution", "legal_claim", "financial_figure",
    "policy_determination", "policy_proposal", "timestamped_statement",
    "effective_date", "relationship", "other_assertion",
})


def span(record, text):
    start, end = record["start"], record["end"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
        raise ValueError("Invalid span")
    if record.get("quote") != text[start:end]:
        raise ValueError("Span does not reproduce source text")
    return start, end


def categories(values):
    if (not isinstance(values, list) or not values or
            any(not isinstance(v, str) or v not in CATEGORIES for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("Invalid category list")
    return values


def metrics(tp, fp, fn):
    return {"tp": tp, "fp": fp, "fn": fn,
            "precision": fraction(tp, tp+fp), "recall": fraction(tp, tp+fn),
            "f1": fraction(2*tp, 2*tp+fp+fn)}


def validate_review(window):
    review = window["review"]
    first, second = review["reviewer"], review["second_reviewer"]
    if (not isinstance(first, str) or not isinstance(second, str)
            or not first.strip() or not second.strip()
            or first.strip().casefold() == second.strip().casefold()
            or review.get("decision") != "approved"
            or review.get("coverage") != "exhaustive"
            or not isinstance(review.get("adjudication"), str)
            or not review["adjudication"].strip()):
        raise ValueError("Two distinct reviewers, exhaustive coverage and adjudication required")


def prepare(benchmark, documents, manifest, catalog):
    if benchmark.get("schema_version") != 1 or benchmark.get("release_status") != "reviewed":
        raise ValueError("Requires a reviewed, versioned benchmark")
    windows = benchmark["windows"]
    if not windows:
        raise ValueError("No reviewed windows")
    index_unique(windows, "window_id")
    sources = index_unique(catalog["sources"], "id")
    entries = index_unique(manifest["documents"], "document_id")
    public_families = set(benchmark["public_development_families"])
    development = json.loads((PROTOTYPE / "real_documents" / "sources.json").read_text(encoding="utf-8"))
    development_ids = {s["id"] for s in development["sources"]}
    development_urls = {s["url"] for s in development["sources"]}
    public_families.update(s["case_id"] for s in development["sources"])
    if not public_families or not all(isinstance(x, str) and x for x in public_families):
        raise ValueError("Specify public development event families")
    by_document = {}
    expected = set()
    for window in windows:
        ident = window["document_id"]
        doc = documents.get(ident)
        if doc is None or ident not in entries or ident not in sources:
            raise ValueError(f"Missing benchmark input: {ident}")
        if (ident in development_ids or doc.metadata.get("url") in development_urls
                or sources[ident]["case_id"] in public_families):
            raise ValueError(f"Public development event family in held-out evaluation: {ident}")
        if (not valid_provenance(window["source"], doc)
                or not valid_provenance(entries[ident], doc)):
            raise ValueError(f"Source identity mismatch: {ident}")
        validate_review(window)
        start, end = span(window, doc.text)
        if not doc.in_scope(start, end):
            raise ValueError("Reviewed window lies outside document scope")
        if doc.metadata.get("format") == "pdf" and "govinfo.gov" in doc.metadata["url"] and doc.scope is None:
            raise ValueError("Federal Register notice scope unresolved")
        intervals = by_document.setdefault(ident, [])
        if any(a < end and start < b for a,b in intervals):
            raise ValueError("Reviewed windows overlap")
        intervals.append((start,end))
        for label in window["labels"]:
            lo,hi = span(label,doc.text)
            if not start <= lo < hi <= end:
                raise ValueError("Label lies outside reviewed window")
            for category in categories(label["categories"]):
                key = (ident,lo,hi,category)
                if key in expected:
                    raise ValueError("Duplicate gold label")
                expected.add(key)
    return by_document, expected


def evaluate(benchmark, claims, manifest, documents, catalog):
    windows, expected = prepare(benchmark,documents,manifest,catalog)
    # A manifest must describe all exported predictions, including empty
    # documents. An incomplete export is not an empty model result.
    entries = index_unique(manifest["documents"], "document_id")
    counts = Counter(c.get("document_id") for c in claims)
    for ident in set(entries) | set(counts):
        count = entries.get(ident,{}).get("claims")
        if type(count) is not int or count != counts[ident]:
            raise ValueError(f"Manifest prediction count mismatch: {ident}")
    seen = Counter()
    errors = Counter()
    ignored = 0
    ids = Counter(c.get("claim_id") for c in claims)
    for claim in claims:
        reason = audit(claim,documents)
        if reason:
            errors[reason] += 1
            continue
        ident = claim["document_id"]
        loc = claim["locator"]
        start,end = loc["start"],loc["end"]
        if not isinstance(claim.get("claim_id"),str) or not claim["claim_id"] or ids[claim["claim_id"]] != 1:
            errors["missing_or_duplicate_claim_id"] += 1
            continue
        try:
            labels = categories(claim["categories"])
        except ValueError:
            errors["invalid_category_list"] += 1
            continue
        ranges = windows.get(ident,[])
        if not any(a < end and start < b for a,b in ranges):
            ignored += 1
            continue
        if not any(a <= start < end <= b for a,b in ranges):
            errors["crosses_reviewed_window"] += 1
            continue
        for category in labels:
            seen[(ident,start,end,category)] += 1
    tp = sum(1 for k in expected if seen[k])
    fp = sum(seen.values()) - tp
    fn = len(expected) - tp
    # Integrity failures invalidate the run. Do not report partial scores as
    # comparable performance or let malformed predictions silently improve F1.
    result = {"valid_run": not errors, "integrity_errors": dict(errors),
              "reviewed_documents": len(windows),
              "reviewed_windows": sum(map(len,windows.values())),
              "ignored_predictions_outside_reviewed_windows": ignored,
              "gold_span_category_pairs": len(expected),
              "matching": "exact_document_span_and_category_one_to_one",
              "metrics": metrics(tp,fp,fn) if not errors else None,
              "production_certified": False}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("benchmark","claims","manifest","catalog"):
        parser.add_argument("--"+name, required=True, type=Path)
    parser.add_argument("--documents-dir",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    try:
        # Read once: hashes bind exactly the bytes that are parsed.
        raw = {name:getattr(args,name).read_bytes() for name in ("benchmark","claims","manifest","catalog")}
        bench,manifest,catalog = (json.loads(raw[name]) for name in ("benchmark","manifest","catalog"))
        claims = [json.loads(line) for line in raw["claims"].splitlines() if line.strip()]
        docs = load_documents(args.documents_dir,catalog)
        result = evaluate(bench,claims,manifest,docs,catalog)
        result["inputs"] = {name:hashlib.sha256(value).hexdigest() for name,value in raw.items()}
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,sort_keys=True,indent=2,allow_nan=False)+"\n",encoding="utf-8")
        return 0 if result["valid_run"] else 1
    except (OSError,ValueError,KeyError,TypeError,AttributeError,ImportError,RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
