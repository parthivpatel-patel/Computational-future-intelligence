# Local relationship report

Run against an existing private platform SQLite database:

    python -m platform_core.report_cli --database local.db --query query.json

The JSON query has event_id, holdings (objects with holding_id and entity),
predicates (array of allowed directed relation labels), cutoff and
effective_at (offset-aware ISO timestamps). Optional bounded parameters are
max_depth, max_edges, max_paths and max_evidence. Use actual stored event
IDs and explicitly mapped holding entities. Output is a versioned JSON
candidate relationship report with source lineage, disputes, unmatched
holdings and incomplete-result reasons. This is an operator-only local
interface, not a service or an investment recommendation.

Opening the existing database can apply schema migrations. Back up before
upgrading. No live provider is contacted. The report may contain private
holdings and original evidence; protect both input and output. The CLI
does not authenticate callers, perform tenant isolation, verify supplied
entity mappings or redact quotes. Do not expose it to untrusted clients.

The end-to-end subprocess test uses a synthetic local file, journaled
acquisition, durable evidence, an event and explicit cross-domain relation
claims, then reopens the database to generate the report. It does not prove
real-world extraction quality or production readiness.
