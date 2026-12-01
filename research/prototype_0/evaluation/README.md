# Evidence evaluation

This directory defines a public diagnostic suite for document evidence extraction. It is separate from the extractor and its existing regression checks. The first release contains 24 source-based cases from five catalogued documents: the two current reports, Delta's annual filing and two USTR notices. The CrowdStrike annual-report PDF is excluded until its exact pages can be reviewed.

Status: draft, pending human review. Case text was prepared with assistance from an AI tool using the original source renderings. No independent annotator has approved these labels. The suite is visible to developers and therefore is not a held-out test set. It must not be called a validated ground truth corpus.

## Run

Combine this directory with the extraction code from `feat/evidence-extraction` or a later compatible revision. The separate research branch contains no copy of the extractor. Install its PDF dependency and acquire the original documents using the existing downloader. No external model API is required for scoring.

From `research/prototype_0`, run the extractor offline:

```bash
python extract_evidence.py
python evaluation/score.py --claims outputs/evidence/claims.jsonl --manifest outputs/evidence/manifest.json --output outputs/evidence/diagnostics.json
```

The evaluator checks the actual local source bytes against acquisition metadata, reconstructs the text layer, validates claim offsets, quote equality, PDF page, provenance and notice boundaries, then scores the case-specific expectations. Missing documents, missing source anchors and inconsistent provenance block a case rather than counting it as a negative success. The input file hashes are recorded in the report. The command exits nonzero for failed or blocked cases. No results are inferred from absent source data.

Run offline contract tests (fictional fixtures):

```bash
python -m unittest discover -s evaluation -p 'test_*.py' -v
```

## Review and release protocol

1. Open the original source from `real_documents/sources.json`. Locate each short anchor using the section or PDF page. PDF pages are one-based, not the printed Federal Register page numbers. Record acquisition SHA-256 and the exact parser revision in the review ledger. Inspect the surrounding paragraph; a short anchor alone is not sufficient evidence.
2. Independently check each expected category, quantity and unit, date, legal entity, qualification and negative case. Review the interpretation separately. In particular, a verified quotation is evidence that the author made an assertion; it is not proof the assertion is true. Do not infer portfolio exposure from a co-mention.
3. Record a reviewer decision, rationale and correction where needed. A second independent review and adjudication are required before freezing a reviewed release. Do not use the model being evaluated as the arbiter. Keep disagreements and rejected labels in the ledger. The initial suite contains no approved reviews.
4. Freeze original hashes, label version, parser version and evaluator revision before measuring provider performance. Public cases are development diagnostics only. Select additional whole documents and event families, keep test labels out of the public repository and away from developers until the final comparison, and independently annotate complete, bounded sections. Split by event family rather than random sentences.
5. Record the provider and actual model version, configuration, prompt hash, token usage, elapsed processing time and billing records. Use identical source bytes, windows and settings across providers when comparing equivalent tasks. Include rules-only and full-document alternatives; rule-selected windows alone cannot measure recovery of events missed by the rules. No paid calls or external transmission without approval and source rights review.

## Metric definitions

Targeted positive pass rate = passed positive cases / all positive cases (blocked cases remain in the denominator). Negative rejection pass rate uses all negative cases. Report fail and blocked counts explicitly. Valid quote and provenance rate = audited valid outputs / all outputs (undefined if zero outputs). This is a mechanical integrity check, not semantic truth or hallucination rate.

For a future exhaustive labelled test set, define one-to-one claim matching on document ID, source span overlap and semantic label. Precision = TP/(TP+FP); recall = TP/(TP+FN); F1 = 2TP/(2TP+FP+FN). Undefined denominators are null. Evaluate entity resolution on reviewed mentions, with separate ambiguous/abstention cases. Compute semantic unsupported assertion rate using independent review of all sampled predictions, not quote equality. Report latency percentiles and observed cost per processed document only after actual model runs. None of these corpus-level performance measures can be inferred from this diagnostic suite.

## Limits and integration

The scorer enforces the extractor's existing sentence-level field conventions. Some cases deliberately expose weaknesses, including negation, tariff proposals versus final actions, unresolved time zones and unrelated financial amounts. Human interpretation notes are not machine-scored. The current local text parser may split or omit source anchors; blocked cases require review, not silent relabeling. No performance numbers, production certification, live feed or market predictions are claimed. The proposed expansion to 20–30 documents and 300+ reviewed annotations is a separate milestone.
