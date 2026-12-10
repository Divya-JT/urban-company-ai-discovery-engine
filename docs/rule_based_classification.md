# Rule-based classification: rules and status

Rules 1.2.0. **Accuracy unknown:** there is no independent evaluation. Earlier precision, recall and F1 figures were withdrawn on
2026-12-01, because the golden set was used to write the rules and labels another task. The audit, the known defects and the plan for
a fair evaluation are in [rule_based_audit_2026-12-01.md](rule_based_audit_2026-12-01.md).

## Changes in 1.2.0 and final dispositions (2026-12-02, approved)

**Categories.** Two new service pain points: *Own-brand Device Reliability* (DEV-01, DEV-02: Native purifiers, smart locks, boosters) and
*Packages, Memberships & Minimum Orders* (PKG-01, PKG-02). One separate category, *Company Policy & Worker Treatment* (POL-01 objections to
alleged discrimination, POL-02 worker mistreatment), marked `service_pain_point: false` and never counted as a service pain point.
APP-07 (payment options, saved cards, account deletion) is a new App rule. Existing rules gained patterns for pricing, cancellations,
availability, damage, support and app wording; new patterns are appended after the existing ones, so existing matches keep priority.

**Dispositions** (`pipeline/dispositions.py`, version 1.0.0). Every processed review gets exactly one: pain_point, company_policy_concern,
general_dissatisfaction, feature_request, positive_feedback, neutral_feedback, off_topic, no_text or review_needed. The star rating is used
only to send a contradiction to review, never to assign a disposition.

**Claude-reviewed assignments** (`classification_reviewed_assignments.csv`). Claude read each of the 807 reviews the rules left in review:
728 received a non-queue disposition and 79 remain in the human review queue. The file has 810 excerpt rows (555 label rows: 534 service
and 21 policy; 255 rows for non-pain dispositions, one each) and 79 queue rows with a reason and no label. Every row is marked
`reviewed_assignment` and "Claude-reviewed, not human-validated". The runner applies an assignment only while the rules still leave the
review unresolved, and stops before writing anything if an excerpt is not found verbatim in the masked text.

**Held-out half: disclosure.** Rules and word lists were written from the development half (Evidence IDs ending 0-7). Some corrections
were prompted by held-out reviews (narrowing false matches; the cash-payment pattern), and two held-out-only patterns were removed. Against
the stage-41 proposal, 144 held-out records changed: 78 label changes (20 of them only the ethics -> policy rename) and 66 disposition-only
changes. The held-out half is therefore **not independent validation**, and no accuracy figure is reported.

**Golden set.** Unchanged and withheld from the corpus run. The development check moved from 25 same / 7 different to 24 / 8 because golden
review 21 now matches POL-01 (company policy), which the `repeat_barrier` mapping cannot express.

**Not classified.** The 79 queued reviews, all privacy-held records (including the in-window Claude-collected ConsumerComplaints.in
complaints ev_59617185 and ev_c1512c1e) and the 33 golden-set records.

## Changes in 1.1.0 (2026-12-02)

Made from the reviews that 1.0.0 left unmatched. Method: the unmatched reviews were split by Evidence ID; patterns were written from the
development half (last hex digit 0-7) and their matches in the held-out half (8-f) were then read. That reading was done by the person
who wrote the rules (Claude), on a small number of matches, so it is a plausibility check, not an independent accuracy measure. No golden-set
record was read or used; the golden-set development check is unchanged (25 same, 7 different).

No rule was added or removed; existing rules gained patterns. Effect on the stored scope: 38 reviews changed, 26 became classified
(25 unmatched, 1 ambiguous), 12 classified reviews gained a further pain point, and none lost one.

| Change | Rule | Pain point | Example wording (synthetic, written for this table; checked not to occur in any review) | Reviews changed (development / held-out) |
|---|---|---|---|---|
| Cancelled at the "end moment" or after confirmation; plural "slots/orders/appointments got cancelled" | BKG-04 | Booking | "both my morning slots got cancelled" | 6 / 1 before the exclude below; 6 / 0 after |
| "Requested cancellation" stays out (who asked is unclear) | BKG-04 exclude | - | "marked as requested cancellation at the end moment" | removes 1 |
| Surge pricing, "too much charge", "charge/quote high", prices "too high" or that "hit the roof" | PRC-03 | Pricing | "they quote high for every small job" | 11 / 4 |
| Prices that go "up and down" or vary | PRC-05 | Pricing | "the price variation is huge every week" | 2 / 0 |
| The chatbot is called Ria; "AI help" | term BOT (SUP-02) | Support | "help through Ria is useless every time" | 1 / 1 |
| "Doesn't/don't provide service in our area"; no service in a six-digit pin code | APP-04 | App | "no service in my pin 600001" | 3 / 1 |
| "zero support", "zero quality" are complaints, not negations | negation.not_negation | Support, Quality | "support from customer care is zero" | 1 / 1 |
| Session cut short by a stated time | QLT-03 | Quality | "promised 2 hours, giving only 90 mins" | 1 / 0 |
| Service "degrading" or "deteriorated" (also misspelt "detariated") | QLT-02 | Quality | "the service slowly started degrading" | 5 / 3 before the fix below; 4 / 2 after |
| "declined" removed from that pattern: a professional who declined to provide the service is a refusal, not declining quality | QLT-02 | - | - | removes 1 wrong held-out match |

