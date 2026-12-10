"""Prepare a privacy-safe human-label evaluation sample.

This module reads only masked ``prepared_evidence.jsonl`` records. It creates
review metadata and an empty human-label template; it never calls a provider or
generates AI labels.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import yaml

from pipeline.privacy import contains_detectable_pii
from pipeline.validate import ALLOWED_UNCERTAINTY_FLAGS


ROOT = Path(__file__).resolve().parents[1]
CODEBOOK_PATH = ROOT / "codebook.yaml"
PREPARED_EVIDENCE_PATH = ROOT / "data" / "processed" / "prepared_evidence.jsonl"
EVALUATION_DIR = ROOT / "data" / "evaluation"
DEFAULT_SAMPLE_SIZE = 100
DEFAULT_SAMPLE_SEED = "urban-company-evaluation-v1"

FIXED_SAMPLE_COLUMNS = ("evidence_id", "source", "text_masked")
FINAL_SAMPLE_COLUMNS = (
    "supporting_evidence_excerpt",
    "confidence",
    "uncertainty_flags",
    "reviewer_notes",
)


def load_codebook(path: Path = CODEBOOK_PATH) -> dict[str, Any]:
    """Load the unchanged YAML codebook used to constrain human labels."""
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(document, dict) or not isinstance(document.get("dimensions"), dict):
        raise ValueError("Codebook must contain a dimensions mapping")
    return document


def load_prepared_records(path: Path = PREPARED_EVIDENCE_PATH) -> list[dict[str, Any]]:
    """Load masked derived records without reading any raw source file."""
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid prepared-evidence JSON at line {line_number}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"Prepared-evidence line {line_number} is not an object")
            records.append(record)
    return records


def _is_privacy_review_required(record: dict[str, Any]) -> bool:
    return record.get("privacy_status") == "review_required" or record.get("privacy_review_required") is True


def build_privacy_review_report(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Return review-only metadata without text, usernames, URLs, or IDs beyond Evidence ID."""
    review_records = [record for record in records if _is_privacy_review_required(record)]
    entries = [
        {
            "evidence_id": str(record.get("evidence_id", "")),
            "source": str(record.get("source", "")),
            "record_type": str(record.get("record_type", "")),
            "privacy_status": record.get("privacy_status"),
            "privacy_categories": list(record.get("pii_categories") or []),
            "privacy_review_reasons": list(record.get("privacy_review_reasons") or []),
        }
        for record in sorted(review_records, key=lambda item: str(item.get("evidence_id", "")))
    ]
    return {
        "report_type": "privacy_review_manifest",
        "contains_customer_text": False,
        "contains_personal_identifiers": False,
        "review_required_records": len(entries),
        "records": entries,
        "ai_labels_generated": False,
        "provider_calls": 0,
    }


def _allocate_stratified_counts(counts: dict[str, int], sample_size: int) -> dict[str, int]:
    available_sources = sorted(source for source, count in counts.items() if count > 0)
    total_available = sum(counts[source] for source in available_sources)
    target = min(sample_size, total_available)
    if target < len(available_sources):
        raise ValueError("Sample size must be at least the number of available sources")

    quotas = {source: target * counts[source] / total_available for source in available_sources}
    allocations = {
        source: min(counts[source], math.floor(quotas[source]))
        for source in available_sources
    }
    for source in available_sources:
        if allocations[source] == 0:
            allocations[source] = 1

    while sum(allocations.values()) < target:
        candidates = [source for source in available_sources if allocations[source] < counts[source]]
        if not candidates:
            break
        source = max(
            candidates,
            key=lambda item: (quotas[item] - math.floor(quotas[item]), counts[item] - allocations[item], item),
        )
        allocations[source] += 1

    while sum(allocations.values()) > target:
        candidates = [source for source in available_sources if allocations[source] > 1]
        if not candidates:
            raise ValueError("Unable to allocate the requested sample size")
        source = min(
            candidates,
            key=lambda item: (quotas[item] - math.floor(quotas[item]), allocations[item], item),
        )
        allocations[source] -= 1
    return allocations


def _stable_rank(seed: str, evidence_id: str) -> str:
    return hashlib.sha256(f"{seed}|{evidence_id}".encode("utf-8")).hexdigest()


def _eligible_records(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        record
        for record in records
        if record.get("record_type") == "customer_review"
        and not _is_privacy_review_required(record)
        and record.get("privacy_status") in {"safe", "masked"}
        and record.get("privacy_review_reasons") in (None, [])
        and record.get("privacy_review_required") is False
        and not contains_detectable_pii(record.get("text_masked", ""))
    ]


