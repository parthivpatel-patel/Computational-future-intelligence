# Extraction handoff

The platform-side bridge consumes the existing independent extractor's
manifest document entry and candidate claim rows, with the original bytes
and exact normalized text layer. It does not invoke an extractor or model.

    from platform_core.extraction_bridge import import_claims

    receipt = import_claims(store, document=manifest_entry, raw=original_bytes,
        text=exact_parser_text, claims=document_claims,
        available_at=approved_availability_time, recorded_at=import_time)

Both timestamps must be offset-aware and explicitly supplied by the trusted
operator. A filing timestamp is not automatically certified availability.
The importer verifies both SHA-256 hashes, source identity, parser version,
document scope, candidate status, claim count, extractor claim ID and exact
Unicode offsets. Each imported span remains candidate evidence. The receipt
maps extractor IDs to platform evidence IDs; the source is namespaced
extractor:<document_id>. No event, graph edge or exposure is inferred.

The batch is transactional, identical spans are reused without changing their
original recording time, and category or source metadata conflicts fail
closed. The receipt includes a content-addressed batch_id. Schema v8 archives
the supplied manifest entry, complete candidate claim JSON and ordered
external-to-platform mappings atomically with the source and spans. Original
bytes and exact parser text remain in the source record. Use:

    from platform_core.extraction_archive import get_extraction_batch
    archive = get_extraction_batch(store, receipt.batch_id, cutoff=review_time)

The returned archive exposes document, claims, mappings, source_version_id,
recorded_at and canonical payload_json. A batch unavailable at the cutoff
returns None. Exact replays retain the first batch recording time; changed
annotations with unchanged valid spans produce a separate batch. Metadata
must be finite JSON and the canonical payload is limited to 32 MiB.
Old databases migrate without inventing historical metadata; re-import
original artifacts to archive them at the actual new recording time.

The archive preserves supplied fields, not the original JSON byte formatting,
authenticated extractor identity or verified truth. Qualifiers, entity
annotations and model paraphrases remain unverified; they are not automatically
projected to event or relationship semantics. Retain independent original
artifacts and rights controls. The local database and backups now include
complete supplied extraction metadata; keep them private and never supply
secrets or data lacking authorization. No public API exposes these batches.
The caller remains responsible for source rights, parser provenance and clocks.

The platform CI compatibility job pins the independent extractor revision
ec35b81485a17a03890960c84a83f9252df49d7c and imports its actual rules output
from a fictional local HTML document. No API calls, paid services or changes
to the extractor branch are required. Public HTML and private SEC capture replay have exercised the earlier
handoff path. Semantic interpretation, extraction accuracy and production
live ingestion remain separate work.
