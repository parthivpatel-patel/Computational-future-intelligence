# Bounded research role orchestration

Workflow validates a deterministic dependency DAG of up to 64 trusted
registered handler steps. Logical roles cover observation, hypothesis,
testing, challenge and validation. execute supplies an explicit UTC
cutoff, copies canonical JSON dependency outputs, hashes each successful
output and marks unavailable descendants blocked. Explicit abstention
does not leak exception text. Unexpected faults propagate. Output shape,
depth and serialized size are checked; these do not bound arbitrary
handler compute, memory or side effects.

This is a local workflow executor, not an autonomous LLM agent system.
The caller must supply real research handlers, external deadline and
resource supervision, evidence validation, provider authorization and
durable run records. Completion indicates execution, not scientific
validity. The result never grants publication or deployment authority.
There are no hosted model calls or automatic external actions. Tests
use deterministic fixture handlers.
