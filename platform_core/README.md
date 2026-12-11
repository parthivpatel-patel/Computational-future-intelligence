# Platform core — first development increment

A dependency-free Python 3.10+ reference module, separate from the existing
research prototype and the evidence extractor. It implements immutable
source versions, exact-span candidate assertions and evidence-linked event
proposals with an explicit as-of recording cutoff.

Run from repository root:

    python -m unittest discover -s platform_core/tests -v

The ledger computes raw/text SHA-256 digests, uses versioned deterministic
identifiers, rejects conflicting records and validates chronology. Source
availability is caller-supplied, not independently certified. Event IDs
identify proposals, not independently established real-world event identity.
Candidate assertions do not become verified facts merely by being stored.

The [extraction handoff](EXTRACTION_BRIDGE.md) registers original bytes and
exact parser text and maps independent extractor candidate IDs to platform
spans. A pinned offline compatibility test exercises actual rules output. This module does not
modify the extractor or its dataset. Categories are extensible namespaced
strings; no domain or vendor dependency is embedded in the core.

Limitations: no rights enforcement, tenant authorization, production identity
resolution, event verification, contract migration, real market feed or hosted AI calls.
The [capability registry](CAPABILITIES.md) implements atomic configuration
changes and versioned dependency checks. Runtime lifecycle execution is available for trusted in-process factories. The [SQLite storage adapter](STORAGE.md) provides durable
records, transactional batches, registry history and checked backups.
The [ingestion coordinator](INGESTION.md) supports authorized local snapshots,
bounded acquisition, retries, deduplication and durable acquisition receipts.
The [HTTPS transport and SEC adapter](TRANSPORT.md) support configured public
submissions endpoints; live access validation and other providers remain pending.
The [prediction-market adapters](PREDICTION_MARKETS.md), [SEC filing projection](SEC_FILINGS.md)
and [economic/equity projections](OBSERVATIONS.md) preserve source-linked
market metadata. [Authenticated acquisition plans](AUTHENTICATED.md) and [market quality](MARKET_QUALITY.md)
are implemented; live validation remains pending. The [temporal graph](TEMPORAL_GRAPH.md)
adds evidence-linked relationship claims and bounded event context.
[Candidate exposure queries](EXPOSURE.md) connect explicit held entities to
visible relationship paths, retaining disputes and provenance. The [local
report CLI](REPORT_CLI.md) exposes an end-to-end operator-only query.
No external dependencies or network calls are required for these tests.

[Portfolio candidate screening](SCREENING.md) supports bounded multi-event
queries and comparison against an explicit operator baseline.

[Scoped reporting API](REPORT_API.md) and [private local server](LOCAL_SERVER.md)
expose single-tenant evaluation interfaces; production deployment is pending.

[Identity and contract comparison](IDENTITY_COMPARISON.md) adds conservative
candidate mappings and snapshot-specific reviewed quote comparisons.

[Explicit-assumption scenario arithmetic](SCENARIOS.md) provides conditional
linear P&L calculations, not empirically estimated event impact.

[Binary forecast evaluation](FORECAST_EVALUATION.md) compares explicit
probabilities on matched resolved targets with coverage diagnostics.

[Trusted runtime lifecycle](LIFECYCLE.md) adds staged in-process generations and
lease-based draining; production rollout orchestration remains pending.

[Durable forecast registration](FORECAST_BOOK.md) persists targets, submissions
and evidence-linked resolutions with service-clock chronology.

[Descriptive event studies](EVENT_STUDY.md) reconstruct source-linked
matched return windows and a pre-event market model.

[Bounded research role orchestration](RESEARCH_WORKFLOW.md) executes a
trusted local dependency graph; real AI agents and persistent runs remain open.

[Local event-study sensitivity workflow](EVENT_RESEARCH.md) connects the
research executor to a real analytical handler with explicit review limits.

[Durable local research runs](RESEARCH_BOOK.md) persist sensitivity manifests,
results and review dispositions without granting publication authority.

[Constrained model gateway](MODEL_GATEWAY.md) validates local adapter requests,
scoped evidence and candidate output; external models remain disabled.

[Local hypothesis screening](HYPOTHESIS_SCREEN.md) connects scoped model
candidates to graph evidence checks and an offline rules baseline.

[Imported evidence linkage](EVENT_LINKAGE.md) connects caller-selected
candidate spans to explicit event and relationship proposals, then existing
portfolio exposure and local research workflows. It does not infer links.

[Evidence-linked event impact](EVENT_IMPACT.md) joins candidate portfolio
paths with explicitly selected descriptive equity event studies; prediction
contracts remain separate graph targets.

[Real-document handoff example](REAL_DOCUMENT_HANDOFF.md) exercises the
independent pinned rules engine and platform integration on official historical
notices, with no inferred investment exposure or hosted model calls.
