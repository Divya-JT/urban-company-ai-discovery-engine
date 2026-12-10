"""Extract individual reviews from the complaint web pages in the raw folder as a SUPPLEMENT. Offline.

    python -m pipeline.extract_complaint_pages --run-id pages20261122

The 11 page records of the canonical corpus stay as they are (web pages, never classified). Extracted records get their
own prepared file and manifest, with the same Evidence ID function, masking, privacy decision and duplicate check as the
other supplement. Nothing is guessed:
  * MouthShut: each review has its own link, title and date. A relative date ("13 days ago") is not turned into a date.
  * ConsumerComplaints.in listings: blocks end with "Helpful", but have no date and no link of their own, and most are cut
    off. They are recorded and kept out of classification (no_publication_date).
  * Any other page: no record.
Who ran the crawl behind those pages is not recorded anywhere, so no collector is claimed. The page URL and raw path are kept.
Author names, profile links and the address/website fields are not stored.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pipeline.corpus_scope import CorpusScope
from pipeline.export_rules import mask_flat_numbers
from pipeline.ingest import compose_review_text, generate_evidence_id
from pipeline.prepare_supplement import EXISTING_PREPARED_PATH, NEAR_DUPLICATE_JACCARD, PROCESSED_DIR, ROOT, _in_window, _jaccard, _shingles, supplement_decision
from pipeline.privacy import mask_pii, normalize_for_comparison, sanitize_source_url

RAW_GLOB = "data/raw/customer_feedback/complaints/*.csv"
MOUTHSHUT, LISTING = "mouthshut_page_extract", "consumercomplaints_listing_extract"
_REVIEW = re.compile(
    r"^\*\*\[(?P<title>[^\n]+?)\]\((?P<url>https://www\.mouthshut\.com/review/[^)\s]+)\)\*\*[ \t]*\n+(?P<date>[^\n]+)\n(?P<body>.*?)"
    r"^!\[\]\(https://www\.mouthshut\.com/Images/like-icon\.svg\)", re.M | re.S)
_DATE = re.compile(r"([A-Z][a-z]{2} \d{2}, \d{4}) \d{2}:\d{2} [AP]M(?: \(via .*\))?")
_RELATIVE = re.compile(r"\d+ (?:minute|hour|day|week|month)s? ago(?: \(via .*\))?")
_INTRO_END = "SUBMIT A COMPLAINT"


def _plain(text: str) -> str:
    """Markdown marks removed; wording unchanged."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>~])", r"\1", text)
    text = re.sub(r"\*\*", "", text)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line.strip() for line in text.split("\n"))).strip()


def mouthshut_reviews(markdown: str) -> list[dict[str, Any]]:
    """Complete blocks only. ``date`` is None unless the page states a calendar date."""
    found = []
    for match in _REVIEW.finditer(markdown):
        stated = match["date"].strip()
        exact = _DATE.fullmatch(stated)
        if not exact and not _RELATIVE.fullmatch(stated):
            continue  # not the expected structure: leave it alone
        body = _plain(match["body"])
        if not body or "**[" in match["body"]:
            continue  # the block ran into the next one
        found.append({
            "source_id": match["url"].rstrip("/").rsplit("/", 1)[-1], "url": match["url"], "title": _plain(match["title"]), "body": body,
            "date": datetime.strptime(exact[1], "%b %d, %Y").date().isoformat() if exact else None,
            "flags": [] if exact else ["relative_publication_date"],
        })
    return found


def listing_blocks(markdown: str) -> list[dict[str, Any]]:
    if _INTRO_END not in markdown:
        return []
    found = []
    for block in re.split(r"^Helpful[ \t]*$", markdown.split(_INTRO_END, 1)[1], flags=re.M)[:-1]:
        lines = [line for line in block.split("\n") if not re.match(r"\s*(?:\|\s*)?(?:\*\*(?:Address|Website):\*\*|---|\|?\s*\|?\s*$)", line) or not line.strip()]
        body = _plain("\n".join(lines))
        if not body:
            continue
        flags = ["no_publication_date"]
        if re.search(r"(?:\.{3}|…)\s*$", body):
            flags.append("truncated_excerpt")
        if re.search(r"(?mi)^view replies$|team urban\s?company|team urbanclap", body):
            flags.append("may_contain_company_reply")
        found.append({"source_id": None, "url": None, "title": "", "body": body, "date": None, "flags": flags})
    return found


