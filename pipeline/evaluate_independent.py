"""Single-reviewer reference evaluation v1 of the frozen rule-based classifier.

    python -m pipeline.evaluate_independent status
    python -m pipeline.evaluate_independent prepare [--cutoff 2026-12-24]
    python -m pipeline.evaluate_independent sample
    python -m pipeline.evaluate_independent import-labels
    python -m pipeline.evaluate_independent import-second-look
    python -m pipeline.evaluate_independent repeat-sheet
    python -m pipeline.evaluate_independent import-repeat
    python -m pipeline.evaluate_independent score

One human reviewer labels a stratified sample of reviews published after the rules were frozen; the frozen
rules are compared with those labels. It is NOT independent human validation, NOT inter-reviewer agreement
and NOT ground truth. Method: docs/evaluation_methodology_independent_v1.md.

Separation from production: raw input only from data/raw/evaluation_independent_v1/, output only to
data/evaluation/independent_v1/. Nothing under data/raw/customer_feedback/ or data/processed/ is written,
config.yaml is not read for scope, and the production classifier is only called (classify_text), never changed.
No network, no model, no API. Every output is written once: an existing file is never overwritten with
different content, and a workbook that exists is never replaced.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from dashboard.redact import mask_names
from pipeline import ingest
from pipeline.evaluate_rules import _scores, multilabel_metrics
from pipeline.pre_live_privacy_audit import EXCLUDED_PROCESSING, MANUAL_REVIEW_PROCESSING, _full_corpus_record_decision
from pipeline.prepare_supplement import SUPPLEMENT_SOURCES, build_supplement_records
from pipeline.privacy import contains_detectable_pii
from pipeline.rule_classifier import AMBIGUOUS, CLASSIFIED, UNMATCHED, RuleSet, classify_text, load_rules
from pipeline.run_rule_classification import privacy_problem

ROOT = Path(__file__).resolve().parents[1]

# ------------------------------------------------------------------ fixed before any data is seen
FROZEN_FINGERPRINT = "6084a005432a3bec4f54f742361d8880880cbe0870ff2184bfa7d0b440b8227a"  # rules file + engine
FROZEN_VERSION = "1.2.0"
RULES_LAST_CHANGED = "2026-12-02"
LATEST_PROJECT_REVIEW_DATE = "2026-11-21"
WINDOW_START = "2026-12-03"           # first full day after the last rule change
DEFAULT_CUTOFF = "2026-12-24"
SAMPLE_SEED = "uc-single-reviewer-v1-2026-12-07"
MIN_SUPPORT = 30                      # reference positives needed before a rate is reported
REPEAT_SIZE = 40
REPEAT_GAP_DAYS = 7
BOOTSTRAP_REPLICATES = 2000
EXCERPTS_PER_ERROR_TYPE = 5
EXCERPT_CHARS = 200

# A classified review is placed by its rarest predicted category (Oct-Nov 2026 rule frequencies, rarest first).
RARITY_ORDER = ("policy", "packages", "device", "app", "quality", "conduct", "pricing", "booking", "support")
LOW_RATING, HIGH_OR_NO_RATING = "unmatched:low_rating", "unmatched:high_or_no_rating"
STRATA = (*(f"classified:{c}" for c in RARITY_ORDER), "ambiguous", LOW_RATING, HIGH_OR_NO_RATING)
ALLOCATION = {**{f"classified:{c}": 20 for c in RARITY_ORDER}, "ambiguous": 60, LOW_RATING: 80, HIGH_OR_NO_RATING: 40}
MAIN_SOURCES = ("google_play", "apple_store")
OTHER_SOURCES = "other_sources"       # every other source: a census sub-stratum inside each stratum
INGEST_SOURCES = ("google_play", "apple_store", "trustpilot")            # formats of pipeline.ingest
SUPPLEMENT_FORMAT_SOURCES = ("consumercomplaints_in", "apple_store_web")  # formats of pipeline.prepare_supplement

ELIGIBLE, HELD, EXCLUDED = "eligible", "held_for_privacy_review", "excluded"

# Short scope of each category for the workbook; the full guide is docs/labelling_guide_independent_v1.md.
CATEGORY_HELP = {
    "support": "Could not get help after a problem: support unreachable or unhelpful, bot only, complaint unresolved, "
               "refund refused or delayed, warranty not honoured, repeated chasing.",
    "app": "Problems using the app or finding the service: crashes, errors, login or OTP, a service or option missing or hard "
           "to find, not offered in the area, intrusive ads or calls, payment options, account deletion.",
    "booking": "Late or no-show professional, booking cancelled or rescheduled by the company or professional, no slot or "
               "professional available, kept waiting.",
    "quality": "Poor, wrong or incomplete work, the fault came back, damage, unskilled professional, missing equipment or steps.",
    "pricing": "Extra, hidden or unexpected charges, overcharged, too expensive, cancellation fees, charged without service, "
               "price changed, forced purchases or upselling.",
    "conduct": "Rude or unprofessional behaviour, fraud, scam or theft alleged, distrust or safety concern, cash, tips or "
               "ratings demanded, lying, refusing to work.",
    "device": "An Urban Company own-brand device (for example a Native water purifier, smart lock or booster) is faulty or does not work.",
    "packages": "A forced minimum order or bundle, or a prepaid pack, plan or membership that expired, could not be used or "
                "cancelled, or was not worth it.",
    "policy": "Objection to the company as an organisation: alleged discrimination, or how it treats its professionals. "
              "Not a service pain point.",
}
CATEGORIES = tuple(CATEGORY_HELP)     # the order of classification_rules.yaml
CUSTOMER_VALUES = ("yes", "no", "unsure")
COMPLAINT_VALUES = ("yes", "no", "unclear")
REASON_VALUES = ("none_relevant", "ambiguous", "insufficient_evidence")
SHEET_COLUMNS = ["row_no", "evidence_id", "review_text", "is_customer_review", "service_complaint", *CATEGORIES,
                 "no_category_reason", "language_issue", "note", "labelled_on"]
SECOND_LOOK_COLUMNS = ["row_no", "evidence_id", "review_text", *CATEGORIES, "no_category_reason", "note"]
LABEL_FIELDS = ["evidence_id", "row_no", "is_customer_review", "service_complaint", *CATEGORIES,
                "no_category_reason", "language_issue", "labelled_on"]


class EvaluationError(RuntimeError):
    """A check failed; nothing further was written."""


class EvaluationInputMissing(EvaluationError):
    """A required input (data or labels) has not been supplied yet."""


class FrozenRulesChanged(EvaluationError):
    """The rules or the engine differ from the frozen fingerprint."""


@dataclass(frozen=True)
class Paths:
    root: Path = ROOT

    @property
    def raw(self) -> Path:
        return self.root / "data" / "raw" / "evaluation_independent_v1"

    @property
    def out(self) -> Path:
        return self.root / "data" / "evaluation" / "independent_v1"

    @property
    def sealed(self) -> Path:          # never opened by the reviewer before labelling is complete
        return self.out / "sealed"

    @property
    def reviewer(self) -> Path:        # the only folder the reviewer opens
        return self.out / "for_reviewer"

    def production_prepared(self) -> list[Path]:
        processed = self.root / "data" / "processed"
        return [processed / "prepared_evidence.jsonl", *sorted(processed.glob("supplement_*/prepared_evidence_supplement.jsonl"))]

    def __getattr__(self, name: str) -> Path:
        files = {
            "collection": ("out", "collection_record.json"), "prepared": ("out", "prepared_evidence.jsonl"),
            "privacy": ("out", "privacy_manifest.json"), "frame_summary": ("out", "frame_summary.json"),
            "frame": ("sealed", "frame.jsonl"), "predictions": ("sealed", "rule_predictions.jsonl"),
            "manifest": ("sealed", "sample_manifest.csv"), "sheet": ("reviewer", "labelling_sheet.xlsx"),
            "second_sheet": ("reviewer", "second_look_sheet.xlsx"), "repeat_sheet": ("reviewer", "repeat_sheet.xlsx"),
            "first_pass": ("out", "labels_first_pass.csv"), "reference": ("out", "reference_labels.csv"),
            "repeat_plan": ("out", "repeat_plan.json"), "repeat_labels": ("out", "labels_repeat.csv"),
            "consistency": ("out", "intra_reviewer_consistency.json"), "summary": ("out", "evaluation_summary.json"),
            "confusion": ("out", "confusion_by_category.csv"), "errors": ("out", "error_analysis.csv"),
            "metadata": ("out", "evaluation_metadata.json"),
        }
        if name not in files:
            raise AttributeError(name)
        folder, filename = files[name]
        return getattr(self, folder) / filename


# ------------------------------------------------------------------ small helpers

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rank(seed: str, *parts: str) -> str:
    return _sha("|".join((seed, *parts)).encode("utf-8"))


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _jsonl_bytes(rows: Iterable[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows).encode("utf-8")


def _csv_bytes(rows: list[dict[str, Any]], fields: list[str]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n", extrasaction="raise")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _write_once(path: Path, data: bytes) -> None:
    """Write a file once. Identical content is a no-op; different content is refused."""
    if path.exists():
        if path.read_bytes() == data:
            return
        raise EvaluationError(f"{path.name} already exists with different content; outputs are never overwritten")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _read_json(path: Path) -> Any:
    if not path.exists():
        raise EvaluationInputMissing(f"{path.name} does not exist yet")
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise EvaluationInputMissing(f"{path.name} does not exist yet")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise EvaluationInputMissing(f"{path.name} does not exist yet")
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _file_sha(path: Path) -> str:
    return _sha(path.read_bytes())


def _rating(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _iso_date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as exc:
        raise EvaluationError(f"Not a date (YYYY-MM-DD): {value!r}") from exc


def display_text(text: str) -> str:
    """What the reviewer sees: the masked text, with likely names hidden as on the dashboard, line breaks unified
    and characters that a workbook cannot hold removed."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    shown = mask_names(text).replace("\r\n", "\n").replace("\r", "\n")
    return ILLEGAL_CHARACTERS_RE.sub("", shown)


