"""Prepare newly collected public records as a SUPPLEMENT to the existing corpus.

Nothing existing is rewritten: the canonical prepared_evidence.jsonl and
privacy_exclusion_manifest.json stay untouched. New records get their own
prepared file and manifest in data/processed/supplement_<run_id>/, built with
the same Evidence ID function, PII masking and privacy decision as Stage 1,
plus:
  * flat/house-number masking (export_rules.mask_flat_numbers);
  * date-window filtering (2026-08-01..2026-11-28);
  * exact and near-duplicate detection within the supplement and against the
    existing prepared corpus (duplicates are kept, flagged and excluded from
    classification, with a reference to the canonical record).

Corporate disclosures are passage-extracted separately (pipeline.corporate_passages)
and are never sent to the customer-review classifier.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from pipeline.export_rules import mask_flat_numbers
from pipeline.ingest import generate_evidence_id
from pipeline.pre_live_privacy_audit import _full_corpus_record_decision
from pipeline.privacy import mask_pii, normalize_for_comparison

ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = ROOT / "data" / "processed"
EXISTING_PREPARED_PATH = PROCESSED_DIR / "prepared_evidence.jsonl"
WINDOW_START = "2026-08-01"
WINDOW_END = "2026-11-28"
NEAR_DUPLICATE_JACCARD = 0.9
ELIGIBLE = "eligible_for_external_ai_processing"
EXCLUDED = "excluded"

SUPPLEMENT_SOURCES = {
    # source -> (raw path pattern, column map)
    "consumercomplaints_in": {
        "glob": "data/raw/customer_feedback/complaints_consumercomplaints_in/consumercomplaints_urban_company_{run_id}.csv",
        "source_id": "complaint_id", "url": "url", "date": "date_published", "rating": None,
        "text": lambda row: "\n\n".join(part for part in (row.get("title", "").strip(), row.get("text", "").strip()) if part),
        "collected_at": "collected_at_utc",
    },
    "apple_store_web": {
        "glob": "data/raw/customer_feedback/apple_store_web/apple_app_page_reviews_{run_id}.csv",
        "source_id": "review_id", "url": "url", "date": "date", "rating": "rating",
        "text": lambda row: "\n\n".join(part for part in (row.get("title", "").strip(), row.get("text", "").strip()) if part),
        "collected_at": "collected_at_utc",
    },
}


def _shingles(text: str, size: int = 3) -> set[str]:
    tokens = normalize_for_comparison(text).split()
    return {" ".join(tokens[i:i + size]) for i in range(max(1, len(tokens) - size + 1))} if tokens else set()


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _in_window(timestamp: str | None) -> bool:
    return bool(timestamp) and WINDOW_START <= str(timestamp)[:10] <= WINDOW_END


def build_supplement_records(raw_rows: dict[str, list[dict[str, Any]]], existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return prepared supplement records with eligibility and dedupe decisions attached."""
    existing_exact = {normalize_for_comparison(r.get("text_masked", "")): r["evidence_id"] for r in existing if r.get("record_type") == "customer_review"}
    existing_shingles = [(r["evidence_id"], _shingles(r.get("text_masked", ""))) for r in existing if r.get("record_type") == "customer_review"]
    records: list[dict[str, Any]] = []
    seen_exact: dict[str, str] = {}
    seen_shingles: list[tuple[str, set[str]]] = []
    for source, rows in raw_rows.items():
        config = SUPPLEMENT_SOURCES[source]
        for index, row in enumerate(rows):
            source_id = str(row.get(config["source_id"]) or f"row:{index + 1}")
            raw_text = config["text"](row)
            masked = mask_pii(mask_flat_numbers(raw_text))
            text_masked = mask_flat_numbers(masked.masked_text)
            date = str(row.get(config["date"]) or "") or None
            record = {
                "evidence_id": generate_evidence_id(source, row["_raw_relative_path"], source_id),
                "source": source,
                "source_category": source,
                "record_type": "customer_review",
                "is_customer_review": True,
                "raw_relative_path": row["_raw_relative_path"],
                "source_record_id": source_id,
                "source_url": str(row.get(config["url"]) or "") or None,
                "publication_timestamp": date,
                "collection_timestamp": str(row.get(config["collected_at"]) or "") or None,
                "rating": float(row[config["rating"]]) if config["rating"] and str(row.get(config["rating"]) or "").strip() else None,
                "text_masked": text_masked,
                "pii_detected": masked.baseline_detected,
                "privacy_direct_detected": masked.direct_detected,
                "pii_categories": list(masked.categories),
                "privacy_status": masked.privacy_status,
                "privacy_review_required": masked.review_required,
                "privacy_review_reasons": list(masked.review_reasons),
                "user_identifier_present": False,  # author fields are never collected
                "duplicate_flags": [],
                "duplicate_status": "retained",
                "supplement_flags": [],
            }
            key = normalize_for_comparison(text_masked)
            shingles = _shingles(text_masked)
            duplicate_of = existing_exact.get(key) or seen_exact.get(key)
            if not duplicate_of and len(key) >= 40:
                for other_id, other in seen_shingles + existing_shingles:
                    if _jaccard(shingles, other) >= NEAR_DUPLICATE_JACCARD:
                        duplicate_of = other_id
                        break
            if duplicate_of:
                # duplicate_status keeps the project's validated vocabulary; the
                # canonical reference and the exclusion live in separate fields.
                record["duplicate_flags"] = ["exact_or_near_duplicate"]
                record["duplicate_of"] = duplicate_of
                record["supplement_flags"].append("duplicate")
            else:
                seen_exact.setdefault(key, record["evidence_id"])
                seen_shingles.append((record["evidence_id"], shingles))
            if not _in_window(date):
                record["supplement_flags"].append("outside_date_window")
            if not text_masked.strip():
                record["supplement_flags"].append("empty_text")
            records.append(record)
    return records


