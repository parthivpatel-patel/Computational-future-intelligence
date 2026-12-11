# Local event-study sensitivity workflow

run_event_research connects the source-linked event study to the research
workflow executor. The operator explicitly selects one baseline and up to
five alternative pre-event estimation window lengths. Observe checks the
stored event. Hypothesize records the selected method and windows. Test
computes the descriptive estimates from stored source versions. Challenge
reports coverage, range and direction agreement. Validate always marks
the results as requiring independent review, and grants no causal or
live-signal authority.

An unavailable window is explicitly recorded rather than silently dropped.
Direction agreement is not statistical robustness, causal evidence or a
calibrated forecast. The operator must preselect alternatives and avoid
post-hoc selection. Tests execute the complete local workflow on synthetic
stored data; no empirical result is claimed. No hosted AI calls or external
actions occur.
