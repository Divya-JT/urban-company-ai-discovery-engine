"""Read-only loading and deterministic views over existing Urban Company artifacts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
import yaml

from pipeline.audit_rule_outputs import AuditInputError, cached_audit
from pipeline.corpus_scope import CorpusScope
from pipeline.errors import LLMClientError
from pipeline.evaluation import evidence_excerpt_matches
from pipeline.privacy import contains_detectable_pii
from pipeline.rule_classifier import RuleConfigError, load_rules


ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = ROOT / "data" / "processed"
EVALUATION_DIR = ROOT / "data" / "evaluation"
PREPARED_PATH = PROCESSED_DIR / "prepared_evidence.jsonl"
CODEBOOK_PATH = ROOT / "codebook.yaml"

LABELS_PATH = EVALUATION_DIR / "golden_set_human_labels.csv"
PREDICTIONS_PATH = EVALUATION_DIR / "ai_predictions_golden_set.csv"
METRICS_PATH = EVALUATION_DIR / "ai_evaluation_metrics.json"
METADATA_PATH = EVALUATION_DIR / "ai_evaluation_run_metadata.json"
DISAGREEMENTS_PATH = EVALUATION_DIR / "ai_disagreement_report.csv"
SCHEMA_PATH = EVALUATION_DIR / "evaluation_label_schema.json"
VALIDATION_PATH = EVALUATION_DIR / "golden_set_validation_report.json"
QUALITY_PATH = PROCESSED_DIR / "data_quality_report.json"
# Full-corpus results are read only from the active provider/model's own folder.
# These earlier Groq folders are shown as history and never counted as progress.
HISTORICAL_RUN_DIRS = (
    PROCESSED_DIR / "full_corpus_classification",
    PROCESSED_DIR / "full_corpus_classification_inwindow_20261128",
)
PRIVACY_MANIFEST_PATH = PROCESSED_DIR / "privacy_exclusion_manifest.json"
# Local rule-based classification (pipeline.run_rule_classification, pipeline.evaluate_rules).
RULE_DIR = PROCESSED_DIR / "classification_rule_based"
RULE_CHECKPOINT_PATH = RULE_DIR / "full_corpus_classification_checkpoint.json"
RULE_CLASSIFICATIONS_PATH = RULE_DIR / "full_corpus_classifications.jsonl"
RULE_METRICS_PATH = EVALUATION_DIR / "rule_based" / "rule_golden_metrics.json"
RULE_GOLDEN_PATH = EVALUATION_DIR / "rule_based" / "rule_golden_predictions.csv"
ADJUDICATED_PATH = EVALUATION_DIR / "golden_set_adjudicated.csv"
VALIDATION_RUNS_DIR = EVALUATION_DIR / "validation_runs"
# Private local inputs. They are git-ignored, so a clean clone of the public repository has none of them.
LOCAL_DATA_PATHS = (PREPARED_PATH, RULE_CHECKPOINT_PATH, RULE_CLASSIFICATIONS_PATH, ROOT / "withheld_evidence_ids.yaml",
                    ROOT / "classification_reviewed_assignments.csv")


def missing_local_data() -> list[str]:
    """Private local inputs that are absent, as project-relative paths (empty when the local data is present)."""
    return [path.relative_to(ROOT).as_posix() for path in LOCAL_DATA_PATHS if not path.exists()]

# How each raw folder under data/raw/customer_feedback was obtained (see data/raw/collection_logs and docs/source_inventory.md).
COLLECTION_GROUPS = {
    "google_play": "Supplied platform export (22 Nov 2026)",
    "apple_store": "Supplied platform export (22 Nov 2026)",
    "trustpilot": "Supplied platform export (22 Nov 2026)",
    "complaints": "Supplied page crawl (22 Nov 2026; collector not recorded)",
    "complaints_consumercomplaints_in": "Claude-collected recent feedback (28 Nov 2026)",
    "apple_store_web": "Claude-collected recent feedback (28 Nov 2026)",
}
# Opportunity score: equal weights on the two inputs that the stored evidence can support.
OPPORTUNITY_SCORE_WEIGHTS = {"reach_index": 0.5, "low_rating_share": 0.5}

REVIEW_EXCLUDED_NUMBER = "8"
MULTI_LABEL_FIELDS = {
    "customer_context",
    "need_trigger",
    "booking_motivation",
    "expected_outcome",
    "repeat_barrier",
    "alternative_behaviour",
}


@dataclass
class DashboardData:
    prepared: pd.DataFrame
    safe_reviews: pd.DataFrame
    labels: pd.DataFrame
    predictions: pd.DataFrame
    metrics: dict[str, Any]
    metadata: dict[str, Any]
    schema: dict[str, Any]
    codebook: dict[str, Any]
    disagreements: pd.DataFrame
    validation: dict[str, Any]
    quality: dict[str, Any]
    full_corpus_checkpoint: dict[str, Any]
    errors: list[str]
    themes: list[dict[str, Any]] = field(default_factory=list)
    opportunities: list[dict[str, Any]] = field(default_factory=list)
    # Derived, read-only status views (see the helper functions below).
    golden_provenance: dict[str, Any] = field(default_factory=dict)
    full_corpus_validation: dict[str, int] = field(default_factory=dict)
    privacy_counts: dict[str, int] = field(default_factory=dict)
    corpus_scope: CorpusScope | None = None
    historical_runs: list[dict[str, Any]] = field(default_factory=list)
    # Local rule-based results.
    rule_rows: list[dict[str, Any]] = field(default_factory=list)
    rule_checkpoint: dict[str, Any] = field(default_factory=dict)
    rule_metrics: dict[str, Any] = field(default_factory=dict)
    rule_golden: pd.DataFrame = field(default_factory=pd.DataFrame)
    rule_categories: dict[str, dict[str, Any]] = field(default_factory=dict)
    rule_status: dict[str, Any] = field(default_factory=dict)
    rule_audit: dict[str, Any] = field(default_factory=dict)
    rule_descriptions: dict[str, str] = field(default_factory=dict)
    adjudication: dict[str, Any] = field(default_factory=dict)
    # Evidence ID -> raw file it was prepared from, for the canonical corpus and every supplement in scope.
    raw_paths: dict[str, str] = field(default_factory=dict)
    # Evidence ID -> masked text, for the processed (in-scope, privacy-eligible) records only, supplements included.
    processed_texts: dict[str, str] = field(default_factory=dict)

    @property
    def prepared_count(self) -> int:
        return len(self.prepared)

    @property
    def not_attempted_count(self) -> int:
        if "prediction_status" not in self.predictions.columns:
            return 0
        return int((self.predictions["prediction_status"].astype(str) == "not_attempted").sum())

    @property
    def golden_validation_counts(self) -> dict[str, int]:
        """Validation outcome of successful golden-set responses, computed from the CSV."""
        if self.predictions.empty or "validation_status" not in self.predictions.columns:
            return {}
        successful = self.predictions[self.predictions["prediction_status"].astype(str) == "success"]
        return {
            str(key): int(value)
            for key, value in successful["validation_status"].astype(str).value_counts().items()
        }

    @property
    def full_corpus_status(self) -> dict[str, Any]:
        return full_corpus_status(self.full_corpus_checkpoint, self.corpus_scope)

    @property
    def eligible_count(self) -> int:
        try:
            return int(self.metadata.get("eligible_record_count") or 0)
        except (TypeError, ValueError):
            return len(self.eligible_ids)

    @property
    def eligible_ids(self) -> set[str]:
        if self.labels.empty or "evidence_id" not in self.labels.columns:
            return set()
        labels = self.labels
        if "review_number" in labels.columns:
            labels = labels[labels["review_number"].astype(str) != REVIEW_EXCLUDED_NUMBER]
        return set(labels["evidence_id"].astype(str))

    @property
    def successful_count(self) -> int:
        if "prediction_status" not in self.predictions.columns:
            return 0
        return int((self.predictions["prediction_status"].astype(str) == "success").sum())

    @property
    def failed_count(self) -> int:
        if "prediction_status" not in self.predictions.columns:
            return 0
        return int((self.predictions["prediction_status"].astype(str) == "error").sum())

    @property
    def coverage(self) -> float:
        return self.successful_count / self.eligible_count if self.eligible_count else 0.0

    @property
    def excluded_evidence_ids(self) -> set[str]:
        excluded = {
            str(item.get("evidence_id"))
            for item in (self.metadata.get("excluded_records") or [])
            if isinstance(item, dict) and item.get("evidence_id")
        }
        if not self.labels.empty and {"review_number", "evidence_id"}.issubset(self.labels.columns):
            excluded.update(
                self.labels.loc[
                    self.labels["review_number"].astype(str) == REVIEW_EXCLUDED_NUMBER,
                    "evidence_id",
                ].astype(str)
            )
        return excluded


def _read_json(path: Path, *, optional: bool = True) -> tuple[dict[str, Any], str | None]:
    if not path.exists():
        kind = "Optional" if optional else "Required"
        return {}, f"{kind} artifact unavailable: {path.relative_to(ROOT)}"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {}, f"Could not read {path.relative_to(ROOT)}: {type(exc).__name__}"
    if not isinstance(value, dict):
        return {}, f"Expected a JSON object in {path.relative_to(ROOT)}"
    return value, None


def _read_csv(path: Path) -> tuple[pd.DataFrame, str | None]:
    if not path.exists():
        return pd.DataFrame(), f"Optional artifact unavailable: {path.relative_to(ROOT)}"
    try:
        return pd.read_csv(path, dtype=str, keep_default_na=False), None
    except (OSError, UnicodeError, pd.errors.EmptyDataError, pd.errors.ParserError) as exc:
        return pd.DataFrame(), f"Could not read {path.relative_to(ROOT)}: {type(exc).__name__}"


def _read_jsonl(path: Path) -> tuple[pd.DataFrame, str | None]:
    if not path.exists():
        return pd.DataFrame(), f"Required artifact unavailable: {path.relative_to(ROOT)}"
    records: list[dict[str, Any]] = []
    try:
        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                value = json.loads(line)
                if not isinstance(value, dict):
                    return pd.DataFrame(), f"Invalid JSON record at line {line_number}"
                records.append(value)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return pd.DataFrame(), f"Could not read {path.relative_to(ROOT)}: {type(exc).__name__}"
    return pd.DataFrame(records), None


def _read_codebook() -> tuple[dict[str, Any], str | None]:
    try:
        value = yaml.safe_load(CODEBOOK_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        return {}, f"Could not read {CODEBOOK_PATH.relative_to(ROOT)}: {type(exc).__name__}"
    return value if isinstance(value, dict) else {}, None


def full_corpus_status(
    checkpoint: dict[str, Any],
    scope: CorpusScope | None = None,
) -> dict[str, Any]:
    """Interpret the full-corpus checkpoint without treating a missing stop reason as success.

    With ``scope``, only a live run over the agreed corpus can be "complete"; a
    finished pilot is a subset, and totals are shown against the agreed corpus.
    """
    result = _checkpoint_status(checkpoint)
    if scope is None:
        return result
    expected = scope.expected_eligible_records
    if not checkpoint:
        return {**result, "eligible": expected, "successful": 0, "failed": 0, "not_attempted": expected,
                "explanation": f"No full-corpus run exists for the active model; 0 of {expected:,} in-scope records are classified."}
    problem = scope.problem(checkpoint)
    if result["state"] == "complete" and problem:
        result = {**result, "state": "subset", "label": "Subset finished — not the full corpus"}
    if result["state"] != "complete":
        result["explanation"] += f" Nothing here describes the full corpus of {expected:,} in-scope records"
        result["explanation"] += f": {problem}." if problem else "."
    result["eligible"] = expected
    return result


def _checkpoint_status(checkpoint: dict[str, Any]) -> dict[str, Any]:
    if not checkpoint:
        return {"state": "not_started", "label": "Not started",
                "explanation": "No full-corpus checkpoint exists."}
    eligible = int(checkpoint.get("eligible_record_count") or 0)
    successful = int(checkpoint.get("successful_prediction_count") or 0)
    failed = int(checkpoint.get("failed_prediction_count") or 0)
    not_attempted = int(checkpoint.get("not_attempted_count") or 0)
    stop_reason = checkpoint.get("stop_reason")
    run_status = checkpoint.get("run_status")
    counts = f"{successful:,} of {eligible:,} eligible records have a successful response; {failed:,} failed; {not_attempted:,} not attempted."
    if run_status == "aborted" or str(stop_reason or "").startswith("aborted_"):
        state, label = "aborted", "Aborted"
        explanation = f"The last run aborted ({stop_reason}). {counts}"
    elif run_status is None and stop_reason in (None, "in_progress") and "mode" not in checkpoint:
        state, label = "interrupted", "Interrupted — no final status recorded"
        explanation = (
            "The last run ended without writing a final checkpoint, so no stop reason was recorded "
            f"(stop_reason={stop_reason!r} means missing status, not a model result or a completed run). {counts}"
        )
    elif eligible and successful >= eligible:
        state, label = "complete", "Complete"
        explanation = counts
    else:
        state, label = "partial", "Partial"
        explanation = f"The last run stopped with reason {stop_reason!r}. {counts}"
    return {"state": state, "label": label, "explanation": explanation,
            "eligible": eligible, "successful": successful, "failed": failed, "not_attempted": not_attempted}


def _sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def rule_status(
    checkpoint: dict[str, Any], rows: list[dict[str, Any]], metrics: dict[str, Any], current_sha256: str | None,
    audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Whether the stored rule-based results are complete and belong to the current rules."""
    problems: list[str] = []
    if not checkpoint:
        state = "not_started"
        problems.append("No rule-based run exists. Run: python -m pipeline.run_rule_classification")
    else:
        eligible = int(checkpoint.get("eligible_record_count") or 0)
        ids = {row.get("evidence_id") for row in rows}
        shas = {row.get("rules_sha256") for row in rows}
        if not eligible or len(rows) != eligible or len(ids) != eligible:
            problems.append(f"The classification file holds {len(ids):,} records, but {eligible:,} are eligible")
        if not checkpoint.get("processing_complete"):
            problems.append(f"The run reports {int(checkpoint.get('failed_count') or 0):,} failed record(s) or other input problems")
        run_sha = (checkpoint.get("run_identity") or {}).get("rules_sha256")
        if shas - {run_sha}:
            problems.append("The classification file and its checkpoint come from different rules")
        for name, ids in sorted(((audit or {}).get("problems") or {}).items()):
            problems.append(f"Integrity audit: {name.replace('_', ' ')} in {len(ids):,} record(s)")
        problems += [f"Integrity audit: {line}" for line in (audit or {}).get("checkpoint_differences") or ()]
        state = "complete" if not problems else "partial"
        if current_sha256 is None:
            problems.append("classification_rules.yaml can't be read")
        elif run_sha != current_sha256:
            problems.append("The rules changed after this run. Run: python -m pipeline.run_rule_classification")
            state = "stale" if state == "complete" else state
    evaluation = "not_run"
    if metrics:
        evaluation = "current" if metrics.get("rules_sha256") == current_sha256 else "stale"
        if evaluation == "stale":
            problems.append("The golden-set check belongs to other rules. Run: python -m pipeline.evaluate_rules")
    labels = {"not_started": "Not started", "partial": "Incomplete or inconsistent", "stale": "Out of date", "complete": "Processing complete"}
    # Independent validation does not exist; nothing in this project may claim it.
    return {"state": state, "label": labels[state], "evaluation": evaluation, "problems": problems, "validation_label": "Not validated"}


