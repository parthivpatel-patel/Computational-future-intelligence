# Temporal graph: evidence-linked claims

The first durable graph layer stores directed relationship claims with
namespaced endpoints, predicates, polarity, exact evidence references,
recording time and an optional effective interval [from,until). Schema v5
adds a relation table and indexes transactionally. Existing data remains
unchanged. Each assertion requires evidence already recorded by its
recording time. Identical assertions deduplicate; conflicting immutable
records are rejected. Supporting and disputing claims coexist.

relations_from queries recording cutoff and optional effective time
independently. traverse performs bounded deterministic outgoing traversal
with cycle protection, explicit depth/edge budgets and truncation status.
Disputing claims are returned but not expanded; contradiction resolution
is not implemented. No relationship is automatically classified as true
or causal. Node identities are caller-supplied namespaces, not verified
entity resolution. There is no inferred cross-market equivalence,
quantified exposure propagation, or evidence extractor integration yet.
Tests use synthetic records and exercise persistence, temporal cutoff,
cycles, budgets and rollback. Production graph workload and authorization
validation remain pending.

Reserved event:, evidence: and source: node references must identify real
ledger records visible at claim recording time. Other entity namespaces
are still caller assertions. event_context returns a visible event proposal,
bounded outgoing graph traversal and exact evidence lineage (source hash,
reference, offsets and quote), with separate lineage truncation. This is
an investigatory context, not an attributed causal or exposure conclusion.
