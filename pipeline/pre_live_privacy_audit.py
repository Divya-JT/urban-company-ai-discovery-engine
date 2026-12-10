"""Audit the exact golden-set payload path without making provider calls."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from itertools import combinations
from pathlib import Path
from typing import Any

from pipeline.classify import _masked_input
from pipeline.evaluation import load_prepared_records
from pipeline.privacy import contains_detectable_pii, mask_pii
from pipeline.schemas import MaskedReviewInput
from pipeline.validate import validate_prepared_record
from pipeline.validate_golden_set import validate_golden_set_files


ROOT = Path(__file__).resolve().parents[1]
PREPARED_EVIDENCE_PATH = ROOT / "data" / "processed" / "prepared_evidence.jsonl"
REVIEW_NUMBER_EXCLUDED_FOR_PRIVACY = 8  # golden-set review 8: excluded for privacy
EVALUATION_DIR = ROOT / "data" / "evaluation"
AUDIT_REPORT_PATH = EVALUATION_DIR / "pre_live_privacy_audit.json"
FULL_CORPUS_PRIVACY_REPORT_PATH = ROOT / "data" / "processed" / "full_corpus_privacy_preflight.json"
FULL_CORPUS_PRIVACY_MANIFEST_PATH = ROOT / "data" / "processed" / "privacy_exclusion_manifest.json"
MANUAL_PRIVACY_BREAKDOWN_PATH = ROOT / "data" / "processed" / "manual_privacy_review_breakdown.json"
REVIEW_8_EVIDENCE_ID = "ev_f94731a2b5e6d156dfb1b0fbe2dbf40f"
ELIGIBLE_PROCESSING = "eligible_for_external_ai_processing"
EXCLUDED_PROCESSING = "excluded"
MANUAL_REVIEW_PROCESSING = "requires_manual_review"

FORBIDDEN_PAYLOAD_KEYS = {
    "raw_text",
    "text",
    "raw_relative_path",
    "source_record_id",
    "user_identifier",
    "user_identifier_present",
    "userName",
    "author",
    "author_url",
    "consumer/id",
    "reviewerName",
}
LOGGER_SENSITIVE_TOKENS = {
    "user_payload",
    "messages",
    "api_key",
    "text_masked",
    "content",
    "groq_api_key",
    "anthropic_api_key",
}


def _logger_safety_check() -> dict[str, Any]:
    checked_paths = [
        ROOT / "pipeline" / "run_golden_set_evaluation.py",
        ROOT / "pipeline" / "run_full_corpus_classification.py",
        ROOT / "pipeline" / "llm_client.py",
    ]
    logger_lines: list[str] = []
    unsafe_line_count = 0
    for path in checked_paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            lowered = line.lower()
            if "logger." in lowered:
                logger_lines.append(line)
                if any(token in lowered for token in LOGGER_SENSITIVE_TOKENS):
                    unsafe_line_count += 1
    return {
        "files_checked": [path.name for path in checked_paths],
        "logger_statement_count": len(logger_lines),
        "unsafe_logger_statement_count": unsafe_line_count,
        "passed": unsafe_line_count == 0,
    }


def audit_pre_live_privacy() -> dict[str, Any]:
    """Audit all eligible records and the exact ``MaskedReviewInput`` payload."""
    # The golden-set records come from the retired LLM evaluation module (local only).
    try:
        from pipeline.run_golden_set_evaluation import _eligible_records, _load_evaluation_records
    except ModuleNotFoundError as exc:
        raise SystemExit("This default audit belongs to the retired LLM path, whose code is not in the public repository. "
                         "Use --full-corpus or --manual-review-breakdown.") from exc

    golden_validation = validate_golden_set_files()
    golden_rows, sample_rows, prepared_records = _load_evaluation_records()
    eligible_records, excluded_records = _eligible_records(golden_rows, sample_rows, prepared_records)
    prepared_issues: dict[str, list[str]] = {}
    payload_errors: dict[str, list[str]] = {}
    residual_pii_ids: list[str] = []
    forbidden_key_ids: list[str] = []
    source_text_mismatch_ids: list[str] = []
    payloads: list[dict[str, Any]] = []

    for record in eligible_records:
        evidence_id = str(record.get("evidence_id", ""))
        issues = validate_prepared_record(record)
        if issues:
            prepared_issues[evidence_id] = issues
        if contains_detectable_pii(record.get("text_masked", "")):
            residual_pii_ids.append(evidence_id)
        try:
            payload = _masked_input(record).model_dump(mode="json")
        except Exception as exc:
            payload_errors[evidence_id] = [type(exc).__name__]
            continue
        payloads.append(payload)
        if set(payload) != set(MaskedReviewInput.model_fields):
            payload_errors[evidence_id] = ["payload_field_set_mismatch"]
        if set(payload) & FORBIDDEN_PAYLOAD_KEYS:
            forbidden_key_ids.append(evidence_id)
        if payload.get("text_masked") != record.get("text_masked"):
            source_text_mismatch_ids.append(evidence_id)

    payload_fields = list(MaskedReviewInput.model_fields)
    review8_records = [
        row for row in golden_rows
        if str(row.get("review_number", "")).strip() == str(REVIEW_NUMBER_EXCLUDED_FOR_PRIVACY)
    ]
    review8_ids = [row.get("evidence_id", "").strip() for row in review8_records]
    payload_ids = {str(payload.get("evidence_id", "")) for payload in payloads}
    review8_payload_present = bool(payload_ids.intersection(review8_ids))
    privacy_review_required_count = sum(
        record.get("privacy_status") == "review_required"
        or record.get("privacy_review_required") is True
        for record in eligible_records
    )
    privacy_pass_count = sum(
        not validate_prepared_record(record)
        and record.get("privacy_status") != "review_required"
        and record.get("privacy_review_required") is False
        and not contains_detectable_pii(record.get("text_masked", ""))
        for record in eligible_records
    )
    log_safety = _logger_safety_check()
    failed_checks: list[str] = []

    if golden_validation["overall_validation_status"] == "failed":
        failed_checks.append("golden_set_validation")
    if len(eligible_records) != 32:
        failed_checks.append("eligible_record_count")
    if privacy_review_required_count:
        failed_checks.append("eligible_privacy_review_records")
    if not review8_records or review8_payload_present:
        failed_checks.append("review_8_exclusion")
    if privacy_pass_count != len(eligible_records):
        failed_checks.append("existing_privacy_checks")
    if residual_pii_ids:
        failed_checks.append("residual_detectable_pii")
    if forbidden_key_ids:
        failed_checks.append("forbidden_payload_keys")
    if source_text_mismatch_ids:
        failed_checks.append("payload_text_source_mismatch")
    if payload_errors:
        failed_checks.append("payload_construction")
    if not log_safety["passed"]:
        failed_checks.append("logger_safety")

    warnings = [
        {
            "review_number": str(REVIEW_NUMBER_EXCLUDED_FOR_PRIVACY),
            "evidence_id": evidence_id,
            "reason": "excluded_due_to_privacy",
        }
        for evidence_id in review8_ids
    ]
    return {
        "report_type": "pre_live_privacy_audit",
        "audit_mode": "local_only_no_api_calls",
        "eligible_record_count": len(eligible_records),
        "privacy_pass_count": privacy_pass_count,
        "privacy_review_required_count": privacy_review_required_count,
        "privacy_status_counts": dict(Counter(str(record.get("privacy_status")) for record in eligible_records)),
        "review_8_exclusion": {
            "review_number": str(REVIEW_NUMBER_EXCLUDED_FOR_PRIVACY),
            "evidence_ids": review8_ids,
            "excluded": bool(review8_records),
            "payload_present": review8_payload_present,
        },
        "payload_fields": payload_fields,
        "payload_record_count": len(payloads),
        "checks": {
            "golden_validation_status": golden_validation["overall_validation_status"],
            "existing_privacy_issues_by_record": prepared_issues,
            "payload_errors_by_record": payload_errors,
            "residual_detectable_pii_ids": residual_pii_ids,
            "forbidden_payload_key_ids": forbidden_key_ids,
            "payload_text_source_mismatch_ids": source_text_mismatch_ids,
            "logger_safety": log_safety,
            "external_api_calls_made": 0,
            "raw_text_transmitted": False,
        },
        "warnings": warnings,
        "failed_checks": failed_checks,
        "overall_audit_status": "failed" if failed_checks else "passed_with_warnings" if warnings else "passed",
    }


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _full_corpus_record_decision(record: dict[str, Any]) -> dict[str, Any]:
    """Return a non-sensitive processing decision for one prepared record."""
    evidence_id = str(record.get("evidence_id", ""))
    reason_codes: list[str] = []
    validation_issues = validate_prepared_record(record)
    masking_result = mask_pii(record.get("text_masked", ""))

    if evidence_id == REVIEW_8_EVIDENCE_ID:
        reason_codes.append("explicit_review_8_exclusion")
    if record.get("record_type") != "customer_review":
        reason_codes.append("non_customer_review_record")
    if record.get("privacy_status") == "review_required":
        reason_codes.append("privacy_status_review_required")
    if record.get("privacy_review_required") is True:
        reason_codes.append("privacy_review_flag")
    for reason in record.get("privacy_review_reasons") or []:
        reason_codes.append(f"privacy_review_reason:{reason}")
    if contains_detectable_pii(record.get("text_masked", "")):
        reason_codes.append("residual_detectable_pii_in_masked_text")
    for reason in masking_result.review_reasons:
        reason_codes.append(f"masking_review_reason:{reason}")
    for issue in validation_issues:
        reason_codes.append(f"prepared_validation:{issue}")

    reason_codes = _unique(reason_codes)
    if evidence_id == REVIEW_8_EVIDENCE_ID or record.get("record_type") != "customer_review":
        processing_eligibility = EXCLUDED_PROCESSING
    elif reason_codes:
        processing_eligibility = MANUAL_REVIEW_PROCESSING
    else:
        processing_eligibility = ELIGIBLE_PROCESSING

    return {
        "evidence_id": evidence_id,
        "source": str(record.get("source", "")),
        "record_type": str(record.get("record_type", "")),
        "raw_relative_path": str(record.get("raw_relative_path", "")),
        "privacy_status": str(record.get("privacy_status", "")),
        "privacy_review_required": record.get("privacy_review_required"),
        "processing_eligibility": processing_eligibility,
        "reason_codes": reason_codes,
    }


def audit_full_corpus_privacy() -> tuple[dict[str, Any], dict[str, Any]]:
    """Audit every prepared record without returning or storing customer text."""
    records = load_prepared_records(PREPARED_EVIDENCE_PATH)
    decisions = [_full_corpus_record_decision(record) for record in records]
    records_by_id = {decision["evidence_id"]: decision for decision in decisions}
    eligibility_counts = Counter(decision["processing_eligibility"] for decision in decisions)
    privacy_status_counts = Counter(decision["privacy_status"] for decision in decisions)
    record_type_counts = Counter(decision["record_type"] for decision in decisions)
    source_status_counts: dict[str, dict[str, int]] = {}
    reason_counts: Counter[str] = Counter()
    residual_pii_ids: list[str] = []
    manual_review_ids: list[str] = []
    excluded_ids: list[str] = []
    eligible_ids: list[str] = []
    for decision in decisions:
        source_status_counts.setdefault(decision["source"], Counter())[
            decision["processing_eligibility"]
        ] += 1
        reason_counts.update(decision["reason_codes"])
        if "residual_detectable_pii_in_masked_text" in decision["reason_codes"]:
            residual_pii_ids.append(decision["evidence_id"])
        if decision["processing_eligibility"] == MANUAL_REVIEW_PROCESSING:
            manual_review_ids.append(decision["evidence_id"])
        elif decision["processing_eligibility"] == EXCLUDED_PROCESSING:
            excluded_ids.append(decision["evidence_id"])
        elif decision["processing_eligibility"] == ELIGIBLE_PROCESSING:
            eligible_ids.append(decision["evidence_id"])

    source_status_counts = {
        source: dict(counts) for source, counts in source_status_counts.items()
    }
    status_total = sum(eligibility_counts.values())
    review8_decision = records_by_id.get(REVIEW_8_EVIDENCE_ID)
    report = {
        "report_type": "full_corpus_privacy_preflight",
        "audit_mode": "local_only_no_api_calls",
        "prepared_record_count": len(records),
        "processing_eligibility_counts": dict(eligibility_counts),
        "privacy_status_counts": dict(privacy_status_counts),
        "record_type_counts": dict(record_type_counts),
        "source_processing_counts": source_status_counts,
        "reason_code_counts": dict(reason_counts),
        "eligible_for_external_ai_processing_count": len(eligible_ids),
        "excluded_record_count": len(excluded_ids),
        "requires_manual_review_count": len(manual_review_ids),
        "non_customer_review_count": record_type_counts.get("web_page", 0),
        "detectable_pii_record_count": len(residual_pii_ids),
        "detectable_pii_evidence_ids": residual_pii_ids,
        "review_8_exclusion": {
            "evidence_id": REVIEW_8_EVIDENCE_ID,
            "present_in_prepared_data": review8_decision is not None,
            "processing_eligibility": review8_decision.get("processing_eligibility")
            if review8_decision
            else EXCLUDED_PROCESSING,
            "excluded": review8_decision is not None
            and review8_decision.get("processing_eligibility") == EXCLUDED_PROCESSING,
        },
        "reconciliation": {
            "eligibility_status_total": status_total,
            "matches_prepared_record_count": status_total == len(records),
            "eligible_excluded_manual_sum": len(eligible_ids) + len(excluded_ids) + len(manual_review_ids),
            "matches_prepared_record_count_by_categories": (
                len(eligible_ids) + len(excluded_ids) + len(manual_review_ids) == len(records)
            ),
        },
        "checks": {
            "external_api_calls_made": 0,
            "raw_text_transmitted": False,
            "raw_text_stored_in_report": False,
            "unresolved_pii_records_eligible": bool(
                set(residual_pii_ids).intersection(eligible_ids)
            ),
        },
        "manifest_file": FULL_CORPUS_PRIVACY_MANIFEST_PATH.name,
        "source_traceability_fields": ["evidence_id", "source", "record_type", "raw_relative_path"],
    }
    manifest = {
        "manifest_type": "full_corpus_privacy_exclusion_manifest",
        "audit_report": FULL_CORPUS_PRIVACY_REPORT_PATH.name,
        "prepared_record_count": len(records),
        "records_by_evidence_id": records_by_id,
    }
    return report, manifest


def write_full_corpus_privacy_outputs(
    report_path: Path = FULL_CORPUS_PRIVACY_REPORT_PATH,
    manifest_path: Path = FULL_CORPUS_PRIVACY_MANIFEST_PATH,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Write only metadata keyed by Evidence ID; never write prepared text."""
    report, manifest = audit_full_corpus_privacy()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report, manifest


