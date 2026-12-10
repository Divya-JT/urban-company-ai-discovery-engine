# Artifact status and authority map

Verified 2026-11-28 by reading the files, their SHA-256 hashes and their producers. Nothing listed here was
regenerated or modified during verification. "Authoritative" means it is the source of record for its purpose.

## Rule-based classification (current since 2026-12-01)

| Artifact | Producer | Status |
|---|---|---|
| `classification_rules.yaml` | maintained by hand | Authoritative rules |
| `data/processed/classification_rule_based/full_corpus_classifications.jsonl` | `pipeline.run_rule_classification` | Current results (rules 1.2.0): rule-based labels with evidence, one disposition per review, Claude-reviewed assignments kept apart (`label_source`); accuracy not measured. Folder README and docs/classification_approaches.md separate it from the API-based history |
| `data/processed/discovery/discovery_answers.json` | `pipeline.discovery_questions` | Answers to the eight discovery questions from the stored run: syntheses, findings, masked excerpts with Evidence IDs, statuses and limitations; exploratory, not validated |
| `classification_reviewed_assignments.csv` | Claude's reading, 2026-12-02 (approved) | 807 records: 728 assignments with exact excerpts (Claude-reviewed, not human-validated) and 79 human-review-queue entries; applied by the runner only where the rules leave a review unresolved |
| `data/processed/classification_rule_based/full_corpus_classification_checkpoint.json` | same | Current run summary |
| `data/processed/classification_rule_based/classification_rules_snapshot.yaml` | same | The rules that produced the stored rows |
| `data/evaluation/rule_based/rule_golden_*` | `pipeline.evaluate_rules` | Development check only; **not** an evaluation |
| `data/evaluation/rule_based/withdrawn_20261201/` | earlier version | **Withdrawn** scores, kept unchanged as history; do not cite |
| `pipeline/evaluate_independent.py`, `tests/test_evaluate_independent.py` | added 2026-12-07 | Single-reviewer reference evaluation v1 of the frozen rules 1.2.0; implemented and tested on synthetic data only |
| `data/raw/evaluation_independent_v1/` | the project owner (not yet collected) | Evaluation-only exports of reviews published from 2026-12-03; never under `data/raw/customer_feedback/`, never in the production corpus |
| `data/evaluation/independent_v1/` | `pipeline.evaluate_independent` | **Does not exist yet.** Will hold the collection record, prepared evidence, privacy manifest, frame summary, `sealed/` predictions and sample manifest, `for_reviewer/` workbooks, reference labels, consistency, summary, confusion tables and error analysis. No metric exists until the owner's labels are complete |
| `docs/evaluation_methodology_independent_v1.md`, `docs/labelling_guide_independent_v1.md` | 2026-12-07 | Method and reviewer guide of that evaluation. **Not pursued** (2026-12-07): no new reviews will be collected; the module, folders above and guide stay unused |
| `pipeline/compare_existing_labels.py`, `tests/test_compare_existing_labels.py` | added 2026-12-07 | Read-only comparison of rules 1.2.0 with existing labels (human golden set; Claude-reviewed assignments kept separate). Agreement counts only, no accuracy |
| `data/evaluation/existing_label_comparison_20261207/` | `pipeline.compare_existing_labels` | Summary JSON and per-record comparisons (IDs and labels, no review text); write-once |
| `docs/evaluation_existing_labels_2026-12-07.md` | 2026-12-07 | Report of that comparison: method, files, calculations, permitted statement |
| `docs/AI_Evidence_Log.md` (local only; not in the public repository) | 2026-12-07, append-only | What the system is, what has been measured, what may be claimed |

Everything below that mentions Groq, Anthropic, OpenAI or an AI classifier is **history**. The human labels are unchanged.

## Inputs and preparation

