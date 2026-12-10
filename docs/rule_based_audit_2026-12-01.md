# Audit of the rule-based classification (2026-12-01)

Scope: rules 1.0.0, the stored rows in `data/processed/classification_rule_based/` and the dashboard. The rules and the engine were
not changed. Integrity can be re-checked at any time with `python -m pipeline.audit_rule_outputs`.

## Verdict
- **Traceable and complete:** every eligible record has exactly one row; every label traces to a rule and to exact wording.
- **Accuracy unknown:** no independent evaluation exists. Nothing here is validated.
- **Known classification defects:** see below. They are recorded, not fixed, so that a fair evaluation can be planned first.

## Count reconciliation

| Input | Prepared | Eligible | Held for privacy review | Excluded |
|---|---|---|---|---|
| Canonical corpus | 11,021 | 10,965 | 44 | 12 |
| Supplement 20261128 | 26 | 6 | 3 | 17 |
| **Total** | **11,047** | **10,971** | **47** | **29** |

Canonical exclusions: 11 crawler web pages and Review 8. Supplement exclusions: 17 reviews outside the date window.
10,971 = 3,468 classified + 505 ambiguous + 6,998 unmatched + 0 failed.

**10,965 versus 10,971:** the difference is exactly the 6 eligible supplement reviews, all from consumercomplaints.in and dated inside the
window. They are new Evidence IDs and share no text with the canonical corpus. 10,965 was never wrong; it counts the canonical corpus only.

**Scope caveat:** the canonical corpus is not limited to the 90-day window, while the supplement is. The agreed 90-day scope is 8,516
processed reviews, of which 2,758 are classified.

## Record-level integrity (10,971 rows, recomputed independently)
No duplicate, missing or ineligible records. No invalid, repeated or unsupported labels. All evidence wording appears in the source text,
all rule IDs exist with the right category and strength, all text hashes and metadata match, and every ambiguous or unmatched row has a
reason. 1,334 rows have more than one category, which the schema allows. 2,420 rows share their text with another row (one short text
occurs 482 times); they are separate reviews and always get the same labels.

Gaps found and fixed: the dashboard trusted totals without checking rows against source records; a rule ID had no stored definition
after a rule change; rule meanings weren't shown next to the evidence.

## Classification quality: what reading found
The assistant that wrote the rules read these samples. They are not human validation and give no reliable rate.

- **Matches (90, 15 per category, new random draw):** about 10 look wrong and 8 doubtful.
  - Booking `ev_933f7d…`: the no-show wording refers to an entry in the app's booking list, not a missed visit.
  - Quality `ev_a27aad…` (5 stars): a double negative about the cleaning is praise. `ev_bc1b7f…`: the "tool" match is about the app's AI
    assistant, not work tools.
  - Pricing `ev_d67e3a…`: the price word describes the professional's behaviour, not a charge. App `ev_29c3e8…`: the complaint about
    advertisements is not about ads in the app.
- **Misses (50 unmatched reviews of 1-3 stars):** about 20 clearly state one of the six pain points, such as `ev_c0a8bc…` (professionals
  no longer turning up) and `ev_d63ce2…` (a cancellation without notice). With 994 such unmatched reviews, misses are likely common.
- **Negation is often misread.** Defects in the engine, not single rules:
  1. "zero" is both a complaint word and a negation cue, so a complaint such as "zero help from the support desk" (synthetic) cancels itself (e.g. `ev_d8a01d…`).
  2. "without", "no" and "nor" negate an unrelated later phrase: "without" before a cancellation complaint (`ev_f5c5f8…`), and "no" used in "no. 1" before an
     accusation (`ev_80f9b7…`).
  3. Gaps carry negation across phrases with no punctuation between them.
  4. "free" and "had I known" style wording count as negation.

  In 79 review-category pairs of 1-2 star reviews, a strong match was negated and the category wasn't assigned. About 50 look wrong, roughly 1% of all labels.
- **One negated mention makes a whole rule contradictory:** 15 rows are affected, e.g. `ev_69297e…`, cancelled twice but ambiguous.
- **Overlap is broad:** Support with Booking 408, Booking with Conduct 277, Support with Conduct 277. "Fraud", "scam" and "unprofessional"
  often describe a refund, price or cancellation problem, so Conduct & Trust is inflated as a topic.
- **Not all reviewers are customers:** some are employees or write about politics. The rules don't separate them.
- **Rule hygiene:** 11 of 260 patterns match no eligible review. `priority` doesn't change any result, although the rules file says it
  orders the evidence.

## Why the golden set supports no performance claim
1. **Contaminated.** It was read while the rules were written. Nine patterns match a golden review and at most three other reviews
   (four match no other review), for example a pattern about chat options. Removing them drops agreement from 16 to 13 categories. Earlier wording that later
   changes "came from other corpus reviews" understated this.
2. **Another task.** `repeat_barrier` records barriers to rebooking. Example: a complaint that the service is not offered in the reviewer's area is Booking by label, App by project definition.
3. **Too small.** 32 eligible records, 15 with any barrier, 2 to 5 per category.

The earlier precision, recall and F1 figures are **withdrawn**. The old files are kept unchanged in
`data/evaluation/rule_based/withdrawn_20261201/`. `pipeline.evaluate_rules` now writes agreement counts only, as a reading aid.

## Privacy
No phone number, e-mail or similar was found in the browsable text or the stored evidence. But **names of service professionals remain in
the prepared "safe" text**: at least 84 of 10,965 reviews by a simple pattern search, and more in lower case or other forms. The earlier
name detector flags only forms like "my name is". The dashboard now hides common name forms on screen. This is a heuristic, names can
still appear, and stored files are unchanged. The evidence wording of 2 rows may hold a name. Don't publish the files or
screenshots without a manual check.

## Plan for an independent evaluation (about 300 reviews)
1. **Freeze.** Record the rules version and fingerprint. If the negation defects are to be fixed, do it before drawing the sample, as a
   new version justified only by this audit. Change nothing after the draw.
2. **Frame.** Eligible reviews, minus the golden set, minus every review read in development or in this audit, minus repeats of the same
   text (keep one at random). Fix the scope first; the 90-day window is the agreed one.
3. **Draw** with a recorded random seed, before anyone sees results:
   - 120 from reviews the rules classified, at least 20 containing each category where possible;
   - 60 from ambiguous; 120 from unmatched, split 80 for 1-3 stars and 40 for 4-5 stars.
   - Record each review's selection probability, so that weighted estimates for the whole frame can be computed.
4. **Label.** A short guide defines each category, with "none", "can't tell" and "not a customer" options; several categories allowed.
   Two people label all reviews independently, in random order, without seeing the rules' answers, the stratum or the rating. Pilot the guide on 20
   other reviews first.
5. **Disagreements.** Report agreement per category before discussion (Cohen's kappa or Krippendorff's alpha, with raw agreement). A third
   person decides the rest. Keep all original labels. If kappa is below about 0.6 for a category, fix its definition before scoring it.
6. **Score once.** Weighted precision, recall and F1 per category and overall with bootstrap confidence intervals, plus the share of complaints left unmatched. Don't
   report a category with fewer than about 30 human positives. `multilabel_metrics` gives the unweighted counts.
7. **Afterwards** the sample becomes development data. A later version needs a new sample.

Expect wide intervals: with about 40 positives in a category, a recall of 0.7 has a 95% interval of roughly ±0.14.
