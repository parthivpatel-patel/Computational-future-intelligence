# Evidence evaluation

This directory defines a public diagnostic suite for document evidence extraction. It is separate from the extractor and its existing regression checks. Revision 4 contains 82 targeted automated diagnostic cases across all 20 catalogued documents, plus three separate manual table-context checks. The previously excluded CrowdStrike annual-report PDF has now been inspected from the supplied capture. All four SEC captures remain private.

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

The scorer enforces the extractor's existing sentence-level field conventions. Some cases deliberately expose weaknesses, including negation, tariff proposals versus final actions, unresolved time zones and unrelated financial amounts. Human interpretation notes are not machine-scored. The current local text parser may split or omit source anchors; blocked cases require review, not silent relabeling. No performance numbers, production certification, live feed or market predictions are claimed. The catalog meets the lower document-count target, not the target of 300+ independently reviewed annotations.

## Exhaustive reviewed evaluation

`benchmark.py` implements a separate, strict span/category evaluation for exhaustively annotated source windows. Each window is bound to the original byte hash, text hash, parser revision, exact text and document scope. The tool requires a review decision, two distinct reviewer identifiers, a coverage declaration and adjudication. These are recorded attestations, not authentication of reviewer independence. Only a human review process can establish that independence.

Keep the completed benchmark, labels, reviewer records and frozen source copies outside this public repository. The public diagnostic cases (including all event families already used here) are not eligible for held-out testing. The caller must provide a catalog with the private documents as well as all public development family IDs. Review all labels within each window, including windows with no relevant assertions. Nonoverlapping windows are mandatory.

Input contract: schema_version 1, release_status reviewed, public_development_families (list of strings), windows (list). Every window has window_id, document_id, source (same provenance as extractor), start, end, quote, review (reviewer, second_reviewer, decision approved, coverage exhaustive, adjudication), and labels (list of start, end, quote, categories). A label may contain multiple categories. The scorer counts each exact document/span/category pair once; extra categories or nonmatching spans count as false positives, missing labels as false negatives. It rejects overlapping windows, duplicate gold labels, incomplete exports, stale hashes and duplicate candidate IDs. Out-of-window predictions are not scored; boundary-crossing predictions invalidate the run. Invalid output suppresses the performance metrics. Exact span matching is intentionally strict; alternative boundary-tolerant metrics require a separate preregistered method.

```bash
python evaluation/benchmark.py --benchmark /private/reviewed.json --catalog /private/sources.json --documents-dir /private/documents --claims outputs/evidence/claims.jsonl --manifest outputs/evidence/manifest.json --output /private/score.json
```

No reviewed private corpus or provider results are included. Tests use fictional inputs and do not constitute real-document validation. Do not claim the 20–30 document / 300+ reviewed annotation target is complete.

## Integration and annotation workflow

The pinned extractor integration workflow checks the actual extraction branch revision `ec35b81485a17a03890960c84a83f9252df49d7c` without merging its files into this branch. The offline fixture checks the extractor CLI through the scorer. A separate bounded acquisition step requests the public GPO catalog (including PDFs); it reports source hashes and partial diagnostic results, or explicit errors if unavailable. It never calls hosted models, requests SEC documents without a genuine contact, or stores raw source text as a CI artifact. A failed acquisition or diagnostic step is not a passing real-document benchmark even when the workflow is green.

Use `review_windows.py --catalog /private/sources.json --documents-dir /private/documents --source DOCUMENT_ID --output /private/windows.json` to generate contiguous, deterministic unlabelled windows for independent annotation. Inspect boundaries and merge/repartition where needed before review; an assertion crossing a window boundary is not automatically truncated into a valid label. This tool creates no labels or review approvals and will not overwrite an existing workspace. The scorer also rejects truncated claim exports using the extractor's manifest counts. Held-out family checks include the public catalog automatically, rather than relying solely on the caller's list.

### First actual source replay

Pinned engine revision `ec35b81485a17a03890960c84a83f9252df49d7c`, evaluator revision `a2ac57d9f00c2f1d2135b557b88bdb099f10af50`, [run 46902026805](https://github.com/parthivpatel-patel/Computational-future-intelligence/actions/runs/46902026805). Three original GPO notices were acquired, hashed and parsed. The rules-only engine emitted nine candidates, all passing mechanical quote and provenance checks. Two of ten positive diagnostic cases passed and eight failed with no valid matching claim. Zero cases were blocked. The eight misses include the phased duty schedule, a conditional policy clause, certification assertions and pharmaceutical withdrawal context. This is targeted public draft-case coverage, not precision, recall or market prediction performance. No hosted model was called. The diagnostic step exited nonzero despite the offline integration workflow succeeding. Subsequent runs must retain this distinction rather than treating a green workflow as evidence of model accuracy.

### Independent annotation handoff

Generate blank windows once, then make separate private copies for reviewer A and reviewer B. Each reviewer labels the source without inspecting the other review or extraction predictions. Submit individual files with `release_status: individual_review`, per-window `review.decision: submitted`, `review.coverage: exhaustive` and the genuine reviewer identifier. Use `review_consensus.py --first /private/a.json --second /private/b.json --output /private/disagreements.json` to produce exact span/category agreement and every disagreement. Empty positive agreement is undefined rather than perfect. The tool does not approve labels, infer truth, or create reviewer identities. A separate adjudicator must inspect disagreement and agreed labels against original sources, preserve both reviews and their hashes, and only then create the reviewed benchmark required by `benchmark.py`. The tool can verify matching review records; it cannot authenticate independence or actual human participation.

### Expanded government-source baseline

[Run 46902283906](https://github.com/parthivpatel-patel/Computational-future-intelligence/actions/runs/46902283906) acquired all 16 government documents, including two PDFs. The frozen report is `reports/government_rules_replay.json`. The rules baseline passed 24 of 47 positive cases and both negative cases; 23 positive cases failed, zero blocked. All 288 exported candidates passed the mechanical integrity checks. This does not establish semantic accuracy, precision, recall or validated ground truth. No hosted model was called. The diagnostic gate failed. The four SEC sources were not requested in this run because a genuine SEC access contact has not been supplied; acquire them locally using the documented downloader. A source hash changed between the two replay receipts for at least one source, so comparisons must use a common pinned byte snapshot rather than independently retrieved copies. The snapshot files were temporary and are not retained in this public repository. The human review ledger remains unapproved; the private benchmark and provider comparisons remain pending.

### SEC source preparation and reference handoff

All four SEC source captures are available locally. Three are MHT browser archives with the matching filing HTML extracted; the fourth is the unchanged supplied PDF. This is capture-level provenance, not a claim of byte equivalence to the SEC server. All 36 SEC source anchors were located uniquely in an independent whitespace-normalized reference text layer. The PDF reader reports 128 physical pages. Physical page 114 was visually checked for the table scale. The automated suite now contains 82 cases across 20 documents, with 3 additional manual checks in `manual_table_checks.json`. The aggregate capture fingerprints and limitations are recorded in `reports/sec_source_preparation.json`. No raw uploaded files, private review records or source excerpts are committed. The local handoff package contains the prepared documents, metadata, review CSV and replay instructions. The pinned engine replay on the SEC inputs remains unexecuted because the local runtime could not retrieve the repository code. Human review remains pending. This fulfills preparation of a targeted development reference set, not a validated private benchmark or production certification. The earlier 300-case aspiration is not a requirement for this scoped handoff.
