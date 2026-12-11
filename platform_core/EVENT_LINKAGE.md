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
