from copy import deepcopy
from datetime import datetime,timedelta,timezone
import hashlib
import unittest

from platform_core.extraction_bridge import import_claims
from platform_core.storage import SQLiteStore

T=datetime(2026,1,1,tzinfo=timezone.utc)


class ExtractionBridgeTests(unittest.TestCase):
    def setUp(self):
        self.db=SQLiteStore(":memory:")
        self.addCleanup(self.db.close)
        self.raw=b"<p>Revenue was $10 million.</p><p>Outage affected customers.</p>"
        self.text="Revenue was $10 million.\nOutage affected customers."
        self.doc=dict(document_id="fixture",url="https://example.invalid/filing",
            parser_version="fixture-v1",source_sha256=hashlib.sha256(self.raw).hexdigest(),
            text_sha256=hashlib.sha256(self.text.encode()).hexdigest(),scope=None,claims=2)
        self.rows=[self.row(0,24,"financial_figure"),self.row(25,len(self.text),"event_report")]

    def row(self,start,end,category):
        source={k:self.doc[k] for k in ("document_id","url","source_sha256","text_sha256","parser_version")}
        key=f"{source['source_sha256']}:{source['text_sha256']}:{start}:{end}"
        return dict(claim_id=hashlib.sha256(key.encode()).hexdigest()[:20],
            document_id="fixture",claim_type="document_assertion",review_state="candidate",
            categories=[category],quote=self.text[start:end],source=source,
            locator=dict(start=start,end=end,page=None,section=None,section_kind=None),
            extractors=["rules-v1"],qualifiers=[])

    def run_import(self,**kw):
        return import_claims(self.db,**(dict(document=self.doc,raw=self.raw,text=self.text,
            claims=self.rows,available_at=T,recorded_at=T)|kw))

    def test_import_and_replay(self):
        receipt=self.run_import()
        self.assertEqual(len(receipt.mappings),2)
        e=self.db.evidence_record(receipt.mappings[0][1])
        self.assertEqual(e.quote,self.rows[0]["quote"])
        self.assertEqual(e.state,"candidate")
        self.assertEqual(self.db.events_as_of(T),())
        self.assertEqual(self.run_import(recorded_at=T+timedelta(days=1)),receipt)
        self.assertEqual(self.db.evidence_record(e.evidence_id).recorded_at,T)

    def test_reject_changed_bytes_text_and_quote(self):
        for kw in (dict(raw=self.raw+b"x"),dict(text=self.text+"x")):
            with self.assertRaises(ValueError):
                self.run_import(**kw)
        rows=deepcopy(self.rows)
        rows[1]["quote"]="wrong"
        with self.assertRaises(ValueError):
            self.run_import(claims=rows)
        self.assertEqual(self.db.sources_as_of(T),())

    def test_reject_provenance_id_count_and_scope(self):
        for field,value in (("claim_id","fake"),("review_state","verified"),
                            ("document_id","other")):
            rows=deepcopy(self.rows)
            rows[0][field]=value
            with self.assertRaises(ValueError):
                self.run_import(claims=rows)
        with self.assertRaises(ValueError):
            self.run_import(claims=self.rows[:1])
        with self.assertRaises(ValueError):
            self.run_import(document=self.doc|{"scope":[0,24]})
        self.assertEqual(self.db.sources_as_of(T),())

    def test_transaction_rollback_on_existing_category_conflict(self):
        first=self.run_import(document=self.doc|{"claims":1},claims=self.rows[1:])
        rows=deepcopy(self.rows)
        rows[1]["categories"]=["relationship"]
        with self.assertRaises(ValueError):
            self.run_import(claims=rows)
        self.assertEqual(len(self.db.evidence_as_of(T)),1)
        self.assertEqual(self.db.evidence_record(first.mappings[0][1]).categories,("event_report",))

    def test_no_backdating(self):
        self.run_import(recorded_at=T+timedelta(days=1))
        with self.assertRaises(ValueError):
            self.run_import()
        self.assertEqual(self.db.evidence_as_of(T),())


    def test_link_event_and_cross_market_paths(self):
        from platform_core.event_linkage import ClaimRef,RelationInput,link_imported_event
        from platform_core.exposure import Holding,candidate_exposures
        receipt=self.run_import()
        financial,event=(ClaimRef(receipt.source_version_id,row[0]) for row in receipt.mappings)
        kw=dict(receipts=(receipt,),category="operational_disruption",event_claims=(event,),
            relations=(RelationInput(None,"affects","issuer:fixture","supports",event),
                       RelationInput("issuer:fixture","related","contract:fixture","supports",financial)),
            recorded_at=T)
        linked=link_imported_event(self.db,**kw)
        self.assertEqual(linked.event.state,"proposed")
        self.assertEqual(link_imported_event(self.db,**kw),linked)
        result=candidate_exposures(self.db,linked.event.event_id,
            (Holding("equity","issuer:fixture"),Holding("prediction","contract:fixture")),
            predicates=("affects","related"),cutoff=T,effective_at=T)
        self.assertEqual({p.holding_id for p in result.candidates},{"equity","prediction"})
        self.assertEqual({e.evidence_id for e in result.lineage},{row[1] for row in receipt.mappings})
        self.assertTrue(self.db.check_integrity())

    def test_linkage_rolls_back_invalid_relation(self):
        from platform_core.event_linkage import ClaimRef,RelationInput,link_imported_event
        receipt=self.run_import()
        ref=ClaimRef(receipt.source_version_id,receipt.mappings[1][0])
        with self.assertRaises(ValueError):
            link_imported_event(self.db,receipts=(receipt,),category="fixture",event_claims=(ref,),
                relations=(RelationInput(None,"related","issuer:fixture","supports",ref),
                           RelationInput(None,"invalid predicate","issuer:other","supports",ref)),
                recorded_at=T)
        self.assertEqual(self.db.events_as_of(T),())
        self.assertEqual(len(self.db.evidence_as_of(T)),2)

    def test_forged_mapping_and_future_claim_rejected(self):
        from platform_core.event_linkage import ClaimRef,link_imported_event
        from platform_core.extraction_bridge import ImportedClaims
        receipt=self.run_import(recorded_at=T+timedelta(days=1))
        ref=ClaimRef(receipt.source_version_id,receipt.mappings[0][0])
        kw=dict(category="fixture",event_claims=(ref,),relations=())
        with self.assertRaises(ValueError):
            link_imported_event(self.db,receipts=(receipt,),recorded_at=T,**kw)
        swapped=ImportedClaims(receipt.source_version_id,
            ((ref.claim_id,receipt.mappings[1][1]),))
        with self.assertRaises(ValueError):
            link_imported_event(self.db,receipts=(swapped,),recorded_at=T+timedelta(days=1),**kw)
        self.assertEqual(self.db.events_as_of(T+timedelta(days=1)),())


    def document_batch(self):
        from platform_core.event_linkage import DocumentImport,DocumentClaimRef
        first=DocumentImport(self.doc,self.raw,self.text,tuple(self.rows),T)
        other_doc=self.doc|{"document_id":"fixture-other","url":"https://example.invalid/other"}
        other_rows=deepcopy(self.rows)
        for row in other_rows:
            row["document_id"]="fixture-other"
            row["source"]=row["source"]|{"document_id":"fixture-other","url":other_doc["url"]}
        second=DocumentImport(other_doc,self.raw,self.text,tuple(other_rows),T)
        first_ref=DocumentClaimRef("fixture",self.rows[1]["claim_id"])
        second_ref=DocumentClaimRef("fixture-other",other_rows[1]["claim_id"])
        return first,second,first_ref,second_ref

    def test_atomic_multi_document_handoff(self):
        from platform_core.event_linkage import RelationInput,import_and_link_event
        from platform_core.exposure import Holding,candidate_exposures
        first,second,a,b=self.document_batch()
        kwargs=dict(documents=(first,second),category="fixture",event_claims=(a,b),
            relations=(RelationInput(None,"related","issuer:fixture","supports",a),
                RelationInput("issuer:fixture","related","contract:fixture","supports",b)),
            recorded_at=T,occurred_at=T)
        result=import_and_link_event(self.db,**kwargs)
        self.assertEqual(len(result.receipts),2)
        self.assertNotEqual(result.receipts[0].source_version_id,result.receipts[1].source_version_id)
        self.assertEqual(len(result.linked.event.evidence_ids),2)
        self.assertEqual(import_and_link_event(self.db,**kwargs),result)
        report=candidate_exposures(self.db,result.linked.event.event_id,
            (Holding("equity","issuer:fixture"),Holding("prediction","contract:fixture")),
            predicates=("related",),cutoff=T,effective_at=T)
        self.assertEqual({p.holding_id for p in report.candidates},{"equity","prediction"})
        self.assertEqual(len({e.source_version_id for e in report.lineage}),2)
        self.assertTrue(self.db.check_integrity())

    def test_atomic_handoff_rolls_back_every_new_record(self):
        from platform_core.event_linkage import RelationInput,import_and_link_event
        first,second,a,b=self.document_batch()
        with self.assertRaises(ValueError):
            import_and_link_event(self.db,documents=(first,second),category="fixture",
                event_claims=(a,b),relations=(RelationInput(None,"related","issuer:fixture","supports",a),
                    RelationInput(None,"invalid predicate","issuer:other","supports",b)),recorded_at=T)
        self.assertEqual(self.db.sources_as_of(T),())
        self.assertEqual(self.db.evidence_as_of(T),())
        self.assertEqual(self.db.events_as_of(T),())

    def test_handoff_rejects_unknown_and_duplicate_document(self):
        from platform_core.event_linkage import DocumentClaimRef,import_and_link_event
        first,second,a,b=self.document_batch()
        for docs,refs in (((first,first),(a,)),((first,second),(DocumentClaimRef("missing",a.claim_id),))):
            with self.assertRaises(ValueError):
                import_and_link_event(self.db,documents=docs,category="fixture",
                    event_claims=refs,relations=(),recorded_at=T)
            self.assertEqual(self.db.sources_as_of(T),())
        self.assertEqual(self.db.events_as_of(T),())

    def test_handoff_preserves_preexisting_import_after_failure(self):
        from platform_core.event_linkage import DocumentClaimRef,import_and_link_event
        first,second,a,b=self.document_batch()
        prior=self.run_import()
        with self.assertRaises(ValueError):
            import_and_link_event(self.db,documents=(first,second),category="fixture",
                event_claims=(DocumentClaimRef("missing",a.claim_id),),
                relations=(),recorded_at=T)
        self.assertEqual(tuple(s.version_id for s in self.db.sources_as_of(T)),(prior.source_version_id,))
        self.assertEqual(len(self.db.evidence_as_of(T)),2)
        self.assertEqual(self.db.events_as_of(T),())


    def test_archive_preserves_metadata_and_mapping_across_restart(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from platform_core.extraction_archive import get_extraction_batch
        rows=deepcopy(self.rows)
        rows[1]["qualifiers"]=["conditional"]
        rows[1]["entities"]=[{"id":"issuer:fixture","confidence":0.75}]
        rows[1]["locator"]["section"]="Item 8.01"
        doc=self.doc|{"rights_review":"pending","warnings":["fixture"]}
        with TemporaryDirectory() as directory:
            path=Path(directory)/"archive.db"
            with SQLiteStore(path) as db:
                kw=dict(document=doc,raw=self.raw,text=self.text,claims=rows,available_at=T)
                receipt=import_claims(db,**kw,recorded_at=T)
                self.assertTrue(receipt.batch_id.startswith("extraction:"))
                self.assertIsNone(get_extraction_batch(db,receipt.batch_id,cutoff=T-timedelta(microseconds=1)))
            with SQLiteStore(path) as db:
                batch=get_extraction_batch(db,receipt.batch_id,cutoff=T)
                self.assertEqual(batch.document,doc)
                self.assertEqual(batch.claims,tuple(rows))
                self.assertEqual(batch.mappings,receipt.mappings)
                self.assertEqual(batch.source_version_id,receipt.source_version_id)
                self.assertEqual(batch.recorded_at,T)
                self.assertEqual(import_claims(db,**kw,recorded_at=T+timedelta(days=1)),receipt)
                self.assertEqual(get_extraction_batch(db,receipt.batch_id,cutoff=T+timedelta(days=1)),batch)
                self.assertTrue(db.check_integrity())

    def test_distinct_extractor_annotations_do_not_overwrite_old_batch(self):
        from platform_core.extraction_archive import get_extraction_batch
        first=self.run_import()
        rows=deepcopy(self.rows)
        rows[1]["qualifiers"]=["estimated"]
        later=T+timedelta(days=1)
        second=self.run_import(claims=rows,recorded_at=later)
        self.assertNotEqual(first.batch_id,second.batch_id)
        self.assertEqual(first.mappings,second.mappings)
        self.assertIsNone(get_extraction_batch(self.db,second.batch_id,cutoff=T))
        self.assertEqual(get_extraction_batch(self.db,first.batch_id,cutoff=later).claims[1]["qualifiers"],[])
        self.assertEqual(get_extraction_batch(self.db,second.batch_id,cutoff=later).claims[1]["qualifiers"],["estimated"])
        self.assertEqual(len(self.db.evidence_as_of(later)),2)
        with self.assertRaises(ValueError):
            self.run_import(claims=rows,recorded_at=T)

    def test_invalid_archive_payload_rolls_back_import(self):
        rows=deepcopy(self.rows)
        rows[1]["confidence"]=float("nan")
        with self.assertRaises(ValueError):
            self.run_import(claims=rows)
        self.assertEqual(self.db.sources_as_of(T),())
        self.assertEqual(self.db.evidence_as_of(T),())
        self.assertTrue(self.db.check_integrity())

    def test_archive_corruption_detected(self):
        import sqlite3
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from platform_core.storage import StorageError
        from platform_core.extraction_archive import get_extraction_batch
        with TemporaryDirectory() as directory:
            path=Path(directory)/"archive.db"
            with SQLiteStore(path) as db:
                receipt=import_claims(db,document=self.doc,raw=self.raw,text=self.text,
                    claims=self.rows,available_at=T,recorded_at=T)
            with sqlite3.connect(path) as db:
                db.execute("UPDATE extraction_batches SET payload='{}'")
            with SQLiteStore(path) as db:
                with self.assertRaises(StorageError):
                    get_extraction_batch(db,receipt.batch_id,cutoff=T)
                with self.assertRaises(StorageError):
                    db.check_integrity()

    def test_v7_migration_preserves_existing_evidence_without_inventing_archive(self):
        import sqlite3
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from platform_core.storage import DATABASE_VERSION
        from platform_core.extraction_archive import get_extraction_batch
        with TemporaryDirectory() as directory:
            path=Path(directory)/"old.db"
            with SQLiteStore(path) as db:
                receipt=import_claims(db,document=self.doc,raw=self.raw,text=self.text,
                    claims=self.rows,available_at=T,recorded_at=T)
            with sqlite3.connect(path) as db:
                db.execute("DROP TABLE extraction_batches")
                db.execute("PRAGMA user_version=7")
            with SQLiteStore(path) as db:
                self.assertIsNone(get_extraction_batch(db,receipt.batch_id,cutoff=T))
                self.assertEqual(len(db.evidence_as_of(T)),2)
                self.assertTrue(db.check_integrity())
                restored=import_claims(db,document=self.doc,raw=self.raw,text=self.text,
                    claims=self.rows,available_at=T,recorded_at=T+timedelta(days=1))
                self.assertEqual(restored,receipt)
                self.assertIsNone(get_extraction_batch(db,restored.batch_id,cutoff=T))
                self.assertTrue(db.check_integrity())
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],DATABASE_VERSION)


