"""Extract verbatim customer/quality passages from collected corporate disclosures.

Corporate rows are macro benchmarks (service_category "Corporate/Macro",
booking_journey_stage "Macro Benchmark") and are NEVER sent to the
customer-review classifier.

Rules (documented in docs/public_collection_2026-11-28.md):
  * Text is extracted with pypdf; only whitespace is normalised (PDF line
    breaks), wording is not changed.
  * Text is split into sentences and grouped into passages of up to
    MAX_PASSAGE_CHARS. A passage is kept when it discusses customers,
    repeat/retention, ratings/quality or trust AND core home services.
  * Passages primarily about InstaHelp (quick-service housekeeping) are
    excluded, unless the mention is "ex-InstaHelp"/"excluding InstaHelp".
    Passages only about Native products are excluded.
  * Exact/near-duplicate passages across documents (press releases repeat
    the letter) keep the first occurrence, letters before press releases.
  * post_date is the date stated in the document text, or, where the text
    carries none, the PDF CreationDate metadata (the basis is recorded).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from pipeline.prepare_supplement import NEAR_DUPLICATE_JACCARD, _jaccard, _shingles

ROOT = Path(__file__).resolve().parents[1]
MAX_PASSAGE_CHARS = 700
MIN_PASSAGE_CHARS = 120

_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_STATED_DATE = re.compile(rf"\b({_MONTH})\s+(\d{{1,2}}),\s+(20\d\d)\b")
_CUSTOMER = re.compile(r"(?i)\b(repeat\w*|retention|retain\w*|cohort\w*|customers?|consumers?|ratings?|quality|NPS|trust\w*|satisf\w*|complain\w*|rework|redo|warranty)\b")
_CORE = re.compile(r"(?i)\b(india consumer services|home services?|core (?:business|services?)|categor\w*|beauty|salon|spa|cleaning|pest|appliance|repair\w*|plumb\w*|electric\w*|carpent\w*|paint\w*|service professionals?|professionals?)\b")
_INSTAHELP = re.compile(r"(?i)\binsta\s?help\b")
_EX_INSTAHELP = re.compile(r"(?i)\b(ex[- ]insta\s?help|excluding insta\s?help|other than insta\s?help)\b")
_NATIVE = re.compile(r"(?i)\bnative\b")
DOCUMENT_ORDER = ("shareholder_letter", "earnings_call_transcript", "results_press_release")
MONTHS = {m: i for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August",
                                      "September", "October", "November", "December"), start=1)}


def normalise_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def stated_or_metadata_date(reader: PdfReader, first_pages_text: str) -> tuple[str | None, str]:
    match = _STATED_DATE.search(first_pages_text)
    if match:
        return f"{match.group(3)}-{MONTHS[match.group(1)]:02d}-{int(match.group(2)):02d}", "date stated in document text"
    created = str((reader.metadata or {}).get("/CreationDate", ""))
    created_match = re.match(r"D:(\d{4})(\d{2})(\d{2})", created)
    if created_match:
        return "-".join(created_match.groups()), "PDF CreationDate metadata (no date stated in text)"
    return None, "unknown"


def split_passages(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z“\"(])", text)
    passages, current = [], ""
    for sentence in sentences:
        if current and len(current) + 1 + len(sentence) > MAX_PASSAGE_CHARS:
            passages.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        passages.append(current)
    return passages


def passage_decision(passage: str) -> tuple[bool, str]:
    if len(passage) < MIN_PASSAGE_CHARS:
        return False, "too_short"
    if _INSTAHELP.search(passage) and not _EX_INSTAHELP.search(passage):
        return False, "instahelp_primary"
    if _NATIVE.search(passage) and not _CORE.search(passage):
        return False, "native_products_only"
    if _CUSTOMER.search(passage) and _CORE.search(passage):
        return True, "customer_and_core_home_services"
    return False, "not_customer_or_core_relevant"


def extract_corporate_passages(collection_log: Path) -> dict[str, Any]:
    log = json.loads(collection_log.read_text(encoding="utf-8"))
    documents = sorted(
        (d for d in log.get("corporate_documents", []) if d.get("status") == "collected"),
        key=lambda d: (d["period"], DOCUMENT_ORDER.index(d["document_type"])),
    )
    kept: list[dict[str, Any]] = []
    kept_shingles: list[set[str]] = []
    counts: dict[str, dict[str, int]] = {}
    for document in documents:
        path = ROOT / document["raw_relative_path"]
        reader = PdfReader(str(path))
        page_texts = [normalise_whitespace(page.extract_text() or "") for page in reader.pages]
        post_date, date_basis = stated_or_metadata_date(reader, " ".join(page_texts[:2]))
        tally = counts.setdefault(document["raw_relative_path"], {})
        for page_number, page_text in enumerate(page_texts, start=1):
            for index, passage in enumerate(split_passages(page_text), start=1):
                keep, reason = passage_decision(passage)
                if keep:
                    shingles = _shingles(passage)
                    if any(_jaccard(shingles, other) >= NEAR_DUPLICATE_JACCARD for other in kept_shingles):
                        keep, reason = False, "duplicate_of_earlier_passage"
                tally[reason] = tally.get(reason, 0) + 1
                if not keep:
                    continue
                kept_shingles.append(shingles)
                source_id = f"{Path(document['raw_relative_path']).stem}#p{page_number}-s{index}"
                kept.append({
                    "evidence_id": "ev_" + hashlib.sha256(f"corporate_disclosure|{document['raw_relative_path']}|{source_id}".encode()).hexdigest()[:32],
                    "source": "corporate_disclosure",
                    "record_type": "corporate_disclosure",
                    "document_type": document["document_type"],
                    "period": document["period"],
                    "source_id": source_id,
                    "source_url": document["url"],
                    "raw_relative_path": document["raw_relative_path"],
                    "page": page_number,
                    "post_date": post_date,
                    "post_date_basis": date_basis,
                    "text": passage,
                    "selection_reason": reason,
                    "collected_at_utc": document["collected_at_utc"],
                })
    return {"passages": kept, "decision_counts_by_document": counts}


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract corporate macro passages (offline)")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    out_dir = ROOT / "data" / "processed" / f"supplement_{args.run_id}"
    out_path = out_dir / "corporate_passages.jsonl"
    if out_path.exists():
        raise FileExistsError(f"Refusing to overwrite {out_path}")
    result = extract_corporate_passages(ROOT / "data" / "raw" / "collection_logs" / f"public_collection_{args.run_id}_corporate.json")
    out_dir.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for passage in result["passages"]:
            handle.write(json.dumps(passage, ensure_ascii=False, sort_keys=True) + "\n")
    (out_dir / "corporate_passages_report.json").write_text(json.dumps({
        "passages_kept": len(result["passages"]),
        "by_document": {k: sum(1 for p in result["passages"] if p["raw_relative_path"] == k) for k in result["decision_counts_by_document"]},
        "decision_counts_by_document": result["decision_counts_by_document"],
        "dates": sorted({(p["period"], p["document_type"], p["post_date"], p["post_date_basis"]) for p in result["passages"]}),
    }, ensure_ascii=False, indent=2, default=list) + "\n", encoding="utf-8")
    print(json.dumps({"passages_kept": len(result["passages"]), "decision_counts_by_document": result["decision_counts_by_document"]}, indent=2))


if __name__ == "__main__":
    main()
