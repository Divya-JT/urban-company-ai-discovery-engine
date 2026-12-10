# Labelling guide: single-reviewer reference evaluation v1

> **Not pursued (decision of 2026-12-07).** The project owner decided not to collect new reviews or create a new evaluation dataset, so
> this guide was never used: no review was labelled with it and no metric exists. It is kept for the record only. The comparison with
> existing labels is in [evaluation_existing_labels_2026-12-07.md](evaluation_existing_labels_2026-12-07.md).

**Guide version:** 1.1-draft (2026-12-07; single reviewer). It becomes 1.1 after the pilot (see step 2 below) and must not change once
labelling of the evaluation sample has started.

**Who uses it:** the single reviewer of the single-reviewer reference evaluation
([evaluation_methodology_independent_v1.md](evaluation_methodology_independent_v1.md)).

**What you are doing:** reading short customer reviews of Urban Company and recording which problems each review describes,
using the nine categories below. Your labels become the reference that the rule-based classifier is compared with, so label
what the text says, not what you think the classifier would do.

**Where the definitions come from.** The nine categories and their scope are those of `classification_rules.yaml` (category names and
the descriptions of the rules in each category), written here as plain definitions. The sheet never shows what the rules decided.

## Your files

Open only the folder `data/evaluation/independent_v1/for_reviewer/`:
- `labelling_sheet.xlsx`: the main sheet (about 300 reviews). Fill in the *Labels* sheet and save it under the same name.
- `second_look_sheet.xlsx`: appears only if you used `?`; lists just those rows.
- `repeat_sheet.xlsx`: appears after your first pass is imported; its *Instructions* sheet gives the earliest date you may start.

Do not change the `row_no`, `evidence_id` or `review_text` columns, and do not sort or delete rows: an import that finds a changed or
reordered row is refused. These workbooks do not exist yet; they are created after the reviews are collected and privacy-checked.

## Rules for every review

1. **Stay blind to the classifier.** Until labelling and the repeat check are finished, do not open the dashboard, the production
   classification files, the sealed predictions or the sample manifest, and do not discuss individual reviews with anyone.
2. **Label only what the text states or clearly describes.** Do not guess at causes, consequences or what the customer will do next.
   A complaint is not evidence that the customer will stop booking.
3. **Several categories can apply.** Mark every category the review clearly describes. Most reviews have zero or one; some have two
   or three.
4. **Past problems count; hypothetical ones do not.** "The professional came two hours late" counts. "If they come late I will cancel"
   or "hope they are on time" does not.
5. **Negated or resolved-in-the-customer's-favour statements do not count.** "Not late this time", "arrived on time", "no hidden charges"
   are not problems.
6. **Only Urban Company's service.** A complaint about another company or a local technician does not count, unless the review also
   complains about Urban Company.
7. **Praise is not a category.** A purely positive review gets no category (reason: `none_relevant`).
8. **Language.** Label Hindi, Hinglish or other languages if you can understand them confidently. If you cannot, mark
   `insufficient_evidence` and put `Y` in `language_issue`.
9. **Masked text.** Text such as `[NAME]`, `[PHONE]` or `[EMAIL]` replaces personal details. Ignore it; never try to recover it.
10. **The star rating, source and date are hidden on purpose.** Judge the text alone.

## The sheet: what to fill in

| Column | Values | Meaning |
|---|---|---|
| `is_customer_review` | `yes` / `no` / `unsure` | `no` for text that is not a customer's experience (spam, a job advert, a message from a professional about their own job, a test message) |
| `service_complaint` | `yes` / `no` / `unclear` | Does the customer complain about any part of Urban Company's service, app or company? Answer this even when no category fits (for example "worst service ever" with no detail is `yes`) |
| `support` … `policy` (9 columns) | `Y` / blank / `?` | `Y` = the review clearly describes this problem; blank = it does not; `?` = you cannot decide for this category |
| `no_category_reason` | `none_relevant` / `ambiguous` / `insufficient_evidence` | Required when no category is `Y`; leave blank when at least one is `Y` |
| `language_issue` | `Y` / blank | You could not fully understand the language or script |
| `note` | free text, optional | Why you were unsure. Never copy names, phone numbers or addresses into a note |
| `labelled_on` | date (YYYY-MM-DD) | Fill in once per row |

**Choosing the `no_category_reason`:**
- `none_relevant`: the text is readable and clearly contains none of the nine problems (praise, a neutral comment, a question, an unrelated
  topic, or a general complaint with no topic such as "very bad", which is `service_complaint = yes` with no category).
- `ambiguous`: a problem is described, but it could reasonably fit different categories and you cannot choose (use `?` on the candidate
  categories as well).
- `insufficient_evidence`: the text is too short, cut off, unreadable or unclear to judge.

## The nine categories

The example sentences below are **invented for this guide**. None is a real review.

### 1. `support`: Customer Support & Issue Resolution
The customer could not get help, or help failed, after something went wrong.
- **Includes:** support cannot be reached or does not reply; only a chatbot; support is rude, unhelpful or does not understand; a
  complaint stays unresolved; nobody takes responsibility; refund refused, missing or delayed; warranty or guarantee not honoured;
  repeated chasing.
- **Excludes:** the original problem itself (label that in its own category as well, if described).
- *Invented example:* "Raised a complaint about the damage, three calls later still no response." → `support` (and `quality` for the damage).

### 2. `app`: App Usability & Service Discovery
Problems using the app or finding the service.
- **Includes:** crashes, errors, the app not loading or updating; login, OTP or account problems; a needed service or option is missing or
  hard to find; the service is not offered in the customer's area; intrusive ads, notifications or promotional calls; payment options
  missing or forced, a card saved without consent, an account that cannot be deleted.
