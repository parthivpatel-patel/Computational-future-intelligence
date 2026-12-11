# Entity and contract comparison foundations

Direct identity lookup uses the existing durable relationship graph with
predicate identity.maps_to and explicit alias.* namespaces. It abstains
on ambiguity, disputes, invalid target namespaces or truncation. Effective
and recording times are independent. Candidate mapping is not verified
identity; no automatic ticker merges, fuzzy matching or transitive links.

ComparisonReview is an ephemeral operator assertion binding two exact
source versions, explicitly corresponding outcome labels, a review time
and reference. compare_quotes reconstructs the snapshots from the store
and rejects unavailable, missing-price, stale-recorded, mismatched-time,
closed or missing-rule inputs. The output is the difference of reported
prices, not a calibrated probability difference, executable spread,
arbitrage or event impact. Recording age is not quote freshness. The
reviewer must actually examine both settlement rules and event definitions;
the code cannot verify semantic equivalence or authenticate the reviewer.

Tests use synthetic records. Durable review approval and revocation,
verified security identity reference data, market timestamp verification,
real data and empirical calibration remain pending.
