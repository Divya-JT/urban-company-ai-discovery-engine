# Comparison of the rule-based classifier with existing labels (2026-12-07)

**Bottom line: classification accuracy has not been measured.** No independent, human-labelled test set exists in the project. The
comparisons below use only data that already existed. They give **agreement counts**, not accuracy, precision, recall or F1.

- Scope decision (2026-12-07): no new reviews collected, no new evaluation dataset; the single-reviewer evaluation
  ([evaluation_methodology_independent_v1.md](evaluation_methodology_independent_v1.md)) is not pursued.
- Classifier: local rules 1.2.0, fingerprint `6084a005432a3bec4f54f742361d8880880cbe0870ff2184bfa7d0b440b8227a`. No API calls; no rule,
  label or production file changed.
- Reproduce: `python -m pipeline.compare_existing_labels --check` (prints, writes nothing). Results:
  `data/evaluation/existing_label_comparison_20261207/` (`comparison_summary.json`, `golden_set_record_comparison.csv`,
  `claude_reviewed_record_comparison.csv`; IDs and labels only, no review text). Tests: `tests/test_compare_existing_labels.py`.

## 1. Files and which labels may serve as a reference

| File (SHA-256 prefix) | Labels by | Used as | Why |
|---|---|---|---|
| `data/evaluation/golden_set_human_labels.csv` (`3a0d490e…`) | a human | **Reference, development check only** (Part A) | Only human labels in the project. Field `repeat_barrier` maps approximately to six of the nine categories |
| `data/evaluation/golden_set_adjudicated.csv` (`1ba907e6…`) | adjudication | Confirms Part A's labels | Kept the human `repeat_barrier` value in all 33 records (0 changed) |
| `data/evaluation/rule_based/rule_golden_predictions.csv` (`57990522…`) | the rules | Prediction side of Part A | Re-classifying the golden texts reproduces it exactly |
| `classification_reviewed_assignments.csv` (`0eaa6257…`) | Claude | **Comparison only, not a reference** (Part B) | Not human-validated; written by the same assistant as the rules; exists only for reviews the rules left unresolved |
| `data/processed/classification_rule_based/full_corpus_classifications.jsonl` (`c9472139…`) | the rules | Prediction side of Part B | Production run of 2026-12-02, unchanged |
| `data/evaluation/ai_predictions_golden_set.csv` | retired LLM classifier | Not used | Machine output, not a reference |
| `data/evaluation/evaluation_sample.csv` (67 rows outside the golden set) | none | Not used | No labels filled in |
| Human review queue (79 records) | none | Not used | Unresolved; no label exists |
| `data/evaluation/rule_based/withdrawn_20261201/` | — | Not used | Withdrawn scores of rules 1.0.0 |
| Other golden-set fields (stage, sentiment, outcome…) | a human | Not used | No counterpart in the rules' output |

Mapping (`golden_labels` in `classification_rules.yaml`): support ← service_recovery; app ← discoverability; booking ←
availability_or_convenience; quality ← service_quality; pricing ← price_or_value; conduct ← professional_conduct, trust. Device, packages and
policy have no counterpart. `no_barrier_stated` and `unknown` mean no category.

## 2. Part A: human golden set (development check)

33 labelled reviews; review 8 excluded for privacy; **32 compared**; 15 carry a barrier, 17 do not.

| Measure | Calculation | Result |
|---|---|---|
| Exact category agreement | 24 / 32 | 75.0% |
| — reviews with a barrier | 8 / 15 | 53.3% |
| — reviews without a barrier | 16 / 17 | 94.1% |
| Any barrier vs any service category | (13 both yes + 17 both no) / 32 | 93.8% |
| Human labels also found by the rules (six mapped categories) | 16 / 23 | 69.6% |
| Rule labels also in the human label | 16 / 18 | 88.9% |

Any-barrier table: both yes 13; human yes, rules no 2 (reviews 22, 25); human no, rules yes 0; both no 17.

**The 24 matches:** 8 where both give the same categories (reviews 1, 2, 3, 5, 10, 28, 30, 32), and 16 where both give none (14
`no_barrier_stated`, 2 `unknown`: reviews 9, 13). Two-thirds of the matches are therefore "nothing found on both sides".

**The 8 mismatches:**

| Review | Human (mapped) | Rules | Type |
|---|---|---|---|
| 11 | app | support + app | rules add a category |
| 14 | booking | app | different category |
| 21 | unknown (none) | policy | rules find a category the label has not |
| 22 | quality | ambiguous, candidate quality | not decided by the rules |
| 24 | includes quality | missed quality | rules find part |
| 29 | includes pricing, conduct | missed both | rules find part |
| 100 | includes support | missed support | rules find part |
| 25 | support | unmatched | rules find nothing |

**Why 24/32 is not accuracy:** (1) the rules were written with these reviews in view, so this is development data; (2) the label records
barriers to rebooking, a related but different task, and the mapping is approximate; (3) 32 reviews, 15 with a barrier: one review moves a
rate by about 3–7 points. For the same reasons precision, recall and F1 are not reported (per category there are 2–5 human positives).

## 3. Part B: Claude-reviewed assignments (not human, not ground truth)

807 records: 728 with a Claude assignment, 79 human-review-queue entries without a label. Rule status of all 807: 179 ambiguous, 628 unmatched,
**0 classified**. None of the 3,031 reviews the rules classified has a Claude label, so these labels **cannot check any category the rules
assigned**.

| Comparison | Calculation | Result |
|---|---|---|
| Ambiguous: rule candidates = Claude's categories | 41 / 177 | 23.2% |
| — partial overlap / different / Claude gave none | 24 / 84 / 28 of 177 | — |
| Unmatched: Claude found a service pain point the rules did not | 309 / 551 | 56.1% |

Claude dispositions for the 551 unmatched: pain point 309, positive 144, feature request 34, general dissatisfaction 30, company policy 15,
off-topic 10, neutral 9. Company policy is reported apart from service pain points.

**Interpretation:** at most, indicative of gaps: of unmatched reviews that Claude read, about half described a service problem the rules did
not catch. It is not a recall figure: the labels are not human, not independent of the rules, and the 551 are not a random sample of
unmatched reviews (5,133 in total).

## 4. Most defensible statement

> Classification accuracy has not been measured: no independent, human-labelled test set exists. In a development check on 32
> human-labelled reviews (labelled for repeat-booking barriers, a related but different task, and seen while the rules were written), the
> rules' categories matched the human-derived categories exactly for 24 of 32 reviews (75%), and for 8 of the 15 reviews that describe a
> barrier (53%). This is an agreement count, not an accuracy rate.

Must not be said: "75% accurate", any precision/recall/F1, or that agreement with Claude's labels validates the classifier.