def _rule_rows(path: Path) -> tuple[list[dict[str, Any]], str | None]:
    if not path.exists():
        return [], None
    frame_rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise ValueError
                frame_rows.append(value)
    except (OSError, ValueError) as exc:
        return [], f"Could not read {path.name}: {type(exc).__name__}"
    return frame_rows, None


def golden_provenance(
    predictions_path: Path = PREDICTIONS_PATH,
    metrics_path: Path = METRICS_PATH,
    runs_dir: Path = VALIDATION_RUNS_DIR,
    current_run_id: str | None = None,
) -> dict[str, Any]:
    """Identify which validation run produced the canonical golden-set files."""
    prediction_hash = _sha256(predictions_path)
    metrics_hash = _sha256(metrics_path)
    predictions_run = metrics_run = None
    if runs_dir.exists():
        for run_dir in sorted(runs_dir.iterdir()):
            if not run_dir.is_dir():
                continue
            if prediction_hash and predictions_run is None and _sha256(run_dir / "ai_predictions_golden_set.csv") == prediction_hash:
                predictions_run = run_dir.name.removeprefix("run_")
            if metrics_hash and metrics_run is None and _sha256(run_dir / "ai_evaluation_metrics.json") == metrics_hash:
                metrics_run = run_dir.name.removeprefix("run_")
    consistent = predictions_run is not None and predictions_run == metrics_run
    return {
        "predictions_run": predictions_run,
        "metrics_run": metrics_run,
        "current_run": current_run_id,
        "consistent": consistent,
        "metrics_are_current": bool(current_run_id) and metrics_run == current_run_id,
        "predictions_are_current": bool(current_run_id) and predictions_run == current_run_id,
    }


