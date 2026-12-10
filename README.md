# Urban Company AI Discovery Engine

A privacy-first research pipeline and Streamlit dashboard that finds pain points in public Urban
Company customer reviews with fixed local rules. The research question: **what prevents customers from
making another eligible booking within 90 days of their first completed booking?** Public reviews can
surface barriers and stated intent. They **cannot** measure the actual 90-day repeat-booking rate.

> **Status (2026-12-09):** the full-corpus classification is **complete**. It was produced by the **local, deterministic,
> rule-based classifier** (rules 1.2.0, nine categories), with no AI model, API key or network: all 8,494 in-scope reviews
> were processed with 0 failures (see *Latest results*). The results are rule-based predictions plus Claude-reviewed assignments;
> **none is human-validated, and accuracy has not been measured.** The earlier LLM paths are **retired and locked**.
>
> **This public repository contains no customer data.** See [Data not included in this repository](#data-not-included-in-this-repository)
> for what is excluded and what can and cannot run from a clean clone.

## Customer-facing MVP: Guided Discovery for Full Home Cleaning

The project's customer-facing MVP, **Guided Discovery for Full Home Cleaning**, has been completed separately. Its purpose is to help
customers discover and compare suitable full home cleaning service options.

- **The completed MVP** is a separate deliverable. Its implementation is **not included in this repository**, and no link to it is
  published here.
- **This repository** contains the research pipeline and the read-only research dashboard whose evidence informed the MVP.
- The MVP is for discovery and comparison. It does not provide live booking, payment, real-time professional availability or a
  production integration with Urban Company systems.
- The research evidence behind it is exploratory (see *Latest results* and the limits stated there); it is not validated customer
  prevalence or causal evidence.

## Dashboard Preview

Screenshots of the read-only Streamlit research dashboard (`app.py`), taken from a local run with the private data present. A clean
clone of this repository has no customer data, so there the dashboard runs in its **public mode**: the same nine pages with the
aggregate results of the stored run and no review text (see *Public deployment*). The dashboard displays stored research results
only: it does not book, take payments or show real-time availability.

### Key Findings: overview

![Key Findings page: scope banner and the rule-based classification overview](docs/images/dashboard-overview.png)

*The scope banner and the rule-based classification overview: 8,494 in-scope reviews, of which 3,031 classified, 330 ambiguous and
5,133 unmatched by the local rules. The banner states that accuracy is not validated, that Claude-reviewed assignments are not
human-validated, and that 79 reviews remain in the human review queue.*

### Pain Points

![Pain Points page: rule-based assignments per service pain point](docs/images/pain-points.png)

*Rule-based assignments for each of the eight service pain-point categories (Company Policy is reported separately). Claude-reviewed
labels are excluded from the chart. The counts are rule-based predictions, not validated customer prevalence, and show no cause.*

### Discovery Questions

![Discovery Questions page: corpus used for the answers and its source breakdown](docs/images/discovery-questions.png)

*The corpus behind the discovery answers: 8,415 of the 8,494 processed reviews are used (the 79 in the human review queue are set
aside), with the breakdown by source and dataset. The answers are exploratory and do not show whether a customer actually booked
again.*

### Opportunity Areas

![Opportunity Areas page: one opportunity hypothesis per pain point with its evidence counts](docs/images/opportunity-areas.png)

*One product opportunity hypothesis per pain point, each marked "Hypothesis — not validated", with its rule-based review count and
how many of those reviews were rated 1–2 stars. No area is scored or ranked; they are listed in the fixed order of the rules file.*

### How It Works

![How It Works page: the five pipeline steps](docs/images/how-it-works.png)

*The five pipeline steps: prepare, scope, classify with fixed local rules (no AI model or API), review and audit, and hypothesise.
The page also states what the counts cannot show.*

## Data not included in this repository

The following are excluded by `.gitignore` for privacy (customer text, reviewer metadata) and because they are local research
artefacts, not reusable inputs:

| Excluded | What it holds |
|---|---|
| `data/raw/` | Supplied review exports, the supplied page crawl, the Claude-collected supplement, company reports, collection logs |
| `data/processed/` | Prepared (masked) evidence, privacy manifests, the rule-based classification results, discovery answers |
| `data/evaluation/` | The human-labelled golden set, evaluation outputs and the retired LLM runs |
| `data/export/` | Historical exploratory keyword exports |
| `withheld_evidence_ids.yaml` | Evidence IDs of golden-set records that must never be classified |
| `classification_reviewed_assignments.csv` | The Claude-reviewed assignments, with exact excerpts of review text |
| `deliverables/` | Draft dataset exports containing verbatim review text |
| `backups/`, `patches/`, `scratch/`, `logs/` | Local history, ad-hoc scripts and run logs |

No substitute or synthetic dataset is provided, so the published code cannot reproduce the results on its own. What is published is
an aggregate summary of the stored results, `public_data/dashboard_snapshot.json` (counts and summaries only; no review text, excerpt,
Evidence ID, per-review row or golden-set record), which the dashboard's public mode reads.

**Code not included:** the retired LLM provider clients, runners, run safeguards and recovery tools, their settings and their
tests are kept locally for history and are not part of this repository (see *Retired LLM paths*). The completed rule-based pipeline
and the dashboard do not use them.

**Runs from a clean clone:** installing the requirements, the compile check, the offline test suite, and the dashboard in its public
mode (aggregate results only). Tests that need private
data are **skipped**, and each skip names the missing file (for example
`needs private local data not included in the public repository: data/evaluation/golden_set_human_labels.csv`). The rule engine,
the privacy and preparation logic and the prefilter are tested on made-up texts and run everywhere.

**Needs the local data (does not run from a clean clone):** the corpus classification and audit (`pipeline.run_rule_classification`,
`pipeline.audit_rule_outputs`), the golden-set development check (`pipeline.evaluate_rules`), discovery answers
(`pipeline.discovery_questions`), input rebuilding, rebuilding the public snapshot, and the dashboard's review-level views (review
text, excerpts, Evidence IDs, golden-set records). Without the data these commands stop with a message that names the missing private
file, and the dashboard opens in its public mode: aggregate results from the snapshot, with the review-level views marked as
restricted. It never displays substitute numbers.