def select_evaluation_sample(
    records: Iterable[dict[str, Any]],
    *,
    sample_size: int = DEFAULT_SAMPLE_SIZE,
    seed: str = DEFAULT_SAMPLE_SEED,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Select a reproducible source-stratified sample using Evidence-ID hashing."""
    if sample_size < 1:
        raise ValueError("sample_size must be positive")
    eligible = _eligible_records(records)
    by_source: dict[str, list[dict[str, Any]]] = {}
    for record in eligible:
        by_source.setdefault(str(record.get("source", "")), []).append(record)
    allocations = _allocate_stratified_counts(
        {source: len(source_records) for source, source_records in by_source.items()},
        sample_size,
    )
    selected: list[dict[str, Any]] = []
    for source in sorted(by_source):
        ranked = sorted(
            by_source[source],
            key=lambda record: _stable_rank(seed, str(record.get("evidence_id", ""))),
        )
        selected.extend(ranked[: allocations[source]])
    selected.sort(key=lambda record: (str(record.get("source", "")), str(record.get("evidence_id", ""))))
    return selected, allocations


def validate_evaluation_records(
    sample: Iterable[dict[str, Any]],
    prepared_records: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Validate IDs, source eligibility, privacy status, and masked text."""
    prepared_by_id = {str(record.get("evidence_id", "")): record for record in prepared_records}
    seen: set[str] = set()
    issues: list[str] = []
    sample_list = list(sample)
    for record in sample_list:
        evidence_id = str(record.get("evidence_id", ""))
        if evidence_id in seen:
            issues.append(f"{evidence_id}:duplicate_evidence_id")
        seen.add(evidence_id)
        source_record = prepared_by_id.get(evidence_id)
        if source_record is None:
            issues.append(f"{evidence_id}:evidence_id_not_found")
            continue
        if source_record.get("record_type") != "customer_review":
            issues.append(f"{evidence_id}:non_review_record")
        if _is_privacy_review_required(source_record):
            issues.append(f"{evidence_id}:privacy_review_required")
        if source_record.get("privacy_status") not in {"safe", "masked"}:
            issues.append(f"{evidence_id}:invalid_privacy_status")
        if contains_detectable_pii(source_record.get("text_masked", "")):
            issues.append(f"{evidence_id}:residual_detectable_pii")
        if record.get("text_masked") != source_record.get("text_masked"):
            issues.append(f"{evidence_id}:masked_text_mismatch")
    return {
        "sample_records": len(sample_list),
        "unique_evidence_ids": len(seen),
        "issues": issues,
        "valid": not issues,
    }


def _sample_columns(codebook: dict[str, Any]) -> tuple[str, ...]:
    return FIXED_SAMPLE_COLUMNS + tuple(codebook["dimensions"]) + FINAL_SAMPLE_COLUMNS


def build_human_label_row(record: dict[str, Any], codebook: dict[str, Any]) -> dict[str, str]:
    """Create one row with traceability fields populated and human fields blank."""
    row = {
        "evidence_id": str(record["evidence_id"]),
        "source": str(record["source"]),
        "text_masked": str(record["text_masked"]),
    }
    for column in codebook["dimensions"]:
        row[column] = ""
    for column in FINAL_SAMPLE_COLUMNS:
        row[column] = ""
    return row


def _split_human_values(value: str) -> list[str]:
    return [part.strip() for part in value.split("|") if part.strip()]


_QUOTED_EVIDENCE_SPAN_RE = re.compile(r'"([^"]+)"')


def extract_evidence_spans(excerpt: str) -> list[str]:
    """Extract one or more evidence spans without treating ``|`` as a separator.

    Quoted spans are preferred when present. For unquoted annotations, a
    semicolon can separate multiple excerpts, as in the approved golden-set
    annotation. A continuous excerpt remains one span even if it contains a
    semicolon.
    """
    value = str(excerpt or "").strip()
    if not value:
        return []
    quoted_spans = _QUOTED_EVIDENCE_SPAN_RE.findall(value)
    if value.count('"'):
        return [span.strip() for span in quoted_spans if span.strip()]
    if ";" in value:
        parts = [part.strip() for part in value.split(";") if part.strip()]
        if len(parts) > 1:
            return parts
    return [value]


def evidence_excerpt_matches(masked_text: str, excerpt: str) -> bool:
    """Require every extracted evidence span to occur exactly in masked text."""
    value = str(excerpt or "").strip()
    text = str(masked_text or "")
    if not value:
        return False
    if value in text:
        return True
    spans = extract_evidence_spans(value)
    return bool(spans) and all(span in text for span in spans)


def validate_human_label_rows(
    rows: Iterable[dict[str, Any]],
    prepared_records: Iterable[dict[str, Any]],
    codebook: dict[str, Any],
) -> dict[str, Any]:
    """Validate template rows while allowing all human-label fields to be blank."""
    prepared_by_id = {str(record.get("evidence_id", "")): record for record in prepared_records}
    dimensions = codebook["dimensions"]
    issues: list[str] = []
    row_list = list(rows)
    for row in row_list:
        evidence_id = str(row.get("evidence_id", ""))
        source_record = prepared_by_id.get(evidence_id)
        if source_record is None:
            issues.append(f"{evidence_id}:evidence_id_not_found")
            continue
        for dimension, definition in dimensions.items():
            value = str(row.get(dimension, "") or "").strip()
            if not value:
                continue
            allowed = set((definition.get("allowed_labels") or {}).keys())
            if definition.get("type") == "multi":
                labels = _split_human_values(value)
                if any(label not in allowed for label in labels):
                    issues.append(f"{evidence_id}:{dimension}:label_not_allowed")
            elif definition.get("type") == "single" and value not in allowed:
                issues.append(f"{evidence_id}:{dimension}:label_not_allowed")
            elif definition.get("type") == "text" and not value:
                issues.append(f"{evidence_id}:{dimension}:empty_text")

        confidence = str(row.get("confidence", "") or "").strip()
        if confidence:
            try:
                confidence_value = float(confidence)
            except ValueError:
                issues.append(f"{evidence_id}:confidence_not_numeric")
            else:
                if not 0 <= confidence_value <= 1:
                    issues.append(f"{evidence_id}:confidence_out_of_range")

        uncertainty_flags = str(row.get("uncertainty_flags", "") or "").strip()
        if uncertainty_flags:
            if any(flag not in ALLOWED_UNCERTAINTY_FLAGS for flag in _split_human_values(uncertainty_flags)):
                issues.append(f"{evidence_id}:uncertainty_flag_not_allowed")

        excerpt = str(row.get("supporting_evidence_excerpt", "") or "").strip()
        if excerpt:
            if not evidence_excerpt_matches(str(source_record.get("text_masked", "")), excerpt):
                issues.append(f"{evidence_id}:excerpt_not_in_masked_text")

    return {
        "rows": len(row_list),
        "issues": issues,
        "valid": not issues,
        "human_labels_blank": all(
            not str(row.get(column, "") or "").strip()
            for row in row_list
            for column in (*dimensions.keys(), *FINAL_SAMPLE_COLUMNS)
        ),
    }


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare_evaluation_artifacts(
    *,
    prepared_path: Path = PREPARED_EVIDENCE_PATH,
    output_dir: Path = EVALUATION_DIR,
    sample_size: int = DEFAULT_SAMPLE_SIZE,
    seed: str = DEFAULT_SAMPLE_SEED,
) -> dict[str, Any]:
    """Create the privacy manifest, blank CSV template, schema, and report."""
    codebook = load_codebook()
    records = load_prepared_records(prepared_path)
    privacy_report = build_privacy_review_report(records)
    selected, allocations = select_evaluation_sample(records, sample_size=sample_size, seed=seed)
    record_validation = validate_evaluation_records(selected, records)
    if not record_validation["valid"]:
        raise ValueError("Evaluation sample validation failed")

    rows = [build_human_label_row(record, codebook) for record in selected]
    row_validation = validate_human_label_rows(rows, records, codebook)
    if not row_validation["valid"]:
        raise ValueError("Human-label template validation failed")

    output_dir.mkdir(parents=True, exist_ok=True)
    privacy_report_path = output_dir / "privacy_review_report.json"
    sample_path = output_dir / "evaluation_sample.csv"
    schema_path = output_dir / "evaluation_label_schema.json"
    report_path = output_dir / "evaluation_sample_report.json"
    _write_json(privacy_report_path, privacy_report)
    _write_json(
        schema_path,
        {
            "codebook_version": codebook.get("version"),
            "multi_label_separator": "|",
            "dimensions": {
                name: {
                    "type": definition.get("type"),
                    "allowed_labels": list((definition.get("allowed_labels") or {}).keys()),
                }
                for name, definition in codebook["dimensions"].items()
            },
            "uncertainty_flags": sorted(ALLOWED_UNCERTAINTY_FLAGS),
        },
    )
    columns = _sample_columns(codebook)
    with sample_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)

    source_distribution = dict(Counter(str(record["source"]) for record in selected))
    report = {
        "report_type": "human_evaluation_sample",
        "sample_size_requested": sample_size,
        "sample_size_actual": len(selected),
        "sampling_method": "deterministic stratified sampling by source using SHA-256(seed|evidence_id) rank",
        "sampling_seed": seed,
        "source_allocations": allocations,
        "source_distribution": source_distribution,
        "customer_review_records_available": len(_eligible_records(records)),
        "privacy_review_records_excluded": privacy_report["review_required_records"],
        "crawler_records_excluded": sum(record.get("record_type") == "web_page" for record in records),
        "ai_labels_generated": False,
        "provider_calls": 0,
        "record_validation": record_validation,
        "template_validation": row_validation,
        "artifacts": {
            "privacy_review_report": privacy_report_path.name,
            "evaluation_sample": sample_path.name,
            "evaluation_label_schema": schema_path.name,
        },
    }
    _write_json(report_path, report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare a masked human-label evaluation sample")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    parser.add_argument("--seed", default=DEFAULT_SAMPLE_SEED)
    args = parser.parse_args()
    if not args.prepare:
        print("Evaluation preparation is available; no sample was generated.")
        return
    report = prepare_evaluation_artifacts(sample_size=args.sample_size, seed=args.seed)
    print(f"Privacy-review records reported: {report['privacy_review_records_excluded']}")
    print(f"Evaluation sample prepared: {report['sample_size_actual']} records")
    print(f"Source distribution: {report['source_distribution']}")
    print("AI labels generated: false; provider calls: 0")


if __name__ == "__main__":
    main()
