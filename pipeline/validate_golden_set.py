"""Validate the approved human-labelled golden set without external calls.

The validator reads the golden CSV and the existing masked evaluation sample,
but never prints or transmits review text. Reports contain only Evidence IDs,
field names, labels, source names, and validation metadata.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

from pipeline.evaluation import load_codebook, validate_human_label_rows
from pipeline.privacy import contains_detectable_pii
from pipeline.validate import ALLOWED_UNCERTAINTY_FLAGS, EVIDENCE_ID_RE


ROOT = Path(__file__).resolve().parents[1]
EVALUATION_DIR = ROOT / "data" / "evaluation"
DEFAULT_GOLDEN_PATH = EVALUATION_DIR / "golden_set_human_labels.csv"
DEFAULT_SAMPLE_PATH = EVALUATION_DIR / "evaluation_sample.csv"
DEFAULT_METADATA_PATH = EVALUATION_DIR / "golden_set_metadata.json"
DEFAULT_SCHEMA_PATH = EVALUATION_DIR / "evaluation_label_schema.json"
DEFAULT_PRIVACY_PATH = EVALUATION_DIR / "privacy_review_report.json"
DEFAULT_REPORT_PATH = EVALUATION_DIR / "golden_set_validation_report.json"

EXPECTED_REVIEW_NUMBERS = set(range(1, 33)) | {100}
EXPECTED_SOURCE_COUNTS = {"apple_store": 9, "google_play": 23, "trustpilot": 1}
REQUIRED_FIXED_COLUMNS = {"review_number", "evidence_id", "source", "text_masked"}
REQUIRED_ANNOTATION_COLUMNS = (
    "supporting_evidence_excerpt",
    "confidence",
    "uncertainty_flags",
)


def _read_csv(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    """Read CSV headers with BOM tolerance and preserve cell values exactly."""
    if not path.exists():
        raise FileNotFoundError(f"{path.name} is not in this copy of the project. It is private local data, excluded from the public "
                                f"repository (README: 'Data not included in this repository'). Expected at: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = [str(name or "").lstrip("\ufeff") for name in (reader.fieldnames or [])]
        rows = []
        for row in reader:
            rows.append(
                {
                    str(key or "").lstrip("\ufeff"): str(value or "")
                    for key, value in row.items()
                }
            )
    return rows, fieldnames


def _read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return value


def _split_multi(value: str) -> list[str]:
    return [part.strip() for part in value.split("|") if part.strip()]


def _review_number(row: dict[str, str]) -> int | None:
    value = row.get("review_number", "").strip()
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _record_integrity(rows: list[dict[str, str]]) -> dict[str, Any]:
    evidence_ids = [row.get("evidence_id", "").strip() for row in rows]
    duplicate_ids = [
        evidence_id
        for evidence_id, count in Counter(evidence_ids).items()
        if evidence_id and count > 1
    ]
    missing_ids = [str(index + 1) for index, evidence_id in enumerate(evidence_ids) if not evidence_id]
    malformed_ids = [
        evidence_id
        for evidence_id in evidence_ids
        if evidence_id and not EVIDENCE_ID_RE.fullmatch(evidence_id)
    ]
    review_numbers = [_review_number(row) for row in rows]
    malformed_review_numbers = [
        str(index + 1) for index, number in enumerate(review_numbers) if number is None
    ]
    actual_numbers = {number for number in review_numbers if number is not None}
    source_counts = dict(Counter(row.get("source", "").strip() for row in rows))
    return {
        "record_count": len(rows),
        "expected_record_count": 33,
        "record_count_valid": len(rows) == 33,
        "missing_evidence_ids": missing_ids,
        "malformed_evidence_ids": malformed_ids,
        "duplicate_evidence_ids": duplicate_ids,
        "evidence_ids_valid": not missing_ids and not malformed_ids and not duplicate_ids,
        "review_numbers": [number for number in review_numbers if number is not None],
        "malformed_review_numbers": malformed_review_numbers,
        "review_selection_valid": actual_numbers == EXPECTED_REVIEW_NUMBERS
        and len(review_numbers) == len(EXPECTED_REVIEW_NUMBERS)
        and not malformed_review_numbers,
        "source_counts": source_counts,
        "expected_source_counts": EXPECTED_SOURCE_COUNTS,
        "source_distribution_valid": source_counts == EXPECTED_SOURCE_COUNTS,
    }


def _source_integrity(
    golden_rows: list[dict[str, str]],
    sample_rows: list[dict[str, str]],
) -> dict[str, Any]:
    sample_by_id: dict[str, dict[str, str]] = {}
    duplicate_sample_ids: list[str] = []
    for row in sample_rows:
        evidence_id = row.get("evidence_id", "").strip()
        if evidence_id in sample_by_id:
            duplicate_sample_ids.append(evidence_id)
        sample_by_id[evidence_id] = row

    missing_from_sample: list[str] = []
    source_mismatches: list[dict[str, str]] = []
    text_mismatches: list[str] = []
    for row in golden_rows:
        evidence_id = row.get("evidence_id", "").strip()
        sample_row = sample_by_id.get(evidence_id)
        if sample_row is None:
            missing_from_sample.append(evidence_id)
            continue
        if row.get("source", "").strip() != sample_row.get("source", "").strip():
            source_mismatches.append(
                {
                    "evidence_id": evidence_id,
                    "golden_source": row.get("source", "").strip(),
                    "sample_source": sample_row.get("source", "").strip(),
                }
            )
        if row.get("text_masked", "") != sample_row.get("text_masked", ""):
            text_mismatches.append(evidence_id)
    return {
        "sample_record_count": len(sample_rows),
        "duplicate_sample_evidence_ids": duplicate_sample_ids,
        "golden_ids_missing_from_sample": missing_from_sample,
        "source_mismatches": source_mismatches,
        "masked_text_mismatches": text_mismatches,
        "all_records_match_sample": not (
            duplicate_sample_ids or missing_from_sample or source_mismatches or text_mismatches
        ),
    }


def _schema_conflicts(codebook: dict[str, Any], evaluation_schema: dict[str, Any]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    codebook_dimensions = codebook.get("dimensions") or {}
    schema_dimensions = evaluation_schema.get("dimensions") or {}
    if set(codebook_dimensions) != set(schema_dimensions):
        conflicts.append(
            {
                "field": "dimensions",
                "codebook_only": sorted(set(codebook_dimensions) - set(schema_dimensions)),
                "schema_only": sorted(set(schema_dimensions) - set(codebook_dimensions)),
            }
        )
    for dimension in sorted(set(codebook_dimensions) & set(schema_dimensions)):
        codebook_definition = codebook_dimensions[dimension]
        schema_definition = schema_dimensions[dimension]
        if codebook_definition.get("type") != schema_definition.get("type"):
            conflicts.append(
                {
                    "field": dimension,
                    "reason": "type_mismatch",
                    "codebook_type": codebook_definition.get("type"),
                    "schema_type": schema_definition.get("type"),
                }
            )
        codebook_labels = set((codebook_definition.get("allowed_labels") or {}).keys())
        schema_labels = set(schema_definition.get("allowed_labels") or [])
        if codebook_labels != schema_labels:
            conflicts.append(
                {
                    "field": dimension,
                    "reason": "allowed_labels_mismatch",
                    "codebook_only": sorted(codebook_labels - schema_labels),
                    "schema_only": sorted(schema_labels - codebook_labels),
                }
            )
    codebook_flags = set(ALLOWED_UNCERTAINTY_FLAGS)
    schema_flags = set(evaluation_schema.get("uncertainty_flags") or [])
    if codebook_flags != schema_flags:
        conflicts.append(
            {
                "field": "uncertainty_flags",
                "reason": "allowed_flags_mismatch",
                "validator_only": sorted(codebook_flags - schema_flags),
                "schema_only": sorted(schema_flags - codebook_flags),
            }
        )
    return conflicts


def _annotation_quality(
    golden_rows: list[dict[str, str]],
    sample_rows: list[dict[str, str]],
    codebook: dict[str, Any],
) -> dict[str, Any]:
    sample_by_id = {row.get("evidence_id", "").strip(): row for row in sample_rows}
    reference_rows = [
        {
            "evidence_id": row.get("evidence_id", "").strip(),
            "source": row.get("source", "").strip(),
            "text_masked": sample_by_id.get(row.get("evidence_id", "").strip(), {}).get(
                "text_masked", row.get("text_masked", "")
            ),
        }
        for row in golden_rows
    ]
    label_validation = validate_human_label_rows(golden_rows, reference_rows, codebook)
    dimensions = codebook.get("dimensions") or {}
    required_fields = tuple(dimensions) + REQUIRED_ANNOTATION_COLUMNS
    missing_annotation_fields: list[dict[str, str]] = []
    duplicate_multi_labels: list[dict[str, str]] = []
    for row in golden_rows:
        evidence_id = row.get("evidence_id", "").strip()
        for field in required_fields:
            if not row.get(field, "").strip():
                missing_annotation_fields.append({"evidence_id": evidence_id, "field": field})
        for field, definition in dimensions.items():
            if definition.get("type") != "multi":
                continue
            values = _split_multi(row.get(field, ""))
            if len(values) != len(set(values)):
                duplicate_multi_labels.append({"evidence_id": evidence_id, "field": field})

    invalid_labels = [
        issue
        for issue in label_validation["issues"]
        if ":label_not_allowed" in issue
    ]
    confidence_issues = [
        issue
        for issue in label_validation["issues"]
        if ":confidence_" in issue
    ]
    excerpt_issues = [
        issue
        for issue in label_validation["issues"]
        if ":excerpt_" in issue
    ]
    uncertainty_issues = [
        issue
        for issue in label_validation["issues"]
        if ":uncertainty_" in issue
    ]
    return {
        "label_validation_issues": label_validation["issues"],
        "invalid_labels": invalid_labels,
        "missing_annotation_fields": missing_annotation_fields,
        "duplicate_multi_labels": duplicate_multi_labels,
        "confidence_issues": confidence_issues,
        "supporting_excerpt_issues": excerpt_issues,
        "uncertainty_flag_issues": uncertainty_issues,
        "annotation_quality_valid": not (
            label_validation["issues"] or missing_annotation_fields or duplicate_multi_labels
        ),
    }


def _privacy_checks(golden_rows: list[dict[str, str]], metadata: dict[str, Any]) -> dict[str, Any]:
    warnings: list[dict[str, str]] = []
    review8_rows = [row for row in golden_rows if _review_number(row) == 8]
    for row in review8_rows:
        warnings.append(
            {
                "review_number": "8",
                "evidence_id": row.get("evidence_id", "").strip(),
                "source": row.get("source", "").strip(),
                "reason": "manual_privacy_review_required; do not transmit unredacted source text",
            }
        )
    residual_text_ids = [
        row.get("evidence_id", "").strip()
        for row in golden_rows
        if contains_detectable_pii(row.get("text_masked", ""))
    ]
    residual_excerpt_ids = [
        row.get("evidence_id", "").strip()
        for row in golden_rows
        if contains_detectable_pii(row.get("supporting_evidence_excerpt", ""))
    ]
    metadata_note_present = "Review 8" in str(metadata.get("privacy_note", ""))
    return {
        "privacy_warnings": warnings,
        "review8_warning_present": bool(warnings),
        "metadata_privacy_note_present": metadata_note_present,
        "residual_detectable_pii_in_text_ids": residual_text_ids,
        "residual_detectable_pii_in_excerpt_ids": residual_excerpt_ids,
        "privacy_content_check_valid": not residual_text_ids and not residual_excerpt_ids,
    }


def validate_golden_set_data(
    golden_rows: list[dict[str, str]],
    sample_rows: list[dict[str, str]],
    metadata: dict[str, Any],
    evaluation_schema: dict[str, Any],
    privacy_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate loaded golden-set data and return a non-sensitive report."""
    record_integrity = _record_integrity(golden_rows)
    source_integrity = _source_integrity(golden_rows, sample_rows)
    codebook = load_codebook()
    conflicts = _schema_conflicts(codebook, evaluation_schema)
    annotation_quality = _annotation_quality(golden_rows, sample_rows, codebook)
    privacy = _privacy_checks(golden_rows, metadata)
    missing_label_fields = [
        item
        for item in annotation_quality["missing_annotation_fields"]
        if item["field"] in (codebook.get("dimensions") or {})
    ]

    metadata_validation = metadata.get("validation") or {}
    metadata_checks_valid = (
        metadata.get("record_count") == 33
        and metadata.get("selection") == "Reviews 1–32 plus Review 100"
        and metadata.get("source_counts") == EXPECTED_SOURCE_COUNTS
        and all(metadata_validation.get(key) is True for key in (
            "record_count_33",
            "review_numbers_1_to_32_plus_100",
            "evidence_ids_match_original_sample",
            "sources_match_original_sample",
            "review_text_matches_original_sample",
            "unique_evidence_ids",
            "all_approved_status",
        ))
    )
    privacy_report_count_valid = privacy_report is None or privacy_report.get("review_required_records") == 54

    passed_checks: list[str] = []
    failed_checks: list[str] = []

    def add_check(name: str, passed: bool) -> None:
        (passed_checks if passed else failed_checks).append(name)

    add_check("record_count", record_integrity["record_count_valid"])
    add_check("evidence_ids", record_integrity["evidence_ids_valid"])
    add_check("review_selection", record_integrity["review_selection_valid"])
    add_check("source_distribution", record_integrity["source_distribution_valid"])
    add_check("source_match_against_evaluation_sample", source_integrity["all_records_match_sample"])
    add_check("golden_metadata", metadata_checks_valid)
    add_check("codebook_schema_consistency", not conflicts)
    add_check("codebook_labels", not annotation_quality["invalid_labels"] and not missing_label_fields)
    add_check("multi_label_format", not annotation_quality["duplicate_multi_labels"])
    add_check("annotation_completeness", not annotation_quality["missing_annotation_fields"])
    add_check("confidence", not annotation_quality["confidence_issues"])
    add_check("supporting_excerpts", not annotation_quality["supporting_excerpt_issues"])
    add_check("uncertainty_flags", not annotation_quality["uncertainty_flag_issues"])
    add_check("annotation_quality", annotation_quality["annotation_quality_valid"])
    add_check("privacy_content", privacy["privacy_content_check_valid"])
    add_check("privacy_review_manifest_count", privacy_report_count_valid)

    warnings = privacy["privacy_warnings"]
    overall_status = "failed" if failed_checks else "passed_with_warnings" if warnings else "passed"
    return {
        "report_type": "golden_set_validation",
        "overall_validation_status": overall_status,
        "total_records": len(golden_rows),
        "passed_checks": passed_checks,
        "failed_checks": failed_checks,
        "warnings": warnings,
        "summary": {
            "passed_check_count": len(passed_checks),
            "failed_check_count": len(failed_checks),
            "warning_count": len(warnings),
        },
        "record_integrity": record_integrity,
        "source_integrity": source_integrity,
        "codebook_conflicts": conflicts,
        "invalid_labels": annotation_quality["invalid_labels"],
        "missing_label_fields": missing_label_fields,
        "annotation_quality": annotation_quality,
        "evidence_id_mismatches": {
            "golden_ids_missing_from_sample": source_integrity["golden_ids_missing_from_sample"],
            "duplicate_golden_ids": record_integrity["duplicate_evidence_ids"],
            "malformed_golden_ids": record_integrity["malformed_evidence_ids"],
        },
        "source_mismatches": source_integrity["source_mismatches"],
        "privacy_warnings": warnings,
        "privacy": privacy,
        "metadata_check": {
            "valid": metadata_checks_valid,
            "privacy_report_count_valid": privacy_report_count_valid,
        },
        "ai_classification_performed": False,
        "groq_calls_made": False,
    }


