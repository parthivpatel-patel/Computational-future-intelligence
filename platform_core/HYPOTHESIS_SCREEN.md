# Local hypothesis screening

The graph baseline constructs investigation questions from explicit stored
candidate paths, including only authorized supporting evidence. It uses no
LLM and does not discover new facts. screen_hypotheses invokes a scoped
local gateway adapter and independently checks whether each accepted
candidate cites all supporting evidence of at least one returned path to
the target. Returned disputes are preserved even when they were not in the
model grant. Reports retain unmatched targets and graph incompleteness.
Evidence coverage does not establish natural-language entailment,
semantic correctness, economic exposure, or causal truth.

The model and challenger execute separately at a common recording cutoff;
the trusted host must prevent backdated writes between reads. The graph
baseline is a deterministic reference, not an independent learned agent.
There is no automatic hypothesis verification, publication or deployment,
no hosted inference, and no actual empirical performance claim. Tests use
synthetic stored graph relationships and local adapters.

## Local research roles

`run_hypothesis_research` executes observe, hypothesize, challenge and
validate roles through the existing bounded research executor. The roles
share one SQLite transaction and recording cutoff. It preserves scoped model
receipts, rejection and abstention, graph disputes and incomplete coverage.
The validator returns review-only dispositions, never verified truth or
permission to publish, trade or deploy. These are logical roles using trusted
local adapters, not autonomous learned agents. The enclosing transaction holds
a write reservation while the local adapter runs; the host must provide
bounded trusted execution. The research book can persist the complete local workflow result and
model receipt digests; external inference remains disabled.
