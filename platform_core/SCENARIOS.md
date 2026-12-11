# Explicit-assumption linear scenarios

evaluate_scenario accepts an evidence-linked candidate exposure report,
signed marked exposures in one caller-selected currency and explicitly
supplied return shocks with assumption references. It calculates
conditional P&L = marked exposure times assumed return using Decimal
arithmetic. Short exposure is negative. It reports included and total
gross exposure, individual conditional P&L, missing positions and
returned disputes. Every report holding must be supplied, and shocks
must have a returned candidate path. Missing shocks are never silently
treated as zero impacts.

This is transparent scenario arithmetic, not empirical event attribution,
estimated return, calibrated risk, fair value or a recommendation. The
position marks, currency and shocks are supplied by the caller and not
verified against live prices. Graph paths provide investigation context
only. No options, nonlinear positions, FX conversions, prediction
contract payoffs, scenario probabilities or historical estimation are
supported. Do not use this as an actual portfolio risk estimate without
validated inputs and independently estimated models.
