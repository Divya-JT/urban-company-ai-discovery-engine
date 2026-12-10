"""Deterministic validation for prepared records and AI responses."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from typing import Any

from pipeline.privacy import contains_detectable_pii

STATUS = "not_started"
EVIDENCE_ID_RE = re.compile(r"^ev_[0-9a-f]{32}$")
ALLOWED_DUPLICATE_STATUSES = {"retained", "duplicate_candidate", "excluded_confirmed_duplicate", "review_required"}
ALLOWED_PRIVACY_STATUSES = {"safe", "masked", "review_required"}
ALLOWED_UNCERTAINTY_FLAGS = {
    "not_stated",
    "ambiguous",
    "quote_unverified",
    "unsupported_inference",
    "multiple_stages",
    "source_context_only",
}


def validate_prepared_record(record: dict[str, Any]) -> list[str]:
    """Return validation issues for one masked Stage 1 record."""
    issues: list[str] = []
    required = (
        "evidence_id",
        "source",
        "record_type",
        "raw_relative_path",
        "source_record_id",
        "text_masked",
        "privacy_status",
        "privacy_review_required",
        "privacy_direct_detected",
    )
    for field in required:
        if field not in record or record[field] in (None, ""):
            issues.append(f"missing:{field}")
    evidence_id = record.get("evidence_id")
    if evidence_id and not EVIDENCE_ID_RE.fullmatch(str(evidence_id)):
        issues.append("invalid:evidence_id")
    if record.get("duplicate_status") not in ALLOWED_DUPLICATE_STATUSES:
        issues.append("invalid:duplicate_status")
    if record.get("record_type") not in {"customer_review", "web_page"}:
        issues.append("invalid:record_type")
    privacy_status = record.get("privacy_status")
    if privacy_status not in ALLOWED_PRIVACY_STATUSES:
        issues.append("invalid:privacy_status")
    review_required = record.get("privacy_review_required")
    if not isinstance(review_required, bool):
        issues.append("invalid:privacy_review_required")
    elif privacy_status == "review_required" and review_required is not True:
        issues.append("privacy:review_status_flag_mismatch")
    elif privacy_status in {"safe", "masked"} and review_required is not False:
        issues.append("privacy:review_status_flag_mismatch")
    if privacy_status == "review_required" and not record.get("privacy_review_reasons"):
        issues.append("privacy:missing_review_reason")
    direct_detected = record.get("privacy_direct_detected")
    if not isinstance(direct_detected, bool):
        issues.append("invalid:privacy_direct_detected")
    if privacy_status == "safe" and (
        record.get("pii_detected") or direct_detected or record.get("pii_categories")
    ):
        issues.append("privacy:safe_status_has_detected_pii")
    if privacy_status == "masked" and not direct_detected:
        issues.append("privacy:masked_status_without_detected_pii")
    if contains_detectable_pii(record.get("text_masked", "")):
        issues.append("privacy:detectable_pii_in_masked_text")
    if record.get("is_customer_review") is True and record.get("record_type") != "customer_review":
        issues.append("classification:page_marked_as_customer_review")
    if record.get("is_customer_review") is False and record.get("record_type") == "customer_review":
        issues.append("classification:review_marked_as_non_review")
    return issues


def validate_prepared_records(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Validate prepared records and return counts without changing records."""
    record_list = list(records)
    evidence_id_counts = Counter(str(record.get("evidence_id", "")) for record in record_list)
    duplicate_evidence_ids = [
        evidence_id
        for evidence_id, count in evidence_id_counts.items()
        if evidence_id and count > 1
    ]
    total = 0
    valid = 0
    issues_by_record: dict[str, list[str]] = {}
    for record in record_list:
        total += 1
        evidence_id = str(record.get("evidence_id", ""))
        issues = validate_prepared_record(record)
        if evidence_id in duplicate_evidence_ids:
            issues.append("identity:duplicate_evidence_id")
        if issues:
            issues_by_record[evidence_id] = issues
        else:
            valid += 1
    return {
        "total_records": total,
        "valid_records": valid,
        "invalid_records": total - valid,
        "unique_evidence_ids": len(evidence_id_counts),
        "duplicate_evidence_ids": duplicate_evidence_ids,
        "issues_by_record": issues_by_record,
    }


