# Evidence extraction

## Purpose

This component turns original filings and notices into **candidate evidence**: exact passages that assert something specific, with enough provenance to find each passage again and enough structure to filter and link it. It is the first stage of the separation of duties in the blueprint (document extraction). It does not verify that a statement is true, decide that two documents describe the same event, or infer exposure.

## Pipeline

```mermaid
flowchart TD
  A[Original bytes + metadata sidecar] --> B[Verify SHA-256 against metadata]
  B --> C[Text layer: HTML visible text / pypdf pages]
  C --> D[Strip print furniture, scope to the named notice]
  D --> E[Sentence spans + section labels]
  E --> F[Rules select candidate sentences]
  F --> G[Deterministic fields: dates, times, amounts, qualifiers, entities]
  E -. optional .-> H[Claude proposes spans in rule-selected windows]
  H --> I[Locate each quote in the source; reject if absent or ambiguous]
  I --> G
  G --> J[claims.jsonl + manifest.json]
```

The text layer is the reference for every offset. Its SHA-256 (`text_sha256`) is stored next to the SHA-256 of the original bytes, so a parser change that would move offsets is detectable.

## Claim record

| Field | Meaning |
| --- | --- |
| `claim_id` | Stable hash of the source bytes, text layer and span. Rules and LLM findings for the same span share an ID. |
| `claim_type` | Always `document_assertion`: what the source said, not an observed fact. |
| `categories` | `event_report`, `causal_attribution`, `legal_claim`, `financial_figure`, `policy_determination`, `policy_proposal`, `timestamped_statement`, `effective_date`, `relationship` (LLM may add `other_assertion`). |
| `quote`, `locator` | Exact source text with `start`/`end` offsets, PDF `page`, nearest `section` heading and `section_kind`. |
| `qualifiers` | Hedging found in the quote: `negated`, `estimated`, `approximate`, `lower_bound`, `forward_looking`, `conditional`, `alleged`, `proposed`, `retroactive`, `general_risk_context`. |
| `dates`, `times` | Normalized values, or an explicit abstention (`month_day_without_year`, `no_unique_full_date_in_sentence`, `tz_label_contradicts_calendar` with both candidate instants). |
| `amounts` | Dollar amounts and percentages as written. Table captions such as "(in thousands)" are flagged, never applied. |
| `entities` | Exact matches against `real_documents/entities.json`. A form shared by several entities is reported as `ambiguous` with all candidates. |
| `extractors` | `rules-v1` and/or `llm:<model>`. Agreement between the two is visible here. |
| `review_state` | Always `candidate`. |
| `source` | URL, filing date, acceptance time, retrieval time, both hashes, parser version and rights-review status. |

LLM-found claims also carry `quote_match` (`exact` or `whitespace_or_quote_mark_normalized`), `model_qualifiers` and `model_paraphrase`. The paraphrase helps search and review. It is never evidence.

## Claude-assisted extraction

```bash
python extract_evidence.py --dry-run-llm                      # windows and characters that would be sent
python extract_evidence.py --llm --allow-external-transmission --max-llm-chunks 5
python evaluate_evidence.py --claims outputs/evidence/claims.jsonl
```

Safeguards:

- **Explicit consent.** Nothing is sent without `--allow-external-transmission`. The catalogued documents still have `rights_review: pending`; the manifest records a warning for each document sent before approval.
- **Bounded spend.** Only windows that already contain rule candidates are sent, ranked by candidate density, capped per document by `--max-llm-chunks`. The manifest reports calls, characters, tokens and a list-price cost estimate.
- **The model selects; code extracts.** Claude returns quotes, categories and qualifiers through a JSON schema (structured outputs). Each quote must occur exactly once in the excerpt sent. Offsets, dates, times, amounts and entity identities are recomputed from the source characters. Rejected proposals are logged with a reason, so the rate of unsupported quotes can be measured.
- **Untrusted input.** Document text is wrapped as data, and the system prompt tells the model to treat embedded instructions as content.
- **Refusals and failures.** Requests use server-side fallbacks (`fallbacks: "default"`). Refusals, truncated output, malformed JSON and per-request API errors are recorded and skipped. Authentication and configuration errors stop the run.

Defaults are `claude-opus-5-5` at effort `medium`. Change them with `--model` and `--effort`, and compare results on the gold cases before changing a default.

## Libraries

| Need | Choice | Reason |
| --- | --- | --- |
| HTML (EDGAR, iXBRL) | standard library `html.parser` | No dependency; hidden iXBRL headers and `display:none` facts are skipped. |
| PDF text | `pypdf` | Pure Python, BSD licence, correct reading order on Federal Register three-column pages, keeps table rows aligned. |
| LLM | `anthropic` SDK | Structured outputs, refusal fallbacks, typed errors. Optional. |

Deliberately not used yet: PyMuPDF (AGPL licence, which needs review before commercial use), spaCy and transformer NER (no labelled set yet to show they beat rules), embeddings and vector search (retrieval is not the bottleneck at six documents), and OCR (only two image-only pages in the annual report so far).

Candidates once a labelled set exists: `pdfplumber` for table cell geometry, which is what the "(in thousands)" problem needs; `rapidfuzz` to *propose* alias candidates for human review, never to resolve them; `pydantic` for typed claim schemas when an API is added.

## Evaluation

`real_documents/gold_claims.json` holds hand-written expectations for the six catalogued documents. They include negative cases: notices printed next to the target notice must not be attributed to it, and an unrelated "$500 million" must not be linked to the outage parties. `evaluate_evidence.py` scores the rules directly, or any `claims.jsonl`, so the rules-only and rules-plus-LLM runs can be compared on the same cases. These are regression checks, not a benchmark. Precision and recall need an independently labelled sample.

`tests/test_evidence.py` covers the same behaviours with fictional text, runs without network access or optional dependencies, and uses a fake client for the LLM path.

## Known limitations

- Sentence segmentation is rule-based. Headings without terminal punctuation can be joined to the following sentence.
- Tables are flattened to text. Rows survive, but column alignment and units must be checked against the original.
- A wrapped line ending in a hyphen keeps the hyphen ("consump-tion"), which preserves the source characters but can defeat keyword rules.
- Section labels come from heading patterns, including tables of contents, so a label is a hint and not structure.
- There is no coreference: "we" and "the Company" are not resolved to the filer. Use `source.publisher`.
- Times without a year in the same sentence are kept but not normalized, even when the document makes the year obvious.
- Acceptance times are filing metadata, not verified first public availability.
