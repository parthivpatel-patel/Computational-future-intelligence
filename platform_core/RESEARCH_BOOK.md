# Durable local research runs

Schema v7 stores an explicit versioned event sensitivity manifest and input
source IDs before execution. Registration commits independently; execution
stores the canonical workflow result and SHA-256 atomically. Interrupted
execution leaves a pending run. Exact reruns of completed records return
the original result; reproduce recomputes and compares the canonical result.
An immutable review disposition references the exact result digest. Neither
review nor workflow completion authorizes publication or live deployment.

This is retrospective analysis registration, not prospective scientific
preregistration. The operator controls the inputs and service clock; the
database is trusted, not tamper-proof. Method changes require a new version.
Review references are not authenticated identities. There are no external
agents, model calls, automatic execution schedule or real-data findings.
Tests use synthetic stored bars. Compute occurs in a local DB transaction;
production concurrency and resource bounds require further validation.

## Local hypothesis research

The existing research-run schema also accepts a versioned
`HypothesisManifest(grant, predicates, cutoff, effective_at)`. Register it
with `ResearchBook.register`, then call `execute(run_id)` for the deterministic
graph baseline, or pass `gateway=...` for a caller-configured trusted local
adapter. The manifest binds the model, exact event and evidence IDs, target
nodes, approval reference, predicates and both timestamps. The result stores
model receipt hashes, candidate statements and evidence references, graph
challenges and review-only dispositions. Completed runs return the recorded
result without invoking the adapter again. No database migration is needed.

`reproduce` recomputes the graph baseline; a non-baseline run requires an
explicit fresh local gateway. A byte-identical result is a reproducibility
check, not proof of semantic correctness. Unexpected execution failure leaves
the registration pending; adapter side effects cannot be rolled back and
exactly-once invocation after interruption is not guaranteed. No external
model execution, publication authority or live signal is provided.