def _historical_runs() -> list[dict[str, Any]]:
    """Earlier Groq runs (other scopes or mixed models), for display only."""
    runs: list[dict[str, Any]] = []
    for folder in HISTORICAL_RUN_DIRS:
        checkpoint, _ = _read_json(folder / "full_corpus_classification_checkpoint.json")
        if checkpoint:
            runs.append({
                "folder": folder.name,
                "successful": int(checkpoint.get("successful_prediction_count") or 0),
                "eligible": int(checkpoint.get("eligible_record_count") or 0),
            })
    return runs


def _full_corpus_validation(path: Path) -> dict[str, int]:
    latest: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("evidence_id"):
                    latest[str(row["evidence_id"])] = row
    except (OSError, UnicodeError):
        return {}
    counts: dict[str, int] = {}
    for row in latest.values():
        if row.get("prediction_status") == "success":
            key = str(row.get("validation_status", "unknown"))
            counts[key] = counts.get(key, 0) + 1
    return counts


def _privacy_counts(prepared: pd.DataFrame, manifest: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    decisions = manifest.get("records_by_evidence_id") or {}
    for decision in decisions.values():
        if isinstance(decision, dict):
            key = str(decision.get("processing_eligibility", "unknown"))
            counts[key] = counts.get(key, 0) + 1
    if not prepared.empty and {"record_type", "privacy_review_required"}.issubset(prepared.columns):
        reviews = prepared[prepared["record_type"].astype(str) == "customer_review"]
        counts["customer_reviews_privacy_review_required"] = int((reviews["privacy_review_required"] == True).sum())  # noqa: E712
        counts["records_privacy_review_required"] = int((prepared["privacy_review_required"] == True).sum())  # noqa: E712
    return counts


def _safe_record(record: dict[str, Any], excluded_ids: set[str]) -> bool:
    return (
        str(record.get("evidence_id", "")) not in excluded_ids
        and record.get("record_type") == "customer_review"
        and record.get("privacy_status") in {"safe", "masked"}
        and record.get("privacy_review_required") is False
        and not record.get("privacy_review_reasons")
        and not contains_detectable_pii(record.get("text_masked", ""))
    )


def _safe_reviews(prepared: pd.DataFrame, excluded_ids: set[str]) -> pd.DataFrame:
    if prepared.empty:
        return prepared.copy()
    records = [record for record in prepared.to_dict("records") if _safe_record(record, excluded_ids)]
    return pd.DataFrame(records)


def adjudication_summary(path: Path = ADJUDICATED_PATH) -> dict[str, Any]:
    """How the human decisions on the golden set were recorded. Counts only; a record, not ground truth."""
    if not path.exists():
        return {}
    frame, error = _read_csv(path)
    if error or frame.empty:
        return {"error": error or "empty"}
    sources = [c for c in frame.columns if c.endswith("__adjudication_source")]
    counts: dict[str, int] = {}
    for column in sources:
        for value, n in frame[column].astype(str).value_counts().items():
            counts[str(value)] = counts.get(str(value), 0) + int(n)
    taken = sorted(c.removesuffix("__adjudication_source") for c in sources if (frame[c] == "prediction").any())
    missing = int((frame["prediction_present"] == "no").sum()) if "prediction_present" in frame.columns else 0
    return {"records": len(frame), "fields": len(sources), "by_source": counts, "prediction_kept_in_fields": taken, "prediction_missing_records": missing}


def _raw_paths(prepared: pd.DataFrame, scope: CorpusScope | None) -> dict[str, str]:
    """Evidence ID -> raw_relative_path, read from the prepared files the classification input is built from."""
    paths: dict[str, str] = {}
    if not prepared.empty and {"evidence_id", "raw_relative_path"}.issubset(prepared.columns):
        paths.update(zip(prepared["evidence_id"].astype(str), prepared["raw_relative_path"].astype(str)))
    for directory in (scope.supplement_dirs if scope else ()):
        path = ROOT / directory / "prepared_evidence_supplement.jsonl"
        try:
            for line in path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    record = json.loads(line)
                    paths[str(record.get("evidence_id"))] = str(record.get("raw_relative_path", ""))
        except (OSError, ValueError):
            continue
    return paths


def _processed_texts(prepared: pd.DataFrame, scope: CorpusScope | None, ids: set[str]) -> dict[str, str]:
    """Evidence ID -> masked text for the records the rule run processed (these passed the privacy check), supplements included."""
    texts: dict[str, str] = {}
    if not prepared.empty and {"evidence_id", "text_masked"}.issubset(prepared.columns):
        for evidence_id, text in zip(prepared["evidence_id"].astype(str), prepared["text_masked"]):
            if evidence_id in ids:
                texts[evidence_id] = str(text or "")
    for directory in (scope.supplement_dirs if scope else ()):
        path = ROOT / directory / "prepared_evidence_supplement.jsonl"
        try:
            for line in path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    record = json.loads(line)
                    if str(record.get("evidence_id")) in ids:
                        texts[str(record["evidence_id"])] = str(record.get("text_masked") or "")
        except (OSError, ValueError):
            continue
    return texts


def load_dashboard_data() -> DashboardData:
    """Load all dashboard inputs directly from local artifacts on every rerun."""
    prepared, prepared_error = _read_jsonl(PREPARED_PATH)
    labels, labels_error = _read_csv(LABELS_PATH)
    predictions, predictions_error = _read_csv(PREDICTIONS_PATH)
    metrics, metrics_error = _read_json(METRICS_PATH)
    metadata, metadata_error = _read_json(METADATA_PATH)
    schema, schema_error = _read_json(SCHEMA_PATH)
    disagreements, disagreements_error = _read_csv(DISAGREEMENTS_PATH)
    validation, validation_error = _read_json(VALIDATION_PATH)
    quality, quality_error = _read_json(QUALITY_PATH)
    settings_error = None
    scope: CorpusScope | None = None
    try:
        scope = CorpusScope.from_config()
    except LLMClientError as exc:
        settings_error = f"Scope configuration: {exc}"
    rule_rows, rule_rows_error = _rule_rows(RULE_CLASSIFICATIONS_PATH)
    # Missing rule outputs simply mean "not run yet".
    rule_checkpoint, rule_checkpoint_error = _read_json(RULE_CHECKPOINT_PATH) if RULE_CHECKPOINT_PATH.exists() else ({}, None)
    rule_metrics, rule_metrics_error = _read_json(RULE_METRICS_PATH) if RULE_METRICS_PATH.exists() else ({}, None)
    rule_golden, _ = _read_csv(RULE_GOLDEN_PATH) if RULE_GOLDEN_PATH.exists() else (pd.DataFrame(), None)
    rules_error, rule_categories, rules_sha, rule_descriptions = None, {}, None, {}
    try:
        rules = load_rules()
        rule_categories, rules_sha = rules.categories, rules.sha256
        rule_descriptions = {rule.rule_id: rule.description for rule in rules.rules}
    except RuleConfigError as exc:
        rules_error = str(exc)
    rule_audit: dict[str, Any] = {}
    if rule_checkpoint and rule_rows:
        try:
            rule_audit = cached_audit(ROOT)
        except AuditInputError as exc:
            rule_audit = {"problems": {}, "checkpoint_differences": [f"audit not possible: {exc}"]}
    codebook, codebook_error = _read_codebook()

    themes_path = ROOT / "data" / "export" / "customer_themes.json"
    opportunities_path = ROOT / "data" / "export" / "product_opportunities.json"
    themes: list[dict[str, Any]] = []
    if themes_path.exists():
        try:
            themes = json.loads(themes_path.read_text(encoding="utf-8"))
        except Exception:
            themes = []
    opportunities: list[dict[str, Any]] = []
    if opportunities_path.exists():
        try:
            opportunities = json.loads(opportunities_path.read_text(encoding="utf-8"))
        except Exception:
            opportunities = []

    excluded_ids = {
        str(item.get("evidence_id"))
        for item in (metadata.get("excluded_records") or [])
        if isinstance(item, dict) and item.get("evidence_id")
    }
    if not labels.empty and {"review_number", "evidence_id"}.issubset(labels.columns):
        excluded_ids.update(
            labels.loc[labels["review_number"].astype(str) == REVIEW_EXCLUDED_NUMBER, "evidence_id"]
            .astype(str)
        )

    errors = [
        error
        for error in (
            prepared_error,
            labels_error,
            predictions_error,
            metrics_error,
            metadata_error,
            schema_error,
            disagreements_error,
            validation_error,
            quality_error,
            codebook_error,
        )
        if error
    ]
    if settings_error:
        errors.append(settings_error)
    errors += [error for error in (rule_rows_error, rule_checkpoint_error, rule_metrics_error, rules_error) if error]
    manifest, manifest_error = _read_json(PRIVACY_MANIFEST_PATH)
    if manifest_error:
        errors.append(manifest_error)
    # The AI golden run is history: no LLM configuration is current any more.
    provenance = golden_provenance(current_run_id=None)
    return DashboardData(
        prepared=prepared,
        safe_reviews=_safe_reviews(prepared, excluded_ids),
        labels=labels,
        predictions=predictions,
        metrics=metrics,
        metadata=metadata,
        schema=schema,
        codebook=codebook,
        disagreements=disagreements,
        validation=validation,
        quality=quality,
        full_corpus_checkpoint={},
        errors=errors,
        themes=themes,
        opportunities=opportunities,
        golden_provenance=provenance,
        privacy_counts=_privacy_counts(prepared, manifest),
        corpus_scope=scope,
        historical_runs=_historical_runs(),
        rule_rows=rule_rows,
        rule_checkpoint=rule_checkpoint,
        rule_metrics=rule_metrics,
        rule_golden=rule_golden,
        rule_categories=rule_categories,
        rule_status=rule_status(rule_checkpoint, rule_rows, rule_metrics, rules_sha, rule_audit),
        rule_audit=rule_audit,
        rule_descriptions=rule_descriptions,
        adjudication=adjudication_summary(),
        raw_paths=_raw_paths(prepared, scope),
        processed_texts=_processed_texts(prepared, scope, {str(row.get("evidence_id")) for row in rule_rows}),
    )


def indexed_rows(frame: pd.DataFrame) -> dict[str, dict[str, Any]]:
    if frame.empty or "evidence_id" not in frame.columns:
        return {}
    return {
        str(row["evidence_id"]): row
        for row in frame.to_dict("records")
        if str(row.get("evidence_id", "")).strip()
    }


def evaluation_frame(data: DashboardData) -> pd.DataFrame:
    """Join only the eligible golden IDs to privacy-safe prepared text."""
    if data.safe_reviews.empty or not data.eligible_ids:
        return pd.DataFrame()
    frame = data.safe_reviews[data.safe_reviews["evidence_id"].astype(str).isin(data.eligible_ids)].copy()
    prediction_rows = indexed_rows(data.predictions)
    human_rows = indexed_rows(data.labels)
    fields = list((data.schema.get("dimensions") or {}).keys())
    for field in ("review_number", "prediction_status", "validation_status", "error_type", *fields,
                  "confidence_level", "abstained", "supporting_evidence_excerpt", "uncertainty_flags"):
        frame[field] = frame["evidence_id"].map(
            lambda value, name=field: (
                prediction_rows.get(str(value), {}).get(name, "")
                if name not in {"review_number"}
                else prediction_rows.get(str(value), {}).get(name)
                or human_rows.get(str(value), {}).get(name, "")
            )
        )
    frame["prediction_status"] = frame["prediction_status"].replace("", "not_evaluated")
    return frame


def successful_evaluation_frame(data: DashboardData) -> pd.DataFrame:
    frame = evaluation_frame(data)
    if frame.empty:
        return frame
    return frame[frame["prediction_status"].astype(str) == "success"].copy()


def label_distribution(
    frame: pd.DataFrame,
    field: str,
    *,
    exclude_unknown: bool = False,
) -> pd.DataFrame:
    if frame.empty or field not in frame.columns:
        return pd.DataFrame(columns=["label", "count", "share"])
    values = frame[field].fillna("").astype(str).str.split("|").explode().str.strip()
    values = values[values.ne("")]
    if exclude_unknown:
        values = values[~values.isin({"unknown", "not_stated", "no_barrier_stated"})]
    counts = values.value_counts().rename_axis("label").reset_index(name="count")
    total = len(frame)
    counts["share"] = counts["count"] / total if total else 0.0
    return counts


def display_label(data: DashboardData, field: str, value: Any) -> str:
    key = str(value)
    definition = (data.codebook.get("dimensions") or {}).get(field) or {}
    allowed = definition.get("allowed_labels") or {}
    description = allowed.get(key)
    if description:
        return key.replace("_", " ").title()
    return key.replace("_", " ").title()


def verified_excerpt(text: str, excerpt: Any) -> str:
    value = str(excerpt or "").strip()
    if value and evidence_excerpt_matches(str(text or ""), value):
        return value
    return ""


def dataset_of(data: DashboardData, evidence_id: str) -> str:
    """How the record's raw file was obtained (supplied export, supplied page crawl or Claude-collected), from its raw folder."""
    path = data.raw_paths.get(str(evidence_id))
    return COLLECTION_GROUPS.get(Path(path).parent.name, "Unknown") if path else "Unknown"


def source_counts(data: DashboardData) -> pd.DataFrame:
    """Processed reviews (the classification input and output) per source and dataset, supplements included."""
    if not data.rule_rows:
        return pd.DataFrame(columns=["source", "dataset", "count"])
    counts: dict[tuple[str, str], int] = {}
    for row in data.rule_rows:
        key = (str(row.get("source")), dataset_of(data, str(row.get("evidence_id"))))
        counts[key] = counts.get(key, 0) + 1
    rows = [{"source": s, "dataset": d, "count": n} for (s, d), n in counts.items()]
    return pd.DataFrame(rows).sort_values(["count", "source"], ascending=[False, True]).reset_index(drop=True)


def rating_counts(data: DashboardData) -> pd.DataFrame:
    """Star ratings of the processed reviews; reviews without a rating are left out."""
    ratings = pd.to_numeric(pd.Series([row.get("rating") for row in data.rule_rows], dtype=object), errors="coerce").dropna()
    if ratings.empty:
        return pd.DataFrame(columns=["rating", "count"])
    return ratings.value_counts().sort_index().rename_axis("rating").reset_index(name="count")


REVIEWED_SOURCE, QUEUE_SOURCE = "reviewed_assignment", "none (human review queue)"
DISPOSITION_ORDER = ["pain_point", "company_policy_concern", "general_dissatisfaction", "feature_request", "positive_feedback",
                     "neutral_feedback", "off_topic", "no_text", "review_needed", "failed"]


def non_service_categories(data: DashboardData) -> set[str]:
    """Categories reported apart from service pain points (service_pain_point: false in the rules file)."""
    return {name for name, item in data.rule_categories.items() if (item or {}).get("service_pain_point") is False}


def service_categories(data: DashboardData) -> dict[str, dict[str, Any]]:
    excluded = non_service_categories(data)
    return {name: item for name, item in data.rule_categories.items() if name not in excluded}


def final_labels(row: dict[str, Any]) -> set[str]:
    """Rule-based labels plus Claude-reviewed labels (the latter only on records the rules left unresolved)."""
    return set(row.get("categories") or ()) | set(row.get("reviewed_categories") or ())


def disposition_table(data: DashboardData) -> pd.DataFrame:
    """Records per final disposition: from the rules, from Claude-reviewed assignments, and in the human review queue."""
    counts: dict[tuple[str, str], int] = {}
    for row in data.rule_rows:
        key = (str(row.get("disposition")), str(row.get("label_source")))
        counts[key] = counts.get(key, 0) + 1
    rows = []
    for name in DISPOSITION_ORDER:
        rule, reviewed, queue = counts.get((name, "rule"), 0), counts.get((name, REVIEWED_SOURCE), 0), counts.get((name, QUEUE_SOURCE), 0)
        if rule or reviewed or queue or name not in ("failed",):
            rows.append({"Disposition": name, "Rule-based": rule, "Claude-reviewed": reviewed, "Human review queue": queue, "Records": rule + reviewed + queue})
    return pd.DataFrame(rows)


def label_table(data: DashboardData, categories: Iterable[str] | None = None) -> pd.DataFrame:
    """Per category: records labelled by the rules, by Claude-reviewed assignments, and in total (a record can have several labels)."""
    rows = []
    for name in categories if categories is not None else service_categories(data):
        rule = sum(name in (row.get("categories") or ()) for row in data.rule_rows)
        reviewed = sum(name in (row.get("reviewed_categories") or ()) for row in data.rule_rows)
        rows.append({"Pain point": data.rule_categories.get(name, {}).get("name", name), "Rule-based": rule, "Claude-reviewed": reviewed,
                     "Records": rule + reviewed})
    return pd.DataFrame(rows, columns=["Pain point", "Rule-based", "Claude-reviewed", "Records"])


STATUS_ORDER = ("classified", "ambiguous", "unmatched", "failed")
ASSIGNMENT_COLUMN = "Rule-based assignments"
REVIEWED_COLUMN = "Claude-reviewed (separate; not human-validated)"


def status_counts(data: DashboardData) -> dict[str, int]:
    """Processed records per rule status (classification_status), counted from the output rows."""
    counts = dict.fromkeys(STATUS_ORDER, 0)
    for row in data.rule_rows:
        status = str(row.get("classification_status"))
        counts[status] = counts.get(status, 0) + 1
    return counts


def category_assignment_table(data: DashboardData) -> pd.DataFrame:
    """All rule categories in the rules-file order: record-to-category assignments by the rules, counted from the output rows.

    A classified record can carry several categories, so the assignments add up to more than the classified records.
    Claude-reviewed labels exist only on records the rules left unresolved; they are shown in their own column and never added in.
    """
    classified = status_counts(data)["classified"]
    policy = non_service_categories(data)
    rows = []
    for key, item in data.rule_categories.items():
        rule = sum(key in (row.get("categories") or ()) for row in data.rule_rows)
        reviewed = sum(key in (row.get("reviewed_categories") or ()) for row in data.rule_rows)
        rows.append({
            "Category": (item or {}).get("name", key), "Key": key,
            "Type": "Company policy (not a service pain point)" if key in policy else "Service pain point",
            ASSIGNMENT_COLUMN: rule, "Share of classified records": f"{rule / classified:.1%}" if classified else "-",
            REVIEWED_COLUMN: reviewed,
        })
    return pd.DataFrame(rows, columns=["Category", "Key", "Type", ASSIGNMENT_COLUMN, "Share of classified records", REVIEWED_COLUMN])


def classification_reconciliation(data: DashboardData) -> pd.DataFrame:
    """Every displayed classification count, recomputed from the output rows and set against the run summary (checkpoint)."""
    run, per = data.rule_checkpoint, data.rule_checkpoint.get("per_category") or {}
    status = status_counts(data)
    classified_rows = [row for row in data.rule_rows if row.get("classification_status") == "classified"]
    checks: list[tuple[str, Any, Any]] = [
        ("In-scope records (rows in the output)", len(data.rule_rows), run.get("eligible_record_count")),
        ("Processed", len(data.rule_rows), run.get("successfully_processed_count")),
        ("Classified", status["classified"], run.get("classified_count")),
        ("Ambiguous", status["ambiguous"], run.get("ambiguous_count")),
        ("Unmatched", status["unmatched"], run.get("unmatched_count")),
        ("Failed", status["failed"], run.get("failed_count")),
        ("Classified + ambiguous + unmatched + failed", sum(status[s] for s in STATUS_ORDER), run.get("eligible_record_count")),
    ]
    for key, item in data.rule_categories.items():
        checks.append((f"Rule-based assignments: {(item or {}).get('name', key)}",
                       sum(key in (row.get("categories") or ()) for row in data.rule_rows), (per.get(key) or {}).get("classified")))
    checks += [
        ("All rule-based assignments", sum(len(row.get("categories") or ()) for row in data.rule_rows),
         sum(int((item or {}).get("classified") or 0) for item in per.values())),
        ("Classified records with two or more categories", sum(len(row.get("categories") or ()) >= 2 for row in classified_rows),
         run.get("multi_category_count")),
        ("Records with a rule-based category that are not classified", sum(bool(row.get("categories")) for row in data.rule_rows
                                                                             if row.get("classification_status") != "classified"), 0),
    ]
    return pd.DataFrame([{"Count": name, "From the output rows": shown, "Run summary": expected, "Match": shown == expected}
                         for name, shown, expected in checks])


def labels_per_classified_record(data: DashboardData) -> pd.DataFrame:
    """How many rule-based categories each classified record carries."""
    counts: dict[int, int] = {}
    for row in data.rule_rows:
        if row.get("classification_status") == "classified":
            n = len(row.get("categories") or ())
            counts[n] = counts.get(n, 0) + 1
    return pd.DataFrame([{"Categories on the record": n, "Classified records": counts[n]} for n in sorted(counts)])


def _excerpt_around(text: str, phrase: str, width: int = 140) -> str:
    position = text.find(phrase) if phrase else -1
    if position < 0:
        return text[: 2 * width] + (" ..." if len(text) > 2 * width else "")
    start, end = max(0, position - width), min(len(text), position + len(phrase) + width)
    return ("... " if start else "") + text[start:end] + (" ..." if end < len(text) else "")


def processed_evidence(data: DashboardData, *, category: str | None = None, status: str | None = None,
                       source: str | None = None, limit: int = 200) -> tuple[int, pd.DataFrame]:
    """Processed records with their evidence, in Evidence ID order: the number that match the filters and the first `limit` of them.

    Text is the stored masked text; callers must still apply name masking before showing it.
    """
    matched = [row for row in sorted(data.rule_rows, key=lambda r: str(r.get("evidence_id")))
               if (category is None or category in (row.get("categories") or ()))
               and (status is None or row.get("classification_status") == status)
               and (source is None or row.get("source") == source)]
    rows = []
    for row in matched[:limit]:
        evidence = row.get("evidence") or ()
        rules: dict[str, str] = {}
        for item in evidence:
            if category is None or item.get("category") == category:
                rules.setdefault(str(item.get("rule_id")), str(item.get("outcome")))
        supporting = next((e for e in evidence if e.get("outcome") == "supports" and (category is None or e.get("category") == category)), None)
        phrase = str((supporting or (evidence[0] if evidence else {})).get("matched_phrase") or "")
        evidence_id = str(row.get("evidence_id"))
        rows.append({
            "Evidence ID": evidence_id, "Source": str(row.get("source")), "Dataset": dataset_of(data, evidence_id),
            "Rating": row.get("rating"), "Rule status": row.get("classification_status"),
            "Rule-based categories": ", ".join(row.get("categories") or ()) or "none",
            "Matched rule IDs": ", ".join(r if o == "supports" else f"{r} ({o.replace('_', ' ')})" for r, o in rules.items()) or "none",
            "Disposition": str(row.get("disposition")).replace("_", " "),
            "Decided by": {"rule": "rules", REVIEWED_SOURCE: "Claude-reviewed (not human-validated)", QUEUE_SOURCE: "human review queue (unresolved)"}
                          .get(str(row.get("label_source")), str(row.get("label_source"))),
            "Claude-reviewed categories": ", ".join(row.get("reviewed_categories") or ()) or "-",
            "Masked excerpt": _excerpt_around(data.processed_texts.get(evidence_id, ""), phrase),
        })
    return len(matched), pd.DataFrame(rows)


def keyword_export_summary(data: DashboardData) -> dict[str, Any]:
    """What the stored historical keyword export holds, read from the export itself (nothing recomputed)."""
    ids: set[str] = set()
    sources: dict[str, int] = {}
    for theme in data.themes:
        theme_ids = {str(i) for i in theme.get("evidence_ids") or ()}
        ids |= theme_ids
    texts = indexed_rows(data.prepared)
    for evidence_id in ids:
        source = str((texts.get(evidence_id) or {}).get("source", "not in the prepared file"))
        sources[source] = sources.get(source, 0) + 1
    in_scope = {str(row.get("evidence_id")) for row in data.rule_rows}
    return {"themes": len(data.themes), "sum_of_theme_counts": sum(int(t.get("supporting_review_count") or 0) for t in data.themes),
            "unique_reviews": len(ids), "unique_reviews_by_source": dict(sorted(sources.items(), key=lambda kv: -kv[1])),
            "unique_reviews_in_classification_scope": len(ids & in_scope)}


def input_by_file(data: DashboardData) -> pd.DataFrame:
    """Processed reviews per raw file, with how the file was obtained and the final disposition of each review."""
    excluded = non_service_categories(data)
    counts: dict[tuple[str, str], dict[str, int]] = {}
    for row in data.rule_rows:
        key = (data.raw_paths.get(str(row.get("evidence_id")), "not traced"), str(row.get("source")))
        item = counts.setdefault(key, {})
        disposition = str(row.get("disposition"))
        bucket = disposition if disposition in ("pain_point", "company_policy_concern", "review_needed") else "other"
        item[bucket] = item.get(bucket, 0) + 1
        item["processed"] = item.get("processed", 0) + 1
        item["reviewed"] = item.get("reviewed", 0) + (row.get("label_source") == REVIEWED_SOURCE)
        item["rule_classified"] = item.get("rule_classified", 0) + bool(set(row.get("categories") or ()) - excluded)
    rows = []
    for (path, source), item in sorted(counts.items()):
        folder = Path(path).parent.name
        rows.append({
            "How it was obtained": COLLECTION_GROUPS.get(folder, "Unknown"), "Source": source, "Raw file": path,
            "Processed": item["processed"], "Service pain point": item.get("pain_point", 0), "of which rule-based": item["rule_classified"],
            "Company policy": item.get("company_policy_concern", 0), "Other dispositions": item.get("other", 0),
            "Human review queue": item.get("review_needed", 0), "Claude-reviewed records": item["reviewed"],
        })
    return pd.DataFrame(rows)


def unresolved_by_rating(data: DashboardData) -> pd.DataFrame:
    """Ambiguous and no-matching-rule reviews per star-rating band, from the stored results."""
    bands = ["1-2 stars", "3 stars", "4-5 stars", "No rating"]
    counts = {status: dict.fromkeys(bands, 0) for status in ("ambiguous", "unmatched")}
    for row in data.rule_rows:
        status = row.get("classification_status")
        if status in counts:
            rating = row.get("rating")
            band = "No rating" if rating is None else "1-2 stars" if float(rating) <= 2 else "3 stars" if float(rating) < 4 else "4-5 stars"
            counts[status][band] += 1
    return pd.DataFrame([{"Star rating": b, "No matching rule": counts["unmatched"][b], "Ambiguous": counts["ambiguous"][b]} for b in bands])


def unresolved_reasons(data: DashboardData) -> pd.DataFrame:
    """Distinct reviews per reason, for reviews with no matching rule and ambiguous reviews (not reason mentions)."""
    labels = {"unmatched": "No matching rule", "ambiguous": "Ambiguous"}
    totals: dict[str, int] = {}
    counts: dict[tuple[str, str], int] = {}
    for row in data.rule_rows:
        status = row.get("classification_status")
        if status not in labels:
            continue
        totals[status] = totals.get(status, 0) + 1
        for reason in {str(r).split(":")[0] for r in row.get("reasons") or ()}:
            counts[(status, reason)] = counts.get((status, reason), 0) + 1
    rows = [{"Result": labels[status], "Reason": reason.replace("_", " "), "Reviews": n, "Reviews with this result": totals[status]}
            for (status, reason), n in sorted(counts.items(), key=lambda kv: (list(labels).index(kv[0][0]), -kv[1]))]
    return pd.DataFrame(rows, columns=["Result", "Reason", "Reviews", "Reviews with this result"])


def opportunity_scores(data: DashboardData) -> dict[str, dict[str, Any]]:
    """Per pain-point category, an unvalidated evidence indicator computed from the stored rule results only.

    reach_index      = reviews classified in the category / reviews classified in the largest category
    low_rating_share = of those reviews that carry a star rating, the share rated 1 or 2
    score            = 100 x (0.5 x reach_index + 0.5 x low_rating_share)

    The inputs are rule-based predictions with unknown accuracy, so this is not a validated opportunity score
    and is not used to rank opportunities.
    """
    stats: dict[str, dict[str, Any]] = {}
    for category in service_categories(data):  # company policy is not a service pain point
        matched = [row for row in data.rule_rows if category in (row.get("categories") or ())]
        rated = [float(row["rating"]) for row in matched if row.get("rating") is not None]
        stats[category] = {"matched": len(matched), "rated": len(rated), "low_rated": sum(1 for r in rated if r <= 2),
                           "sources": len({row.get("source") for row in matched})}
    largest = max((item["matched"] for item in stats.values()), default=0)
    for item in stats.values():
        item["reach_index"] = item["matched"] / largest if largest else 0.0
        item["low_rating_share"] = item["low_rated"] / item["rated"] if item["rated"] else 0.0
        item["score"] = round(100 * sum(weight * item[name] for name, weight in OPPORTUNITY_SCORE_WEIGHTS.items()), 1)
    return stats


def search_reviews(
    data: DashboardData,
    *,
    query: str = "",
    source: str = "All sources",
    rating: str = "All ratings",
) -> pd.DataFrame:
    frame = data.safe_reviews.copy()
    if frame.empty:
        return frame
    if source != "All sources":
        frame = frame[frame["source"].astype(str) == source]
    if rating != "All ratings":
        frame = frame[pd.to_numeric(frame["rating"], errors="coerce").astype("Int64").astype(str) == rating]
    if query.strip():
        needle = query.casefold()
        frame = frame[frame["text_masked"].astype(str).str.casefold().str.contains(needle, na=False)]
    return frame


def local_evidence_search(data: DashboardData, terms: Iterable[str], limit: int = 8) -> pd.DataFrame:
    frame = data.safe_reviews.copy()
    if frame.empty:
        return frame
    terms = [term.casefold().strip() for term in terms if term.strip()]
    if not terms:
        return pd.DataFrame(columns=frame.columns)
    text = frame["text_masked"].astype(str).str.casefold()
    mask = text.apply(lambda value: any(term in value for term in terms))
    result = frame[mask].copy()
    result["match_terms"] = result["text_masked"].astype(str).apply(
        lambda value: ", ".join(term for term in terms if term in value.casefold())
    )
    return result.head(limit)


def rule_examples(data: DashboardData, category: str, limit: int = 3) -> list[dict[str, Any]]:
    """Traceable examples of a category, shown only from the privacy-safe browse set.

    Taken in Evidence ID order (an opaque hash), so they are not picked for effect.
    """
    texts = indexed_rows(data.safe_reviews)
    found: list[dict[str, Any]] = []
    for row in sorted(data.rule_rows, key=lambda r: str(r.get("evidence_id"))):
        if category not in (row.get("categories") or ()) or row.get("requires_review"):
            continue
        safe = texts.get(str(row["evidence_id"]))
        match = next((e for e in row.get("evidence") or () if e.get("category") == category and e.get("outcome") == "supports"), None)
        if not safe or match is None:
            continue
        text, phrase = str(safe.get("text_masked") or ""), str(match.get("matched_phrase") or "")
        position = text.find(phrase)
        if not phrase or position < 0:
            continue  # an example must be traceable to the exact wording
        start, end = max(0, position - 140), min(len(text), position + len(phrase) + 140)
        found.append({
            "evidence_id": row["evidence_id"], "source": safe.get("source", ""), "rating": row.get("rating"), "rule_id": match.get("rule_id"),
            "matched_phrase": phrase, "excerpt": ("... " if start else "") + text[start:end] + (" ..." if end < len(text) else ""),
        })
        if len(found) >= limit:
            break
    return found


def rule_breakdown(data: DashboardData, field_name: str) -> pd.DataFrame:
    """Classified reviews per category and value of one dataset field."""
    rows = []
    for category, item in service_categories(data).items():  # company policy is reported apart
        counts: dict[str, int] = {}
        for row in data.rule_rows:
            if category in (row.get("categories") or ()):
                value = row.get(field_name)
                if field_name == "rating":
                    value = "not stated" if value is None else f"{int(float(value))} star"
                key = str(value or "not stated")
                counts[key] = counts.get(key, 0) + 1
        rows.append({"Pain point": item["name"], **{key: counts[key] for key in sorted(counts)}})
    frame = pd.DataFrame(rows).fillna(0)
    return frame.astype({column: int for column in frame.columns if column != "Pain point"})


def output_status(data: DashboardData) -> dict[str, str]:
    return {
        "classification": f"local rule-based classification: {data.rule_status.get('label', 'Unknown')}",
        "themes": "historical exploratory keyword export (26 Nov 2026) kept apart; the nine rule categories are the current findings",
        "opportunities": "opportunity hypotheses with an unvalidated evidence indicator; not scored or ranked",
        "ask_engine": "local evidence search only; no LLM calls",
    }
