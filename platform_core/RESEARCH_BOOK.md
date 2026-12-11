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
