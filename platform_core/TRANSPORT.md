# Read-only HTTPS and SEC submissions

The transport uses exact configured host/path pairs, HTTPS on port 443,
verified TLS 1.2+, public DNS address checks and a pinned numeric socket
address. It retains the original hostname for certificate checks and SNI.
No redirects, environment proxies, custom headers, queries, credentials,
compressed bodies or non-JSON responses are accepted. Reads are bounded
and transient network failures integrate with existing ingestion retries.
403/429 and 503 with Retry-After do not automatically retry.

The first provider is SEC public company submissions JSON, not the
authenticated EDGAR filing API. Official documentation:
https://www.sec.gov/search-filings/edgar-application-programming-interfaces
https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data
SEC's limit applies across all machines per user. The adapter now requires
a durable ProviderControl using scope "sec". All cooperating workers must
share one local SQLite database. A single active permit is held for the
entire request, followed by a one-second cooldown. Access restrictions
persist across worker restarts. Independent hosts and other applications
are not coordinated; deploy only a single shared acquisition service.

Example (operator supplies a genuine identifying organization and contact,
and a genuine acquisition approval; no credentials needed):

    from platform_core.sec_provider import SECSubmissions, submissions_request
    from platform_core.ingestion import Grant, Ingestor, UTF8Parser
    from platform_core.storage import SQLiteStore
    request = submissions_request(320193)
    from platform_core.provider_control import ProviderControl
    grant = Grant(*request.identity, approved_acquisition_reference)
    with SQLiteStore("local.db") as store:
        provider = SECSubmissions([320193], user_agent=approved_user_agent,
                                  control=ProviderControl(store))
        receipt = Ingestor(store, [provider], UTF8Parser(), [grant]).ingest(request)

Unexpected faults leave a durable active permit; do not automatically expire
it. Inspect control.state("sec") and recover only after verifying the previous
worker is stopped and any provider restriction has cleared. Recovery requires
the observed generation and explicit operator confirmation. The reference is
a caller assertion, not authenticated or persisted audit evidence.

The adapter checks response CIK and basic submissions structure, then stores
the original bytes using the existing journal. It does not yet normalize
filings or extract evidence. The transport and provider tests use controlled
test doubles, not live provider responses. No real SEC access was attempted
by this change; user agent identity and source-use approval must be supplied.

Remaining security/reliability limitations: no authenticated API adapters,
multi-host rate coordinator, live network smoke test, authenticated recovery
audit history, or an absolute OS-level launch/reaping deadline. The synchronous socket timeouts
and body budget do not replace a supervised worker deadline. The allowlist
is trusted deployment configuration, not an arbitrary URL fetch service.
Production egress restrictions, monitoring and workload tests are required.

## Supervised network execution

SEC now defaults to SupervisedHTTPSGet. The parent retains the durable
provider permit while a fresh Python subprocess performs DNS, TLS and HTTP.
The standard-library subprocess timeout kills and reaps the worker before
returning a retryable deadline failure. Unexpected worker faults leave the
permit active for operator recovery. Configuration travels via stdin, not
command arguments; output is a bounded status/body protocol from trusted
worker code. Process launch and kernel reaping are not strictly time bounded.
There is no process sandbox or authenticated remote execution. Deploy from
an installed or trusted working directory and environment. Tests include an
actual sleeping child timeout and an actual invalid-config worker invocation;
no real provider access or network latency claim is made.

## Durable operational visibility

Schema v4 records provider control transitions atomically alongside current
state. Migrating v3 seeds the history with the existing latest state only;
unknown earlier transitions are not fabricated. Operator recovery records a
reference (use a nonsecret incident ID), not authenticated identity. History
pages omit active permit tokens. SQLiteStore.acquisition_metrics() returns
current counts grouped by provider and status from the durable journal. It
is a local snapshot, not a metrics exporter or a per-attempt latency record.
Use provider_history(scope) for restart-safe transition inspection. External
monitoring, authenticated administrative actions, retention and load tests
remain pending.