## Quick start (offline)

The steps below assume the local data described above is present. From a clean clone, only steps 1 and 4 apply.

```powershell
# 1. Install (once; this step downloads packages). The core needs no AI package.
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt        # requirements.txt + pytest

# 2. Classify the agreed scope, audit the stored results, and write the golden-set development check (under a minute).
#    After a change to the raw data or to preparation, rebuild first (see "Rebuild the inputs" below).
.\.venv\Scripts\python.exe -m pipeline.run_rule_classification
.\.venv\Scripts\python.exe -m pipeline.audit_rule_outputs
.\.venv\Scripts\python.exe -m pipeline.evaluate_rules

# 3. Dashboard
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address localhost --browser.gatherUsageStats false

# 4. Tests and compile check
.\.venv\Scripts\python.exe -m compileall -q pipeline tests dashboard app.py
.\.venv\Scripts\python.exe -m pytest -q
```

**Rebuild the inputs** (only after raw data or preparation change; replaces the derived files under `data/processed/`):

```powershell
.\.venv\Scripts\python.exe -m pipeline.ingest --prepare
.\.venv\Scripts\python.exe -m pipeline.pre_live_privacy_audit --full-corpus
.\.venv\Scripts\python.exe -m pipeline.pre_live_privacy_audit --manual-review-breakdown
.\.venv\Scripts\python.exe -m pipeline.extract_complaint_pages --run-id pages20261122   # once; it refuses to overwrite
```

`Run-UrbanCompanyAI.ps1` runs steps 2, 4 (tests) and 3. Add `--check` to the first or last command of step 2 to write nothing. The
dashboard opens at `http://localhost:8501` with nine pages; add `--server.port 8510` if the port is busy.
No `.env` file is needed.

## Public deployment (Streamlit Community Cloud)

The dashboard has two modes and the same nine pages in both. `app.py` chooses the mode itself:

| Mode | When | Reads | Shows |
|---|---|---|---|
| **Local** | the private data is present | the stored run under `data/` and the private files | everything, including masked review text and excerpts |
| **Public** | the private data is absent (a clean clone, Streamlit Community Cloud) | `public_data/dashboard_snapshot.json` and `classification_rules.yaml` | aggregate results only |

Set `UC_DASHBOARD_MODE=public` (or `local`) to force a mode, for example to preview the public mode on a local copy. No secret, API
key or `.env` file is needed in either mode, and no page calls a model or an external API.

