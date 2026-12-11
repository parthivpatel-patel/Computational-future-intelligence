# Binary forecast evaluation

evaluate_binary uses explicit target definitions, a forecast cutoff and a
later resolution boundary. Each model supplies at most one forecast per
target. Late forecasts and duplicate resolutions are rejected. Visible
resolutions must reference a stored evidence span recorded no later than
the resolution. A resolution is still an operator assertion, not verified
settlement.

Compare models on identical resolved targets with forecasts from every
selected model. Report unresolved targets and missing forecast coverage
separately; never impute missing outcomes or scores. Brier score is the
mean squared probability error (lower is better). Fixed-width calibration
bins report count, mean forecast and observed frequency; empty bins are
explicitly empty. Probability 1 belongs to the final bin. Decimal arithmetic
uses a local precision context.

This is a scoring library, not a trained forecasting model. The caller
must freeze target definitions, model forecasts and timestamps before
outcomes are known. Inputs are not durably preregistered by this library.
Source-linked resolution does not authenticate reviewers or prevent
backdating. No live evaluation, confidence intervals, dependence-aware
inference or calibrated forecasting ability has been established.