| Artifact | Producer | Status | Notes |
|---|---|---|---|
| `data/raw/**` (4 CSVs, 8 PDFs) | external exports | Authoritative, immutable | Never modified |
| `data/processed/prepared_evidence.jsonl` | Stage 1 preparation | Authoritative | 11,021 records: 11,010 customer reviews and 11 crawler web pages; Apple and Trustpilot text is title + body (2026-12-02) |
| `data/processed/privacy_exclusion_manifest.json` | `pipeline.pre_live_privacy_audit` | Authoritative | 10,962 eligible · 47 reviews held for manual review · 12 excluded (11 web pages and review 8), as of 2026-12-02 |
| `data/evaluation/golden_set_human_labels.csv` | human labelling | Authoritative | 33 labelled records; 32 eligible (review 8 excluded for privacy) |
| `data/evaluation/golden_set_comparison_rebuilt.csv`, `…_mapping.csv` | rebuilt 2026-12-02 | Derived | Human vs historical AI labels per field, joined by Evidence ID |
| `data/evaluation/golden_set_adjudicated.csv` | human decisions 2026-12-02 | Record | Which value a person chose per differing field; never used as ground truth |
| `withheld_evidence_ids.yaml` | fixed list 2026-12-01 | Scope | 33 golden-related Evidence IDs kept out of the corpus run |
| `data/processed/supplement_pages20261122/` | `pipeline.extract_complaint_pages` | Derived | 200 records from the supplied crawler pages: 20 MouthShut reviews, 180 undated listing blocks (never classified) |

The figure 54 is the number of **prepared records** flagged for privacy review: 44 customer reviews plus
10 crawler web pages. Only the 44 reviews are relevant to classification.

## Golden-set evaluation

| Artifact | Matches run | Prompt version | Content |
|---|---|---|---|
| `ai_predictions_golden_set.csv` (canonical) | `run_live_8fcf987ef80d9f07` (byte-identical) | **current** | 32 success: 26 valid · 4 needs_review · 2 invalid |
| `ai_evaluation_metrics.json` (canonical) | `run_live_8fcf987ef80d9f07` (byte-identical) | **current** | 32 scored records |
| `ai_disagreement_report.csv` (canonical) | `run_live_8fcf987ef80d9f07` (byte-identical) | **current** | 91 human/AI disagreements |
| `ai_evaluation_run_metadata.json` (canonical) | `run_live_8fcf987ef80d9f07` (byte-identical) | **current** | `run_status: finished`; 12 requests in the final resume |

**Completed 2026-11-28.** The 01:53–02:17 UTC attempt stopped at 20/32 when review 22
(`ev_18bf5acbeffd4080d2434edd333b90aa`) got HTTP 400 `json_validate_failed`. The approved capped resume (02:39:55–02:50:58 UTC; no retries, hard limit of 12 requests)
sent **12 requests**, evaluated the 12 remaining records with **0 failures**, and published all four canonical
files together from this run. Review 22 is now `success / valid`. All 32 rows record `openai/gpt-oss-20b` and the current prompt fingerprint.

The metrics are based on **32 records only**; one record moves a rate by about 3 percentage points. The weakest
dimensions are **repeat_barrier 0.31** and **expected_outcome 0.53**. The run metadata records `max_retries: 2`
from the retired LLM configuration in use at the time (now kept in a local-only legacy file, not in the public `config.yaml`); the final resume used `max_retries: 0` for that invocation only.

**Historical note.** Before the 2026-11-28 fix, a live golden run replaced only the canonical predictions CSV,
so the canonical set mixed predictions from `live_8fcf987ef80d9f07` with metrics, disagreements and metadata from
the earlier-prompt run `live_f69f70f217ea64c5`. That run remains in `validation_runs/` as history; its metrics
describe an earlier prompt version and must not be cited as the current classifier's quality.

`data/evaluation/validation_runs/run_*` holds the immutable per-run artifacts: `dry_*` are mock runs and `live_*`
are live runs. `run_dry_e5f9384806d4e2e5` was rewritten by the test suite before the 2026-11-28 fix (mock
output only). Tests can no longer write under `data/`.

## Full-corpus classification

Since 2026-11-30 the dashboard and `pipeline.run_analysis` (retired; local only, not in the public repository) read only
`data/processed/classification_groq_openai_gpt_oss_20b/`, which doesn't exist yet (0 of 8,494 in-scope records; no LLM run over the agreed scope has been made). The
folder below and `full_corpus_classification_inwindow_20261128/` (10 of 25, pilot) are history with other scopes or
mixed models, and never count as progress.

