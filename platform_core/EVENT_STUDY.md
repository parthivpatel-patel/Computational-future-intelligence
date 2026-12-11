# Descriptive event-to-asset analysis

estimate_event_study reconstructs stored raw IEX one-minute pages for an
explicit asset and benchmark, requiring an exact minute-aligned event
proposal time, complete matched windows and positive observed volume.
The pre-event estimation window and event window are separate, with a
configurable gap. Fit OLS simple returns in the pre-window, then compute
post-event abnormal returns and their arithmetic sum. Each return links
both underlying close observations to durable source IDs. Duplicate
consistent observations deduplicate; conflicting versions and absent
minutes fail closed. No interpolation, forward fill, or significance
claim. Source visibility is evaluated at analysis cutoff; this is a
retrospective diagnostic, not a reconstruction of a pre-event live feed.
The event time is caller-reported and not verified first public notice.

Raw IEX bars are not consolidated, corporate-action-adjusted total returns
or necessarily representative of the market. Only contiguous windows are
supported, without exchange-calendar, session or halt validation. Benchmark
choice, confounding news, selection, microstructure and inference require
independent research. No empirical dataset or causal estimate was produced
by the synthetic regression tests. Do not interpret this as a live signal.
