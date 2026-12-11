# Durable binary forecast registration

Schema v6 adds immutable target, forecast and resolution tables. ForecastBook
uses a trusted service clock, registers definitions before their cutoff,
accepts one probability per target/model, and records evidence-linked
resolutions only after the target boundary. Exact retries are idempotent;
changes conflict. Evaluation reads selected registered targets and visible
submissions from a single transaction. The existing paired Brier evaluator
reports unresolved and missing coverage. Backups include the new tables.

The trusted local database and service clock are not tamper-proof. The
caller chooses model and target IDs and supplies settlement interpretations.
No authenticated adjudication, cancellation, correction workflow, external
timestamp attestation or trained forecasting model is implemented. Tests
use deterministic clocks and synthetic evidence, not actual forecast results.