If `llm.provider` is set to `openai_batch`, they read `data/processed/classification_openai_batch_<model>/` instead (it
doesn't exist yet): `full_corpus_classifications.jsonl`, the checkpoint, and `batch_jobs/<job>/` (request file, manifest,
state, downloaded results).

| Artifact | Status | Notes |
|---|---|---|
| `full_corpus_classifications.jsonl` | Authoritative, append-only | 19 rows, all `success` (6 valid · 12 needs_review · 1 invalid); latest row per Evidence ID wins |
| `full_corpus_classification_checkpoint.json` | Authoritative, but **interrupted** | Last written 14:57:03 UTC by a per-record update; the run crashed before the final write, so `stop_reason: None` means **missing status**, not a result |
| `ai_request_diagnostics.jsonl` (this folder) | Authoritative | Includes the HTTP 400 `json_validate_failed` at 14:58:03 UTC; structured codes only |
| `full_corpus_run_report.txt` | **Superseded** | Hand-written 30 s after the crash; wrongly calls the run healthy |
| `full_corpus_run_report_CORRECTION_20261127.txt` | Authoritative correction | Timeline and the meaning of `stop_reason: None` |
| `full_corpus_run_manifest.json`, `full_corpus_run_metrics.json` | Snapshot at 14:58:33 UTC | Counts correct; contain no failure information |
| `audit_failed_predictions.jsonl`, `data/processed/dry_run_cli_check/` | Historical | 24 Nov audit and dry-run outputs; not read by the pipeline |

## Request diagnostics

| Artifact | Status | Notes |
|---|---|---|
| `data/evaluation/ai_request_diagnostics.jsonl` | Authoritative | Golden-set diagnostics; 8 `json_validate_failed` entries (24–28 Nov), the latest at 2026-11-28T02:17:43Z. Entries written before 28 Nov carry no `run_id`/`evidence_id` |

## Analysis outputs

| Artifact | Producer | Status |
|---|---|---|
| `data/export/customer_themes.json` | `run_final_text_analysis.py` (keyword match, no LLM) | **Exploratory**: 6 keyword themes over masked safe reviews; read by the dashboard |
| `data/export/product_opportunities.json` | same | **Exploratory**: ordered by keyword count; `composite_score: null` |
| `data/export/*_before_text_analysis.json` | backup copies | Historical; the script no longer overwrites an existing backup |
| `data/processed/validated_customer_themes.json` | earlier `pipeline.run_analysis` run (retired; local only) on ~51 partial predictions | **Stale, misleadingly named**: not validated corpus findings; not read by the dashboard |
| `data/processed/ranked_product_opportunities.json` | same | **Stale**: composite scores computed from samples of about 6 reviews; do not cite |

`pipeline.run_analysis` and its modules `pipeline/themes.py` and `pipeline/opportunities.py` are retired and kept locally only; they are
not available in the public repository. `pipeline.run_analysis` refuses to run until the checkpoint **and** the predictions file both show every
eligible record with a successful response. It no longer mixes golden-set predictions into corpus findings.

## Repository hygiene (left in place; safe to delete after review)
All items in this section are local only: they are git-ignored and not part of the public repository (2026-12-09).
- Root files `)`, `tat().st_mtime,` and `nul`: accidental shell-redirect output (pager help text and a
  `timeout` error message). Not used by anything.
- `pipeline/llm_client.py.bak`, `pipeline/llm_client_backup.py`, `pipeline/llm_client_before_schema_fix.py`:
  old copies; no module imports them.
- `patches/`: the one-time 2026-11-25 update, already integrated. Three files are now **older** than the live
  modules. `Run-UrbanCompanyAI-LegacyLLM.ps1` re-applies them only with `-ApplyLegacyPatches`.
- `project_execution_bundle.zip`, `backups/`: historical bundles.
- Until 2026-12-07 no file named "AI Evidence Log" existed. Since then `docs/AI_Evidence_Log.md` (kept locally; not in the public repository) records the classification
  system, its measurements and permitted claims. The audit trail of the retired LLM runs remains the
  diagnostics files, the per-run `validation_runs/` folders, the run logs in `logs/`, and the correction addendum.
