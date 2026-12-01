"""Extract candidate evidence claims from locally stored original documents.

Rules run offline and need only the standard library (plus pypdf for PDFs).
LLM-assisted extraction is optional, sends excerpts to the selected provider
(--provider claude, openai or gemini), and runs only when both --llm and
--allow-external-transmission are given. API keys are read from .env.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evidence import PARSER_VERSION, RULES_VERSION
from evidence import llm as llm_extractor
from evidence import providers, rules
from evidence.annotate import EntityMatcher
from evidence.documents import discover, load_document
from evidence.env import load_env

ROOT = Path(__file__).resolve().parent
DEFAULT_DOCUMENTS = ROOT / "real_documents" / "local_documents"
DEFAULT_ENTITIES = ROOT / "real_documents" / "entities.json"
DEFAULT_OUTPUT = ROOT / "outputs" / "evidence"
DEFAULT_ENV = ROOT / ".env"


def load_matcher(path: Path) -> EntityMatcher | None:
    if not path.exists():
        return None
    return EntityMatcher(json.loads(path.read_text(encoding="utf-8"))["entities"])


def run(args: argparse.Namespace) -> dict[str, Any]:
    paths = discover(args.documents_dir)
    if args.source:
        paths = [p for p in paths if p.name.split(".")[0] in args.source or _metadata_id(p) in args.source]
    if not paths:
        raise ValueError(f"No documents with metadata sidecars found in {args.documents_dir}")
    matcher = load_matcher(args.entities)

    model = providers.resolve_model(args.provider, args.model)
    provider = None
    if args.llm and not args.dry_run_llm:
        if not args.allow_external_transmission:
            raise ValueError(f"--llm sends source excerpts to {providers.NAMES[args.provider]}; "
                             "add --allow-external-transmission to confirm")
        try:
            provider = providers.create(args.provider, model)
        except ImportError as exc:
            raise RuntimeError(f"--provider {args.provider} needs its SDK: pip install -r requirements-extract.txt") from exc

    all_claims: list[dict[str, Any]] = []
    documents = []
    for path in paths:
        document = load_document(path)
        result = rules.extract(document, matcher)
        claims = result["claims"]
        entry: dict[str, Any] = {
            **document.provenance(),
            "file": path.name,
            "pages": len(document.pages) or None,
            "scope": list(document.scope) if document.scope else None,
            "sentences": result["sentence_count"],
            "rule_claims": len(claims),
            "skipped_long_spans": result["skipped_long_spans"],
            "warnings": document.warnings,
        }
        if args.llm:
            windows = llm_extractor.select_chunks(llm_extractor.chunks(document), claims, args.max_llm_chunks)
            entry["llm_windows"] = len(windows)
            entry["llm_chars"] = sum(end - start for start, end in windows)
            if document.metadata.get("rights_review") != "approved":
                entry["warnings"].append(f"rights_review is {document.metadata.get('rights_review', 'unknown')!r}")
            if provider is not None:
                llm_claims, llm_run = llm_extractor.extract(
                    document, claims, provider, matcher,
                    allow_external_transmission=True,
                    effort=args.effort, max_chunks=args.max_llm_chunks,
                )
                claims = llm_extractor.merge(claims, llm_claims)
                entry["llm"] = llm_run.report()
        entry["claims"] = len(claims)
        entry["categories"] = dict(sorted(Counter(c for claim in claims for c in claim["categories"]).items()))
        documents.append(entry)
        all_claims.extend(claims)

    return {
        "manifest": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "parser_version": PARSER_VERSION,
            "rules_version": RULES_VERSION,
            "llm": {"enabled": provider is not None,
                    "provider": args.provider if provider else None,
                    "model": model if provider else None},
            "entity_registry": str(args.entities.name) if matcher else None,
            "documents": documents,
            "notice": "Candidate claims only. A quote shows what a source asserted, not that it is true.",
        },
        "claims": all_claims,
    }


def _metadata_id(path: Path) -> str | None:
    try:
        return json.loads(path.with_name(path.name + ".metadata.json").read_text(encoding="utf-8")).get("id")
    except (OSError, json.JSONDecodeError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--documents-dir", type=Path, default=DEFAULT_DOCUMENTS)
    parser.add_argument("--source", action="append", help="Source ID or file stem; repeatable")
    parser.add_argument("--entities", type=Path, default=DEFAULT_ENTITIES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--llm", action="store_true", help="Add LLM-proposed spans (verified against the source)")
    parser.add_argument("--provider", default="claude", choices=providers.PROVIDERS,
                        help="LLM provider for --llm (default: claude)")
    parser.add_argument("--allow-external-transmission", action="store_true",
                        help="Confirm that sending excerpts of these documents to the selected provider is permitted")
    parser.add_argument("--dry-run-llm", action="store_true", help="Report what --llm would send, without calling the API")
    parser.add_argument("--model", help="Model ID; default from <PROVIDER>_MODEL in .env, else "
                        + ", ".join(f"{name}: {model}" for name, model in providers.DEFAULT_MODELS.items()))
    parser.add_argument("--effort", default="medium", choices=("low", "medium", "high", "xhigh", "max"),
                        help="Claude effort / OpenAI reasoning effort (xhigh and max become high); not used for Gemini")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV, help="KEY=VALUE file with API keys (default: .env)")
    parser.add_argument("--max-llm-chunks", type=int, default=10, help="Per-document call budget")
    args = parser.parse_args()
    # Variables already set in the environment take precedence over the file.
    load_env(args.env_file)
    if args.dry_run_llm:
        args.llm = True
    try:
        result = run(args)
    except (ValueError, OSError, PermissionError, RuntimeError) as exc:
        parser.error(str(exc))

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "claims.jsonl").open("w", encoding="utf-8") as handle:
        for claim in result["claims"]:
            handle.write(json.dumps(claim, ensure_ascii=False) + "\n")
    (args.output / "manifest.json").write_text(json.dumps(result["manifest"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    for entry in result["manifest"]["documents"]:
        line = f"{entry['document_id']:<16} {entry['claims']:>4} claims  {entry['categories']}"
        if "llm_windows" in entry:
            line += f"  | llm windows={entry['llm_windows']} chars={entry['llm_chars']}"
        if "llm" in entry:
            report = entry["llm"]
            line += f" verified={report['proposals'] - report['rejected_proposals']}/{report['proposals']} cost~${report['estimated_cost_usd_at_list_price']}"
        print(line)
    print(f"Wrote {len(result['claims'])} claims to {args.output / 'claims.jsonl'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