**What the public mode shows.** Key Findings, Pain Points, Discovery Questions, Customer Segments, Opportunity Areas, Quality &
Evaluation and How It Works show the same counts, tables and caveats as the local copy: scope and source coverage, prepared, eligible
and excluded record counts, the rule-based classification counts, category assignments and the rules that found them, the eight
discovery answers (findings as counts), the opportunity hypotheses with their evidence counts, the golden-set development check
(agreement counts, not accuracy), the integrity audit, and the Claude-collected records' contribution.

**What it leaves out.** Review text, masked or not; excerpts and quotes; Evidence IDs and per-review rows; golden-set records and
their labels; the wording of human-review-queue reasons (grouped instead, because the wording can quote a review). Masking alone does
not make a review safe to publish. Where a page depends on review text, it says so: **Ask the Engine** runs the same local rule
classifier on text the visitor types (not stored), and **Evidence Explorer** shows the rule catalogue and the classifier's results on
six sentences that are labelled as synthetic and are never presented as customer feedback or research evidence.

**The snapshot.** `public_data/dashboard_snapshot.json` is written from a local copy that has the private data, with the
dashboard's own functions on the stored run, so its numbers equal the local dashboard's. Nothing is recalculated in a different way.
The command refuses to write if the privacy check fails: no forbidden field (text, excerpt, Evidence ID…), no Evidence ID pattern, no
detectable personal information, and no run of 8 consecutive words shared with any review text.

```powershell
.\.venv\Scripts\python.exe -m dashboard.public_snapshot            # rebuild after the stored run changes (needs the local data)
.\.venv\Scripts\python.exe -m dashboard.public_snapshot --check    # compare with the stored run; writes nothing
$env:UC_DASHBOARD_MODE = "public"; .\.venv\Scripts\python.exe -m streamlit run app.py   # preview the public mode locally
```

**Deploy on Streamlit Community Cloud** (from the public GitHub repository; nothing private is uploaded):

1. Commit and push `public_data/dashboard_snapshot.json` together with the code.
2. On share.streamlit.io choose *Create app*, then this repository, branch `main` and main file path `app.py`.
3. Under *Advanced settings*, choose the Python version. The project is tested with **Python 3.14.7** and the versions pinned in
   `requirements.txt`; if 3.14 is not offered, choose the newest version available and check that the installation succeeds.
4. Leave *Secrets* empty and deploy. Community Cloud installs `requirements.txt` from the repository root.

No `.streamlit/config.toml` is needed.

## How the classification works

| Part | File |
|---|---|
| Rules (edit these) | `classification_rules.yaml` |
| Engine | `pipeline/rule_classifier.py` |
| Corpus run | `pipeline/run_rule_classification.py` → `data/processed/classification_rule_based/` |
| Independent integrity audit (read-only) | `pipeline/audit_rule_outputs.py` |
| Development check on the golden set, not an evaluation | `pipeline/evaluate_rules.py` → `data/evaluation/rule_based/` |

- **Nine categories** (rules 1.2.0: 64 rules, 54 strong and 10 weak). A review can have several.
  - Eight service pain points: Customer Support & Issue Resolution; App Usability & Service Discovery; Booking, Scheduling &
    Arrival Reliability; Service Quality & Incomplete Outcomes; Pricing & Unexpected Charges; Professional Conduct & Trust;
    Own-brand Device Reliability; Packages, Memberships & Minimum Orders.
  - One separate category, Company Policy & Worker Treatment, which is **not** a service pain point and is reported apart.
  - The first six existed before 1.2.0. Device, Packages and Company Policy were added in 1.2.0 (2026-12-02); comparisons with
    older material (the golden set, the historical keyword export) cover the original six only.
- **Each rule** has an ID, category, patterns, optional inclusion (`requires`) and exclusion (`exclude`) conditions,
  negation handling and strength. The file header explains the notation. `priority` is documentation only; it changes no result.
  The rules that produced the stored rows are kept next to them in `classification_rules_snapshot.yaml`.
- **Context:** "not late" is recorded as negated and doesn't count. Statements about other providers don't count.
  Conditional statements and contradictions ("on time last week but late today") go to human review. Generic complaints
  ("bad service") never assign a category.
