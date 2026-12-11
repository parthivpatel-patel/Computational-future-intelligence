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
closed. Keep the original manifest, claims and original document separately:
the ledger does not retain qualifiers, entity annotations, model paraphrases,
page/section metadata or raw extractor receipts. The receipt mapping is
returned, not independently persisted. The caller is responsible for source
rights, trusted parser text provenance and recording-clock correctness.

The platform CI compatibility job pins the independent extractor revision
ec35b81485a17a03890960c84a83f9252df49d7c and imports its actual rules output
from a fictional local HTML document. No API calls, paid services or changes
to the extractor branch are required. PDF and live-document validation,
semantic interpretation and extraction accuracy remain separate work.
