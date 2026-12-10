# Single-reviewer reference evaluation v1 of the rule-based classifier: methodology

## Status (2026-12-07)

> **Not pursued (decision of 2026-12-07).** The project owner decided not to collect new reviews or create a new evaluation dataset. This
> method is kept for the record only; nothing below was carried out. The comparison with existing labels is in
> [evaluation_existing_labels_2026-12-07.md](evaluation_existing_labels_2026-12-07.md).

| Part | Status |
|---|---|
| Method, labelling guide, sampling design | **Done** (this document; [labelling_guide_independent_v1.md](labelling_guide_independent_v1.md)) |
| Evaluation code `pipeline/evaluate_independent.py` and tests `tests/test_evaluate_independent.py` | **Done**; 22 tests pass on synthetic data |
| Collection of reviews published 2026-12-03 to the cutoff | **Not done**: needs the project owner's approval |
| Labelling workbook | **Not created**: it is generated only from collected, privacy-checked data |
| Labelling, second look, repeat check | **Not done**: the project owner's work |
| Metrics | **None exist.** No accuracy, precision, recall or F1 for the rule-based classifier may be reported until the steps above are complete |

**What this evaluation is:** a comparison of the frozen rules with labels from **one human reviewer** who does not see the rules' output,
on reviews published after the rules were last changed. It is a **single-reviewer reference evaluation**. It is **not** independent human
validation, it measures **no** agreement between reviewers, and its labels are **not** ground truth.

## 1. What is evaluated

The **frozen local rule-based classifier**, rules version 1.2.0, and only its category output (`categories`, plus `candidate_categories`
for ambiguous results) over the nine categories of `classification_rules.yaml`.

| Frozen identity | Value |
|---|---|
| Run fingerprint (rules file + engine), `rules_sha256` | `6084a005432a3bec4f54f742361d8880880cbe0870ff2184bfa7d0b440b8227a` |
| `classification_rules.yaml` file SHA-256 | `96e4b2d1a51be79748f041c5ef3f12bb1a8dd648f67fd311ae5762c058761d72` (last modified 2026-12-02 18:16 IST) |
| `pipeline/rule_classifier.py` file SHA-256 | `38f2df5b172324bd09622dd203747fa4c50c282dbd06aee01a4ef64d2695602c` |

`check_frozen_rules()` refuses to classify or score unless the loaded rules have exactly this fingerprint and version. At scoring time every
sampled review is classified again and must reproduce its sealed prediction. Production outputs (`data/processed/classification_rule_based/`),
the production corpus and its Claude-collected records are never read for writing.

**Not evaluated here:** dispositions, the 728 Claude-reviewed assignments, the retired LLM classifier, and the discovery-question answers.

## 2. How this differs from the golden-set development check

| | Golden-set development check (exists) | This evaluation (implemented, no data yet) |
|---|---|---|
| Records | 32 eligible of 33 (`golden_set_human_labels.csv`) | About 300 reviews published after the last rule change |
| Labels | `repeat_barrier` (barriers to rebooking), mapped approximately to categories | The nine categories, labelled directly |
| Seen during rule writing | Yes | No |
| Output | Agreement counts only (24 same / 8 different) | Per-category precision, recall, F1 with intervals, where support allows |
| May be called accuracy | **No** | Only as "single-reviewer reference evaluation", with its limits |

The golden set and its approved labels are unchanged and keep their role as a development reference.

## 3. Dates and the evaluation window

| Date | Fact | Source |
|---|---|---|
| 2026-11-21 | Latest publication date of any review prepared in the project | all prepared files |
| **2026-12-02** | **Rules 1.2.0 last changed** (and the production run finished) | file modification time; checkpoint `updated_at_utc` |
| **2026-12-03** | **Window start**: first full day after the last rule change | `WINDOW_START` in the code |
| 2026-12-24 | Proposed cutoff (last publication date included); fixed with `prepare --cutoff` | `DEFAULT_CUTOFF` |

Reviews published from 2026-11-22 to 2026-12-02 were never in the project, but appeared before the rules were final, so they are not
strictly post-freeze and are excluded. With the 2026-12-03 start, every review is "published after the rules were frozen".
Dates are the publication dates as stored by preparation (UTC for the app stores), compared as calendar dates.

## 4. Is it realistic?

Volumes below are **estimates** from Oct–Nov 2026 in-window data (Google Play about 63 reviews/day, App Store about 12/day). They are not
collection counts; `prepare` and `sample` record the actual numbers in `collection_record.json` and `frame_summary.json`.