Held-out matches read after the final edits: all looked like the assigned complaint on my reading; one held-out match of the draft
(above) was wrong and one was unclear, and both were removed before the rules were applied.

Themes found in the unmatched reviews and **not** turned into rules (keyword-sized, approximate, out of 5,326 unmatched under 1.0.0):
very short reviews, mostly praise (2,462 of three words or fewer; 2,323 rated 4-5); posts about a religion or discrimination
controversy (about 40), which are not a service pain point; faults of the company's own appliances such as water purifiers (about 50),
which no category covers; account deletion, saved cards and payment options (about 13); feature requests (about 48); dissatisfaction
without a reason, such as "avoid" or "waste of time" (about 52), which stays unresolved on purpose; and Hindi text (about 107), which
the rules cover only for a few phrases. Generic complaints ("bad service") stay ambiguous by design.

## Rule groups

### Customer Support & Issue Resolution

| Rule | Strength | What it finds |
|---|---|---|
| SUP-01 | strong | Support or a human can't be reached. |
| SUP-02 | strong | Support is only a bot, or the bot doesn't help. |
| SUP-03 | strong | Support is described as bad, rude or unhelpful. |
| SUP-04 | strong | Support doesn't help, answer or understand. |
| SUP-05 | strong | Refund refused, missing or delayed. |
| SUP-06 | strong | An issue or complaint stays unresolved. |
| SUP-07 | strong | No accountability, or responsibility refused. |
| SUP-08 | strong | Nobody replies, calls back or answers. |
| SUP-09 | strong | Warranty or guarantee not honoured. |
| SUP-10 | strong | Repeated follow-up or chasing about an issue. |
### App Usability & Service Discovery

| Rule | Strength | What it finds |
|---|---|---|
| APP-01 | strong | The app crashes, hangs or has technical errors. |
| APP-02 | strong | The app does not work, open, load or update. |
| APP-03 | strong | Login, OTP, sign-up or account problems. |
| APP-04 | strong | The service is not offered in the customer's area. |
| APP-05 | strong | A service or option is hard to find, missing or unclear in the app. |
| APP-06 | strong | Intrusive ads, notifications or promotional calls. |
| APP-90 | weak | The app is called bad without saying why. |
| APP-92 | weak | Service called not available without saying where or why. |
| APP-91 | weak | The app is called not good without saying why. |
### Booking, Scheduling & Arrival Reliability

| Rule | Strength | What it finds |
|---|---|---|
| BKG-01 | strong | The professional arrived or the service started late. |
| BKG-02 | strong | Not on time or not at the booked time. |
| BKG-03 | strong | The professional did not come. |
| BKG-04 | strong | The booking was cancelled by the company or the professional. |
| BKG-05 | strong | The booking was rescheduled, or had to be. |
| BKG-08 | strong | Cancelled or rescheduled without notice, reason or consent. |
| BKG-06 | strong | No slot or professional available. |
| BKG-07 | strong | The customer was kept waiting for the service. |
| BKG-90 | weak | Called unreliable or badly organised without details. |
| BKG-91 | weak | Called not reliable without details. |
### Service Quality & Incomplete Outcomes

| Rule | Strength | What it finds |
|---|---|---|
| QLT-01 | strong | Property, appliance or person damaged. |
| QLT-02 | strong | Work, cleaning, repair or quality described as bad. |
| QLT-03 | strong | Work not done, not done properly or not completed. |
| QLT-04 | strong | The fault persists, recurs or appears after the service. |
| QLT-05 | strong | Professionals described as unskilled or untrained. |
| QLT-06 | strong | Professionals not skilled, not trained or not good at the work. |
| QLT-07 | strong | Missing equipment, materials or promised steps. |
| QLT-90 | weak | Service or experience called bad without saying why. |
| QLT-91 | weak | Service called not good without saying why. |
### Pricing & Unexpected Charges

| Rule | Strength | What it finds |
|---|---|---|
| PRC-01 | strong | Extra, hidden or unexpected charges. |
| PRC-02 | strong | Overcharged, overpriced or charged several times. |
| PRC-03 | strong | Described as expensive, or prices as high or rising. |
| PRC-04 | strong | Cancellation fees, or charged without service. |
| PRC-08 | strong | Charged although the service was not given. |
| PRC-91 | weak | A visiting, platform or service fee is mentioned without a complaint about it. |
| PRC-05 | strong | Price unclear, changed or different from what was shown. |
| PRC-06 | strong | Forced or unnecessary purchases and upselling. |
| PRC-07 | strong | Looting or ripping off, together with money or prices. |
| PRC-90 | weak | Looting or waste of money without details. |
### Professional Conduct & Trust

| Rule | Strength | What it finds |
|---|---|---|
| CND-01 | strong | Rude, abusive, threatening or otherwise bad behaviour. |
| CND-02 | strong | Described as unprofessional. |
| CND-03 | strong | Described as not professional. |
| CND-04 | strong | Fraud, scam, cheating or theft alleged. |
| CND-05 | strong | Distrust or a safety concern. |
| CND-06 | strong | Cash, off-app payment, tips or ratings demanded. |
| CND-07 | strong | Lying, false promises or misleading statements. |
| CND-08 | strong | Professional refused work, used the phone or demanded help instead of working. |
| CND-90 | weak | Fake or shady company without details. |
