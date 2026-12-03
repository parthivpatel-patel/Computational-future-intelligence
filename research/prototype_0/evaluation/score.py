"""Score targeted evidence checks and audit candidate quotes against local source text.

Uses the evidence extraction branch's parser only to reconstruct its text layer.
No external service calls, no model inference, no full-corpus precision claims.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROTOTYPE = ROOT.parent


def norm(text):
    return " ".join(text.split())


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fraction(numerator, denominator):
    return numerator / denominator if denominator else None


def index_unique(items, key):
    result = {}
    for item in items:
        value = item[key]
        if not isinstance(value, str) or not value or value in result:
            raise ValueError(f"Invalid or duplicate {key}: {value!r}")
        result[value] = item
    return result


def fields(claim):
    return {
        "categories": set(claim["categories"]),
        "qualifiers": set(claim["qualifiers"]),
        "dates": {x["value"] for x in claim["dates"]},
        "usd": {x["value"] for x in claim["amounts"] if x.get("currency") == "USD"},
        "percent": {x["value"] for x in claim["amounts"] if x.get("unit") == "percent"},
        "entity_ids": {x["entity_id"] for x in claim["entities"] if x["entity_id"] is not None},
        "ambiguous_entities": {x["text"] for x in claim["entities"]
                               if x.get("match") == "ambiguous" and x.get("entity_id") is None
                               and len(set(x.get("candidates", []))) > 1},
        "timestamps": {x["timestamp"] for x in claim["times"] if x["timestamp"] is not None},
        "time_warnings": {w for x in claim["times"] for w in x["warnings"]},
    }


def check_fields(claim, case):
    actual = fields(claim)
    problems = []
    for key, expected in case["expect"].items():
        if key == "exclude_entity_ids":
            candidates = {c for e in claim["entities"] for c in e.get("candidates", [])}
            if set(expected) & (actual["entity_ids"] | candidates):
                problems.append(key)
        elif key not in actual:
            raise ValueError(f"Unsupported expectation: {key}")
        elif not set(expected) <= actual[key]:
            problems.append(key)
    if case.get("forbid_resolved_timestamp") and actual["timestamps"]:
        problems.append("resolved_timestamp_not_permitted")
    return problems


def occurrences(text, anchor):
    # Whitespace only is flexible. No fuzzy matching or paraphrase substitution.
    parts = norm(anchor).split(" ")
    if not parts or not parts[0]:
        raise ValueError("Empty anchor")
    pattern = r"\s+".join(re.escape(part) for part in parts)
    return [(m.start(), m.end()) for m in re.finditer(pattern, text)]


def valid_provenance(record, doc):
    expected = doc.provenance()
    return all(record.get(k) == expected.get(k) for k in
               ("document_id", "url", "source_sha256", "text_sha256", "parser_version"))


def audit(claim, documents):
    try:
        doc = documents[claim["document_id"]]
        loc = claim["locator"]
        start, end = loc["start"], loc["end"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(doc.text):
            return "invalid_offsets"
        if claim["quote"] != doc.text[start:end]:
            return "quote_mismatch"
        if not valid_provenance(claim["source"], doc):
            return "source_identity_mismatch"
        if loc.get("page") != doc.page_at(start):
            return "page_mismatch"
        if claim["claim_type"] != "document_assertion" or claim["review_state"] != "candidate":
            return "invalid_claim_state"
        fields(claim)  # Reject missing or malformed fields before scoring.
        if not doc.in_scope(start, end):
            return "outside_document_scope"
        return None
    except (KeyError, TypeError, ValueError, AttributeError):
        return "invalid_claim_schema_or_unknown_document"


def evaluate(suite, claims, manifest, documents):
    if suite.get("schema_version") != 1:
        raise ValueError("Unsupported suite version")
    cases = suite["cases"]
    index_unique(cases, "id")
    entries = index_unique(manifest["documents"], "document_id")
    needed = {c["document_id"] for c in cases}
    output_counts = Counter(c.get("document_id") for c in claims)
    for ident in set(entries) | set(output_counts):
        count = entries.get(ident, {}).get("claims")
        if type(count) is not int or count != output_counts[ident]:
            raise ValueError(f"Manifest prediction count mismatch: {ident}")
    blockers = {}
    for ident in needed:
        doc = documents.get(ident)
        if doc is None:
            blockers[ident] = "source_missing"
        elif ident not in entries:
            blockers[ident] = "manifest_missing_document"
        elif not valid_provenance(entries[ident], doc):
            blockers[ident] = "manifest_source_mismatch"
        elif doc.metadata.get("format") == "pdf" and "govinfo.gov" in doc.metadata["url"] and doc.scope is None:
            blockers[ident] = "notice_scope_unresolved"

    audited = []
    ids = Counter(c.get("claim_id") for c in claims)
    for claim in claims:
        reason = audit(claim, documents)
        if reason is None and (not isinstance(claim.get("claim_id"), str)
                               or not claim.get("claim_id") or ids[claim.get("claim_id")] != 1):
            reason = "missing_or_duplicate_claim_id"
        audited.append((claim, reason))
    results = []
    for case in cases:
        ident = case["document_id"]
        result = {"id": case["id"], "kind": case["kind"], "document_id": ident}
        if ident in blockers:
            results.append({**result, "status": "blocked", "detail": blockers[ident]})
            continue
        doc = documents[ident]
        anchors = [(a,b) for a,b in occurrences(doc.text, case["anchor"])
                   if (not case.get("pages") or doc.page_at(a) in case["pages"])
                   and (not case.get("outside_scope") or not doc.in_scope(a,b))
                   and (case["kind"] == "negative" or doc.in_scope(a,b))]
        if case.get("context_anchor") and not occurrences(doc.text, case["context_anchor"]):
            anchors = []
        if not anchors:
            results.append({**result, "status": "blocked", "detail": "source_anchor_not_found_in_expected_location"})
            continue
        matches = []
        invalid = 0
        for claim, reason in audited:
            if claim.get("document_id") != ident:
                continue
            quote = claim.get("quote")
            if not isinstance(quote, str) or norm(case["anchor"]) not in norm(quote):
                continue
            if case.get("context_anchor") and norm(case["context_anchor"]) not in norm(quote):
                continue
            if case.get("pages") and claim.get("locator", {}).get("page") not in case["pages"]:
                continue
            if reason:
                invalid += 1
            else:
                loc = claim["locator"]
                if any(loc["start"] <= a and b <= loc["end"] for a,b in anchors):
                    matches.append(claim)
        if case["kind"] == "negative":
            # A rejected out-of-scope candidate in the exported output is still a failure.
            status = "fail" if matches or invalid else "pass"
            detail = f"matching_outputs={len(matches)+invalid}"
        elif case["kind"] == "positive":
            if not matches:
                status, detail = "fail", "no_valid_matching_claim"
            else:
                attempts = [check_fields(c, case) for c in matches]
                best = min(attempts, key=lambda x: (len(x), x))
                status, detail = ("fail", ",".join(best)) if best else ("pass", "")
        else:
            raise ValueError(f"Unknown case kind: {case['kind']}")
        results.append({**result, "status": status, "detail": detail})

    totals = {}
    for kind in ("positive", "negative"):
        counts = Counter(r["status"] for r in results if r["kind"] == kind)
        total = sum(counts.values())
        totals[kind] = {"total": total, **{s: counts[s] for s in ("pass","fail","blocked")},
                        "pass_rate_all_cases": fraction(counts["pass"], total)}
    reasons = Counter(reason for _, reason in audited if reason)
    invalid = sum(reasons.values())
    return {
        "suite_status": suite["release_status"],
        "scope": "targeted_public_diagnostics_not_exhaustive",
        "case_results": results,
        "case_counts": totals,
        "document_blockers": blockers,
        "integrity": {"total_claims": len(claims), "invalid_claims": invalid,
                      "invalid_reasons": dict(sorted(reasons.items())),
                      "valid_quote_and_provenance_rate": fraction(len(claims)-invalid, len(claims))},
        "diagnostic_gate_passed": (not invalid and all(r["status"] == "pass" for r in results)
                                    and bool(results)),
        "production_certified": False,
    }


def load_documents(folder, catalog):
    sys.path.insert(0, str(PROTOTYPE))
    from evidence.documents import load_document
    result = {}
    for source in catalog["sources"]:
        path = folder / source["filename"]
        sidecar = path.with_name(path.name + ".metadata.json")
        if not path.is_file() or not sidecar.is_file():
            continue
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if (meta.get("id") != source["id"] or meta.get("url") != source["url"]
                or meta.get("format") != source["format"]
                or not re.fullmatch(r"[0-9a-f]{64}", str(meta.get("sha256")))):
            raise ValueError(f"Missing or inconsistent acquisition provenance: {path.name}")
        doc = load_document(path, meta)
        result[doc.document_id] = doc
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=ROOT / "cases.json")
    parser.add_argument("--claims", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--documents-dir", type=Path,
                        default=PROTOTYPE / "real_documents" / "local_documents")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        suite_bytes = args.suite.read_bytes()
        suite = json.loads(suite_bytes)
        catalog = json.loads((PROTOTYPE / "real_documents" / "sources.json").read_text(encoding="utf-8"))
        documents = load_documents(args.documents_dir, catalog)
        claims_bytes = args.claims.read_bytes()
        manifest_bytes = args.manifest.read_bytes()
        claims = [json.loads(line) for line in claims_bytes.splitlines() if line.strip()]
        manifest = json.loads(manifest_bytes)
        report = evaluate(suite, claims, manifest, documents)
        report["inputs"] = {"suite_sha256": hashlib.sha256(suite_bytes).hexdigest(),
                            "claims_sha256": hashlib.sha256(claims_bytes).hexdigest(),
                            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest()}
        content = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(content, encoding="utf-8")
        print(content, end="")
        return 0 if report["diagnostic_gate_passed"] else 1
    except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