def extract(rows: list[dict[str, str]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(records without privacy decisions, one summary per page)."""
    records, pages = [], []
    for number, row in enumerate(rows, start=1):
        page_url = sanitize_source_url(row.get("url")) or ""
        host, markdown = urlsplit(page_url).netloc, (row.get("markdown") or "").replace("\r\n", "\n")
        source, items = (MOUTHSHUT, mouthshut_reviews(markdown)) if host == "www.mouthshut.com" else (LISTING, listing_blocks(markdown)) if host == "www.consumercomplaints.in" else ("", [])
        seen: Counter[str] = Counter()
        for item in items:
            key = item["source_id"]
            if key is None:
                digest = hashlib.sha256(item["body"].encode("utf-8")).hexdigest()[:16]
                seen[digest] += 1
                key = f"{urlsplit(page_url).path}#{digest}" + (f"-{seen[digest]}" if seen[digest] > 1 else "")
            records.append({**item, "source": source, "source_id": key, "page_url": page_url, "page_number": number, "collected_at": row.get("crawl/loadedTime")})
        pages.append({"page": number, "url": page_url, "source": source or None, "records": len(items)})
    return records, pages


def prepare(items: list[dict[str, Any]], raw_path: str, existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    reviews = [r for r in existing if r.get("record_type") == "customer_review"]
    exact = {normalize_for_comparison(r.get("text_masked", "")): r["evidence_id"] for r in reviews}
    shingles = [(r["evidence_id"], _shingles(r.get("text_masked", ""))) for r in reviews]
    starts = [(r["evidence_id"], normalize_for_comparison(r.get("text_masked", ""))) for r in reviews if r["source"] == "consumercomplaints_in"]
    done: list[dict[str, Any]] = []
    for item in items:
        masked = mask_pii(mask_flat_numbers(compose_review_text(item["title"], item["body"])))
        text = mask_flat_numbers(masked.masked_text)
        record = {
            "evidence_id": generate_evidence_id(item["source"], raw_path, item["source_id"]), "source": item["source"], "source_category": "complaints",
            "record_type": "customer_review", "is_customer_review": True, "raw_relative_path": raw_path, "source_record_id": item["source_id"],
            "source_url": item["url"] or item["page_url"], "source_page_url": item["page_url"], "source_page_number": item["page_number"],
            "publication_timestamp": item["date"], "collection_timestamp": item["collected_at"], "rating": None, "text_masked": text,
            "title_masked": mask_pii(item["title"]).masked_text, "body_masked": mask_flat_numbers(mask_pii(mask_flat_numbers(item["body"])).masked_text),
            "pii_detected": masked.baseline_detected, "privacy_direct_detected": masked.direct_detected, "pii_categories": list(masked.categories),
            "privacy_status": masked.privacy_status, "privacy_review_required": masked.review_required, "privacy_review_reasons": list(masked.review_reasons),
            "user_identifier_present": False, "duplicate_flags": [], "duplicate_status": "retained", "supplement_flags": list(item["flags"]),
        }
        key, own = normalize_for_comparison(text), _shingles(text)
        duplicate = exact.get(key)
        if not duplicate and len(key) >= 40:
            duplicate = next((other for other, s in shingles if _jaccard(own, s) >= NEAR_DUPLICATE_JACCARD), None)
            # An excerpt of a full complaint that was collected separately. Long and literal, so it can't be chance.
            start = key.rstrip(".… ")[:120] if item["source"] == LISTING else ""
            duplicate = duplicate or (next((other for other, full in starts if start in full), None) if len(start) >= 40 else None)
        if duplicate:
            record["duplicate_flags"], record["duplicate_of"] = ["exact_or_near_duplicate"], duplicate
            record["supplement_flags"].append("duplicate")
        else:
            exact.setdefault(key, record["evidence_id"])
            shingles.append((record["evidence_id"], own))
        if record["publication_timestamp"] and not _in_window(record["publication_timestamp"]):
            record["supplement_flags"].append("outside_date_window")
        done.append(record)
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract individual reviews from the complaint web pages (offline)")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    out = PROCESSED_DIR / f"supplement_{args.run_id}"
    prepared_path, manifest_path = out / "prepared_evidence_supplement.jsonl", out / "privacy_exclusion_manifest_supplement.json"
    for path in (prepared_path, manifest_path):
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite {path}")
    (raw,) = sorted(ROOT.glob(RAW_GLOB))
    csv.field_size_limit(2**31 - 1)
    with raw.open(encoding="utf-8-sig", newline="") as handle:
        items, pages = extract(list(csv.DictReader(handle)))
    existing = []
    for path in [EXISTING_PREPARED_PATH, *sorted(PROCESSED_DIR.glob("supplement_*/prepared_evidence_supplement.jsonl"))]:
        existing += [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
    withheld = CorpusScope.from_config().withheld  # not compared with anything
    records = prepare(items, raw.relative_to(ROOT).as_posix(), [r for r in existing if r["evidence_id"] not in withheld])
    if len({r["evidence_id"] for r in records} | {r["evidence_id"] for r in existing}) != len(records) + len(existing):
        raise RuntimeError("Evidence IDs are not unique")
    decisions = {r["evidence_id"]: supplement_decision(r) for r in records}
    report = {"run_id": args.run_id, "pages": pages, "eligibility": {
        s: dict(Counter(decisions[r["evidence_id"]]["processing_eligibility"] for r in records if r["source"] == s)) for s in (MOUTHSHUT, LISTING)}}
    out.mkdir(parents=True, exist_ok=True)
    prepared_path.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in records), encoding="utf-8", newline="\n")
    manifest_path.write_text(json.dumps({"manifest_type": "privacy_exclusion_manifest_supplement", "run_id": args.run_id, "prepared_record_count": len(records),
                                         "records_by_evidence_id": decisions, "report": report}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