| Window (from 2026-12-03) | Expected reviews | Ambiguous | Unmatched, 1–3 stars | Device / packages / policy predicted |
|---|---|---|---|---|
| to 2026-12-17 (15 days) | about 1,125 | about 42 | about 71 | about 8 / 7 / 2 |
| **to 2026-12-24 (22 days, recommended)** | **about 1,650** | **about 61** | **about 104** | **about 12 / 11 / 4** |

**Workload for one reviewer** (estimated at 40–60 seconds per review): main sample about 300 reviews, 3.5–5 hours; pilot 20, 20–30 minutes;
second look, 20–30 minutes; repeat check 40 reviews, 30–40 minutes. **About 5–7 hours over 4–5 sessions** of at most about 90 minutes.

## 5. Collection (not done; needs approval)

**Tool: not verified.** The tool that produced the 2026-11-22 exports is not recorded in the project; the file names
(`dataset_google-play-reviews-scraper_…`, `dataset_app-store-reviews-scraper_…`) suggest a scraper service's dataset export. Check the tool's
current terms before running it.
This project makes no collection or network call.

**What to export.** Urban Company reviews in India, newest first, reaching back to at least 2026-12-03, collected on or after
2026-12-26 for a 2026-12-24 cutoff. Expected volume (estimate): Google Play about 1,400, App Store about 260; set any result limit above
these (for example 2,500 and 600) so the export reaches back to 2026-12-03. `prepare` warns if the earliest review in an export is later
than 2026-12-03.

**Accepted formats** (the production preparation code; extra columns are ignored):

| Folder under `data/raw/evaluation_independent_v1/` | Required columns |
|---|---|
| `google_play/` | `text`, `reviewId`, `date`, `rating` (also read: `scrapedAt`, `userName`, which is never stored) |
| `apple_store/` | `text`, `title`, `review_id`, `updated`, `rating` (also read: `scraped_at`, `author`, never stored) |
| `trustpilot/` | the 2026-11-22 Trustpilot export format (`text`, `title`, `id`, `publishedDate`, `rating`, …) |
| `consumercomplaints_in/`, `apple_store_web/` | the Claude-collected CSV formats of 2026-11-28 (see `pipeline/prepare_supplement.py`) |

Smaller sources are optional (expected 0–5 reviews in the window); collecting them from web pages would be a network action that needs
separate approval. MouthShut crawler pages are not supported in v1.

**Kept out of production.** Raw files go to `data/raw/evaluation_independent_v1/<source>/`, **never** under `data/raw/customer_feedback/`
(production preparation scans that folder recursively). All outputs go to `data/evaluation/independent_v1/`. `config.yaml` is not changed.
Tests check that the evaluation folder lies outside every production input folder.

## 6. Preparation and eligibility (`prepare`)

Each export is parsed, its text composed (title + body where present) and masked with the **production functions** (`ingest._prepare_csv_file`
or `prepare_supplement.build_supplement_records`, which call `privacy.mask_pii` and `ingest.generate_evidence_id`). Reviewer names are never
stored. Each record then gets exactly one status, checked in this order:

1. `excluded`: not a customer review (production privacy decision);
2. `excluded: seen_in_production_corpus`: the same source and review ID is already in the production corpus (for example an edited old review);
3. `excluded: duplicate_source_record`: the same review in two exports (the first is kept);
4. `excluded`: no or invalid publication date, published before 2026-12-03, or after the cutoff;
5. `excluded: empty_text`;
6. `held_for_privacy_review`: the production privacy decision (`_full_corpus_record_decision`) or gate (`privacy_problem`) flags it, or the
   text shown to the reviewer still contains detectable personal data. Held records are never classified, sampled or shown;
7. otherwise `eligible`.

Outputs: `prepared_evidence.jsonl` (masked records), `privacy_manifest.json` (status and reasons per Evidence ID, no text),
`collection_record.json` (file hashes, actual counts by source, status and reason, date ranges, warnings).

## 7. Sampling design (`sample`)

**Frame:** all eligible reviews. The frozen rules classify each once; predictions go to `sealed/rule_predictions.jsonl`.

**Mutually exclusive strata.** Each review is assigned by this priority order, so it falls in exactly one cell:

1. **Rule status**: classified, ambiguous or unmatched.
2. **Classified:** the **rarest** predicted category, in the fixed order policy, packages, device, app, quality, conduct, pricing, booking,
   support (a review predicted booking and quality is in `classified:quality`). **Unmatched:** rated 1–3 stars (`unmatched:low_rating`) or
   rated 4–5 or unrated (`unmatched:high_or_no_rating`).