class ExtractorCompatibilityTests(unittest.TestCase):
    def test_actual_rules_output(self):
        import os
        import sys
        from pathlib import Path
        from tempfile import TemporaryDirectory
        root=os.environ.get("CFI_EXTRACTOR_ROOT")
        if not root:
            self.skipTest("independent extractor checkout not configured")
        sys.path.insert(0,root)
        self.addCleanup(sys.path.remove,root)
        from evidence.documents import load_document
        from evidence.rules import extract
        raw=b"<html><body><p>Revenue was $10 million.</p><p>The outage affected customers.</p></body></html>"
        with TemporaryDirectory() as directory:
            path=Path(directory)/"fixture.html"
            path.write_bytes(raw)
            document=load_document(path,metadata={"id":"fixture","url":"https://example.invalid/filing",
                "format":"html","sha256":hashlib.sha256(raw).hexdigest()})
            claims=extract(document)["claims"]
            self.assertGreater(len(claims),0)
            manifest={**document.provenance(),"scope":document.scope,"claims":len(claims)}
            with SQLiteStore(":memory:") as db:
                result=import_claims(db,document=manifest,raw=raw,text=document.text,
                    claims=claims,available_at=T,recorded_at=T)
                self.assertEqual(len(result.mappings),len(claims))
                for row, (external_id,evidence_id) in zip(claims,result.mappings):
                    self.assertEqual(external_id,row["claim_id"])
                    self.assertEqual(db.evidence_record(evidence_id).quote,row["quote"])
                from platform_core.event_linkage import ClaimRef,RelationInput,link_imported_event
                from platform_core.exposure import Holding,candidate_exposures
                from platform_core.model_gateway import ResearchGrant
                from platform_core.hypothesis_screen import BASELINE
                from platform_core.research_book import ResearchBook,HypothesisManifest
                ref=ClaimRef(result.source_version_id,result.mappings[0][0])
                linked=link_imported_event(db,receipts=(result,),category="fixture",
                    event_claims=(ref,),relations=(RelationInput(None,"related",
                        "issuer:fixture","supports",ref),),recorded_at=T)
                exposure=candidate_exposures(db,linked.event.event_id,
                    (Holding("fixture","issuer:fixture"),),predicates=("related",),
                    cutoff=T,effective_at=T)
                self.assertEqual(len(exposure.candidates),1)
                grant=ResearchGrant(BASELINE,linked.event.event_id,(result.mappings[0][1],),
                    ("issuer:fixture",),"synthetic integration fixture")
                book=ResearchBook(db,clock=lambda:T)
                book.register("extractor-e2e",HypothesisManifest(grant,("related",),T,T))
                run=book.execute("extractor-e2e")
                self.assertTrue(book.reproduce(run.run_id))
                self.assertFalse(__import__("json").loads(run.result_json)["publication_authorized"])
                self.assertTrue(db.check_integrity())


if __name__=="__main__":
    unittest.main()
