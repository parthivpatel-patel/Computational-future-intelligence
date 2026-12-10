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
SEC's limit applies across all machines per user. This adapter paces one
worker to one request per second, and suspends on access restrictions.
Do not use parallel instances without enforcing an aggregate cap.

Example (operator supplies a genuine identifying organization and contact,
and a genuine acquisition approval; no credentials needed):

    from platform_core.sec_provider import SECSubmissions, submissions_request
    from platform_core.ingestion import Grant, Ingestor, UTF8Parser
    from platform_core.storage import SQLiteStore
    request = submissions_request(320193)
    provider = SECSubmissions([320193], user_agent=approved_user_agent)
    grant = Grant(*request.identity, approved_acquisition_reference)
    with SQLiteStore("local.db") as store:
        receipt = Ingestor(store, [provider], UTF8Parser(), [grant]).ingest(request)

The adapter checks response CIK and basic submissions structure, then stores
the original bytes using the existing journal. It does not yet normalize
filings or extract evidence. The transport and provider tests use controlled
test doubles, not live provider responses. No real SEC access was attempted
by this change; user agent identity and source-use approval must be supplied.

Remaining security/reliability limitations: no authenticated API adapters,
global rate coordinator, live network smoke test, persistent circuit state,
or strict wall-clock DNS/header deadline. The synchronous socket timeouts
and body budget do not replace a supervised worker deadline. The allowlist
is trusted deployment configuration, not an arbitrary URL fetch service.
Production egress restrictions, monitoring and workload tests are required.