def build_manual_privacy_review_breakdown(
    manifest_path: Path = FULL_CORPUS_PRIVACY_MANIFEST_PATH,
    prepared_path: Path = PREPARED_EVIDENCE_PATH,
) -> dict[str, Any]:
    """Summarize manual-review metadata without loading text into the output."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    prepared_records = load_prepared_records(prepared_path)
    prepared_by_id = {str(record.get("evidence_id", "")): record for record in prepared_records}
    manual_rows = [
        row
        for row in manifest.get("records_by_evidence_id", {}).values()
        if row.get("processing_eligibility") == MANUAL_REVIEW_PROCESSING
        and row.get("record_type") == "customer_review"
    ]
    manual_rows.sort(key=lambda row: str(row.get("evidence_id", "")))
    manual_ids = {str(row.get("evidence_id", "")) for row in manual_rows}
    reason_codes = sorted({
        code
        for row in manual_rows
        for code in row.get("reason_codes", [])
    })
    reason_counts = {
        code: sum(code in row.get("reason_codes", []) for row in manual_rows)
        for code in reason_codes
    }
    reason_signatures = Counter(
        "|".join(sorted(row.get("reason_codes", []))) for row in manual_rows
    )
    pair_counts = Counter(
        "|".join(pair)
        for row in manual_rows
        for pair in combinations(sorted(row.get("reason_codes", [])), 2)
    )

    def ids_matching(predicate) -> list[str]:
        return [
            str(row["evidence_id"])
            for row in manual_rows
            if predicate(row)
        ]

    direct_codes = {
        "residual_detectable_pii_in_masked_text",
        "masking_review_reason:detector_match_remains_after_masking",
    }
    uncertain_codes = {
        "privacy_review_reason:heuristic_personal_name_detection",
        "privacy_review_reason:heuristic_street_address_detection",
    }
    masking_codes = {
        "residual_detectable_pii_in_masked_text",
        "masking_review_reason:detector_match_remains_after_masking",
    }
    validation_prefix = "prepared_validation:"

    category_ids = {
        "automatically_detected_direct_personal_information": ids_matching(
            lambda row: bool(direct_codes.intersection(row.get("reason_codes", [])))
        ),
        "ambiguous_or_uncertain_personal_information": ids_matching(
            lambda row: bool(uncertain_codes.intersection(row.get("reason_codes", [])))
        ),
        "masking_failure_or_incomplete_masking": ids_matching(
            lambda row: bool(masking_codes.intersection(row.get("reason_codes", [])))
        ),
        "other_validation_or_privacy_concerns": ids_matching(
            lambda row: any(
                code.startswith(validation_prefix)
                or code in {"privacy_status_review_required", "privacy_review_flag"}
                for code in row.get("reason_codes", [])
            )
        ),
    }
    # The exact current reason code is privacy_status_review_required; retain the
    # administrative flag as a separate count without treating it as new PII.
    metadata_flag_ids = ids_matching(
        lambda row: {
            "privacy_status_review_required",
            "privacy_review_flag",
        }.issubset(set(row.get("reason_codes", [])))
    )
    category_counts = {name: len(ids) for name, ids in category_ids.items()}
    category_counts["privacy_review_metadata_flags"] = len(metadata_flag_ids)

    already_masked_ids = ids_matching(
        lambda row: row.get("privacy_status") == "masked"
        and not any(code.startswith("masking_review_reason:") for code in row.get("reason_codes", []))
    )
    reconsideration_ids = sorted(set().union(
        set(category_ids["ambiguous_or_uncertain_personal_information"]),
        set(already_masked_ids),
    ))

    excluded_rows = [
        row
        for row in manifest.get("records_by_evidence_id", {}).values()
        if row.get("processing_eligibility") == EXCLUDED_PROCESSING
    ]
    excluded_rows.sort(key=lambda row: str(row.get("evidence_id", "")))
    excluded_by_reason: dict[str, list[str]] = {}
    for row in excluded_rows:
        for code in row.get("reason_codes", []):
            excluded_by_reason.setdefault(code, []).append(str(row["evidence_id"]))

    missing_from_prepared = sorted(manual_ids - set(prepared_by_id))
    return {
        "report_type": "manual_privacy_review_breakdown",
        "audit_mode": "local_only_no_api_calls",
        "customer_records_reviewed": len(manual_rows),
        "manifest_record_count": len(manifest.get("records_by_evidence_id", {})),
        "prepared_record_count": len(prepared_records),
        "reason_code_counts": reason_counts,
        "reason_signature_counts": dict(reason_signatures),
        "reason_code_pair_overlap_counts": dict(pair_counts),
        "records_with_multiple_reasons": sum(len(row.get("reason_codes", [])) > 1 for row in manual_rows),
        "privacy_concern_category_counts": category_counts,
        "privacy_concern_category_evidence_ids": category_ids,
        "privacy_review_metadata_flag_evidence_ids": metadata_flag_ids,
        "already_masked_manual_review_records": sorted(already_masked_ids),
        "possible_reconsideration_candidates": {
            "candidate_count": len(reconsideration_ids),
            "evidence_ids": reconsideration_ids,
            "candidate_only": True,
            "condition": "Human confirms the heuristic is a false positive or approves a masked replacement; eligibility must not change automatically.",
        },
        "records_that_must_remain_excluded": {
            "count": len(excluded_rows),
            "by_reason_code": excluded_by_reason,
            "evidence_ids": [str(row["evidence_id"]) for row in excluded_rows],
        },
        "checks": {
            "manual_ids_present_in_prepared_data": not missing_from_prepared,
            "missing_manual_ids": missing_from_prepared,
            "contains_review_text_values": False,
            "contains_personal_identifier_values": False,
            "contains_source_identifier_values": False,
            "external_api_calls_made": 0,
        },
        "privacy_interpretation": {
            "automatic_direct_pii_count": category_counts["automatically_detected_direct_personal_information"],
            "ambiguous_heuristic_count": category_counts["ambiguous_or_uncertain_personal_information"],
            "masking_failure_count": category_counts["masking_failure_or_incomplete_masking"],
            "note": "No record is reconsidered automatically. The configured name/address heuristics are conservative and their absence is not proof that text contains no personal information.",
        },
    }


def write_manual_privacy_review_breakdown(
    output_path: Path = MANUAL_PRIVACY_BREAKDOWN_PATH,
) -> dict[str, Any]:
    report = build_manual_privacy_review_breakdown()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local pre-live privacy and payload audit")
    parser.add_argument(
        "--full-corpus",
        action="store_true",
        help="Audit all prepared records and write the processed-data privacy manifest",
    )
    parser.add_argument(
        "--manual-review-breakdown",
        action="store_true",
        help="Summarize customer records requiring manual privacy review",
    )
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--manifest", type=Path, default=FULL_CORPUS_PRIVACY_MANIFEST_PATH)
    args = parser.parse_args()
    if args.manual_review_breakdown:
        report = write_manual_privacy_review_breakdown(args.output or MANUAL_PRIVACY_BREAKDOWN_PATH)
        print(f"Customer records reviewed: {report['customer_records_reviewed']}")
        print(f"Records with multiple reasons: {report['records_with_multiple_reasons']}")
        print(f"Possible reconsideration candidates: {report['possible_reconsideration_candidates']['candidate_count']}")
        print(f"Must remain excluded: {report['records_that_must_remain_excluded']['count']}")
        if not report["checks"]["manual_ids_present_in_prepared_data"]:
            raise SystemExit(1)
        return
    if args.full_corpus:
        report, _ = write_full_corpus_privacy_outputs(
            args.output or FULL_CORPUS_PRIVACY_REPORT_PATH,
            args.manifest,
        )
        print(f"Prepared records: {report['prepared_record_count']}")
        print(f"Eligible for external AI processing: {report['eligible_for_external_ai_processing_count']}")
        print(f"Excluded: {report['excluded_record_count']}")
        print(f"Requires manual privacy review: {report['requires_manual_review_count']}")
        print(f"Detectable PII records: {report['detectable_pii_record_count']}")
        print(f"Review 8 excluded: {report['review_8_exclusion']['excluded']}")
        if not report["reconciliation"]["matches_prepared_record_count_by_categories"]:
            raise SystemExit(1)
        if report["checks"]["unresolved_pii_records_eligible"]:
            raise SystemExit(1)
        return
    report = audit_pre_live_privacy()
    output_path = args.output or AUDIT_REPORT_PATH
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Eligible records: {report['eligible_record_count']}")
    print(f"Privacy-pass records: {report['privacy_pass_count']}")
    print(f"Review 8 excluded: {report['review_8_exclusion']['excluded']}")
    print(f"External API calls: {report['checks']['external_api_calls_made']}")
    print(f"Overall audit status: {report['overall_audit_status']}")
    if report["overall_audit_status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
