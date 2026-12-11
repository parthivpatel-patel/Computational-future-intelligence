# Evidence-linked equity event impact

`estimate_linked_impact` combines existing candidate exposure paths and the
descriptive market-model event study under one SQLite transaction and one
recording cutoff. Each EquityStudyInput binds an explicit Holding, study
plan and original asset/benchmark source version IDs. The caller supplies
the entity-to-symbol correspondence; this module does not verify it.

For each selected equity, a returned supporting path permits descriptive
historical analysis. Contested paths are retained and labeled, not treated
as verified. Missing bars, unavailable event time, conflicting versions or
other rejected study inputs yield unavailable, never zero. A holding with
no returned path is not assigned an impact estimate. The exposure report
preserves evidence lineage, cutoff, effective time, unmatched holdings and
work-budget truncation. Up to 32 equity studies and 68 additional holdings
are accepted. Additional holdings (including event contracts) receive
graph results only, not equity returns.

Completeness means graph work was not truncated and every requested equity
study computed; it does not mean all additional holdings are matched,
causality is established or source coverage is exhaustive. Each computed
study retains alpha, beta, estimation returns, abnormal return observations,
CAR and source IDs. No cross-sectional aggregation across unlike windows
is performed. No forecast, portfolio P&L, causal estimate or signal is
authorized. All sources are caller-selected, so selection bias, confounding,
session alignment, data rights, security identity and corporate actions
still require substantive empirical work.

Regression tests use synthetic stored IEX-shaped bars and explicit graph
claims, including prediction-contract paths, disputed evidence, missing
bars and future-recorded edges. This establishes integration behavior,
not performance on real market data. No live API calls are made.
