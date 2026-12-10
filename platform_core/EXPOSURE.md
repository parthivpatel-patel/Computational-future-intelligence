# Evidence-linked candidate relationship queries

candidate_exposures accepts a visible event proposal, explicit caller-held
market/entity nodes, predicate allowlist, independent recording and effective
time cutoffs, and bounded traversal budgets. It returns directed candidate
paths, supporting and visible disputing claims, source hashes and exact
evidence spans. Cycles are excluded per path; alternate evidence paths can
coexist. Paths can reach either equity-linked entities or prediction-contract
nodes if the caller supplies the corresponding claims and identities.

Unmatched holdings mean no returned path within the configured query, not
absence of exposure. Edge, path, result and evidence limits are explicit.
Visible disputes are retained; lack of a returned dispute is not proof that
a relationship is uncontested, especially with incomplete graph coverage.
The module does not infer entity identity, contract equivalence, causal
direction, P&L, impact magnitude, probabilities or portfolio recommendations.

Holdings are caller-supplied ephemeral inputs; do not send client portfolios
to public repositories. The integration tests use synthetic holdings and
claims in SQLite. No live data, validated relationship extraction,
commercial performance or production workload is demonstrated.
