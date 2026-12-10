# Data Quality Rules: Duplicate Handling

**Status:** Written as a proposed policy before any processing. The policy below is unchanged; the status is updated.

**Current state (verified 2026-12-09 against the stored inputs and the 2026-12-02 rule-based run):** the raw files are unchanged and no
record was deleted. Records were **excluded from the classification input**, not removed from any file:
- **Date window** (2026-08-01 to 2026-11-28): 2,449 privacy-eligible records were published outside it.
- **Privacy and eligibility manifest:** 205 excluded (crawler pages that are not reviews, page extracts with no date or truncated or
  duplicated text, supplement records outside the window, privacy flags) and 66 held for manual privacy review.
- **Withheld by Evidence ID:** 33 golden-set records.
- **Duplicates:** 18 records extracted from the supplied complaint pages were flagged as duplicates (17 of them repeat a Claude-collected
  ConsumerComplaints.in complaint, 1 repeats another extract); none is in the classification input. Within the main review exports,
  records that share identical text (1,719 records, 6,961 distinct texts in the input) were **kept** as separate observations, as this
  policy requires; no text-based deduplication was applied to them.

Result: 11,247 prepared records, 8,494 in the classification input.

## Core Principle

Identical or similar wording is not sufficient evidence that two customer-feedback records are the same customer observation. Raw data is immutable, and independent customer feedback must remain available for review.

## A. Exact Duplicate Files

- Identify exact duplicate files using SHA-256 hashes.
- Record every duplicate file path and the matching hash group.
- Do not delete, overwrite, rename, or move any raw file.
- If one file is excluded from a future analytical dataset, record the excluded path, canonical retained path, hash, reason, and decision date.
- Original file counts must remain available for audit and reconciliation.

The current inventory found no exact duplicate file groups across the 12 raw files.

## B. Exact Duplicate Records

- Do not decide that records are duplicates using identical review text alone.
- Compare all available review IDs, source IDs, user identifiers, URLs, timestamps, ratings, and source metadata.
- If the same review record is confirmed to have been exported more than once, flag it for analytical deduplication.
- Preserve every original raw record even when an analytical copy is excluded.
- Record the canonical record ID, excluded record ID, evidence used, exclusion reason, and validation status.

An identical full row is a duplicate candidate, not an automatic deletion instruction, until source identifiers and timestamps support the conclusion.

## C. Same Review Text from Different Users

- Retain all records when the available identifiers indicate independent users or when identity cannot be established.
- Treat independently submitted identical feedback as separate customer observations.
- Never remove a record solely because its review text matches another record.
- Report repeated-text observations separately from confirmed duplicate records.

## D. Repeated Reviews from the Same User

- Flag repeated reviews using available user identifiers, review IDs, profile identifiers, and timestamps.
- Do not automatically remove repeated reviews from the same user.
- Retain the records unless a duplicate export or repeated copy of the same review is confirmed.
- A later review from the same user may represent a new service experience and must not be collapsed without evidence.

## E. Similar but Non-Identical Reviews

- Retain all similar but non-identical records.
- Do not merge or remove records based on semantic similarity, shared phrases, sentiment, rating, category, or model similarity.
- Similarity may be used later to flag records for human review, never as a standalone exclusion rule.

## Traceability Requirements for Future Analytical Data

- Keep raw files immutable.
- Preserve the original source path for every derived record.
- Preserve source identifiers, review IDs, user or profile identifiers where permitted for controlled audit use, and all available timestamps.
- Assign every derived record a stable evidence ID without replacing the source identifier.
- Record one of `retained`, `duplicate_candidate`, `excluded_confirmed_duplicate`, or `review_required` as the analytical duplicate status.
- Every excluded analytical record must have an exclusion reason.
- For a confirmed duplicate, record the canonical record reference and the evidence used to confirm duplication.
- Preserve independently submitted feedback even when wording is identical.
- Report original record counts, duplicate candidates, confirmed exclusions, and final analytical record counts separately.
- Do not inflate customer counts by treating repeated exports as separate customers.
- Do not use public review counts as the denominator for the actual 90-day repeat booking rate.

## Current Inventory Interpretation

The authoritative per-source repeated-text counts are maintained in
`docs/source_inventory.md`. They are text observations only, must not be
described as records to delete, and remain subject to identifier and timestamp
checks during a future approved analytical step.

## Required Reporting in Future Runs

Every future data-quality report must show:

- Original file count and exact duplicate-file groups.
- Original record count by source.
- Exact duplicate-record candidates by source.
- Confirmed analytical exclusions and exclusion reasons.
- Repeated-text observations that were retained.
- Same-user repeat-review flags that were retained.
- Final analytical record count by source.
- The difference between review records and unique customers, where customer identity is available.

No rule in this document authorizes modification of `data/raw/` or starts the cleaning milestone.
