# Classification approaches (status 2026-12-02)

The project has two classification approaches. They are stored in different folders and never mixed.

| | Local rule-based | API-based (LLM) |
|---|---|---|
| Status | **Run over the agreed scope.** 8,494 of 8,494 eligible reviews processed (rules 1.2.0); 0 failed; 0 external API calls. Every review has one disposition: 7,687 from the rules, 728 Claude-reviewed assignments (not human-validated), 79 in the human review queue | **Not run over the agreed scope**; retired. Code locked (`classification.allow_legacy_llm_runs: false`) |
| Code | `pipeline/rule_classifier.py`, `pipeline/run_rule_classification.py`, `pipeline/audit_rule_outputs.py`, `classification_rules.yaml` | Provider clients, runners and safeguards, kept locally only (not in the public repository) |
| Outputs | `data/processed/classification_rule_based/` (results, checkpoint, rules snapshot, provenance); `data/evaluation/rule_based/` (golden-set development check) | History only: `data/processed/full_corpus_classification/` (19 of 10,965 records, interrupted 2026-11-27), `data/processed/full_corpus_classification_inwindow_20261128/` (10 of 25, pilot), `data/evaluation/ai_*` and `validation_runs/` (golden set 32 of 32, run `live_8fcf987ef80d9f07`) |
| Used by the dashboard | Every count, chart, score and example | Only as history: the record counts above, on Quality & Evaluation → Approaches and history |

No folder was moved: the API-based modules and their tests read the historical paths, so moving them would break them.
Each output folder holds a `README.md` saying which approach it belongs to.

## Terms used on the dashboard
- **Disposition**: exactly one per processed review (see docs/rule_based_classification.md, Changes in 1.2.0).
- **Claude-reviewed assignment**: a disposition and labels recorded by Claude from reading a review the rules left unresolved, with exact excerpts; not human-validated.
- **Human review queue**: unclear or sensitive reviews; counted, not classified.
- **Eligible**: passed the privacy check, published 2026-08-01 to 2026-11-28, and not one of the 33 withheld golden-set records.
- **Processed**: the rule engine evaluated the review and stored one result. It does not mean a pain point was found.
- **Classified**: at least one of the nine rule categories assigned (eight service pain points, plus Company Policy & Worker
  Treatment, which is not a service pain point), with the exact matched wording as evidence. Rules before 1.2.0 had six categories;
  comparisons with older material (the golden set, the historical keyword export) still cover those six only.
- **Ambiguous**: contradictory, conditional or generic evidence; no pain point assigned.
- **No matching rule** (`unmatched` in the files): no usable rule evidence; not placed in any pain point.
- **Failed**: could not be evaluated; no result.

## Opportunity areas: hypotheses with an evidence indicator
Each pain point has one opportunity hypothesis. None is scored or ranked: no validated evidence exists. The dashboard shows an
unvalidated evidence indicator, `100 × (0.5 × reach + 0.5 × low-rating share)`, computed by `dashboard.data.opportunity_scores`:
- reach = reviews classified in the pain point ÷ reviews classified in the largest pain point;
- low-rating share = of those reviews with a star rating, the share rated 1 or 2.

The areas are listed in the fixed order of the rules file. The indicator is not a priority or impact estimate; its inputs are rule-based
predictions with unknown accuracy. Evidence still needed for validated scoring: the accuracy of the rule labels on a fresh, independently
labelled sample; booking data linking each problem to repeat booking; and a severity, feasibility and effort assessment.

## Data in the classification input (verified from the stored results)
| How it was obtained | Source | Raw file | Processed |
|---|---|---|---:|
| Supplied platform export (22 Nov 2026) | Google Play | `data/raw/customer_feedback/google_play/dataset_google-play-reviews-scraper_2026-11-22_17-42-57-565.csv` | 7,492 |
| Supplied platform export (22 Nov 2026) | Apple App Store | `.../apple_store/dataset_app-store-reviews-scraper_2026-11-22_17-54-49-703.csv` | 985 |
| Supplied platform export (22 Nov 2026) | Trustpilot | `.../trustpilot/dataset_trustpilot-reviews-scraper_2026-11-22_18-06-42-414.csv` | 4 |
| Supplied page crawl (collector not recorded) | MouthShut (extracted) | `.../complaints/dataset_website-content-crawler_2026-11-22_18-35-23-112.csv` | 7 |
| Claude-collected recent feedback (28 Nov 2026) | ConsumerComplaints.in | `.../complaints_consumercomplaints_in/consumercomplaints_urban_company_20261128.csv` | 6 (5 classified, 1 no matching rule) |

Claude's 8 App Store product-page reviews (`apple_store_web/`) were all published before the window. Of its 18 ConsumerComplaints.in
complaints, 9 are outside the window and 3 are held for privacy review. The dashboard recomputes this table on every load
(Key Findings → Data included), and `tests/test_real_data_coverage.py` checks it.