def _same_text(a: Any, b: str) -> bool:
    """Workbook text comparison that ignores whitespace changes a spreadsheet program may make on saving."""
    return " ".join(str(a or "").split()) == " ".join(b.split())


def _as_int(value: Any) -> int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else None


# ------------------------------------------------------------------ frozen rules

def check_frozen_rules(rules: RuleSet | None = None) -> RuleSet:
    """The rules and engine must match the frozen fingerprint, or nothing is classified or scored."""
    rules = rules or load_rules()
    if rules.sha256 != FROZEN_FINGERPRINT or rules.version != FROZEN_VERSION:
        raise FrozenRulesChanged(f"Rules {rules.version} / {rules.sha256[:12]}... differ from the frozen {FROZEN_VERSION} / "
                                 f"{FROZEN_FINGERPRINT[:12]}...; this evaluation only scores the frozen version")
    if tuple(rules.categories) != CATEGORIES:
        raise FrozenRulesChanged("The categories differ from the nine frozen categories")
    return rules


# ------------------------------------------------------------------ step 1: prepare

def _raw_files(paths: Paths) -> list[tuple[str, Path]]:
    if not paths.raw.exists():
        raise EvaluationInputMissing(f"No evaluation exports: {paths.raw.relative_to(paths.root).as_posix()}/ does not exist")
    found, unexpected = [], []
    for path in sorted(paths.raw.rglob("*")):
        if not path.is_file() or path.name.lower() == "readme.md":
            continue
        relative = path.relative_to(paths.raw)
        source = relative.parts[0] if len(relative.parts) > 1 else None
        if source in (*INGEST_SOURCES, *SUPPLEMENT_FORMAT_SOURCES) and path.suffix.lower() == ".csv":
            found.append((source, path))
        else:
            unexpected.append(relative.as_posix())
    if unexpected:
        raise EvaluationError("Unexpected files in the evaluation raw folder (expected <source>/<file>.csv with source one of "
                              f"{', '.join((*INGEST_SOURCES, *SUPPLEMENT_FORMAT_SOURCES))}): {', '.join(unexpected)}")
    if not found:
        raise EvaluationInputMissing("No evaluation exports have been supplied yet")
    return found