3. **Source sub-stratum** inside the stratum: `google_play`, `apple_store`, or `other_sources` (every other source).

This replaces the earlier separate "other sources" stratum, which overlapped with the rule-status strata.

**Targets and allocation per stratum:**

| Stratum | Target |
|---|---|
| `classified:policy`, `classified:packages`, `classified:device`, `classified:app`, `classified:quality`, `classified:conduct`, `classified:pricing`, `classified:booking`, `classified:support` | 20 each |
| `ambiguous` | 60 |
| `unmatched:low_rating` | 80 |
| `unmatched:high_or_no_rating` | 40 |

- `other_sources` cells: census (all), on top of the target.
- Google Play and App Store cells: census if together they hold no more than the target; otherwise the target is split in proportion to
  their sizes (largest remainder), and each non-empty cell gets at least one review, so no eligible review has a zero selection probability.
- Rare strata (policy, packages, device) are expected to be smaller than 20 and will therefore be a census.

**Identical texts.** Reviews with exactly the same masked text **in the same cell** form one group (identical text gives identical rule output;
the reviewer labels it once). A seeded random member represents the group, and the group is sampled as one unit.

**Draw.** Within each cell, groups are ranked by SHA-256(`seed|draw|cell|representative`) and the first `n` taken.
**Seed: `uc-single-reviewer-v1-2026-12-07`**, fixed in the code before any data exist.

**Selection probability and weight.** In a cell with `N` groups of which `n` are sampled, every review in the cell has selection
probability `π = n/N` (the chance that its group is sampled). A sampled group of size `g` has weight `w = g × N/n` and stands for its `g`
reviews. Each eligible review therefore has exactly one probability, oversampled cells get small weights, and identical texts are counted
once per review in the estimates. A review counts towards **every** category it has (reference or rule) with the same weight.

`validate_sample()` checks: every eligible review in exactly one cell and one group; `1 ≤ n ≤ N`; `π = n/N` in (0, 1]; weights `g × N/n`;
the manifest lists exactly the sampled groups. Outputs: `sealed/frame.jsonl`, `sealed/sample_manifest.csv`, `frame_summary.json` (actual
counts per stratum and cell, aggregate rule coverage, seeds and file hashes) and the blind workbook.

## 8. Blind labelling (`for_reviewer/`)

`for_reviewer/labelling_sheet.xlsx` has two sheets: *Instructions* (the rules of the guide and the nine category definitions) and *Labels*.
*Labels* shows **only** row number, Evidence ID and the review text, in a seeded random order, plus the label columns:
`is_customer_review`, `service_complaint`, the nine categories (`Y` / blank / `?`), `no_category_reason`, `language_issue`, `note`,
`labelled_on`, with drop-down lists. It never shows source, date, rating, stratum, weight, rule status, predicted or candidate categories,
rule IDs or matched wording. The ID and text columns are protected against accidental edits (no password). The text is the masked text
with likely names hidden as on the dashboard (`dashboard.redact.mask_names`); it is checked for detectable personal data before the sheet is written.

The reviewer opens only `for_reviewer/`. `sealed/`, `frame_summary.json` and every other file stay closed until labelling and the repeat
check are finished.

**Import (`import-labels`).** Refused, with row numbers and no text, if any row is incomplete or invalid, if a row number, Evidence ID or
text was changed, or if rows were reordered. A valid first pass is saved as `labels_first_pass.csv`.

