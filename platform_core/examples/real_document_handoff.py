"""Run the existing platform handoff on a local official historical HTML notice.

No download, hosted model, private portfolio, trading or inferred economic
relationship. The two case definitions are explicit demonstration selections.
"""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from platform_core.contracts import _utc
from platform_core.event_linkage import DocumentImport, DocumentClaimRef, RelationInput, import_and_link_event
from platform_core.exposure import Holding, candidate_exposures
from platform_core.extraction_archive import get_extraction_batch
from platform_core.hypothesis_screen import BASELINE
from platform_core.model_gateway import ResearchGrant
from platform_core.research_book import HypothesisManifest, ResearchBook
from platform_core.storage import SQLiteStore

CASES = {
    "cbp_china_2025": {
        "url": "https://www.govinfo.gov/content/pkg/FR-2025-03-06/html/2025-03677.htm",
        "anchor": "from 10 percent to 20 percent",
        "context": "The new E.O. increases",
        "topic": "policy:china_import_duties",
    },
    "cbp_india_2025": {
        "url": "https://www.govinfo.gov/content/pkg/FR-2025-08-27/html/2025-16419.htm",
        "anchor": "eastern daylight time on August 27, 2025",
        "context": "duties set out in the Annex",
        "topic": "policy:india_import_duties",
    },
}


def replay(case_id, path, *, recorded_at, expected_sha256):
    """Use an already configured independent extractor on pinned local bytes."""
    from evidence.documents import load_document
    from evidence.rules import extract

    case=CASES[case_id]
    recorded_at=_utc(recorded_at)
    with Path(path).open("rb") as stream:
        raw=stream.read(4*1024*1024+1)
    if not 1<=len(raw)<=4*1024*1024:
        raise ValueError("source size outside demonstration bounds")
    sha=hashlib.sha256(raw).hexdigest()
    if sha!=expected_sha256:
        raise ValueError("original source digest mismatch")
    # Use a private byte snapshot, avoiding a read/parse race on the input path.
    with TemporaryDirectory() as directory:
        snapshot=Path(directory)/"notice.html"
        snapshot.write_bytes(raw)
        document=load_document(snapshot,metadata={"id":case_id,"url":case["url"],
            "format":"html","sha256":sha})
    claims=extract(document)["claims"]
    def normalized(text):
        return " ".join(text.casefold().split())
    selected=[row for row in claims
              if normalized(case["anchor"]) in normalized(row["quote"])
              and normalized(case["context"]) in normalized(row["quote"])]
    if len(selected)!=1:
        raise ValueError("expected exactly one candidate matching explicit case anchors")
    row=selected[0]
    manifest={**document.provenance(),"scope":document.scope,"claims":len(claims)}
    ref=DocumentClaimRef(case_id,row["claim_id"])
    topic=case["topic"]
    with TemporaryDirectory() as directory:
        db_path=Path(directory)/"demo.db"
        with SQLiteStore(db_path) as db:
            result=import_and_link_event(db,documents=(DocumentImport(manifest,raw,document.text,
                tuple(claims),recorded_at),),category="policy_notice",event_claims=(ref,),
                relations=(RelationInput(None,"concerns",topic,"supports",ref),),
                recorded_at=recorded_at)
            event=result.linked.event
            evidence_id=event.evidence_ids[0]
            # The only linked target is the subject of the policy notice.
            # Fictional market holdings intentionally remain unmatched.
            holdings=(Holding("policy_topic",topic),Holding("fictional_equity","issuer:demo_unmapped"),
                      Holding("fictional_contract","contract:demo_unmapped"))
            report=candidate_exposures(db,event.event_id,holdings,predicates=("concerns",),
                cutoff=recorded_at,effective_at=recorded_at)
            if ({p.holding_id for p in report.candidates}!={"policy_topic"}
                    or set(report.unmatched_holding_ids)!={"fictional_equity","fictional_contract"}
                    or report.incomplete or len(report.lineage)!=1
                    or report.lineage[0].quote!=row["quote"]):
                raise RuntimeError("unexpected candidate report")
            try:
                candidate_exposures(db,event.event_id,holdings,predicates=("concerns",),
                    cutoff=recorded_at-timedelta(microseconds=1),effective_at=recorded_at)
            except ValueError:
                pass
            else:
                raise RuntimeError("event visible before recording")
            grant=ResearchGrant(BASELINE,event.event_id,(evidence_id,),(topic,),
                "explicit public-notice demonstration")
            book=ResearchBook(db,clock=lambda:recorded_at)
            book.register("notice",HypothesisManifest(grant,("concerns",),recorded_at,recorded_at))
            run=book.execute("notice")
            outcome=json.loads(run.result_json)
            if not outcome["complete"] or outcome["publication_authorized"]:
                raise RuntimeError("unexpected research disposition")
            if json.loads(outcome["steps"][1]["output_json"])["status"]!="candidate":
                raise RuntimeError("expected candidate hypothesis")
            digest=run.result_sha256
            receipt=result.receipts[0]
            archive_id=receipt.batch_id
        with SQLiteStore(db_path) as db:
            book=ResearchBook(db,clock=lambda:recorded_at)
            if book.get("notice").result_sha256!=digest or not book.reproduce("notice"):
                raise RuntimeError("research replay failed")
            archive=get_extraction_batch(db,archive_id,cutoff=recorded_at)
            if (archive is None or archive.claims!=tuple(claims)
                    or archive.mappings!=receipt.mappings
                    or archive.document!=json.loads(json.dumps(manifest))):
                raise RuntimeError("extraction archive replay failed")
            if not db.check_integrity():
                raise RuntimeError("ledger integrity failed")
    return {"schema_version":1,"status":"passed","case_id":case_id,"source_url":case["url"],
            "raw_sha256":sha,"text_sha256":document.text_sha256,
            "parser_version":manifest["parser_version"],"recorded_at":recorded_at.isoformat(),
            "claims_imported":len(claims),"selected_claim_id":row["claim_id"],
            "selected_evidence_id":evidence_id,"event_id":event.event_id,
            "matching_policy_paths":len(report.candidates),
            "unmatched_holdings":list(report.unmatched_holding_ids),
            "research_result_sha256":digest,"reproduced_after_restart":True,
            "extraction_batch_id":archive_id,"metadata_reproduced_after_restart":True,
            "pre_recording_event_rejected":True,"external_model_calls":0,
            "notice":"Actual historical source; explicit policy topic only. Fictional holdings; no verified exposure or accuracy benchmark."}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extractor-root",required=True,type=Path)
    parser.add_argument("--case",required=True,choices=CASES)
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--sha256",required=True)
    parser.add_argument("--recorded-at",required=True,help="Actual local recording time, offset-aware ISO 8601")
    args=parser.parse_args(argv)
    root=args.extractor_root.resolve(strict=True)
    if not (root/"evidence"/"rules.py").is_file():
        parser.error("trusted independent extractor checkout required")
    sys.path.insert(0,str(root))
    try:
        result=replay(args.case,args.source,recorded_at=datetime.fromisoformat(args.recorded_at),
                      expected_sha256=args.sha256)
    finally:
        sys.path.remove(str(root))
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
