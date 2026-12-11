# Constrained research model gateway

The gateway accepts explicitly registered model/version adapters and an
exact caller-approved event, evidence span and target scope. Only local
adapters are invoked; external adapters fail before any call. Source
content is read at the supplied cutoff. Only authorized spans and their
identifiers/hashes are provided, not entire documents or source URLs.
The response must be bounded UTF-8 JSON with candidate hypothesis text,
an allowed target and known evidence IDs. Invalid outputs are rejected;
empty proposals and explicit abstention remain distinct. Receipts retain
input/output hashes, model version, approval reference and candidate
status. No structural check establishes that a quote entails a hypothesis.

Local adapters are trusted code, not sandboxed; a malicious adapter could
perform arbitrary I/O. Deploy with OS-level network and resource isolation
before running untrusted models. Per-instance call and byte limits do not
measure token usage, monetary cost or wall-clock compute. There is no hosted
provider, actual learned model inference, authenticated grant
or autonomous publication/deployment. Tests use deterministic local doubles.

The [research book](RESEARCH_BOOK.md) persists local workflow receipts and
review dispositions, including input/output digests rather than raw model
payloads. Standalone gateway calls remain in-memory.