def validate_golden_set_files(
    *,
    golden_path: Path = DEFAULT_GOLDEN_PATH,
    sample_path: Path = DEFAULT_SAMPLE_PATH,
    metadata_path: Path = DEFAULT_METADATA_PATH,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
    privacy_path: Path = DEFAULT_PRIVACY_PATH,
) -> dict[str, Any]:
    golden_rows, golden_columns = _read_csv(golden_path)
    sample_rows, sample_columns = _read_csv(sample_path)
    metadata = _read_json(metadata_path)
    evaluation_schema = _read_json(schema_path)
    privacy_report = _read_json(privacy_path) if privacy_path.exists() else None
    report = validate_golden_set_data(
        golden_rows,
        sample_rows,
        metadata,
        evaluation_schema,
        privacy_report,
    )
    report["file_schema"] = {
        "golden_missing_required_columns": sorted(REQUIRED_FIXED_COLUMNS - set(golden_columns)),
        "golden_annotation_columns_present": sorted(
            set(golden_columns) & set(REQUIRED_ANNOTATION_COLUMNS)
        ),
        "sample_has_evidence_id_source_text": {
            field: field in sample_columns for field in ("evidence_id", "source", "text_masked")
        },
    }
    required_columns_valid = not report["file_schema"]["golden_missing_required_columns"] and all(
        report["file_schema"]["sample_has_evidence_id_source_text"].values()
    )
    if not required_columns_valid:
        report["failed_checks"].append("file_schema")
        report["summary"]["failed_check_count"] += 1
        report["overall_validation_status"] = "failed"
    else:
        report["passed_checks"].append("file_schema")
        report["summary"]["passed_check_count"] += 1
    return report


def write_report(report: dict[str, Any], path: Path = DEFAULT_REPORT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate the approved golden set")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN_PATH)
    parser.add_argument("--sample", type=Path, default=DEFAULT_SAMPLE_PATH)
    parser.add_argument("--metadata", type=Path, default=DEFAULT_METADATA_PATH)
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA_PATH)
    parser.add_argument("--privacy-report", type=Path, default=DEFAULT_PRIVACY_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT_PATH)
    args = parser.parse_args()
    report = validate_golden_set_files(
        golden_path=args.golden,
        sample_path=args.sample,
        metadata_path=args.metadata,
        schema_path=args.schema,
        privacy_path=args.privacy_report,
    )
    write_report(report, args.output)
    print(f"Golden-set records: {report['total_records']}")
    print(f"Overall validation status: {report['overall_validation_status']}")
    print(f"Failed checks: {report['summary']['failed_check_count']}")
    print(f"Warnings: {report['summary']['warning_count']}")
    if report["overall_validation_status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
