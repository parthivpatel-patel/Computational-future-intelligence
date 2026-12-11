# Imported evidence to event graph

The platform-side linkage operation consumes one or more receipts returned by
`import_claims`. The trusted caller supplies explicit event and relationship
interpretations. Extraction categories and quotes alone never determine an
event's identity, occurrence time, causal direction or financial impact.

```python
from platform_core.event_linkage import ClaimRef, RelationInput, link_imported_event

ref = ClaimRef(receipt.source_version_id, receipt.mappings[0][0])
linked = link_imported_event(
    store, receipts=(receipt,), category="operational_disruption",
    event_claims=(ref,),
    relations=(RelationInput(None, "related", "issuer:example", "supports", ref),),
    recorded_at=recording_time,
)
```

The example is fictional. None denotes the newly proposed event, not an
unknown entity; other node identifiers must be explicitly supplied. A
relationship can support or dispute a candidate link, and may have an
explicit effective interval. The caller chooses the event category, event
evidence, relation semantics and event time. A quote is not proof that the
caller chose the correct interpretation.

The linker rechecks source-scoped external claim IDs against stored evidence
offsets and source/text digests; unknown, mismatched and future-recorded
evidence is rejected. The event and its edges are registered atomically via
the existing SQLite ledger. A failure rolls back the event and all new
edges, without deleting the previously imported source or evidence.
Identical input at the original recording time can be replayed. A receipt is
a caller-supplied mapping, not an authenticated extraction attestation.

Use the resulting event ID with `candidate_exposures`, then an explicitly
scoped ResearchGrant and HypothesisManifest with ResearchBook. The offline
graph baseline can reproduce a recorded research result. The scoped
/v1/research endpoint can retrieve that result without triggering a model.
All outputs remain candidate findings and review-only research, not verified
exposure, causal estimates, trade signals or permission to publish.

The existing pinned-extractor compatibility job now exercises the real
rules implementation on fictional HTML through evidence import, event
linkage, portfolio path retrieval, durable hypothesis research and replay.
No changes to the independent extraction branch are needed. Real documents,
independent interpretation validation and production readiness remain open.


## Atomic multi-document handoff

Use `import_and_link_event` when an operator has already obtained the
extractor's outputs for several original documents. Each `DocumentImport`
contains a manifest entry, original bytes, exact parser text, tuple of
candidate claims and explicit availability time. A `DocumentClaimRef`
identifies the document ID and external claim ID. Supply those references
for event evidence and for the evidence field of each RelationInput.

The operation resolves the external references to source-version-scoped
platform IDs, imports candidates and links the explicitly interpreted event
and edges in one transaction. Up to eight distinct document IDs, 10,000
total claims, 64 MiB original bytes and 16 million text characters are
accepted per handoff. Invalid inputs or linkage failure roll back every
newly written record, preserving previously committed imports. Replaying
the identical request at its original recording time reuses records.
Identical content in distinct documents remains separately attributable.

No extractor changes, automatic interpretation, entity inference, live
data acquisition, provider calls or forecasting are introduced. The
synthetic integration tests demonstrate multi-source provenance and
candidate portfolio paths; they do not establish real-world accuracy.
