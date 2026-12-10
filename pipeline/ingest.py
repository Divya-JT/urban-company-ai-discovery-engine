"""Deterministic raw-source preparation for Stage 1.

Raw files are read only. Derived records contain masked text, stable evidence
IDs, source paths, and quality flags. No record is excluded at this stage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

from pipeline.privacy import (
    mask_pii,
    normalize_identifier,
    sanitize_source_url,
)
from pipeline.validate import validate_prepared_records


ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"

SOURCE_DIRECTORIES = {
    "google_play": RAW_DIR / "customer_feedback" / "google_play",
    "apple_store": RAW_DIR / "customer_feedback" / "apple_store",
    "trustpilot": RAW_DIR / "customer_feedback" / "trustpilot",
    "complaints": RAW_DIR / "customer_feedback" / "complaints",
    "other_sources": RAW_DIR / "customer_feedback" / "other_sources",
    "company_reports": RAW_DIR / "company_reports",
}

CSV_SOURCE_CONFIG: dict[str, dict[str, str | None]] = {
    "google_play": {
        "text": "text",
        "source_id": "reviewId",
        "published_at": "date",
        "collected_at": "scrapedAt",
        "rating": "rating",
        "source_url": None,
        "user_id": "userName",
        "record_type": "customer_review",
    },
    "apple_store": {
        "text": "text",
        "title": "title",
        "source_id": "review_id",
        "published_at": "updated",
        "collected_at": "scraped_at",
        "rating": "rating",
        "source_url": None,
        "user_id": "author",
        "record_type": "customer_review",
    },
    "trustpilot": {
        "text": "text",
        "title": "title",
        "source_id": "id",
        "published_at": "publishedDate",
        "collected_at": "scrapedAt",
        "rating": "rating",
        "source_url": "url",
        "user_id": "consumer/id",
        "record_type": "customer_review",
    },
    "complaints": {
        "text": "text",
        "source_id": "url",
        "published_at": None,
        "collected_at": "crawl/loadedTime",
        "rating": None,
        "source_url": "url",
        "user_id": None,
        "record_type": "web_page",
    },
}


def sha256_file(path: Path) -> str:
    """Hash a raw file for provenance without modifying it."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate_evidence_id(source: str, relative_path: str, source_record_id: str) -> str:
    """Generate a stable ID from source identity, not review text."""
    material = f"{source}|{relative_path}|{source_record_id}".encode("utf-8")
    return f"ev_{hashlib.sha256(material).hexdigest()[:32]}"


def _is_missing(value: object) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _clean_scalar(value: object) -> str | None:
    return None if _is_missing(value) else str(value).strip()


def _iso_timestamp(value: object) -> str | None:
    if _is_missing(value):
        return None
    parsed = pd.to_datetime(value, errors="coerce", utc=True)
    if pd.isna(parsed):
        return None
    return parsed.isoformat()


def _comparable(text: str) -> str:
    """Words only: case, spacing and punctuation don't matter. Emoji, accents and Indic vowel signs are kept."""
    value = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(" " if unicodedata.category(c)[0] in "PZC" else c for c in value).split())


def compose_review_text(title: str | None, body: str | None) -> str:
    """Title, blank line, body; only the body when it already contains the title (also one cut off with an ellipsis)."""
    title, body = (title or "").strip(), (body or "").strip()
    if not title or not body:
        return title or body
    words, text = _comparable(title), _comparable(body)
    if words:
        repeated = f" {words} " in f" {text} " or (re.search(r"(?:…|\.{3})$", title) is not None and text.startswith(words))
    else:
        repeated = title in body  # punctuation only
    return body if repeated else f"{title}\n\n{body}"


