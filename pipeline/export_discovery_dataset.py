"""Build the 90-day discovery dataset (CSV + XLSX) from existing artifacts.

Inputs (read-only): the canonical prepared corpus and privacy manifest, the
supplement folder(s) from pipeline.prepare_supplement, the corporate passages
from pipeline.corporate_passages, and optionally a full-corpus predictions
JSONL. Nothing is sent to any provider.

Modes:
  * draft (default): model-derived fields are left blank and InstaHelp
    exclusion is pending; files are named *_DRAFT_preclassification.*
  * --final: every included customer row must have a successful prediction;
    InstaHelp rows (classifier service_category "instahelp") are excluded;
    files use the deliverable names. Refuses to run otherwise.

Scope of Raw_Data: customer reviews dated 2026-08-01..2026-11-28 that are
privacy-eligible, plus the corporate macro passages. Classified records outside
the window are not part of this 90-day dataset (they remain in the
classification outputs).
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font

from pipeline import export_rules as rules

ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = ROOT / "data" / "processed"
DELIVERABLES_DIR = ROOT / "deliverables"
WINDOW_START = "2026-08-01"
WINDOW_END = "2026-11-28"
ELIGIBLE = "eligible_for_external_ai_processing"
BASE_NAME = "urban_company_90d_discovery_data"

# Source-type rows for Source_Summary_Counts (the eight requested types).
SOURCE_TYPES = (
    ("1. Apple App Store", ("apple_store", "apple_store_web")),
    ("2. Google Play Store", ("google_play",)),
    ("3. Review & complaint sites (Trustpilot, MouthShut, ConsumerComplaints.in)", ("trustpilot", "consumercomplaints_in")),
    ("4. Reddit", ()),
    ("5. X/Twitter", ()),
    ("6. YouTube comments", ()),
    ("7. Shareholder letters / filings / transcripts", ("corporate_disclosure",)),
    ("8. Other public forums (Quora, Team-BHP, ...)", ()),
)
ACCESS_NOTES = {
    "1. Apple App Store": "Existing export (1,000 reviews, 2026-09-01..2026-11-20). New: public product page only (8 reviews, all before the window); the RSS feed is disallowed by robots.txt.",
    "2. Google Play Store": "Existing export only (10,000 reviews to 2026-11-21). No new collection: only Google's internal endpoint is available, which the access rules exclude.",
    "3. Review & complaint sites (Trustpilot, MouthShut, ConsumerComplaints.in)": "Trustpilot: existing 10 only (robots.txt disallows all). MouthShut: HTTP 403 bot protection, not bypassed. ConsumerComplaints.in: 18 collected (terms forbid harvesting personal information; author data not collected).",
    "4. Reddit": "Not collected: robots.txt disallows all; API requires OAuth.",
    "5. X/Twitter": "Not collected: login required.",
    "6. YouTube comments": "Not collected: authenticated API key required; scraping prohibited by terms.",
    "7. Shareholder letters / filings / transcripts": "6 documents (Q1 FY27 dated 2026-07-31, Q2 FY27 dated 2026-10-16: shareholder letter, call transcript, press release each) from the official investor-relations links. Counts are verbatim passages: 88 kept; 72 InstaHelp-primary and 30 Native-only passages excluded. Q1 FY27 passages predate the window and are included under the 'most recent FY27 releases' rule. NSE archive unreachable for this client.",
    "8. Other public forums (Quora, Team-BHP, ...)": "Not collected: Quora robots.txt disallows; Team-BHP HTTP 403 bot protection.",
}


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()] if path.exists() else []


def _in_window(date: str | None) -> bool:
    return bool(date) and WINDOW_START <= str(date)[:10] <= WINDOW_END


def load_inputs(supplement_dirs: list[Path]) -> dict[str, Any]:
    canonical = _jsonl(PROCESSED_DIR / "prepared_evidence.jsonl")
    manifest = json.loads((PROCESSED_DIR / "privacy_exclusion_manifest.json").read_text(encoding="utf-8"))["records_by_evidence_id"]
    records = [(record, manifest.get(record["evidence_id"], {})) for record in canonical]
    corporate: list[dict[str, Any]] = []
    for directory in supplement_dirs:
        supplement_manifest = json.loads((directory / "privacy_exclusion_manifest_supplement.json").read_text(encoding="utf-8"))["records_by_evidence_id"]
        records += [(record, supplement_manifest.get(record["evidence_id"], {})) for record in _jsonl(directory / "prepared_evidence_supplement.jsonl")]
        corporate += _jsonl(directory / "corporate_passages.jsonl")
    return {"records": records, "corporate": corporate}


def latest_predictions(path: Path | None) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in _jsonl(path) if path else []:
        latest[str(row.get("evidence_id"))] = row
    return latest


def build_rows(inputs: dict[str, Any], predictions: dict[str, dict[str, Any]], *, final: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Counter]]:
    rows: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    tally: dict[str, Counter] = defaultdict(Counter)
    seen_source_ids: set[tuple[str, str]] = set()
    missing_predictions = 0
    for record, decision in inputs["records"]:
        source = record["source"]
        if record.get("record_type") != "customer_review":
            tally[source]["excluded_not_customer_review"] += 1
            continue
        tally[source]["collected"] += 1
        date = str(record.get("publication_timestamp") or "")[:10] or None
        if not _in_window(date):
            tally[source]["excluded_outside_window"] += 1
            continue
        tally[source]["in_window"] += 1
        if decision.get("processing_eligibility") != ELIGIBLE:
            reason = "excluded_privacy_review" if decision.get("processing_eligibility") == "requires_manual_review" else "excluded_other"
            tally[source][reason] += 1
            continue
        key = (source, str(record.get("source_record_id")))
        if key in seen_source_ids:
            tally[source]["deduplicated_same_source_id"] += 1
            continue
        seen_source_ids.add(key)
        tally[source]["eligible"] += 1
        text = rules.mask_flat_numbers(str(record.get("text_masked") or ""))
        prediction = predictions.get(record["evidence_id"])
        labels = (prediction or {}).get("codebook_labels") or {}
        classified = bool(prediction) and prediction.get("prediction_status") == "success"
        if final and not classified:
            missing_predictions += 1
            continue
        if classified and rules.is_instahelp(labels, text):
            tally[source]["excluded_instahelp"] += 1
            continue
        repeat = rules.map_repeat_signal(labels) if classified else ""
        rows.append({
            "record_id": "",
            "source_id": str(record.get("source_record_id") or ""),
            "source_platform": rules.SOURCE_PLATFORM_BY_SOURCE[source],
            "source_url": str(record.get("source_url") or rules.LISTING_URL_BY_SOURCE.get(source, "")),
            "post_date": date,
            "verbatim_text": text,
            "service_category": rules.map_service_category(labels) if classified else "",
            "is_instahelp": "FALSE" if classified else "",
            "booking_journey_stage": rules.map_journey_stage(labels) if classified else "",
            "repeat_signal": repeat,
            "off_app_alternative": rules.map_off_app_alternative(labels, text) if classified else "",
            "city_or_tier": rules.city_or_tier(text),
            "household_type": rules.household_type(text),
            "sentiment_polarity": rules.map_sentiment(labels) if classified else "",
            "bias_bucket": rules.bias_bucket(source, repeat) if classified or source in rules.COMPLAINT_PORTAL_SOURCES else "",
        })
        provenance.append({
            "evidence_id": record["evidence_id"], "source": source, "raw_relative_path": record.get("raw_relative_path"),
            "collection_timestamp": record.get("collection_timestamp"), "url_basis": "per-record URL" if record.get("source_url") else "store listing URL (no per-review URL exposed)",
            "classification_status": (prediction or {}).get("prediction_status", "not_classified"),
            "validation_status": (prediction or {}).get("validation_status", ""),
            "model": (prediction or {}).get("model", ""), "duplicate_status": record.get("duplicate_status", ""),
        })
        tally[source]["included"] += 1
    if final and missing_predictions:
        raise RuntimeError(f"--final requires a successful prediction for every included record; {missing_predictions} are missing")
    for passage in inputs["corporate"]:
        tally["corporate_disclosure"]["collected"] += 1
        # Corporate releases are included by rule ("most recent FY27 releases"),
        # not by the window; count window membership honestly.
        tally["corporate_disclosure"]["in_window" if _in_window(passage.get("post_date")) else "included_outside_window_by_rule"] += 1
        tally["corporate_disclosure"]["eligible"] += 1
        tally["corporate_disclosure"]["included"] += 1
        rows.append({
            "record_id": "", "source_id": passage["source_id"], "source_platform": "Shareholder Letter/Transcript",
            "source_url": passage["source_url"], "post_date": passage.get("post_date"), "verbatim_text": passage["text"],
            "service_category": "Corporate/Macro", "is_instahelp": "FALSE", "booking_journey_stage": "Macro Benchmark",
            "repeat_signal": "Neutral/Unclear", "off_app_alternative": "None Mentioned", "city_or_tier": "Unknown",
            "household_type": "Unknown", "sentiment_polarity": "Neutral", "bias_bucket": "Official Corporate Disclosure",
        })
        provenance.append({
            "evidence_id": passage["evidence_id"], "source": "corporate_disclosure", "raw_relative_path": passage["raw_relative_path"],
            "collection_timestamp": passage["collected_at_utc"], "url_basis": f"document URL; page {passage['page']}; date basis: {passage['post_date_basis']}",
            "classification_status": "not_sent_to_classifier (corporate disclosure)", "validation_status": "", "model": "",
            "duplicate_status": "retained",
        })
    order = sorted(range(len(rows)), key=lambda i: (rows[i]["post_date"] or "9999", rows[i]["source_platform"], rows[i]["source_id"]))
    rows = [rows[i] for i in order]
    provenance = [provenance[i] for i in order]
    for number, (row, prov) in enumerate(zip(rows, provenance), start=1):
        row["record_id"] = f"UC_{number:04d}"
        prov["record_id"] = row["record_id"]
    return rows, provenance, tally


def source_summary(tally: dict[str, Counter]) -> list[dict[str, Any]]:
    summary = []
    for label, sources in SOURCE_TYPES:
        totals = Counter()
        for source in sources:
            totals.update(tally.get(source, Counter()))
        summary.append({
            "source_type": label,
            "collected_records": totals["collected"],
            "in_window": totals["in_window"],
            "included_outside_window_by_rule": totals["included_outside_window_by_rule"],
            "eligible": totals["eligible"],
            "excluded_outside_window": totals["excluded_outside_window"],
            "excluded_privacy_review": totals["excluded_privacy_review"],
            "excluded_instahelp": totals["excluded_instahelp"],
            "excluded_other": totals["excluded_other"],
            "deduplicated": totals["deduplicated_same_source_id"],
            "included_in_raw_data": totals["included"],
            "access_and_coverage_notes": ACCESS_NOTES[label],
        })
    return summary


DATA_DICTIONARY = (
    ("record_id", "Sequential ID UC_0001.. ordered by post_date, platform, source_id.", "UC_0001 ...", "Assigned at export"),
    ("source_id", "The platform's own record ID (review/complaint ID) or document#page-sentence for corporate passages.", "string", "Source data"),
    ("source_platform", "Where the record was collected.", ", ".join(rules.SOURCE_PLATFORMS), "Fixed mapping from project source"),
    ("source_url", "Per-record URL where the platform exposes one; otherwise the public store listing URL (App/Play Store); document URL for corporate rows.", "URL", "Source data"),
    ("post_date", "Publication date as stated by the source (YYYY-MM-DD). Never inferred; empty if unverifiable. Corporate: date stated in the document, else PDF creation date.", "YYYY-MM-DD or empty", "Source data"),
    ("verbatim_text", "Original text, unparaphrased, with privacy masking only: [PHONE], [EMAIL], [FLAT_NO] and the project's other mask tokens. Complaint and App Store web rows are 'title + blank line + body'. Corporate passages: whitespace-normalised PDF text.", "text", "Source data + masking"),
    ("service_category", "Mapped from classifier label service_category: beauty->Salon/Spa; appliance_repair->Appliance Repair; cleaning, pest_control->Cleaning/Pest Control; plumbing, electrical, repairs->Plumbing/Electrical/Carpentry; painting->Painting; other, unknown->Multi-Category/General; corporate->Corporate/Macro.", ", ".join(rules.SERVICE_CATEGORIES), "MODEL-DERIVED (mapping)"),
    ("is_instahelp", "FALSE for every included row. Rows the classifier labels instahelp are excluded and counted in Source_Summary_Counts.", "FALSE", "MODEL-DERIVED (exclusion)"),
    ("booking_journey_stage", "First matching rule: refund/recovery requested -> Redo / Warranty / Refund Issue; explicit switch, switched, or used a local technician/another provider -> Churned / Switched to Local; explicit repeat or rebooked -> Repeat Booking (<90 Days) (the 90-day timing is NOT verifiable from reviews); pre-booking stages, considering/delayed/did not book -> Unmet Need / Pre-Booking; otherwise First-Time Anchor Experience. Corporate -> Macro Benchmark.", ", ".join(rules.JOURNEY_STAGES), "MODEL-DERIVED (mapping)"),
    ("repeat_signal", "explicit_repeat -> Explicit Repeat; explicit_non_return or explicit_switch -> Explicit Non-Repeat; any off-app alternative without an explicit statement -> Silent Churn Proxy; otherwise (including intent only) Neutral/Unclear.", ", ".join(rules.REPEAT_SIGNALS), "MODEL-DERIVED (mapping)"),
    ("off_app_alternative", "Text rule for a partner offering off-app/direct service -> Direct UC Partner Poaching; WhatsApp/MyGate recommendation -> Apartment WhatsApp/MyGate; neighbour/family -> Neighbour/Family Referral; local technician -> Local Technician; another provider AND a named competitor app -> Competitor App; otherwise None Mentioned.", ", ".join(rules.OFF_APP_ALTERNATIVES), "MODEL-DERIVED + text rule"),
    ("city_or_tier", "City only when the text explicitly names exactly one known Indian city (aliases normalised, e.g. Bangalore->Bengaluru); otherwise Unknown. Never inferred.", "city name or Unknown", "EXPORT-ONLY rule"),
    ("household_type", "Only explicit self-descriptions (e.g. 'joint family', 'my wife and kids', 'I live alone', 'my landlord'); conflicting or none -> Unknown.", ", ".join(rules.HOUSEHOLD_TYPES), "EXPORT-ONLY rule"),
    ("sentiment_polarity", "Classifier sentiment; codebook 'unknown' -> Neutral. Corporate rows -> Neutral.", ", ".join(rules.SENTIMENTS), "MODEL-DERIVED (mapping)"),
    ("bias_bucket", "Precedence: corporate -> Official Corporate Disclosure; repeat_signal Silent Churn Proxy -> Silent Churn Signal; complaint/review portals (ConsumerComplaints.in, Trustpilot) -> Complaint Portal Skew; otherwise Organic Discussion.", ", ".join(rules.BIAS_BUCKETS), "EXPORT-ONLY rule"),
)


def write_outputs(rows: list[dict[str, Any]], provenance: list[dict[str, Any]], summary: list[dict[str, Any]], *, final: bool, out_dir: Path) -> dict[str, str]:
    name = BASE_NAME if final else f"{BASE_NAME}_DRAFT_preclassification"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path, xlsx_path, prov_path = out_dir / f"{name}.csv", out_dir / f"{name}.xlsx", out_dir / f"{name}_provenance.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rules.EXPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with prov_path.open("w", encoding="utf-8", newline="") as handle:
        columns = ["record_id", "evidence_id", "source", "raw_relative_path", "collection_timestamp", "url_basis",
                   "classification_status", "validation_status", "model", "duplicate_status"]
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(provenance)
    workbook = Workbook()
    raw = workbook.active
    raw.title = "Raw_Data"
    raw.append(list(rules.EXPORT_COLUMNS))
    for row in rows:
        raw.append([row[column] for column in rules.EXPORT_COLUMNS])
    counts = workbook.create_sheet("Source_Summary_Counts")
    counts.append(list(summary[0].keys()))
    for item in summary:
        counts.append(list(item.values()))
    dictionary = workbook.create_sheet("Data_Dictionary")
    dictionary.append(["column", "definition_and_rule", "allowed_values", "derivation"])
    for entry in DATA_DICTIONARY:
        dictionary.append(list(entry))
    if not final:
        dictionary.append([])
        dictionary.append(["DRAFT NOTICE", "Pre-classification draft: model-derived columns are blank and InstaHelp exclusion is pending until the approved classification run completes. record_id values are provisional.", "", ""])
    for sheet in workbook.worksheets:
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
    workbook.save(xlsx_path)
    return {"csv": str(csv_path.relative_to(ROOT)), "xlsx": str(xlsx_path.relative_to(ROOT)), "provenance": str(prov_path.relative_to(ROOT))}


def main() -> None:
    parser = argparse.ArgumentParser(description="Export the 90-day discovery dataset (offline)")
    parser.add_argument("--supplement-dir", type=Path, action="append", default=[])
    parser.add_argument("--predictions", type=Path, default=None, help="full-corpus predictions JSONL (required with --final)")
    parser.add_argument("--final", action="store_true")
    parser.add_argument("--out-dir", type=Path, default=DELIVERABLES_DIR)
    args = parser.parse_args()
    if args.final and not args.predictions:
        parser.error("--final requires --predictions")
    inputs = load_inputs([ROOT / d if not d.is_absolute() else d for d in args.supplement_dir])
    rows, provenance, tally = build_rows(inputs, latest_predictions(args.predictions), final=args.final)
    if args.final:
        problems = [(row["record_id"], issue) for row in rows for issue in rules.validate_export_row(row)]
        if problems:
            raise SystemExit(f"Export validation failed: {problems[:5]}")
    summary = source_summary(tally)
    paths = write_outputs(rows, provenance, summary, final=args.final, out_dir=args.out_dir)
    print(json.dumps({"rows": len(rows), "by_platform": Counter(r["source_platform"] for r in rows), "files": paths,
                      "summary": [{k: v for k, v in s.items() if k != "access_and_coverage_notes"} for s in summary]}, indent=2, default=dict))


if __name__ == "__main__":
    main()