- **Excludes:** "the app is no good at all" (synthetic) with no reason: that is `service_complaint = yes` with `none_relevant` unless a specific problem is described.
- *Invented example:* "Keeps logging me out and the OTP never arrives." → `app`.

### 3. `booking`: Booking, Scheduling & Arrival Reliability
Problems with when, or whether, the service happened.
- **Includes:** the professional arrived late or not at the booked time; did not come at all; the booking was cancelled or rescheduled by the
  company or professional (especially without notice or consent); no slot or professional available; the customer was kept waiting.
- **Excludes:** the customer cancelling by choice with no problem described.
- *Invented example:* "Booked for 10 am, nobody came and the booking was cancelled at noon." → `booking`.

### 4. `quality`: Service Quality & Incomplete Outcomes
The work itself was poor or incomplete.
- **Includes:** bad cleaning, repair or treatment; work not done, not completed or done wrongly; the fault returned or appeared after the
  service; damage to property, appliances or the person; professionals who lack skill or training; missing equipment, materials or promised steps.
- **Excludes:** behaviour or honesty (that is `conduct`); a general "bad service" with no description of the work (`none_relevant`, complaint `yes`).
- *Invented example:* "AC stopped cooling again two days after the service." → `quality`.

### 5. `pricing`: Pricing & Unexpected Charges
Problems with what the customer paid.
- **Includes:** extra, hidden or unexpected charges; overcharging or being charged twice; prices described as too high or rising; cancellation
  fees; charged although no service was given; a price that changed or differed from what was shown; pushed into unnecessary purchases or upselling.
- **Excludes:** a fee merely mentioned without complaint ("there is a visiting charge"); a refund that support refuses (that is `support`;
  add `pricing` too only if a charge itself is disputed).
- *Invented example:* "Quoted 499, final bill was 1,200 with parts I never asked for." → `pricing`.

### 6. `conduct`: Professional Conduct & Trust
How the professional or company behaved, and whether they can be trusted.
- **Includes:** rude, abusive or threatening behaviour; unprofessional conduct; fraud, scam, cheating or theft alleged; distrust or a safety
  concern; cash, off-app payment, tips or ratings demanded; lying, false promises or misleading statements; the professional refused work,
  stayed on the phone, or made the customer do the work.
- **Excludes:** lack of skill (that is `quality`).
- *Invented example:* "He asked me to pay cash outside the app and give five stars." → `conduct`.

### 7. `device`: Own-brand Device Reliability
Problems with an Urban Company own-brand device (for example a Native water purifier, smart lock or booster pump).
- **Includes:** the device does not work, is faulty, leaks, is noisy, is defective, or was replaced repeatedly.
- **Excludes:** the customer's own appliances being serviced (that is `quality` if the service failed).
- *Invented example:* "The purifier you installed leaks every week." → `device`.

### 8. `packages`: Packages, Memberships & Minimum Orders
Problems with how services are bundled or prepaid.
- **Includes:** a minimum order or bundle forced on the customer (minimum number of rooms, minimum order value, extra services required to
  check out); a prepaid pack, plan or membership that expired, could not be used or cancelled, or was not worth it.
- *Invented example:* "Can't book a single bathroom, it forces two." → `packages`.

### 9. `policy`: Company Policy & Worker Treatment (not a service pain point)
Objections to the company's conduct as an organisation, rather than the customer's own service.
- **Includes:** objections to alleged discrimination by the company (for example by religion or community) or a boycott over it; statements
  that the company mistreats, underpays or pressures its professionals.
- **Note:** this category is reported separately and never counted as a service pain point. Still label it whenever it applies.
- *Invented example:* "They take a huge cut from the workers, I won't support that." → `policy`.

## Boundary cases (agreed in advance)

| Situation | Label |
|---|---|
| Refund refused after a bad service | `support` + the category of the original problem, if described |
| Charged for a visit that never happened | `pricing` + `booking` |
| Professional rude **and** the work was bad | `conduct` + `quality` |
| "Worst service, never again" with no details | no category; `service_complaint = yes`; `none_relevant` |
| "Good service but a bit expensive" | `pricing` (the price is described as a problem) |
| Review about a professional's own job with Urban Company | `is_customer_review = no`; `policy` only if it objects to how the company treats workers |
| Mixed review: praise plus one specific problem | label the problem |

## Process

1. **Read this guide (about 15 minutes).**
2. **Pilot (20 practice reviews, not part of the evaluation).** Label them and note any definition that was unclear. The wording is clarified
   (the scope of the categories does not change) and the guide version becomes 1.1. Pilot labels are never scored, and you are not shown what
   the rules decided for them.
3. **Main labelling (about 300 reviews).** Work through the sheet in its given order, in sessions of no more than about 90 minutes. Use `?`
   rather than forcing a decision.
4. **Second look** (`second_look_sheet.xlsx`, only if you used `?`). When the whole sheet is imported, revisit only your own `?` cells (still
   without any rule output). Replace each `?` with `Y`, leave it blank, or write `U` (still unresolved). Do not change other category cells;
   adjust `no_category_reason` if no category is `Y`. A `U` cell is left out of that category's score. Your first pass is kept unchanged.
5. **Repeat check** (`repeat_sheet.xlsx`, at least 7 days after your last first-pass label; the sheet states the date). Relabel 40 reviews
   from the sample from scratch, in a new order, without looking at your first labels. This measures how consistent your labelling is;
   it does not change your reference labels and does not show whether they are correct.
6. **Sign-off.** Confirm the final labels. No other person and no AI system labels or decides any review.