def _numeric_rating(value: object) -> int | float | None:
    if _is_missing(value):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def apply_duplicate_flags(pending: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Flag duplicate candidates without excluding any prepared record."""
    source_id_counts = Counter(item["_source_id_key"] for item in pending if item["_source_id_key"])
    user_counts = Counter(item["_user_key"] for item in pending if item["_user_key"])
    text_counts = Counter(item["_text_key"] for item in pending if item["_text_key"])
    repeated_text_count = sum(count - 1 for key, count in text_counts.items() if key and count > 1)
    source_id_duplicate_count = sum(count for key, count in source_id_counts.items() if key and count > 1)
    same_user_count = sum(count for key, count in user_counts.items() if key and count > 1)

    prepared: list[dict[str, Any]] = []
    for item in pending:
        flags: list[str] = []
        if item["_source_id_key"] and source_id_counts[item["_source_id_key"]] > 1:
            flags.append("duplicate_source_id_candidate")
        if item["_user_key"] and user_counts[item["_user_key"]] > 1:
            flags.append("same_user_repeat_candidate")
        if item["_text_key"] and text_counts[item["_text_key"]] > 1:
            flags.append("repeated_text_observation")
        item["duplicate_flags"] = flags
        item["duplicate_status"] = "review_required" if "duplicate_source_id_candidate" in flags else "retained"
        item.pop("_user_key")
        item.pop("_source_id_key")
        item.pop("_text_key")
        prepared.append(item)
    return prepared, {
        "repeated_text_observations": repeated_text_count,
        "source_id_duplicate_candidates": source_id_duplicate_count,
        "same_user_repeat_candidates": same_user_count,
    }


def _read_csv(path: Path) -> pd.DataFrame:
    try:
        return pd.read_csv(path, low_memory=False)
    except UnicodeDecodeError:
        return pd.read_csv(path, encoding="utf-8-sig", low_memory=False)


def _file_inventory() -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    rows: list[dict[str, Any]] = []
    hash_groups: dict[str, list[str]] = defaultdict(list)
    for source, directory in SOURCE_DIRECTORIES.items():
        for path in sorted(directory.rglob("*")) if directory.exists() else []:
            if not path.is_file():
                continue
            relative_path = path.relative_to(ROOT).as_posix()
            file_hash = sha256_file(path)
            hash_groups[file_hash].append(relative_path)
            row = {
                "source": source,
                "relative_path": relative_path,
                "file_format": path.suffix.lower().lstrip(".") or "unknown",
                "file_size_bytes": path.stat().st_size,
                "sha256": file_hash,
                "parse_status": "not_attempted",
                "record_count": None,
                "customer_review_count": 0,
                "web_page_count": 0,
                "missing_values": {},
                "full_duplicate_rows": None,
                "repeated_text_observations": None,
                "validation_errors": [],
            }
            if path.suffix.lower() == ".pdf":
                data_head = path.read_bytes()[:5]
                data_tail = path.read_bytes()[-4096:]
                row["parse_status"] = "basic_integrity_checked"
                row["basic_pdf_integrity"] = data_head == b"%PDF-" and b"%%EOF" in data_tail
                if not row["basic_pdf_integrity"]:
                    row["validation_errors"].append("basic_pdf_signature_or_eof_check_failed")
            rows.append(row)
    groups = {digest: paths for digest, paths in hash_groups.items() if len(paths) > 1}
    return rows, groups


def _prepare_csv_file(
    source: str,
    path: Path,
    file_record: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    config = CSV_SOURCE_CONFIG[source]
    frame = _read_csv(path)
    text_column = config["text"]
    if text_column not in frame.columns:
        raise ValueError(f"Missing required text column {text_column!r} in {path}")

    source_id_column = config["source_id"]
    user_column = config["user_id"]
    pending: list[dict[str, Any]] = []
    for row_index, row in frame.iterrows():
        source_id = _clean_scalar(row.get(source_id_column)) if source_id_column else None
        source_id = source_id or f"row:{row_index + 1}"
        relative_path = path.relative_to(ROOT).as_posix()
        body = _clean_scalar(row.get(text_column)) or ""
        title_column = config.get("title")
        title = (_clean_scalar(row.get(title_column)) or "") if title_column else ""
        raw_text = compose_review_text(title, body)
        masked = mask_pii(raw_text)
        source_url = sanitize_source_url(row.get(config["source_url"])) if config["source_url"] else None
        source_record_id = source_id
        if source == "complaints":
            source_record_id = source_url or f"row:{row_index + 1}"
        user_identifier = _clean_scalar(row.get(user_column)) if user_column else None
        pending.append(
            {
                "evidence_id": generate_evidence_id(source, relative_path, source_id),
                "source": source,
                "source_category": source,
                "record_type": config["record_type"],
                "is_customer_review": config["record_type"] == "customer_review",
                "raw_relative_path": relative_path,
                "source_record_id": source_record_id,
                "source_url": source_url,
                "publication_timestamp": _iso_timestamp(row.get(config["published_at"])) if config["published_at"] else None,
                "collection_timestamp": _iso_timestamp(row.get(config["collected_at"])) if config["collected_at"] else None,
                "rating": _numeric_rating(row.get(config["rating"])) if config["rating"] else None,
                "text_masked": masked.masked_text,
                # The two original fields, masked; text_masked is what is classified.
                **({"title_masked": mask_pii(title).masked_text, "body_masked": mask_pii(body).masked_text} if title_column else {}),
                "pii_detected": masked.baseline_detected,
                "privacy_direct_detected": masked.direct_detected,
                "pii_categories": list(masked.categories),
                "privacy_status": masked.privacy_status,
                "privacy_review_required": masked.review_required,
                "privacy_review_reasons": list(masked.review_reasons),
                "user_identifier_present": bool(user_identifier),
                "_user_key": normalize_identifier(user_identifier),
                "_source_id_key": normalize_identifier(source_id),
                # Use the exact stripped raw text for the audit candidate flag. The
                # value is held in memory only and is never written to derived data.
                "_text_key": raw_text.strip(),
            }
        )

    prepared, duplicate_summary = apply_duplicate_flags(pending)

    missing_values = {
        str(column): int(frame[column].isna().sum())
        for column in frame.columns
        if frame[column].isna().any()
    }
    file_record.update(
        {
            "parse_status": "ok",
            "record_count": len(frame),
            "customer_review_count": int(sum(item["is_customer_review"] for item in prepared)),
            "web_page_count": int(sum(not item["is_customer_review"] for item in prepared)),
            "missing_values": missing_values,
            "full_duplicate_rows": int(frame.duplicated().sum()),
            **duplicate_summary,
            "pii_text_records": int(sum(item["pii_detected"] for item in prepared)),
            "privacy_direct_pii_records": int(sum(item["privacy_direct_detected"] for item in prepared)),
            "privacy_review_records": int(sum(item["privacy_review_required"] for item in prepared)),
            "empty_text_records": int(sum(not item["text_masked"] for item in prepared)),
        }
    )
    return prepared, file_record


def prepare_raw_data(output_dir: Path = PROCESSED_DIR) -> dict[str, Any]:
    """Create masked, traceable derived records without excluding raw rows."""
    file_rows, duplicate_file_groups = _file_inventory()
    all_records: list[dict[str, Any]] = []
    prepared_files: list[dict[str, Any]] = []
    for file_row in file_rows:
        source = file_row["source"]
        path = ROOT / file_row["relative_path"]
        if path.suffix.lower() != ".csv":
            prepared_files.append(file_row)
            continue
        try:
            records, updated_file = _prepare_csv_file(source, path, file_row)
        except Exception as exc:
            file_row["parse_status"] = "error"
            file_row["validation_errors"] = [f"{type(exc).__name__}: {exc}"]
            records, updated_file = [], file_row
        all_records.extend(records)
        prepared_files.append(updated_file)

    report = {
        "stage": "stage_1_preparation",
        "raw_files_are_immutable": True,
        "records_excluded": 0,
        "duplicate_file_groups": duplicate_file_groups,
        "files": prepared_files,
        "totals": {
            "raw_files": len(prepared_files),
            "customer_feedback_files": sum(file["source"] != "company_reports" for file in prepared_files),
            "company_report_files": sum(file["source"] == "company_reports" for file in prepared_files),
            "prepared_records": len(all_records),
            "customer_review_records": sum(record["is_customer_review"] for record in all_records),
            "web_page_records": sum(not record["is_customer_review"] for record in all_records),
            "pii_text_records": sum(bool(record["pii_detected"]) for record in all_records),
            "privacy_direct_pii_records": sum(bool(record["privacy_direct_detected"]) for record in all_records),
            "privacy_review_records": sum(bool(record["privacy_review_required"]) for record in all_records),
            "privacy_status_counts": dict(Counter(record["privacy_status"] for record in all_records)),
        },
        "notes": [
            "Repeated text is retained and flagged; it is not treated as confirmed duplication.",
            "Crawler rows are web_page records and are excluded from customer_review_records.",
            "Original review text remains only in immutable raw files.",
            "Name and address matches use conservative heuristics and require manual privacy review.",
        ],
    }
    report["validation"] = validate_prepared_records(all_records)
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "prepared_evidence.jsonl").open("w", encoding="utf-8") as handle:
        for record in all_records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    (output_dir / "data_quality_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output_dir / "validation_report.json").write_text(
        json.dumps(report["validation"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output_dir / "file_inventory.json").write_text(
        json.dumps({"files": prepared_files, "duplicate_file_groups": duplicate_file_groups}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return report


def inventory_raw_files() -> list[dict[str, str]]:
    """Return paths and extensions for raw files without reading their contents."""
    inventory: list[dict[str, str]] = []
    for source, directory in SOURCE_DIRECTORIES.items():
        if not directory.exists():
            continue
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                inventory.append(
                    {
                        "source": source,
                        "relative_path": str(path.relative_to(ROOT)),
                        "extension": path.suffix.lower(),
                    }
                )
    return inventory


def inventory_raw_files() -> list[dict[str, str]]:
    """Return paths and extensions for raw files without reading their contents."""
    inventory: list[dict[str, str]] = []
    for source, directory in SOURCE_DIRECTORIES.items():
        if not directory.exists():
            continue
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                inventory.append(
                    {
                        "source": source,
                        "relative_path": str(path.relative_to(ROOT)),
                        "extension": path.suffix.lower(),
                    }
                )
    return inventory


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    if not args.prepare:
        print("Stage 1 preparation has not run. Use --prepare to create masked derived outputs.")
        return
    report = prepare_raw_data()
    print(
        "Prepared {records} derived records from {files} raw files; excluded 0 records.".format(
            records=report["totals"]["prepared_records"],
            files=report["totals"]["raw_files"],
        )
    )


if __name__ == "__main__":
    main()