def supplement_decision(record: dict[str, Any]) -> dict[str, Any]:
    decision = _full_corpus_record_decision(record)
    extra = list(record.get("supplement_flags") or [])
    if record.get("duplicate_of"):
        extra.append(f"duplicate_of:{record['duplicate_of']}")
    if extra:
        decision["reason_codes"] = decision["reason_codes"] + extra
        decision["processing_eligibility"] = EXCLUDED if decision["processing_eligibility"] == ELIGIBLE else decision["processing_eligibility"]
    decision["supplement"] = True
    return decision


def _read_rows(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row["_raw_relative_path"] = path.relative_to(ROOT).as_posix()
    return rows


def prepare_supplement(run_id: str) -> dict[str, Any]:
    out_dir = PROCESSED_DIR / f"supplement_{run_id}"
    prepared_path = out_dir / "prepared_evidence_supplement.jsonl"
    manifest_path = out_dir / "privacy_exclusion_manifest_supplement.json"
    for path in (prepared_path, manifest_path):
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite {path}")
    raw_rows = {}
    for source, config in SUPPLEMENT_SOURCES.items():
        path = ROOT / config["glob"].format(run_id=run_id)
        if path.exists():
            raw_rows[source] = _read_rows(path)
    existing = [json.loads(line) for line in EXISTING_PREPARED_PATH.open(encoding="utf-8") if line.strip()]
    records = build_supplement_records(raw_rows, existing)
    decisions = {record["evidence_id"]: supplement_decision(record) for record in records}
    out_dir.mkdir(parents=True, exist_ok=True)
    with prepared_path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps({k: v for k, v in record.items() if k != "supplement_flags"} | {"supplement_flags": record["supplement_flags"]}, ensure_ascii=False, sort_keys=True) + "\n")
    report = {
        "run_id": run_id,
        "raw_inputs": {source: rows[0]["_raw_relative_path"] for source, rows in raw_rows.items() if rows},
        "collected_by_source": {source: len(rows) for source, rows in raw_rows.items()},
        "eligibility_by_source": {
            source: dict(Counter(decisions[r["evidence_id"]]["processing_eligibility"] for r in records if r["source"] == source))
            for source in raw_rows
        },
        "outside_window_by_source": dict(Counter(r["source"] for r in records if "outside_date_window" in r["supplement_flags"])),
        "duplicates_by_source": dict(Counter(r["source"] for r in records if r.get("duplicate_of"))),
        "privacy_review_by_source": dict(Counter(r["source"] for r in records if r["privacy_review_required"])),
        "window": [WINDOW_START, WINDOW_END],
    }
    manifest_path.write_text(json.dumps({
        "manifest_type": "privacy_exclusion_manifest_supplement",
        "run_id": run_id,
        "prepared_record_count": len(records),
        "records_by_evidence_id": decisions,
        "report": report,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare a supplement from newly collected public records (offline)")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    print(json.dumps(prepare_supplement(args.run_id), indent=2))


if __name__ == "__main__":
    main()
