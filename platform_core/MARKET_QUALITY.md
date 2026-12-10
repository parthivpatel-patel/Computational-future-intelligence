# Market quality and temporal alignment

assemble_pages traverses a bounded series of explicit authenticated plans.
The callback must obtain authorization and acquire each page through the
journaled provider, then normalize its durable source. It must return the
exact plan and page, or None on unavailable acquisition. Page budgets,
unavailable pages and continuation cycles leave an incomplete result.
Changes in declared economic count, repeated source versions and
overlapping equity timestamps fail closed. This does not guarantee a
provider-side immutable historical snapshot or absence of revisions
between page requests.

align_latest selects the latest visible observation per caller-defined
identity at a UTC recording cutoff. Future observations are excluded;
conflicting simultaneous values fail closed. Freshness is elapsed time
since recording, not market-data latency or exchange-time freshness.
Missing series remain absent. Cross-market economic semantics, event
alignment and quote freshness require separate domain-specific checks.
Tests are deterministic and offline.
