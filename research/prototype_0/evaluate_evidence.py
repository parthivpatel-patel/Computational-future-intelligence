"""Check extracted claims against hand-written expectations for the real documents.

Requires the catalogued source files locally (see real_documents/README.md).
Either extracts with the rules on the fly or scores an existing claims.jsonl,
for example one produced with --llm, so extractors can be compared on the
same cases.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from extract_evidence import DEFAULT_DOCUMENTS, DEFAULT_ENTITIES, load_matcher
from evidence import rules
from evidence.documents import discover, load_document

GOLD = Path(__file__).resolve().parent / "real_documents" / "gold_claims.json"


def failures(claim: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    problems = []
    entity_ids = {e["entity_id"] for e in claim["entities"]} | {c for e in claim["entities"] for c in e["candidates"]}
    checks = {
        "categories_include": set(claim["categories"]),
        "qualifiers_include": set(claim["qualifiers"]),
        "entity_ids_include": entity_ids,
        "date_values_include": {d["value"] for d in claim["dates"]},
        "amount_values_include": {a["value"] for a in claim["amounts"]},
        "time_warnings_include": {w for t in claim["times"] for w in t["warnings"]},
        "timestamps_include": {t["timestamp"] for t in claim["times"]},
        "amount_warnings_include": {w for a in claim["amounts"] for w in a.get("warnings", [])},
    }
    for key, actual in checks.items():
        missing = [value for value in expect.get(key, []) if value not in actual]
        if missing:
            problems.append(f"{key} missing {missing}")
    for text, match in expect.get("entity_matches_include", []):
        if not any(e["text"] == text and e["match"] == match for e in claim["entities"]):
            problems.append(f"entity {text!r} not matched as {match}")
    unexpected = [value for value in expect.get("entity_ids_exclude", []) if value in entity_ids]
    if unexpected:
        problems.append(f"unexpected entities {unexpected}")
    if "page_in" in expect and claim["locator"]["page"] not in expect["page_in"]:
        problems.append(f"page {claim['locator']['page']} not in {expect['page_in']}")
    return problems


def evaluate(claims: list[dict[str, Any]], cases: list[dict[str, Any]], available: set[str]) -> dict[str, Any]:
    results = []
    for case in cases:
        if case["document_id"] not in available:
            results.append({"id": case["id"], "status": "skipped", "detail": "document not available"})
            continue
        matching = [c for c in claims if c["document_id"] == case["document_id"] and case["quote_contains"] in c["quote"]]
        if case.get("must_not_exist"):
            status = "fail" if matching else "pass"
            results.append({"id": case["id"], "status": status, "detail": f"{len(matching)} claim(s) contain the fragment"})
            continue
        if not matching:
            results.append({"id": case["id"], "status": "fail", "detail": "no claim contains the fragment"})
            continue
        attempts = [failures(claim, case.get("expect", {})) for claim in matching]
        best = min(attempts, key=len)
        results.append({"id": case["id"], "status": "pass" if not best else "fail", "detail": "; ".join(best)})
    counts = {status: sum(r["status"] == status for r in results) for status in ("pass", "fail", "skipped")}
    return {"counts": counts, "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents-dir", type=Path, default=DEFAULT_DOCUMENTS)
    parser.add_argument("--claims", type=Path, help="Score an existing claims.jsonl instead of running the rules")
    args = parser.parse_args()
    cases = json.loads(GOLD.read_text(encoding="utf-8"))["cases"]

    if args.claims:
        claims = [json.loads(line) for line in args.claims.read_text(encoding="utf-8").splitlines() if line.strip()]
        available = {c["document_id"] for c in claims}
    else:
        if not args.documents_dir.exists():
            parser.error(f"{args.documents_dir} does not exist; download the documents first")
        matcher = load_matcher(DEFAULT_ENTITIES)
        claims, available = [], set()
        for path in discover(args.documents_dir):
            document = load_document(path)
            available.add(document.document_id)
            claims.extend(rules.extract(document, matcher)["claims"])

    report = evaluate(claims, cases, available)
    for result in report["results"]:
        print(f"{result['status'].upper():<8} {result['id']:<30} {result['detail']}")
    print(json.dumps(report["counts"]))
    return 1 if report["counts"]["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