- **Status per review:** `classified`, `ambiguous` (needs review), `unmatched` or `failed`. Nothing is forced or skipped.
  A 4-5 star rating never changes a result; it only flags a classified review for a second look.
- **Evidence per review:** rule ID, category, exact matched wording, outcome, reasons, rule version, fingerprint and
  timestamp, with the Evidence ID and a hash of the text (the text itself isn't copied).
- **Reruns** replace the output as a whole: no duplicates, and byte-identical when nothing changed. A change to the rules or
  the engine changes the fingerprint, and the dashboard then marks the stored results as out of date.
- **Change the rules:** edit the YAML, raise `version`, rerun step 2 and the tests.
- **Privacy:** only manifest-eligible customer reviews are read, and the privacy gates are checked again per record.
  Review 8, web pages and records held for review are never classified. The dashboard quotes only text that passed the privacy
  gate and hides likely names on screen. Names of professionals can still remain in the text; check before sharing anything.

### Latest results (2026-12-02, rules 1.2.0 + Claude-reviewed assignments, agreed scope 2026-08-01 to 2026-11-28)
**Processed does not mean classified.** Every eligible review has exactly one **disposition**: from the local rules, or, where the rules
left it unresolved, from a **Claude-reviewed assignment** (`classification_reviewed_assignments.csv`: each label with an exact excerpt that
is verified against the masked text; Claude-reviewed, **not human-validated**). Unclear reviews stay in a **human review queue** and are
not classified.

| Records | Count |
|---|---|
| Prepared (canonical 11,021 + Claude-collected 26 + 200 extracted from the supplied complaint pages) | 11,247 |
| Excluded by the eligibility manifest (205: crawler pages that are not reviews, page extracts without a date or truncated or duplicated, supplement records outside the window, privacy flags) or held for manual privacy review (66, incl. 2 in-window Claude-collected complaints) | 271 (205 excluded, 66 held) |
| Withheld by Evidence ID (golden-set records, `withheld_evidence_ids.yaml`) | 33 |
| Privacy-eligible but published outside the window | 2,449 |
| **Eligible and processed** | **8,494** |

| Rule status of the 8,494 | Count |
|---|---:|
| Classified (at least one rule category, with the matched wording as evidence) | 3,031 |
| Ambiguous (contradictory, conditional or generic evidence; no category) | 330 |
| Unmatched (no usable rule evidence) | 5,133 |
| Failed | 0 |

**Coverage is not accuracy.** The rules assign a category to 35.7% of in-scope reviews (3,031 / 8,494). That says how often a rule
fired, not how often the label is right; accuracy has not been measured.

| Disposition | Rule-based | Claude-reviewed | Human review queue | Total |
|---|---:|---:|---:|---:|
| Service pain point | 2,987 | 454 | – | **3,441** |
| Company-policy concern (not a service pain point) | 44 | 19 | – | 63 |
| General dissatisfaction | 297 | 50 | – | 347 |
| Feature request | 103 | 35 | – | 138 |
| Positive feedback | 4,154 | 151 | – | 4,305 |
| Neutral feedback | 58 | 9 | – | 67 |
| Off-topic | 10 | 10 | – | 20 |
| No text | 34 | – | – | 34 |
| Review needed (human review queue) | – | – | 79 | 79 |
| **Total** | **7,687** | **728** | **79** | **8,494** |

| Label (records; a record can have several) | Rule-based | Claude-reviewed | Total |
|---|---:|---:|---:|
| Customer Support & Issue Resolution | 1,057 | 86 | 1,143 |
| App Usability & Service Discovery | 228 | 85 | 313 |
| Booking, Scheduling & Arrival Reliability | 1,060 | 104 | 1,164 |
| Service Quality & Incomplete Outcomes | 512 | 65 | 577 |
| Pricing & Unexpected Charges | 838 | 121 | 959 |
| Professional Conduct & Trust | 783 | 29 | 812 |
| Own-brand Device Reliability (new in 1.2.0) | 54 | 19 | 73 |
| Packages, Memberships & Minimum Orders (new in 1.2.0) | 46 | 25 | 71 |
| **Service labels** | **4,578** | **534** | **5,112** (on 3,441 records; 1,262 with two or more) |
| Company Policy & Worker Treatment (separate; not a service pain point) | 49 | 21 | 70 |

What changed in 1.2.0 and how the reviewed assignments were made: [docs/rule_based_classification.md](docs/rule_based_classification.md).

### Discovery questions (answered from the collected reviews)
`python -m pipeline.discovery_questions` answers the eight discovery questions locally (no API) from the stored run and the masked text,
and writes `data/processed/discovery/discovery_answers.json`; the dashboard's **Discovery Questions** page shows the same answers. Each answer
has a synthesis built from counts, findings with rating/source splits, masked excerpts with Evidence IDs, a status (answered, partially
answered, unavailable) and its limitations. Evidence comes from 8,415 reviews (the 79 in the human review queue are set aside). Findings
use explicit text signals and stored labels: exploratory, not prevalence, not causes, and no review shows whether anyone actually booked
again. City, household type and acquisition source are not recorded, so those comparisons are unavailable. Survey and interview evidence
is not supplied yet and will be kept separate.
Some held-out reviews influenced rule changes, so the held-out half is **not independent validation**; no accuracy score is reported.

Input by collection group: 8,481 user-supplied reviews (Google Play 7,492, Apple App Store 985, Trustpilot 4), 6 Claude-collected
ConsumerComplaints.in complaints, and 7 MouthShut reviews extracted from the supplied crawler pages (who ran that crawl is not recorded).
Apple and Trustpilot text is title plus body.

**Claude-collected supplement: 6 of 26 records are in the classification input.** Claude collected 26 records on 2026-11-28
(18 ConsumerComplaints.in complaints and 8 App Store product-page reviews). Not included: the 8 App Store reviews and 9 of the
complaints were published before the window; 3 complaints are held for manual privacy review (2 of them published inside the window).
Of the 6 included, the rules classified 5 and 1 is in the human review queue, so 5 are used in the discovery answers.

**Accuracy is unknown.** No independent evaluation exists. The golden set was used to write the rules and labels another task, so no
precision, recall or F1 is reported; earlier figures are withdrawn. Counts are **not customer prevalence**, not a ranking, and show no cause.

Golden-set development check (not an evaluation): 32 of 33 records (review 8 is privacy-excluded); the rules match the mapped
human `repeat_barrier` label in 24 and differ in 8 (8 of the 15 records with a barrier match). Under 1.1.0 it was 25 / 7: golden review 21
now gets the company-policy label (POL-01), which the `repeat_barrier` mapping cannot express. The golden files are unchanged. `data/evaluation/golden_set_adjudicated.csv`
records later human decisions and is never used as ground truth. The misread negation "zero support" / "zero quality" was fixed in
1.1.0; other known defects, and an independent-evaluation plan that was later not pursued (2026-12-07), are in
[docs/rule_based_audit_2026-12-01.md](docs/rule_based_audit_2026-12-01.md); the comparison with the labels that already existed is in
[docs/evaluation_existing_labels_2026-12-07.md](docs/evaluation_existing_labels_2026-12-07.md);
the rule list is in [docs/rule_based_classification.md](docs/rule_based_classification.md).

### Opportunity areas are hypotheses; what is not measured
Each pain point has one opportunity hypothesis. None is scored or ranked, because no validated evidence exists. The dashboard shows an
unvalidated evidence indicator, `100 × (0.5 × reach + 0.5 × share of its rated reviews with 1–2 stars)`, that is not used to order the areas.
Validated scoring would need (1) the measured accuracy of the rule labels on a fresh, independently labelled sample, (2) booking data
linking each problem to repeat booking, and (3) a severity, feasibility and effort assessment. See [docs/classification_approaches.md](docs/classification_approaches.md).

## Pipeline stages

| # | Stage | Module | State |
|---|---|---|---|
| 1 | Prepare and mask evidence (stable Evidence IDs, PII masking) | `pipeline.ingest`, `pipeline.privacy` | Complete |
| 2 | Privacy eligibility manifest | `pipeline.pre_live_privacy_audit` | Complete |
| 3 | Full-corpus rule-based classification | `pipeline.run_rule_classification` | Complete |
| 4 | Integrity audit of the stored results | `pipeline.audit_rule_outputs` | Passed |
| 5 | Opportunity hypotheses with an unvalidated evidence indicator | `dashboard.data.opportunity_scores` | Hypotheses; not scored or ranked |
| - | Accuracy of the rules | - | Not measured (no independent labelled sample) |
| - | API-based (LLM) classification | retired modules (local only), locked | Not run over the agreed scope; partial history only |
| - | Exploratory keyword themes | `run_final_text_analysis.py` | Available, exploratory only |

The retired LLM analysis stage (with its theme and opportunity modules) is **not included in this public repository**; it was kept
locally only and could not run without a complete LLM run, which does not exist.

## Retired LLM paths (history, locked)

The completed classification uses the **local, deterministic rule-based classifier** described above. Before it, the project built
and explored LLM-based classification through several providers. Those paths are **retired and locked**: `config.yaml` →
`classification.allow_legacy_llm_runs: false` refuses every live Groq, Anthropic and OpenAI command before a lock file is taken or a
connection is opened. Their code, settings and tests are kept **locally** for history and are **not part of this public
repository**; the rule-based pipeline and the dashboard do not need them. This section documents what was built and explored.

| Provider | What exists | Level of testing |
|---|---|---|
| Groq, `openai/gpt-oss-20b` (official `groq` SDK) | Corpus and golden-set runners; strict JSON-schema output; pacing from verified limits; resumable runs | Offline tests; historical live runs on the 32-record golden set and a small part of the corpus |
| Anthropic, `claude-haiku-5-5` (official `anthropic` SDK) | Client with structured outputs, thinking disabled, no sampling parameters, `max_tokens` 1024, cached system prompt | Offline tests with fake clients; inactive |
| OpenAI Batch (`httpx`, Files and Batches endpoints) | Batch runner with job tracking, `custom_id` matching and a one-review dry run | Offline tests only; never run live |
| Gemini, `gemini-3.5-flash` | Retired client code and the settings of earlier runs | Historical; retired |

In the local code a provider is selected explicitly, with no automatic fallback, and offline readiness checks list every unverified
account setting, which blocks a live run. OpenAI facts read from public documentation are in `docs/openai_batch_evidence.md`. Keys
were read from the process environment only, by live commands.

### Safeguards in the retired code (local only)
- **Privacy:** only masked text from manifest-eligible customer reviews could reach a provider. Records needing privacy review,
  crawler pages and review 8 are blocked. Logs and diagnostics hold structured error codes only, never review text.
- **One live run at a time:** live runs and recovery hold an OS lock, released automatically if the process ends.
- **What counts as complete:** `config.yaml` → `corpus_scope` (8,494 records; no LLM run over this scope exists). The dashboard and
  the retired analysis stage treat a pilot, a subset, a mock run or mixed models as incomplete, and a partial golden run never replaces
  the canonical golden files.
- **Strict acceptance:** a response counts only if it is complete, has one choice and valid JSON matching the schema. Truncated,
  refused, malformed, duplicate, wrong-model or wrong-ID answers become `error` rows and are retried on resume, never counted as
  successes. Rate limits, 5xx errors and timeouts are retried a bounded number of times; repeated failures stop the run.
- **Success is not validity:** post-validation marks each parsed response `valid`, `needs_review` or `invalid`. Theme discovery on
  that path used `valid` rows only.
- **Diagnostics:** failure entries carry `run_id` and `evidence_id` (opaque hashes), the provider, status code, error type and
  failure stage. Provider messages and response text are never stored.

## Artifacts and which ones to trust
See [docs/artifact_status.md](docs/artifact_status.md) for the full authority map. In summary:
- **Authoritative:** raw sources, `prepared_evidence.jsonl`, the privacy manifest, golden human labels, and the rule-based
  results, checkpoint and provenance.
- **Retired LLM golden-set run (history):** the four canonical golden files (predictions, metrics, disagreements, metadata) are
  byte-identical to run `live_8fcf987ef80d9f07`; all 32 rows record `openai/gpt-oss-20b`. The earlier-prompt run
  `live_f69f70f217ea64c5` remains as history only. These say nothing about the rule-based classifier.
- **Stale / misleading name:** `data/processed/validated_customer_themes.json` and `ranked_product_opportunities.json` were produced
  from about 51 partial LLM predictions before the completeness gate existed. They are **not** validated corpus findings, and the
  dashboard doesn't read them.
- **Exploratory:** `data/export/customer_themes.json` and `product_opportunities.json` hold keyword-match counts over masked text.
  Their order is not a priority ranking and they carry no composite score.

## Where the retired LLM path stopped (history)
1. **Full-corpus LLM classification was never completed** (19 records of an earlier, larger scope). Its theme synthesis and
   opportunity scoring stayed gated. The rule-based classifier has since processed the agreed scope.
2. **Golden set:** completed 32/32 on 2026-11-28 in run `live_8fcf987ef80d9f07`, after one HTTP 400 (`json_validate_failed`, review
   22) and a capped 12-request resume with 0 failures.
3. **Unexplained HTTP 400s:** 9 of about 133 GPT-OSS requests got `json_validate_failed`. The evidence is consistent with, but does
   **not** prove, output running past `max_completion_tokens` (2048).
4. **Time:** Groq's 8,000 tokens-per-minute limit allowed about 1 record per minute, roughly 180+ hours for the corpus.

The retired live-run commands and the script that ran them interactively (`Run-UrbanCompanyAI-LegacyLLM.ps1`) are kept locally as
history and are not part of this repository.

## Evaluation limits of the retired AI classifier (history)
- The golden set has 32 eligible records. A one-record difference moves a rate by about 3 percentage points.
- Current-prompt results (run `live_8fcf987ef80d9f07`, **32 records only**): invalid labels 6.25%,
  abstentions 9.4%, 91 human/AI disagreements. Weakest dimensions: **repeat_barrier 0.31** and
  **expected_outcome 0.53**, then customer_context and journey_stage at 0.63 each. Strongest:
  alternative_behaviour 1.00, need_trigger 0.97, repeat_evidence 0.97.
  These are quality-check figures, not corpus prevalence. With n=32 their uncertainty is wide.
- The 32 predictions were produced in three sittings (27 Nov: 3; 28 Nov: 17, then 12), all with the same
  prompt fingerprint and model settings. The run metadata records `max_retries: 2` from the configuration in use at the time (that setting is now in a local-only legacy file, not in the public `config.yaml`);
  the final 12-request resume used `max_retries: 0` for that invocation only.
- Confidence values are model-reported and **not calibrated**.
- Public reviews skew towards vocal and negative experiences and are not a random sample of customers.

## 90-day discovery dataset (2026-08-01 to 2026-11-28)
Details: [docs/public_collection_2026-11-28.md](docs/public_collection_2026-11-28.md). Status: **collection and preparation
done (2026-11-28); classified by the local rule-based run of 2026-12-02** together with the rest of the agreed scope (6 of the
26 Claude-collected records are in that input; see *Latest results*). The draft dataset export in `deliverables/` was written before
classification, holds verbatim review text and is not published.

```powershell
# Steps already done (shown for reproducibility). Collection and preparation refuse to overwrite their outputs;
# the export rewrites only its own files in deliverables/.
.\.venv\Scripts\python.exe -m pipeline.collect_public --run-id 20261128                  # network, no LLM
.\.venv\Scripts\python.exe -m pipeline.prepare_supplement --run-id 20261128
.\.venv\Scripts\python.exe -m pipeline.corporate_passages --run-id 20261128
.\.venv\Scripts\python.exe -m pipeline.export_discovery_dataset --supplement-dir data/processed/supplement_20261128   # DRAFT
```
These commands need the local raw data and network access for collection; they do not run from a clean clone.

## Repository map
**In this repository:** `pipeline/` the pipeline · `dashboard/` and `app.py` the dashboard · `tests/` offline tests (`tests/local_data.py`
marks the ones that need private data) · `classification_rules.yaml` the rules · `codebook.yaml` the human label definitions ·
`config.yaml` run settings of the rule-based pipeline (with the lock that refuses the retired LLM commands) · `public_data/` the aggregate
snapshot read by the dashboard's public mode (`dashboard/public_snapshot.py` writes it, `dashboard/public_pages.py` shows it) ·
`docs/` documentation · `run_final_text_analysis.py` the
historical keyword export · `Run-UrbanCompanyAI.ps1` local run script (needs the local data).

**Local only, not in this repository** (git-ignored): `data/`, `deliverables/`, `withheld_evidence_ids.yaml`,
`classification_reviewed_assignments.csv`, `.env`, the local history folders `backups/`, `patches/`, `scratch/` and `logs/`, the
superseded scaffold page `app/streamlit_app.py`, and the retired LLM code with its settings (`config_legacy_llm.yaml`,
`requirements-legacy-llm.txt`, `.env.example`) and tests.