def _allowed_labels(codebook: dict[str, Any], dimension: str) -> set[str]:
    field = codebook.get("dimensions", {}).get(dimension, {})
    return set((field.get("allowed_labels") or {}).keys())


def validate_codebook_labels(labels: dict[str, Any], codebook: dict[str, Any]) -> list[str]:
    """Validate model labels against the existing YAML codebook."""
    issues: list[str] = []
    dimensions = codebook.get("dimensions", {})
    for dimension in dimensions:
        if dimension not in labels:
            issues.append(f"missing_dimension:{dimension}")
    for dimension, value in labels.items():
        if dimension not in dimensions:
            issues.append(f"unknown_dimension:{dimension}")
            continue
        allowed = _allowed_labels(codebook, dimension)
        field_type = dimensions[dimension].get("type")
        if field_type == "multi":
            if not isinstance(value, list) or not value:
                issues.append(f"invalid_multi:{dimension}")
            elif any(item not in allowed for item in value):
                issues.append(f"invalid_label:{dimension}")
        elif field_type == "single":
            if value not in allowed:
                issues.append(f"invalid_label:{dimension}")
        elif field_type == "text":
            if not isinstance(value, str) or not value.strip():
                issues.append(f"invalid_text:{dimension}")
    return issues


def validate_classification_result(
    result: Any,
    masked_text: str,
    codebook: dict[str, Any],
    *,
    expected_evidence_id: str | None = None,
) -> list[str]:
    """Validate an already parsed Pydantic result without calling a provider."""
    issues: list[str] = []
    evidence_id = getattr(result, "evidence_id", None)
    primary = getattr(result, "primary_journey_stage", None)
    secondary = getattr(result, "secondary_journey_stage", None)
    labels = getattr(result, "codebook_labels", {}) or {}
    if hasattr(labels, "model_dump"):
        labels = labels.model_dump(mode="json")
    if not isinstance(labels, dict):
        labels = {}
    if not labels:
        labels = getattr(result, "labels", {}) or {}
    if not primary:
        primary = labels.get("journey_stage")
    if secondary is None:
        secondary = labels.get("secondary_journey_stage")
    if not evidence_id or not EVIDENCE_ID_RE.fullmatch(str(evidence_id)):
        issues.append("invalid:evidence_id")
    if expected_evidence_id is not None and evidence_id != expected_evidence_id:
        issues.append("identity:evidence_id_mismatch")
    journey_labels = _allowed_labels(codebook, "journey_stage")
    if primary not in journey_labels:
        issues.append("invalid:primary_journey_stage")
    if secondary is not None and secondary not in journey_labels:
        issues.append("invalid:secondary_journey_stage")
    if secondary is not None and secondary == primary:
        issues.append("invalid:secondary_equals_primary")
    barrier_labels = _allowed_labels(codebook, "repeat_barrier")
    barriers = getattr(result, "pain_point_or_barrier", labels.get("repeat_barrier", [])) or []
    if any(value not in barrier_labels for value in barriers):
        issues.append("invalid:pain_point_or_barrier")
    sentiment_labels = _allowed_labels(codebook, "sentiment")
    sentiment = getattr(result, "sentiment", labels.get("sentiment"))
    if sentiment not in sentiment_labels:
        issues.append("invalid:sentiment")
    confidence = getattr(result, "confidence_level", None)
    if not isinstance(confidence, (float, int)) or not 0 <= confidence <= 1:
        issues.append("invalid:confidence_level")
    excerpt = getattr(result, "supporting_evidence_excerpt", None)
    if excerpt is None:
        excerpt = getattr(result, "evidence_quote", None)
    if excerpt and " ".join(str(excerpt).split()) not in " ".join(str(masked_text).split()):
        issues.append("evidence:excerpt_not_found_in_masked_text")
    if not excerpt and not getattr(result, "insufficient_evidence", False):
        issues.append("evidence:missing_excerpt_without_insufficient_flag")
    uncertainty_flags = getattr(result, "uncertainty_flags", []) or []
    if any(flag not in ALLOWED_UNCERTAINTY_FLAGS for flag in uncertainty_flags):
        issues.append("invalid:uncertainty_flags")
    issues.extend(validate_codebook_labels(labels, codebook))
    return issues


def main() -> None:
    print("Validation helpers are available; no records were processed.")


if __name__ == "__main__":
    main()
