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

The SQLite source record is durable; approval references and observation
receipts are returned but not yet persisted. Future increments should add
durable acquisition journals and source-specific policy, transport, timeout,
checkpoint and normalization adapters, including SEC, macro, equity and
prediction-market feeds. No external API calls, credential access or paid
resources were used. Tests are offline and synthetic; no provider latency,
entitlement, live availability or production throughput is established.