**Second look (`import-second-look`).** If any category is `?`, `second_look_sheet.xlsx` lists only those rows, showing the reviewer's own
first-pass answers (never the rules'). Each `?` becomes `Y`, blank or `U` (unresolved); no other category may change. The result is
`reference_labels.csv`. With no `?`, the first pass is the reference directly. The first-pass file is never changed.

**Repeat check (`repeat-sheet`, `import-repeat`).** 40 sampled reviews (seeded), in a new order, without the first labels, on or after the
date 7 days after the last first-pass label (refused otherwise). `intra_reviewer_consistency.json` gives raw agreement and Cohen's kappa per
category and for the two yes/no fields. The first pass (after the second look) remains the reference. **It measures the reviewer's
consistency, not correctness**: a consistent misreading repeats; memory may raise agreement; 40 reviews give unstable kappa for rare categories;
it is not inter-reviewer agreement.

## 9. Metrics (`score`, run once)

**Refusals.** Scoring stops, writing nothing, if: the rules fingerprint changed or the sample was drawn with other rules; any prepared,
privacy, prediction, frame or manifest file differs from the hash recorded at sampling; the sampling or weights fail `validate_sample()`;
reference labels are missing, invalid or still contain `?`; labels, sample and predictions do not match by Evidence ID and text hash; the frozen
rules no longer reproduce a sealed prediction; a sampled record has a privacy issue; or the repeat check is missing (unless
`--without-repeat-check` is given, which is recorded).

**Rule statuses** (none is automatically right or wrong):
- *Classified:* the predicted set is `categories`.
- *Ambiguous:* predicts no category. A reference category it misses is a false negative; it causes no false positive. Separately,
  `candidate_categories` are scored as "if ambiguous candidates were accepted".
- *Unmatched:* predicts no category; reference complaints here are **missed complaints**.

**Reference labels:** `Y` positive, blank negative; `U` cells are left out of that category only (counted). Reviews marked
`is_customer_review = no` or `insufficient_evidence` are left out of category scoring (counted).

**Per category `c`** (each category is its own yes/no decision, so multi-label reviews are handled directly):
- `TP_c = Σ w` where reference and rules both have `c`; `FP_c = Σ w` where only the rules have `c` (**false positives**);
  `FN_c = Σ w` where only the reference has `c`, including ambiguous and unmatched reviews (**false negatives**);
- precision `TP/(TP+FP)`, recall `TP/(TP+FN)`, F1 `2TP/(2TP+FP+FN)`; undefined values stay undefined, never zero;
- **support** = unweighted number of reference positives, plus the weighted estimate;
- reported weighted (estimates for all eligible reviews) and unweighted (what happened in the sample).

**Reporting threshold:** a category with **fewer than 30 reference positives** gets counts and examples only, **no rates, and is left out
of every average**. Device, packages and policy are expected to fall here.

**Averages** over the **service** categories that meet the threshold: micro (from summed counts) and macro (unweighted mean of per-category
values). **Company Policy & Worker Treatment is always reported separately** and never enters a service average.

**Secondary:** exact-set match and Hamming loss over the nine categories (never a headline). **Any service problem:** 2×2 table of
reference complaint (`service_complaint = yes` or any service category) vs. any rule service category, with the weighted share of complaints
the rules miss and the split by rule status. **Unmatched reviews:** the weighted share with a reference complaint and its categories.

**Coverage**, separate from accuracy: the rules' classified, ambiguous and unmatched rates over the whole eligible frame (exact counts).
Coverage says how often the rules give an answer; the metrics say how often that answer matches the reference.

**Uncertainty:** 95% percentile intervals from a stratified bootstrap (reviews resampled with replacement within each cell, 2,000
replicates, seeded). Census cells are resampled too, which slightly overstates uncertainty.

**No single headline accuracy** (`"headline": null`).

**Outputs:** `evaluation_summary.json`, `confusion_by_category.csv` (per-category 2×2 counts, weighted and unweighted),
`error_analysis.csv` (every false positive and false negative with the rules that fired; a masked excerpt of at most 200 characters for up to
5 per category and error type, checked for personal data), `evaluation_metadata.json` (rules, seeds, allocation, input hashes,
limitations). Every output is written once; rerunning with the same inputs gives identical files.

## 10. Commands

```
python -m pipeline.evaluate_independent status
python -m pipeline.evaluate_independent prepare --cutoff 2026-12-24
python -m pipeline.evaluate_independent sample
python -m pipeline.evaluate_independent import-labels
python -m pipeline.evaluate_independent import-second-look      (only if any ? was used)
python -m pipeline.evaluate_independent repeat-sheet
python -m pipeline.evaluate_independent import-repeat
python -m pipeline.evaluate_independent score
```

## 11. If collection falls short; after the baseline

If the collection yields well under about 1,000 eligible reviews: extend the window (a new cutoff before `prepare` is run), or fall back to
the existing corpus, reported as a "disclosed, non-independent, single-reviewer evaluation on the development corpus" (not implemented).

The baseline is published with the frozen version. Any rule change gets a new version, a reason per change, a regression run, and is scored on
a **new** sample published after that change; this sample then becomes development data.

## 12. Limitations to state with any result

- **One reviewer.** Labels reflect one person's reading: no inter-reviewer agreement, no adjudication. Not ground truth, not independent validation.
- The reviewer knows the project and the category scheme well, which may shape labels (the rules' answers are hidden).
- The repeat check measures consistency, not correctness.
- About three weeks of public app-store reviews, mostly Google Play; results describe these reviews, not all customers or other periods.
- Device, packages and policy are expected to be too rare for rates.
- The reviewer sees names masked as on the dashboard; the rules classified the same text before name masking (names carry no category).
- Nothing here measures repeat-booking behaviour.
