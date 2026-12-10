# Source ingestion v1

The coordinator implements a common acquisition boundary for independently
replaceable providers and text parsers. The included LocalFileProvider reads
operator-configured UTF-8 snapshots. It can acquire authorized local filing,
macro or market snapshots without any network call. It does not interpret
financial observations, parse PDF/HTML, establish actual data licensing, or
connect to a live provider.

    from platform_core.ingestion import (
        Grant, Ingestor, LocalFileProvider, Request, UTF8Parser,
    )
    from platform_core.storage import SQLiteStore

    request = Request("fixture.sec", "filing-1", "synthetic://filing-1")
    grant = Grant(*request.identity, "local-test-authorization")
    provider = LocalFileProvider("fixture.sec", {"filing-1": "fixture.txt"})
    with SQLiteStore("local.db") as store:
        result = Ingestor(store, [provider], UTF8Parser(), [grant]).ingest(request)
        print(result.status)

The grant binds the provider, external source key and reference; absence of
a grant prevents acquisition. Grants must reflect a real approved acquisition
policy, not a guess about a provider's terms. The optional SHA-256 pin
verifies acquired bytes. Source IDs are provider-scoped; identical bytes and
parser versions deduplicate atomically while retaining the original recording
time. Changed bytes become a new source version. A historical availability
claim does not make newly acquired data visible before recording.

Per-request byte and text limits, bounded batch size, bounded retries,
worker-local pacing and capped exponential backoff protect this sequential
reference coordinator. Expected provider/data failures return structured
receipts and allow subsequent requests to run; unexpected application or
storage faults propagate. Provider implementations must enforce their own
I/O deadlines and streaming bounds. Local configuration and paths are trusted;
no arbitrary remote URL fetching or untrusted plugin execution is supported.

SQLite schema v2 persists each acquisition intent before provider I/O,
including the approval reference and SHA-256 pin. Successful source writes
and terminal receipts commit in the same transaction. Failed and rejected
receipts are persisted too; unexpected faults leave pending records. Use
acquisitions(status="pending") with keyset pagination to inspect them.
Only after confirming the original worker has stopped may an operator call
interrupt_acquisition(id, finished_at=...) and submit a new request.
No automatic retry of interrupted I/O or remote exactly-once guarantee.
The returned Receipt includes a local journal_id. Recording time is sampled
after parsing; observation time remains separate.
Future increments still need source-specific policy, transport, timeout,
checkpoint and normalization adapters, including SEC, macro, equity and
prediction-market feeds. No external API calls, credential access or paid
resources were used. Tests are offline and synthetic; no provider latency,
entitlement, live availability or production throughput is established.
