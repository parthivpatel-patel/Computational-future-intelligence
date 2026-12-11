# Real-document platform handoff

This is a working integration example, not an extraction benchmark, model
evaluation or production deployment. It uses two historical government
notices already in the research catalog (CBP China duties, 2025-03-06;
CBP India duties, 2025-08-27). The original documents and database stay
local or temporary in CI. No hosted inference or paid provider is used.

## Local reproduction

From the platform repository root, check out the independent extractor at
its tested revision into a separate trusted directory. Obtain the selected
original HTML from the official URL, record the actual local acquisition
time in UTC, and record the SHA-256 digest. Keep that original snapshot
if an exact later replay is required. Do not infer historical availability
from a publication date or reuse a hash from a different download.

    git worktree add --detach ../cfi-extractor ec35b81485a17a03890960c84a83f9252df49d7c
    curl --fail --max-time 40 --max-filesize 4194304 https://www.govinfo.gov/content/pkg/FR-2025-03-06/html/2025-03677.htm -o china.html
    recorded="$(date -u +%Y-%m-%dT%H:%M:%S+00:00)"
    sha="$(sha256sum china.html | cut -d ' ' -f 1)"
    python -m platform_core.examples.real_document_handoff --extractor-root ../cfi-extractor/research/prototype_0 --case cbp_china_2025 --source china.html --sha256 "$sha" --recorded-at "$recorded"

For the India notice use https://www.govinfo.gov/content/pkg/FR-2025-08-27/html/2025-16419.htm
and the case cbp_india_2025. Run separately; these notices are not merged
into a single event. The input path and extractor checkout must be trusted.
An operator must select source documents that are authorized for this use.

## What the example demonstrates

1. Parse the exact original HTML using the independent, pinned rules engine.
2. Select one candidate span by two explicit case anchors; abstain by failing
   the run when no unique matching candidate exists.
3. Import all emitted candidate spans using the platform bridge; verify
   raw/text digests, claim IDs, offsets and source attribution.
4. Create a candidate policy-notice event and one explicit relationship to
   its policy topic. The policy topic is not an investment holding. Fictional
   equity and event-contract holdings are intentionally unmatched.
5. Retrieve a candidate graph report, verify the original selected quote,
   and reject a query preceding the actual recording time.
6. Register a local graph-baseline hypothesis research run; persist and
   reproduce its result after reopening the temporary database.
7. Recover the archived extraction manifest, original candidate fields and
   external-to-ledger mappings after reopening; check ledger integrity.

The output JSON contains hashes, counts, IDs, chronology and the exact
reproduction disposition without raw source text or portfolio data. A green
run establishes this specific mechanical integration path, not extraction
precision/recall, policy interpretation accuracy, genuine portfolio exposure,
causal impact, market prediction or production readiness. No event occurrence
timestamp is manufactured. The same bytes and recording time are required for
an exact rerun. CI independently fetches two official sources, so hashes may
change; a network, parser, anchor or integration failure fails the job.

## Joint handoff boundary

Ethan retains ownership of extraction and provider code. Our side consumes
its manifest, original bytes, exact parser text and candidate claim rows.
For private SEC captures, preserve source rights and run the same existing
DocumentImport / DocumentClaimRef / import_and_link_event API locally with
explicitly reviewed interpretations. This public-notice example does not
replace SEC source replay, independently reviewed evidence labels or final
joint integration. No branch merge is performed by the example.