def _prepare_file(paths: Paths, source: str, path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse and mask one export with the production preparation code."""
    relative = path.relative_to(paths.root).as_posix()
    info = {"path": relative, "source": source, "sha256": _file_sha(path)}
    if source in INGEST_SOURCES:
        if Path(ingest.ROOT).resolve() != paths.root.resolve():
            raise EvaluationError("pipeline.ingest is bound to another project root")
        records, file_record = ingest._prepare_csv_file(source, path, {"relative_path": relative, "validation_errors": []})
        info["rows"] = file_record.get("record_count")
    else:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            row["_raw_relative_path"] = relative
        records = build_supplement_records({source: rows}, [])
        for record in records:
            record.pop("supplement_flags", None)   # production-window flags; this evaluation applies its own window
        info["rows"] = len(rows)
    return records, info


def _production_keys(paths: Paths) -> set[tuple[str, str]]:
    """(source, source record ID) of every review already in the production corpus."""
    files = [p for p in paths.production_prepared() if p.exists()]
    if not files or files[0] != paths.production_prepared()[0]:
        raise EvaluationError("The production corpus cannot be read, so overlap with it cannot be checked")
    keys = set()
    for path in files:
        for row in _read_jsonl(path):
            keys.add((str(row.get("source")), str(row.get("source_record_id"))))
    return keys


def decide(record: dict[str, Any], cutoff: str, production: set[tuple[str, str]], seen: set[tuple[str, str]]) -> tuple[str, list[str]]:
    """(status, reasons) for one prepared record. Order: record type, overlap, duplicates, date, text, privacy."""
    decision = _full_corpus_record_decision(record)
    if decision["processing_eligibility"] == EXCLUDED_PROCESSING:
        return EXCLUDED, decision["reason_codes"]
    key = (str(record.get("source")), str(record.get("source_record_id")))
    if key in production:
        return EXCLUDED, ["seen_in_production_corpus"]
    if key in seen:
        return EXCLUDED, ["duplicate_source_record"]
    seen.add(key)
    published = str(record.get("publication_timestamp") or "")[:10]
    if not published:
        return EXCLUDED, ["no_publication_date"]
    try:
        date.fromisoformat(published)
    except ValueError:
        return EXCLUDED, ["invalid_publication_date"]
    if published < WINDOW_START:
        return EXCLUDED, ["published_before_window"]
    if published > cutoff:
        return EXCLUDED, ["published_after_cutoff"]
    text = record.get("text_masked")
    if not isinstance(text, str) or not any(c.isalnum() for c in text):
        return EXCLUDED, ["empty_text"]
    if decision["processing_eligibility"] == MANUAL_REVIEW_PROCESSING:
        return HELD, decision["reason_codes"]
    gate = privacy_problem(record)
    if gate:
        return HELD, [gate]
    if contains_detectable_pii(display_text(text)):
        return HELD, ["residual_detectable_pii_in_display_text"]
    return ELIGIBLE, []


def prepare(paths: Paths = Paths(), cutoff: str = DEFAULT_CUTOFF) -> dict[str, Any]:
    """Raw evaluation exports -> masked prepared records, privacy manifest and collection record."""
    cutoff = _iso_date(cutoff)
    if cutoff < WINDOW_START:
        raise EvaluationError(f"The cutoff {cutoff} is before the window start {WINDOW_START}")
    production = _production_keys(paths)
    files = _raw_files(paths)
    records, file_info, seen_ids = [], [], set()
    for source, path in files:
        prepared, info = _prepare_file(paths, source, path)
        duplicates = 0
        for record in prepared:
            if record["evidence_id"] in seen_ids:
                duplicates += 1           # the same row twice in one export: kept once
                continue
            seen_ids.add(record["evidence_id"])
            records.append(record)
        file_info.append({**info, "prepared": len(prepared) - duplicates, "repeated_rows_dropped": duplicates})
    decisions, seen = {}, set()
    for record in records:                # file order, then row order: the first copy of a review is kept
        status, reasons = decide(record, cutoff, production, seen)
        decisions[record["evidence_id"]] = {"source": record["source"], "status": status, "reason_codes": reasons,
                                            "publication_date": str(record.get("publication_timestamp") or "")[:10] or None}
    by_source: dict[str, Counter] = defaultdict(Counter)
    reasons: Counter = Counter()
    for item in decisions.values():
        by_source[item["source"]][item["status"]] += 1
        reasons.update(r.split(":")[0] for r in item["reason_codes"])
    ranges, warnings = {}, []
    for source in sorted(by_source):
        dates = sorted(d["publication_date"] for d in decisions.values() if d["source"] == source and d["publication_date"])
        ranges[source] = [dates[0], dates[-1]] if dates else None
        if source in MAIN_SOURCES and dates and dates[0] > WINDOW_START:
            warnings.append(f"{source}: the earliest review in the export is {dates[0]}, after the window start {WINDOW_START}; "
                            "the export may not reach back far enough, so early reviews could be missing")
        if source in MAIN_SOURCES and dates and dates[-1] < cutoff:
            warnings.append(f"{source}: the latest review in the export is {dates[-1]}, before the cutoff {cutoff}")
    collection = {
        "record": "evaluation_collection_record", "evaluation": "single_reviewer_reference_evaluation_v1",
        "window": [WINDOW_START, cutoff], "window_rule": "publication date (as stored, UTC for app stores) on or after "
        f"{WINDOW_START}, the first full day after the last rule change ({RULES_LAST_CHANGED}), and on or before the cutoff",
        "raw_files": file_info, "prepared_records": len(records),
        "status_by_source": {s: dict(c) for s, c in sorted(by_source.items())},
        "status_totals": dict(Counter(d["status"] for d in decisions.values())),
        "exclusion_and_hold_reasons": dict(sorted(reasons.items())), "publication_date_range_by_source": ranges,
        "warnings": warnings, "production_corpus_overlap_checked": True, "external_api_calls": 0,
        "collected_by": "supplied by the project owner (see docs/evaluation_methodology_independent_v1.md)",
    }
    ordered = sorted(records, key=lambda r: r["evidence_id"])
    _write_once(paths.prepared, _jsonl_bytes(ordered))
    _write_once(paths.privacy, _json_bytes({"manifest": "evaluation_privacy_manifest", "window": [WINDOW_START, cutoff],
                                            "records_by_evidence_id": dict(sorted(decisions.items()))}))
    _write_once(paths.collection, _json_bytes(collection))
    return collection


# ------------------------------------------------------------------ step 2: strata, sample, sealed predictions

def assign_stratum(status: str, categories: Iterable[str], rating: Any) -> str:
    """Exactly one stratum per review: rule status, then rarest predicted category or the rating."""
    if status == CLASSIFIED:
        chosen = [c for c in RARITY_ORDER if c in set(categories)]
        if not chosen:
            raise EvaluationError("A classified review has no known category")
        return f"classified:{chosen[0]}"
    if status == AMBIGUOUS:
        return "ambiguous"
    if status == UNMATCHED:
        value = _rating(rating)
        return LOW_RATING if value is not None and value <= 3 else HIGH_OR_NO_RATING
    raise EvaluationError(f"Unknown rule status {status!r}")


def source_group(source: str) -> str:
    return source if source in MAIN_SOURCES else OTHER_SOURCES


def allocate(target: int, groups_by_source: dict[str, int]) -> dict[str, int]:
    """Sample size per source cell of one stratum. Other sources: census. Main sources: census when the stratum
    fits the target, else proportional (largest remainder) with at least one App Store review."""
    allocation = {}
    if groups_by_source.get(OTHER_SOURCES):
        allocation[OTHER_SOURCES] = groups_by_source[OTHER_SOURCES]
    main = {s: groups_by_source[s] for s in MAIN_SOURCES if groups_by_source.get(s)}
    total = sum(main.values())
    if total <= target:
        return {**allocation, **main}
    if target < len(main):
        raise EvaluationError("The stratum target is smaller than its number of source cells")
    exact = {s: target * n / total for s, n in main.items()}
    shares = {s: math.floor(x) for s, x in exact.items()}
    for s in sorted(main, key=lambda s: (-(exact[s] - shares[s]), s))[: target - sum(shares.values())]:
        shares[s] += 1
    for s in main:                       # no main-source cell may get a zero selection probability
        if shares[s] == 0:
            donor = max(shares, key=lambda k: (shares[k], k))
            shares[donor] -= 1
            shares[s] = 1
    return {**allocation, **shares}


def build_sample(items: list[dict[str, Any]], seed: str = SAMPLE_SEED, allocation: dict[str, int] | None = None) -> dict[str, Any]:
    """items: evidence_id, text_key, source, rating, classification_status, categories.

    Reviews with identical text in the same cell form one group; a seeded random member represents it, and the
    group is sampled as one unit (selection probability n/N within its cell, weight = group size x N/n)."""
    allocation = allocation or ALLOCATION
    cells: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    cell_of = {}
    for item in items:
        stratum = assign_stratum(item["classification_status"], item["categories"], item.get("rating"))
        cell = f"{stratum}|{source_group(item['source'])}"
        if item["evidence_id"] in cell_of:
            raise EvaluationError(f"Duplicate Evidence ID {item['evidence_id']}")
        cell_of[item["evidence_id"]] = cell
        cells[cell][item["text_key"]].append(item["evidence_id"])
    groups: dict[str, list[tuple[str, list[str]]]] = {}
    for cell, by_text in cells.items():
        groups[cell] = sorted(((min(m, key=lambda e: _rank(seed, "representative", e)), sorted(m)) for m in by_text.values()))
    sizes: dict[str, dict[str, int]] = defaultdict(dict)
    for cell, members in groups.items():
        stratum, group = cell.split("|")
        sizes[stratum][group] = len(members)
    sampled_n = {}
    for stratum, by_source in sizes.items():
        for group, n in allocate(allocation[stratum], by_source).items():
            sampled_n[f"{stratum}|{group}"] = n
    frame, manifest, table = [], [], []
    for cell in sorted(groups):
        stratum, group = cell.split("|")
        total, n = len(groups[cell]), sampled_n[cell]
        drawn = {rep for rep, _ in sorted(groups[cell], key=lambda g: _rank(seed, "draw", cell, g[0]))[:n]}
        records = 0
        for rep, members in groups[cell]:
            records += len(members)
            for member in members:
                frame.append({"evidence_id": member, "cell": cell, "stratum": stratum, "source_group": group,
                              "group_representative": rep, "group_size": len(members), "cell_groups": total,
                              "cell_sampled": n, "selection_probability": round(n / total, 12), "sampled": rep in drawn})
            if rep in drawn:
                manifest.append({"evidence_id": rep, "cell": cell, "stratum": stratum, "source_group": group,
                                 "group_size": len(members), "cell_groups": total, "cell_sampled": n,
                                 "selection_probability": round(n / total, 12), "weight": round(len(members) * total / n, 12)})
        table.append({"cell": cell, "stratum": stratum, "source_group": group, "records": records, "groups": total, "sampled": n})
    return {"frame": sorted(frame, key=lambda r: r["evidence_id"]), "manifest": sorted(manifest, key=lambda r: r["evidence_id"]),
            "cells": table}


def validate_sample(frame: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> list[str]:
    """Every review in one cell and one group, probabilities n/N in (0, 1], weights = group size x N/n."""
    problems = []
    ids = [r["evidence_id"] for r in frame]
    if len(ids) != len(set(ids)):
        problems.append("a review appears more than once in the frame")
    by_cell: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in frame:
        by_cell[row["cell"]].append(row)
        if row["cell"] != f"{row['stratum']}|{row['source_group']}" or row["stratum"] not in STRATA:
            problems.append(f"{row['evidence_id']}: inconsistent stratum or cell")
    sampled_reps = set()
    for cell, rows in by_cell.items():
        members = {r["evidence_id"] for r in rows}
        reps = {r["group_representative"] for r in rows}
        drawn = {r["group_representative"] for r in rows if r["sampled"]}
        n, total = rows[0]["cell_sampled"], rows[0]["cell_groups"]
        sizes = Counter(r["group_representative"] for r in rows)
        if any(r["cell_sampled"] != n or r["cell_groups"] != total for r in rows):
            problems.append(f"{cell}: rows disagree on the cell sizes")
        if total != len(reps) or n != len(drawn) or not 1 <= n <= total:
            problems.append(f"{cell}: N={total}, n={n} do not match the frame")
        for r in rows:
            if abs(r["selection_probability"] - n / total) > 1e-9 or not 0 < r["selection_probability"] <= 1:
                problems.append(f"{r['evidence_id']}: invalid selection probability")
            if r["group_size"] != sizes[r["group_representative"]] or r["group_representative"] not in members:
                problems.append(f"{r['evidence_id']}: invalid text group")
        sampled_reps |= drawn
        if abs(sum(total / n for _ in drawn) - total) > 1e-9:
            problems.append(f"{cell}: inverse probabilities do not add up to N")
    listed = {r["evidence_id"] for r in manifest}
    if listed != sampled_reps:
        problems.append("the sample manifest does not list exactly the sampled reviews")
    frame_by_id = {r["evidence_id"]: r for r in frame}
    for row in manifest:
        f = frame_by_id.get(row["evidence_id"])
        if f is None:
            continue
        expected = f["group_size"] * f["cell_groups"] / f["cell_sampled"]
        if row["cell"] != f["cell"] or abs(float(row["weight"]) - expected) > 1e-6 or float(row["weight"]) < 1:
            problems.append(f"{row['evidence_id']}: invalid weight or cell in the manifest")
    return problems


def _prediction(record: dict[str, Any], rules: RuleSet) -> dict[str, Any]:
    result = classify_text(record["text_masked"], rules)
    return {"evidence_id": record["evidence_id"], "classification_status": result["classification_status"],
            "categories": result["categories"], "candidate_categories": result["candidate_categories"],
            "rule_evidence": [{"rule_id": e["rule_id"], "category": e["category"], "outcome": e["outcome"]} for e in result["evidence"]],
            "reasons": result["reasons"], "text_sha256": _sha(record["text_masked"].encode("utf-8")),
            "rule_version": rules.version, "rules_sha256": rules.sha256}


def _sheet_rows(sample_ids: Iterable[str], texts: dict[str, str], seed: str, purpose: str) -> list[tuple[int, str, str]]:
    ordered = sorted(sample_ids, key=lambda e: _rank(seed, purpose, e))
    return [(number, eid, display_text(texts[eid])) for number, eid in enumerate(ordered, start=1)]


def _content_hash(rows: list[tuple[int, str, str]]) -> str:
    return _sha(json.dumps(rows, ensure_ascii=False).encode("utf-8"))


def sample(paths: Paths = Paths(), seed: str = SAMPLE_SEED, allocation: dict[str, int] | None = None) -> dict[str, Any]:
    """Frozen rules -> sealed predictions, frame, sample manifest, frame summary and the blind labelling workbook."""
    rules = check_frozen_rules()
    allocation = allocation or ALLOCATION
    collection = _read_json(paths.collection)
    privacy = _read_json(paths.privacy)["records_by_evidence_id"]
    records = {r["evidence_id"]: r for r in _read_jsonl(paths.prepared)}
    if set(records) != set(privacy):
        raise EvaluationError("Prepared records and privacy manifest do not match")
    eligible = sorted(e for e, d in privacy.items() if d["status"] == ELIGIBLE)
    if not eligible:
        raise EvaluationInputMissing("No eligible evaluation reviews")
    for eid in eligible:
        if privacy_problem(records[eid]) or contains_detectable_pii(display_text(records[eid]["text_masked"])):
            raise EvaluationError(f"{eid} has an unresolved privacy issue")
    predictions = [_prediction(records[e], rules) for e in eligible]
    items = [{"evidence_id": p["evidence_id"], "text_key": records[p["evidence_id"]]["text_masked"],
              "source": records[p["evidence_id"]]["source"], "rating": records[p["evidence_id"]].get("rating"),
              "classification_status": p["classification_status"], "categories": p["categories"]} for p in predictions]
    built = build_sample(items, seed, allocation)
    problems = validate_sample(built["frame"], built["manifest"])
    if problems:
        raise EvaluationError("Sampling check failed: " + "; ".join(problems[:5]))
    manifest_fields = ["evidence_id", "cell", "stratum", "source_group", "group_size", "cell_groups", "cell_sampled",
                       "selection_probability", "weight", "text_sha256", "display_sha256"]
    manifest = [{**row, "text_sha256": _sha(records[row["evidence_id"]]["text_masked"].encode("utf-8")),
                 "display_sha256": _sha(display_text(records[row["evidence_id"]]["text_masked"]).encode("utf-8"))}
                for row in built["manifest"]]
    rows = _sheet_rows([r["evidence_id"] for r in manifest], {e: records[e]["text_masked"] for e in records}, seed, "sheet")
    status = Counter(p["classification_status"] for p in predictions)
    frame_bytes, predictions_bytes = _jsonl_bytes(built["frame"]), _jsonl_bytes(predictions)
    manifest_bytes = _csv_bytes(manifest, manifest_fields)
    by_stratum: dict[str, dict[str, int]] = {}
    for cell in built["cells"]:
        entry = by_stratum.setdefault(cell["stratum"], {"records": 0, "groups": 0, "sampled": 0, "target": allocation[cell["stratum"]]})
        for key in ("records", "groups", "sampled"):
            entry[key] += cell[key]
    summary = {
        "summary": "evaluation_frame_summary", "evaluation": "single_reviewer_reference_evaluation_v1",
        "note": "Actual counts from the collected data. Aggregate rule outcomes only; no per-review prediction is shown here.",
        "rules": {"version": rules.version, "fingerprint": rules.sha256}, "window": collection["window"], "seed": seed,
        "allocation": allocation, "eligible_records": len(eligible), "text_groups": len({r["group_representative"] for r in built["frame"]}),
        "sample_size": len(manifest), "by_stratum": by_stratum, "cells": built["cells"],
        "rule_coverage_in_frame": {"records": len(predictions), **{s: status.get(s, 0) for s in (CLASSIFIED, AMBIGUOUS, UNMATCHED)},
                                   **{f"{s}_rate": round(status.get(s, 0) / len(predictions), 4) for s in (CLASSIFIED, AMBIGUOUS, UNMATCHED)}},
        "sheet": {"file": paths.sheet.name, "rows": len(rows), "order_seed": f"{seed}|sheet", "content_sha256": _content_hash(rows)},
        "hashes": {"prepared": _file_sha(paths.prepared), "privacy_manifest": _file_sha(paths.privacy),
                   "rule_predictions": _sha(predictions_bytes), "frame": _sha(frame_bytes), "sample_manifest": _sha(manifest_bytes)},
        "external_api_calls": 0,
    }
    _write_once(paths.predictions, predictions_bytes)
    _write_once(paths.frame, frame_bytes)
    _write_once(paths.manifest, manifest_bytes)
    _write_once(paths.frame_summary, _json_bytes(summary))
    if paths.sheet.exists():
        _check_sheet_layout(paths.sheet, rows, SHEET_COLUMNS)    # never replaced: it may hold labels
    else:
        write_workbook(paths.sheet, rows, "label")
    return summary


# ------------------------------------------------------------------ workbooks

INSTRUCTIONS = {
    "label": [
        "Single-reviewer reference evaluation v1: labelling sheet",
        "Read docs/labelling_guide_independent_v1.md before you start. Label what the text says. Work in sessions of at most about 90 minutes.",
        "Fill in the 'Labels' sheet only. Do not change row_no, evidence_id or review_text. Save the file under the same name.",
        "is_customer_review: yes / no / unsure.  service_complaint: yes / no / unclear (answer it even if no category fits).",
        "Category columns: Y = the review clearly describes this problem; leave blank = it does not; ? = you cannot decide. Several Y are allowed.",
        "no_category_reason: required when no category is Y (none_relevant / ambiguous / insufficient_evidence); leave blank when any category is Y.",
        "language_issue: Y if you could not fully understand the language.  note: optional; never copy names or numbers.  labelled_on: the date (YYYY-MM-DD).",
        "Until labelling and the repeat check are finished, do not open the dashboard, the production results or any file outside this folder.",
    ],
    "second_look": [
        "Second look at your own uncertain cells",
        "Only the cells you marked ? need a decision. Replace each ? with Y (applies), leave it blank (does not apply), or U (still cannot decide).",
        "Do not change any other category cell. Update no_category_reason if your decisions change whether any category is Y.",
        "This sheet shows your own first-pass answers only; it never shows what the rules decided.",
    ],
    "repeat": [
        "Repeat check (intra-reviewer consistency)",
        "Label these reviews again from scratch, as in the main sheet. Do not look at your earlier labels.",
        "This measures how consistent your labelling is; it does not change your reference labels and does not show whether they are correct.",
    ],
}


def write_workbook(path: Path, rows: list[tuple[int, str, str]], mode: str, prefill: dict[str, dict[str, str]] | None = None,
                   extra: list[str] | None = None) -> None:
    """Blind workbook: row number, Evidence ID, masked text and the label fields; nothing else."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, Protection
    from openpyxl.worksheet.datavalidation import DataValidation

    if path.exists():
        raise EvaluationError(f"{path.name} already exists; a workbook is never replaced")
    columns = SECOND_LOOK_COLUMNS if mode == "second_look" else SHEET_COLUMNS
    book = Workbook()
    info = book.active
    info.title = "Instructions"
    for line in [*INSTRUCTIONS["label" if mode == "repeat" else mode], *(INSTRUCTIONS["repeat"] if mode == "repeat" else []), *(extra or [])]:
        info.append([line])
    info.append([])
    info.append(["Category", "Covers"])
    for category in CATEGORIES:
        info.append([category, CATEGORY_HELP[category]])
    info.column_dimensions["A"].width = 18
    info.column_dimensions["B"].width = 140
    info["A1"].font = Font(bold=True)
    sheet = book.create_sheet("Labels")
    sheet.append(columns)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for number, eid, text in rows:
        values = {"row_no": number, "evidence_id": eid, "review_text": text, **((prefill or {}).get(eid) or {})}
        sheet.append([values.get(column) for column in columns])
    last = len(rows) + 1
    letters = {column: sheet.cell(row=1, column=i + 1).column_letter for i, column in enumerate(columns)}

    def validation(column: str, values: Iterable[str]) -> None:
        if column in letters and last >= 2:
            rule = DataValidation(type="list", formula1='"' + ",".join(values) + '"', allow_blank=True, showErrorMessage=True,
                                  errorTitle="Not allowed", error="Choose a value from the list")
            sheet.add_data_validation(rule)
            rule.add(f"{letters[column]}2:{letters[column]}{last}")

    validation("is_customer_review", CUSTOMER_VALUES)
    validation("service_complaint", COMPLAINT_VALUES)
    for category in CATEGORIES:
        validation(category, ("Y", "U") if mode == "second_look" else ("Y", "?"))
    validation("no_category_reason", REASON_VALUES)
    validation("language_issue", ("Y",))
    if "labelled_on" in letters and last >= 2:
        rule = DataValidation(type="date", operator="greaterThan", formula1="DATE(2026,12,1)", allow_blank=True,
                              showErrorMessage=True, error="Enter a date as YYYY-MM-DD")
        sheet.add_data_validation(rule)
        rule.add(f"{letters['labelled_on']}2:{letters['labelled_on']}{last}")
    widths = {"row_no": 7, "evidence_id": 38, "review_text": 90, "note": 30, "labelled_on": 13, "no_category_reason": 22}
    for column, letter in letters.items():
        sheet.column_dimensions[letter].width = widths.get(column, 11)
        for row in range(2, last + 1):
            cell = sheet[f"{letter}{row}"]
            if column == "review_text":
                cell.data_type = "s"        # text that starts with "=" stays text, never a formula
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            if column not in ("row_no", "evidence_id", "review_text"):
                cell.protection = Protection(locked=False)
            if column == "labelled_on":
                cell.number_format = "yyyy-mm-dd"
    sheet.freeze_panes = "D2"
    sheet.protection.sheet = True          # no password: protects the ID and text columns from accidental edits
    sheet.protection.formatColumns = False
    sheet.protection.formatRows = False
    book.active = 1
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    book.save(temporary)
    os.replace(temporary, path)


def _load_sheet(path: Path, columns: list[str]) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    if not path.exists():
        raise EvaluationInputMissing(f"{path.name} does not exist yet")
    book = load_workbook(path, data_only=True)
    if "Labels" not in book.sheetnames:
        raise EvaluationError(f"{path.name} has no 'Labels' sheet")
    values = list(book["Labels"].iter_rows(values_only=True))
    if not values or [str(v) if v is not None else None for v in values[0][: len(columns)]] != columns:
        raise EvaluationError(f"{path.name}: the column headings were changed")
    rows = [dict(zip(columns, row[: len(columns)])) for row in values[1:]]
    while rows and all(v in (None, "") for v in rows[-1].values()):
        rows.pop()
    return rows


def _check_sheet_layout(path: Path, expected: list[tuple[int, str, str]], columns: list[str]) -> list[dict[str, Any]]:
    rows = _load_sheet(path, columns)
    if len(rows) != len(expected):
        raise EvaluationError(f"{path.name}: expected {len(expected)} rows, found {len(rows)}")
    for row, (number, eid, text) in zip(rows, expected):
        if _as_int(row["row_no"]) != number or row["evidence_id"] != eid or not _same_text(row["review_text"], text):
            raise EvaluationError(f"{path.name}, row {number}: the row number, Evidence ID or review text was changed or reordered")
    return rows


# ------------------------------------------------------------------ label validation

def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _label_date(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(_text(value)[:10]).isoformat()
    except ValueError:
        return None


def normalise_label_row(row: dict[str, Any], category_values: tuple[str, ...] = ("Y", "?")) -> tuple[dict[str, str], list[str]]:
    """(clean labels, problems) for one labelled row. Problems never quote the review text."""
    problems = []
    clean: dict[str, str] = {"evidence_id": _text(row.get("evidence_id")), "row_no": _text(row.get("row_no"))}
    for field, allowed in (("is_customer_review", CUSTOMER_VALUES), ("service_complaint", COMPLAINT_VALUES)):
        value = _text(row.get(field)).lower()
        if value not in allowed:
            problems.append(f"{field} must be one of {'/'.join(allowed)}")
        clean[field] = value
    for category in CATEGORIES:
        value = _text(row.get(category)).upper()
        if value not in ("", *category_values):
            problems.append(f"{category} must be {' or '.join(category_values)} or blank")
        clean[category] = value
    reason = _text(row.get("no_category_reason")).lower()
    any_y = any(clean[c] == "Y" for c in CATEGORIES)
    if any_y and reason:
        problems.append("no_category_reason must be blank when a category is Y")
    if not any_y and reason not in REASON_VALUES:
        problems.append(f"no_category_reason is required when no category is Y ({'/'.join(REASON_VALUES)})")
    clean["no_category_reason"] = reason
    language = _text(row.get("language_issue")).upper()
    if language not in ("", "Y"):
        problems.append("language_issue must be Y or blank")
    clean["language_issue"] = language
    labelled_on = _label_date(row.get("labelled_on"))
    if not labelled_on:
        problems.append("labelled_on must be a date (YYYY-MM-DD)")
    clean["labelled_on"] = labelled_on or ""
    return clean, problems


def _expected_sheet(paths: Paths, seed: str) -> tuple[list[tuple[int, str, str]], dict[str, dict[str, Any]], dict[str, Any]]:
    summary = _read_json(paths.frame_summary)
    manifest = _read_csv(paths.manifest)
    records = {r["evidence_id"]: r for r in _read_jsonl(paths.prepared)}
    rows = _sheet_rows([m["evidence_id"] for m in manifest], {e: r["text_masked"] for e, r in records.items()}, seed, "sheet")
    if _content_hash(rows) != summary["sheet"]["content_sha256"]:
        raise EvaluationError("The labelling sheet content no longer matches the frame summary")
    return rows, records, summary


def _raise_problems(where: str, problems: dict[int, list[str]]) -> None:
    if problems:
        listed = "; ".join(f"row {n}: {', '.join(p)}" for n, p in sorted(problems.items())[:15])
        more = f" (and {len(problems) - 15} more rows)" if len(problems) > 15 else ""
        raise EvaluationInputMissing(f"{where} is not complete or not valid. {listed}{more}. Nothing was imported.")


def import_labels(paths: Paths = Paths(), seed: str = SAMPLE_SEED) -> dict[str, Any]:
    """Import the completed first pass; write the second-look sheet for ? cells, or the reference labels."""
    expected, records, _ = _expected_sheet(paths, seed)
    rows = _check_sheet_layout(paths.sheet, expected, SHEET_COLUMNS)
    clean, problems = [], {}
    for number, row in enumerate(rows, start=1):
        labels, issues = normalise_label_row(row)
        if issues:
            problems[number] = issues
        clean.append(labels)
    _raise_problems(paths.sheet.name, problems)
    clean.sort(key=lambda r: r["evidence_id"])
    _write_once(paths.first_pass, _csv_bytes(clean, LABEL_FIELDS))
    uncertain = [r for r in clean if any(r[c] == "?" for c in CATEGORIES)]
    if uncertain:
        order = {eid: number for number, eid, _ in expected}
        second = sorted(((order[r["evidence_id"]], r["evidence_id"], display_text(records[r["evidence_id"]]["text_masked"])) for r in uncertain))
        prefill = {r["evidence_id"]: {**{c: r[c] for c in CATEGORIES}, "no_category_reason": r["no_category_reason"]} for r in uncertain}
        if not paths.second_sheet.exists():
            write_workbook(paths.second_sheet, second, "second_look", prefill)
        return {"imported": len(clean), "rows_with_uncertain_cells": len(uncertain), "next": "second look"}
    _write_reference(paths, clean, {})
    return {"imported": len(clean), "rows_with_uncertain_cells": 0, "next": "repeat sheet"}


def _write_reference(paths: Paths, first: list[dict[str, str]], decided: dict[str, dict[str, str]]) -> None:
    fields = [*LABEL_FIELDS, "second_look"]
    rows = []
    for row in first:
        change = decided.get(row["evidence_id"])
        rows.append({**row, **(change or {}), "second_look": "yes" if change else "no"})
    _write_once(paths.reference, _csv_bytes(sorted(rows, key=lambda r: r["evidence_id"]), fields))


def import_second_look(paths: Paths = Paths(), seed: str = SAMPLE_SEED) -> dict[str, Any]:
    """Only the reviewer's own ? cells may change (to Y, blank or U); everything else must stay as in the first pass."""
    first = {r["evidence_id"]: r for r in _read_csv(paths.first_pass)}
    uncertain = sorted((r for r in first.values() if any(r[c] == "?" for c in CATEGORIES)), key=lambda r: r["evidence_id"])
    if not uncertain:
        raise EvaluationError("The first pass has no ? cells; there is nothing to look at again")
    expected_sheet, records, _ = _expected_sheet(paths, seed)
    order = {eid: number for number, eid, _ in expected_sheet}
    expected = sorted((order[r["evidence_id"]], r["evidence_id"], display_text(records[r["evidence_id"]]["text_masked"])) for r in uncertain)
    rows = _check_sheet_layout(paths.second_sheet, expected, SECOND_LOOK_COLUMNS)
    decided, problems = {}, {}
    for row in rows:
        eid, issues, change = row["evidence_id"], [], {}
        for category in CATEGORIES:
            value = _text(row.get(category)).upper()
            if first[eid][category] == "?":
                if value not in ("", "Y", "U"):
                    issues.append(f"{category}: replace ? with Y, blank or U")
                change[category] = value
            elif value != first[eid][category]:
                issues.append(f"{category} was not a ? cell and must not change")
        merged = {**{c: first[eid][c] for c in CATEGORIES}, **change}
        reason = _text(row.get("no_category_reason")).lower()
        any_y = any(merged[c] == "Y" for c in CATEGORIES)
        if any_y and reason:
            issues.append("no_category_reason must be blank when a category is Y")
        if not any_y and reason not in REASON_VALUES:
            issues.append("no_category_reason is required when no category is Y")
        change["no_category_reason"] = reason
        if issues:
            problems[row["row_no"]] = issues
        decided[eid] = change
    _raise_problems(paths.second_sheet.name, problems)
    _write_reference(paths, list(first.values()), decided)
    return {"second_look_rows": len(decided), "unresolved_cells": sum(v == "U" for d in decided.values() for v in d.values())}


# ------------------------------------------------------------------ repeat check

def _repeat_ids(sample_ids: list[str], seed: str, size: int = REPEAT_SIZE) -> list[str]:
    return sorted(sorted(sample_ids, key=lambda e: _rank(seed, "repeat", e))[:size])


def repeat_sheet(paths: Paths = Paths(), seed: str = SAMPLE_SEED) -> dict[str, Any]:
    first = _read_csv(paths.first_pass)
    records = {r["evidence_id"]: r for r in _read_jsonl(paths.prepared)}
    chosen = _repeat_ids([r["evidence_id"] for r in first], seed)
    last_first = max(r["labelled_on"] for r in first)
    earliest = (date.fromisoformat(last_first) + timedelta(days=REPEAT_GAP_DAYS)).isoformat()
    rows = _sheet_rows(chosen, {e: records[e]["text_masked"] for e in chosen}, seed, "repeat-order")
    plan = {"plan": "repeat_check", "reviews": len(chosen), "evidence_ids": chosen, "order_seed": f"{seed}|repeat-order",
            "first_pass_last_labelled_on": last_first, "earliest_allowed_date": earliest, "gap_days": REPEAT_GAP_DAYS,
            "content_sha256": _content_hash(rows)}
    _write_once(paths.repeat_plan, _json_bytes(plan))
    if not paths.repeat_sheet.exists():
        write_workbook(paths.repeat_sheet, rows, "repeat", extra=[f"Start on or after {earliest} (at least {REPEAT_GAP_DAYS} days after your first pass)."])
    return plan


def cohen_kappa(first: list[Any], second: list[Any]) -> float | None:
    """Cohen's kappa for two passes over the same items; None when chance agreement is 1."""
    if len(first) != len(second) or not first:
        raise ValueError("two equal, non-empty lists are needed")
    n = len(first)
    observed = sum(a == b for a, b in zip(first, second)) / n
    values = set(first) | set(second)
    expected = sum((first.count(v) / n) * (second.count(v) / n) for v in values)
    return None if expected == 1 else round((observed - expected) / (1 - expected), 4)


def import_repeat(paths: Paths = Paths(), seed: str = SAMPLE_SEED) -> dict[str, Any]:
    plan = _read_json(paths.repeat_plan)
    first = {r["evidence_id"]: r for r in _read_csv(paths.first_pass)}
    records = {r["evidence_id"]: r for r in _read_jsonl(paths.prepared)}
    expected = _sheet_rows(plan["evidence_ids"], {e: records[e]["text_masked"] for e in plan["evidence_ids"]}, seed, "repeat-order")
    rows = _check_sheet_layout(paths.repeat_sheet, expected, SHEET_COLUMNS)
    clean, problems = [], {}
    for number, row in enumerate(rows, start=1):
        labels, issues = normalise_label_row(row)
        if labels["labelled_on"] and labels["labelled_on"] < plan["earliest_allowed_date"]:
            issues.append(f"labelled_on is before {plan['earliest_allowed_date']}: the repeat needs a gap of at least {REPEAT_GAP_DAYS} days")
        if issues:
            problems[number] = issues
        clean.append(labels)
    _raise_problems(paths.repeat_sheet.name, problems)
    clean.sort(key=lambda r: r["evidence_id"])
    _write_once(paths.repeat_labels, _csv_bytes(clean, LABEL_FIELDS))
    result = consistency(list(first.values()), clean)
    _write_once(paths.consistency, _json_bytes(result))
    return result


def consistency(first: list[dict[str, str]], repeat: list[dict[str, str]]) -> dict[str, Any]:
    """Agreement between the first pass and the repeat pass of the same reviewer."""
    by_id = {r["evidence_id"]: r for r in first}
    pairs = [(by_id[r["evidence_id"]], r) for r in repeat]
    per_category = {}
    for category in CATEGORIES:
        a = [p[0][category] for p in pairs]
        b = [p[1][category] for p in pairs]
        a_y, b_y = [v == "Y" for v in a], [v == "Y" for v in b]
        per_category[category] = {"raw_agreement": round(sum(x == y for x, y in zip(a, b)) / len(pairs), 4),
                                  "kappa_y_vs_not_y": cohen_kappa(a_y, b_y), "y_in_first_pass": sum(a_y), "y_in_repeat": sum(b_y),
                                  "question_marks_first_pass": a.count("?"), "question_marks_repeat": b.count("?")}
    fields = {}
    for field in ("is_customer_review", "service_complaint"):
        a = [p[0][field] for p in pairs]
        b = [p[1][field] for p in pairs]
        fields[field] = {"raw_agreement": round(sum(x == y for x, y in zip(a, b)) / len(pairs), 4), "kappa": cohen_kappa(a, b)}
    exact = sum(all(p[0][c] == p[1][c] for c in CATEGORIES) for p in pairs)
    return {"result": "intra_reviewer_consistency", "reviews": len(pairs), "per_category": per_category, "fields": fields,
            "all_nine_categories_identical": exact,
            "meaning": "How consistently the single reviewer applied the guide on two occasions. It is not inter-reviewer "
                       "agreement and does not show that the labels are correct; memory of the first pass may raise agreement, "
                       f"and {len(pairs)} reviews give unstable kappa for categories with few Y labels.",
            "first_pass_is_the_reference": True}


# ------------------------------------------------------------------ scoring

@dataclass
class Row:
    evidence_id: str
    cell: str
    weight: float
    status: str
    predicted: frozenset[str]
    candidates: frozenset[str]
    human: frozenset[str]
    unresolved: frozenset[str]
    scored: bool
    complaint: bool
    rule_evidence: tuple[dict[str, Any], ...] = ()


def _counts(rows: list[Row], category: str, view: str = "rules") -> dict[str, float]:
    tp = fp = fn = tn = 0.0
    utp = ufp = ufn = utn = 0
    for r in rows:
        if not r.scored or category in r.unresolved:
            continue
        predicted = category in r.predicted or (view == "candidates" and r.status == AMBIGUOUS and category in r.candidates)
        human = category in r.human
        key = (human, predicted)
        if key == (True, True):
            tp, utp = tp + r.weight, utp + 1
        elif key == (False, True):
            fp, ufp = fp + r.weight, ufp + 1
        elif key == (True, False):
            fn, ufn = fn + r.weight, ufn + 1
        else:
            tn, utn = tn + r.weight, utn + 1
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "utp": utp, "ufp": ufp, "ufn": ufn, "utn": utn}


def _weighted_scores(c: dict[str, float]) -> dict[str, float | None]:
    def ratio(n: float, d: float) -> float | None:
        return None if d == 0 else round(n / d, 4)
    return {"precision": ratio(c["tp"], c["tp"] + c["fp"]), "recall": ratio(c["tp"], c["tp"] + c["fn"]),
            "f1": ratio(2 * c["tp"], 2 * c["tp"] + c["fp"] + c["fn"])}


def _averages(rows: list[Row], categories: list[str], weighted: bool) -> dict[str, Any]:
    per = [_counts(rows, c) for c in categories]
    if not categories:
        return {"micro": None, "macro": None}
    key = (lambda c, k: c[k]) if weighted else (lambda c, k: c["u" + k])
    total = {k: sum(key(c, k) for c in per) for k in ("tp", "fp", "fn")}
    micro = _weighted_scores(total) if weighted else _scores(int(total["tp"]), int(total["fp"]), int(total["fn"]))
    scores = [_weighted_scores(c) if weighted else _scores(c["utp"], c["ufp"], c["ufn"]) for c in per]
    macro = {}
    for name in ("precision", "recall", "f1"):
        defined = [s[name] for s in scores if s[name] is not None]
        macro[name] = round(sum(defined) / len(defined), 4) if defined else None
    return {"micro": micro, "macro": macro}


def _complaint_table(rows: list[Row], service: list[str]) -> dict[str, float]:
    t = {"tp": 0.0, "fp": 0.0, "fn": 0.0, "tn": 0.0, "utp": 0, "ufp": 0, "ufn": 0, "utn": 0}
    for r in rows:
        if not r.scored:
            continue
        human = r.complaint or bool(r.human & set(service))
        rule = bool(r.predicted & set(service))
        key = {(True, True): "tp", (False, True): "fp", (True, False): "fn", (False, False): "tn"}[(human, rule)]
        t[key] += r.weight
        t["u" + key] += 1
    return t


def point_estimates(rows: list[Row], included: list[str], service: list[str]) -> dict[str, float | None]:
    """Weighted values that get bootstrap intervals."""
    values: dict[str, float | None] = {}
    for category in included:
        for name, value in _weighted_scores(_counts(rows, category)).items():
            values[f"{category}.{name}"] = value
    service_included = [c for c in included if c != "policy"]
    averages = _averages(rows, service_included, True)
    for kind in ("micro", "macro"):
        for name, value in (averages[kind] or {}).items():
            values[f"service_{kind}.{name}"] = value
    complaint = _complaint_table(rows, service)
    values["missed_complaint_share"] = None if complaint["tp"] + complaint["fn"] == 0 else round(complaint["fn"] / (complaint["tp"] + complaint["fn"]), 4)
    return values


def bootstrap(rows: list[Row], estimate: Callable[[list[Row]], dict[str, float | None]], replicates: int, seed: str) -> dict[str, Any]:
    """Stratified bootstrap: resample reviews with replacement within each sampling cell."""
    by_cell: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_cell[r.cell].append(r)
    generator = random.Random(int(_rank(seed, "bootstrap")[:16], 16))
    draws: dict[str, list[float]] = defaultdict(list)
    undefined: Counter = Counter()
    cells = sorted(by_cell)
    for _ in range(replicates):
        resample = [generator.choice(by_cell[c]) for c in cells for _ in range(len(by_cell[c]))]
        for name, value in estimate(resample).items():
            if value is None:
                undefined[name] += 1
            else:
                draws[name].append(value)
    intervals = {}
    for name in set(draws) | set(undefined):
        values = sorted(draws.get(name, []))
        if not values:
            intervals[name] = {"low": None, "high": None, "undefined_replicates": undefined[name]}
            continue
        low = values[max(0, math.ceil(0.025 * len(values)) - 1)]
        high = values[min(len(values) - 1, math.ceil(0.975 * len(values)) - 1)]
        intervals[name] = {"low": round(low, 4), "high": round(high, 4), "undefined_replicates": undefined[name]}
    return intervals


def _safe_excerpt(text: str) -> str:
    shown = " ".join(display_text(text).split())
    shown = shown if len(shown) <= EXCERPT_CHARS else shown[:EXCERPT_CHARS].rsplit(" ", 1)[0] + " ..."
    return "" if contains_detectable_pii(shown) else shown


def _verified_inputs(paths: Paths, seed: str, require_repeat: bool) -> dict[str, Any]:
    """Every refusal condition is checked here, before any metric is calculated."""
    rules = check_frozen_rules()
    summary = _read_json(paths.frame_summary)
    if summary["rules"]["fingerprint"] != FROZEN_FINGERPRINT:
        raise FrozenRulesChanged("The sample was drawn with different rules")
    current = {"prepared": paths.prepared, "privacy_manifest": paths.privacy, "rule_predictions": paths.predictions,
               "frame": paths.frame, "sample_manifest": paths.manifest}
    for name, path in current.items():
        if not path.exists() or _file_sha(path) != summary["hashes"][name]:
            raise EvaluationError(f"{path.name} differs from the file recorded when the sample was drawn")
    if not paths.reference.exists():
        raise EvaluationInputMissing("Reference labels are not complete: import the labelling sheet (and the second look) first")
    if require_repeat and not paths.consistency.exists():
        raise EvaluationInputMissing("The repeat check has not been imported (use --without-repeat-check only if it will not be done)")
    frame = _read_jsonl(paths.frame)
    manifest = _read_csv(paths.manifest)
    for row in frame:
        row["sampled"] = bool(row["sampled"])
    typed = [{**m, "group_size": int(m["group_size"]), "cell_groups": int(m["cell_groups"]), "cell_sampled": int(m["cell_sampled"]),
              "selection_probability": float(m["selection_probability"]), "weight": float(m["weight"])} for m in manifest]
    problems = validate_sample(frame, typed)
    if problems:
        raise EvaluationError("The sampling manifest is inconsistent: " + "; ".join(problems[:5]))
    records = {r["evidence_id"]: r for r in _read_jsonl(paths.prepared)}
    privacy = _read_json(paths.privacy)["records_by_evidence_id"]
    predictions = {p["evidence_id"]: p for p in _read_jsonl(paths.predictions)}
    eligible = {e for e, d in privacy.items() if d["status"] == ELIGIBLE}
    if set(predictions) != eligible or {r["evidence_id"] for r in frame} != eligible:
        raise EvaluationError("Predictions, frame and eligible records do not match")
    labels = {r["evidence_id"]: r for r in _read_csv(paths.reference)}
    sampled = {m["evidence_id"] for m in typed}
    if set(labels) != sampled:
        raise EvaluationError("Reference labels and sampled reviews do not match")
    for m in typed:
        eid = m["evidence_id"]
        record, prediction, label = records[eid], predictions[eid], labels[eid]
        text_hash = _sha(record["text_masked"].encode("utf-8"))
        if text_hash != m["text_sha256"] or text_hash != prediction["text_sha256"]:
            raise EvaluationError(f"{eid}: text hashes do not match")
        if privacy_problem(record) or contains_detectable_pii(display_text(record["text_masked"])):
            raise EvaluationError(f"{eid}: unresolved privacy issue")
        again = _prediction(record, rules)
        if (again["classification_status"], again["categories"], again["candidate_categories"]) != (
                prediction["classification_status"], prediction["categories"], prediction["candidate_categories"]):
            raise EvaluationError(f"{eid}: the frozen rules no longer reproduce the sealed prediction")
        if any(label[c] not in ("", "Y", "U") for c in CATEGORIES):
            raise EvaluationInputMissing(f"{eid}: a category is still undecided (?); complete the second look")
        _, issues = normalise_label_row({**label, "row_no": label["row_no"]}, ("Y", "U"))
        if issues:
            raise EvaluationError(f"{eid}: invalid reference label ({', '.join(issues)})")
    return {"rules": rules, "summary": summary, "manifest": typed, "records": records, "predictions": predictions, "labels": labels}


def score(paths: Paths = Paths(), seed: str = SAMPLE_SEED, min_support: int = MIN_SUPPORT, replicates: int = BOOTSTRAP_REPLICATES,
          require_repeat: bool = True) -> dict[str, Any]:
    """All checks, then metrics once. Rates only for categories with at least `min_support` reference positives."""
    data = _verified_inputs(paths, seed, require_repeat)
    rules, summary, labels, predictions, records = data["rules"], data["summary"], data["labels"], data["predictions"], data["records"]
    service = [c for c in CATEGORIES if rules.categories[c].get("service_pain_point", True)]
    rows = []
    for m in data["manifest"]:
        eid, label, prediction = m["evidence_id"], labels[m["evidence_id"]], predictions[m["evidence_id"]]
        scored = label["is_customer_review"] != "no" and label["no_category_reason"] != "insufficient_evidence"
        rows.append(Row(eid, m["cell"], m["weight"], prediction["classification_status"], frozenset(prediction["categories"]),
                        frozenset(prediction["candidate_categories"]), frozenset(c for c in CATEGORIES if label[c] == "Y"),
                        frozenset(c for c in CATEGORIES if label[c] == "U"), scored, label["service_complaint"] == "yes",
                        tuple(prediction["rule_evidence"])))
    scored_rows = [r for r in rows if r.scored]
    support = {c: sum(c in r.human for r in scored_rows if c not in r.unresolved) for c in CATEGORIES}
    included = [c for c in CATEGORIES if support[c] >= min_support]
    service_included = [c for c in included if c in service]
    per_category = {}
    for c in CATEGORIES:
        counts = _counts(rows, c)
        entry = {"name": rules.categories[c]["name"], "service_pain_point": c in service,
                 "reference_positives": support[c], "reference_positives_weighted_estimate": round(sum(r.weight for r in scored_rows if c in r.human), 2),
                 "rule_positives_in_sample": sum(c in r.predicted for r in scored_rows),
                 "unresolved_cells_excluded": sum(c in r.unresolved for r in scored_rows),
                 "counts_unweighted": {k: counts["u" + k] for k in ("tp", "fp", "fn", "tn")},
                 "counts_weighted": {k: round(counts[k], 2) for k in ("tp", "fp", "fn", "tn")},
                 "rates_reported": c in included}
        if c in included:
            entry["unweighted"] = _scores(counts["utp"], counts["ufp"], counts["ufn"])
            entry["weighted"] = _weighted_scores(counts)
            entry["weighted_if_ambiguous_candidates_accepted"] = _weighted_scores(_counts(rows, c, "candidates"))
        else:
            entry["note"] = f"Fewer than {min_support} reference positives: counts and examples only, no rates, not in any average."
        per_category[c] = entry
    estimate = lambda sample_rows: point_estimates(sample_rows, included, service)  # noqa: E731
    intervals = bootstrap(rows, estimate, replicates, seed) if replicates else {}
    for c in included:
        per_category[c]["weighted_ci95"] = {n: intervals.get(f"{c}.{n}") for n in ("precision", "recall", "f1")}
    exact_rows = [r for r in scored_rows if not r.unresolved]
    secondary = {}
    if exact_rows:
        unweighted = multilabel_metrics([set(r.human) for r in exact_rows], [set(r.predicted) for r in exact_rows], list(CATEGORIES))
        weight = sum(r.weight for r in exact_rows)
        secondary = {"reviews": len(exact_rows), "exact_set_match_unweighted": unweighted["exact_match_ratio"],
                     "hamming_loss_unweighted": unweighted["hamming_loss"],
                     "exact_set_match_weighted": round(sum(r.weight for r in exact_rows if r.human == r.predicted) / weight, 4),
                     "hamming_loss_weighted": round(sum(r.weight * len(r.human ^ r.predicted) for r in exact_rows) / (weight * len(CATEGORIES)), 4),
                     "note": "Secondary measures over all nine categories; never a headline accuracy."}
    complaint = _complaint_table(rows, service)
    missed_by_status = Counter()
    for r in scored_rows:
        if (r.complaint or r.human & set(service)) and not r.predicted & set(service):
            missed_by_status[r.status] += 1
    unmatched = [r for r in scored_rows if r.status == UNMATCHED]
    unmatched_weight = sum(r.weight for r in unmatched)
    with_complaint = [r for r in unmatched if r.complaint or r.human & set(service)]
    frame_coverage = summary["rule_coverage_in_frame"]
    averages_unweighted = _averages(rows, service_included, False)
    averages_weighted = _averages(rows, service_included, True)
    result = {
        "report": "single_reviewer_reference_evaluation_v1",
        "description": "Frozen rule-based classifier compared with labels from ONE human reviewer who did not see the rules' output. "
                       "Not independent human validation, not inter-reviewer agreement, not ground truth.",
        "rules": {"version": rules.version, "fingerprint": rules.sha256}, "window": summary["window"],
        "sample": {"reviews": len(rows), "scored_for_categories": len(scored_rows),
                   "not_a_customer_review": sum(1 for m in data["manifest"] if labels[m["evidence_id"]]["is_customer_review"] == "no"),
                   "insufficient_evidence": sum(1 for m in data["manifest"] if labels[m["evidence_id"]]["no_category_reason"] == "insufficient_evidence"),
                   "by_stratum": summary["by_stratum"], "frame_records": summary["eligible_records"]},
        "minimum_support_for_rates": min_support, "categories_with_rates": included,
        "categories_counts_only": [c for c in CATEGORIES if c not in included],
        "per_category": {c: v for c, v in per_category.items() if c != "policy"},
        "company_policy_reported_separately": per_category["policy"],
        "service_averages": {"categories_included": service_included,
                             "weighted": {**averages_weighted, "ci95": {f"{k}.{n}": intervals.get(f"service_{k}.{n}") for k in ("micro", "macro")
                                                                         for n in ("precision", "recall", "f1")} if service_included else None},
                             "unweighted": averages_unweighted,
                             "note": "Micro: from summed counts. Macro: unweighted mean of per-category values. Only categories with rates."},
        "any_service_problem": {"counts_unweighted": {k: complaint["u" + k] for k in ("tp", "fp", "fn", "tn")},
                                "counts_weighted": {k: round(complaint[k], 2) for k in ("tp", "fp", "fn", "tn")},
                                "missed_complaint_share_weighted": None if complaint["tp"] + complaint["fn"] == 0 else round(complaint["fn"] / (complaint["tp"] + complaint["fn"]), 4),
                                "missed_complaint_share_ci95": intervals.get("missed_complaint_share"),
                                "missed_by_rule_status_unweighted": dict(missed_by_status),
                                "definition": "Reference complaint = service_complaint yes or any service category Y; rule complaint = any service category predicted."},
        "unmatched_reviews": {"sampled": len(unmatched), "with_a_reference_complaint": len(with_complaint),
                              "share_with_complaint_weighted": None if not unmatched_weight else round(sum(r.weight for r in with_complaint) / unmatched_weight, 4),
                              "reference_categories_among_them": dict(Counter(c for r in with_complaint for c in r.human))},
        "secondary": secondary, "coverage_in_frame": frame_coverage,
        "intra_reviewer_consistency": _read_json(paths.consistency) if paths.consistency.exists() else {"status": "not done"},
        "headline": None,
        "headline_note": "No single accuracy figure is given: results are per category, with intervals, from one reviewer's labels.",
        "uncertainty": {"method": "stratified bootstrap within sampling cells", "replicates": replicates, "level": 0.95},
        "limitations": LIMITATIONS, "external_api_calls": 0,
    }
    error_rows, shown = [], Counter()
    for c in CATEGORIES:
        for r in sorted(rows, key=lambda r: _rank(seed, "errors", c, r.evidence_id)):
            if not r.scored or c in r.unresolved:
                continue
            kind = "false_positive" if c in r.predicted and c not in r.human else "false_negative" if c in r.human and c not in r.predicted else None
            if not kind:
                continue
            excerpt = ""
            if shown[(c, kind)] < EXCERPTS_PER_ERROR_TYPE:
                excerpt = _safe_excerpt(records[r.evidence_id]["text_masked"])
                shown[(c, kind)] += bool(excerpt)
            error_rows.append({"category": c, "error_type": kind, "evidence_id": r.evidence_id, "rule_status": r.status,
                               "rules_for_this_category": "|".join(dict.fromkeys(e["rule_id"] for e in r.rule_evidence if e["category"] == c)),
                               "rule_categories": "|".join(sorted(r.predicted)), "reference_categories": "|".join(sorted(r.human)),
                               "weight": round(r.weight, 4), "rates_reported_for_category": c in included, "masked_excerpt": excerpt})
    confusion = [{"category": c, "name": rules.categories[c]["name"], "service_pain_point": c in service, "rates_reported": c in included,
                  "reference_positives": support[c], **{f"{k}_unweighted": per_category[c]["counts_unweighted"][k] for k in ("tp", "fp", "fn", "tn")},
                  **{f"{k}_weighted": per_category[c]["counts_weighted"][k] for k in ("tp", "fp", "fn", "tn")},
                  "unresolved_cells_excluded": per_category[c]["unresolved_cells_excluded"]} for c in CATEGORIES]
    metadata = {"metadata": "single_reviewer_reference_evaluation_v1", "rules": result["rules"], "window": summary["window"],
                "seeds": {"sample": seed, "bootstrap": f"{seed}|bootstrap"}, "allocation": summary["allocation"],
                "minimum_support_for_rates": min_support, "repeat_check_required": require_repeat,
                "input_hashes": {**summary["hashes"], "reference_labels": _file_sha(paths.reference)},
                "reviewer": "one human reviewer (the project owner); no AI system labelled or decided any review",
                "limitations": LIMITATIONS, "external_api_calls": 0}
    _write_once(paths.summary, _json_bytes(result))
    _write_once(paths.confusion, _csv_bytes(confusion, list(confusion[0])))
    error_fields = ["category", "error_type", "evidence_id", "rule_status", "rules_for_this_category", "rule_categories",
                    "reference_categories", "weight", "rates_reported_for_category", "masked_excerpt"]
    _write_once(paths.errors, _csv_bytes(error_rows, error_fields))
    _write_once(paths.metadata, _json_bytes(metadata))
    return result


LIMITATIONS = [
    "One human reviewer: no second reviewer, no adjudication, no inter-reviewer agreement. The labels are a reference, not ground truth.",
    "The reviewer knows the project and the category scheme well; the rules' answers were hidden, but the scheme's framing may shape labels.",
    "The repeat check measures the reviewer's consistency, not correctness; memory of the first pass may raise it.",
    "Public reviews published in a short window after the rules were frozen, mostly from Google Play; results describe these reviews, "
    "not all customers or other periods.",
    "Categories with fewer than the minimum number of reference positives have counts and examples only.",
    "Nothing in this evaluation measures repeat-booking behaviour.",
]


# ------------------------------------------------------------------ status and CLI

def status(paths: Paths = Paths()) -> list[str]:
    steps = [
        ("Evaluation exports supplied", paths.raw.exists() and any(p.is_file() for p in paths.raw.rglob("*.csv"))),
        ("Prepared and privacy-checked", paths.collection.exists()),
        ("Sample drawn and labelling sheet written", paths.frame_summary.exists()),
        ("First pass imported", paths.first_pass.exists()),
        ("Reference labels complete (after any second look)", paths.reference.exists()),
        ("Repeat sheet written", paths.repeat_plan.exists()),
        ("Repeat check imported", paths.consistency.exists()),
        ("Scored", paths.summary.exists()),
    ]
    return [f"[{'x' if done else ' '}] {name}" for name, done in steps]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Single-reviewer reference evaluation v1 of the frozen rules (no network, no API)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("--cutoff", default=DEFAULT_CUTOFF, help=f"last publication date included (default {DEFAULT_CUTOFF})")
    for name in ("sample", "import-labels", "import-second-look", "repeat-sheet", "import-repeat"):
        commands.add_parser(name)
    score_parser = commands.add_parser("score")
    score_parser.add_argument("--without-repeat-check", action="store_true", help="score although the repeat check was not done (recorded)")
    args = parser.parse_args(argv)
    paths = Paths()
    try:
        if args.command == "status":
            print("\n".join(status(paths)))
        elif args.command == "prepare":
            record = prepare(paths, args.cutoff)
            print(f"Prepared {record['prepared_records']:,} records; status: {record['status_totals']}")
            for warning in record["warnings"]:
                print(f"WARNING: {warning}")
        elif args.command == "sample":
            summary = sample(paths)
            print(f"Eligible {summary['eligible_records']:,}; sample {summary['sample_size']}; sheet: {paths.sheet.relative_to(paths.root).as_posix()}")
        elif args.command == "import-labels":
            print(import_labels(paths))
        elif args.command == "import-second-look":
            print(import_second_look(paths))
        elif args.command == "repeat-sheet":
            plan = repeat_sheet(paths)
            print(f"Repeat sheet: {plan['reviews']} reviews; start on or after {plan['earliest_allowed_date']}")
        elif args.command == "import-repeat":
            result = import_repeat(paths)
            print(f"Repeat check imported: {result['reviews']} reviews")
        elif args.command == "score":
            result = score(paths, require_repeat=not args.without_repeat_check)
            print(f"Scored {result['sample']['reviews']} reviews; categories with rates: {result['categories_with_rates'] or 'none'}")
    except EvaluationError as exc:
        print(f"Stopped: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
