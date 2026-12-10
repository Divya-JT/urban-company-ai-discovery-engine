"""Classify the whole prepared corpus with the local rules. No model, no network, no API key.

    python -m pipeline.run_rule_classification            (classify everything, write the outputs)
    python -m pipeline.run_rule_classification --check     (classify in memory, write nothing)

Every privacy-eligible record of the canonical corpus and of the configured supplements
gets exactly one row: classified, ambiguous (needs human review), unmatched or failed.
Nothing is skipped silently. Reruns replace the output files as a whole, so records are
never duplicated; with unchanged rules and text the files stay byte-identical, because a
row keeps the timestamp of the run that first produced it.

The retired LLM folders and their checkpoints are never read or written.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import platform
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from pipeline import dispositions
from pipeline.corpus_scope import PROCESSED_DIR, ROOT, CorpusScope
from pipeline.privacy import contains_detectable_pii
from pipeline.rule_classifier import AMBIGUOUS, CLASSIFIED, METHOD, RULES_PATH, UNMATCHED, RuleConfigError, RuleSet, classify_text, load_rules

OUTPUT_DIR = PROCESSED_DIR / "classification_rule_based"
CLASSIFICATIONS_NAME = "full_corpus_classifications.jsonl"
CHECKPOINT_NAME = "full_corpus_classification_checkpoint.json"
SNAPSHOT_NAME = "classification_rules_snapshot.yaml"
PROVENANCE_NAME = "run_provenance.json"
RECHECK_EVERY = 20  # every 20th record is classified again without the prefilter
PREPARED_PATH = PROCESSED_DIR / "prepared_evidence.jsonl"
MANIFEST_PATH = PROCESSED_DIR / "privacy_exclusion_manifest.json"
ELIGIBLE = "eligible_for_external_ai_processing"
REVIEW_8_EVIDENCE_ID = "ev_f94731a2b5e6d156dfb1b0fbe2dbf40f"
FAILED = "failed"
# Decisions recorded by reading reviews the rules left unresolved: Claude-reviewed, not human-validated.
# Applied only where the rules still leave the record in review; every excerpt must appear in the masked text.
REVIEWED_PATH = ROOT / "classification_reviewed_assignments.csv"


class RuleRunError(RuntimeError):
    """The inputs can't be read; nothing was written."""


# ------------------------------------------------------------------ input

def _jsonl(path: Path) -> Iterable[tuple[int, Any]]:
    """(line number, object or None when the line is not a JSON object)."""
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise RuleRunError(f"Cannot read {path.name}") from exc
    for number, line in enumerate(content.split(b"\n"), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line.decode("utf-8"))
        except ValueError:
            value = None
        yield number, value if isinstance(value, dict) else None


def _manifest(path: Path) -> dict[str, dict[str, Any]]:
    try:
        records = json.loads(path.read_text(encoding="utf-8"))["records_by_evidence_id"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuleRunError(f"Cannot read the privacy manifest {path.name}") from exc
    if not isinstance(records, dict):
        raise RuleRunError(f"The privacy manifest {path.name} has no Evidence ID mapping")
    return {str(k): v for k, v in records.items() if isinstance(v, dict)}


def corpus_parts(scope: CorpusScope) -> list[tuple[Path, Path]]:
    """(prepared file, privacy manifest) of the canonical corpus and each supplement."""
    return [(PREPARED_PATH, MANIFEST_PATH)] + [
        (ROOT / d / "prepared_evidence_supplement.jsonl", ROOT / d / "privacy_exclusion_manifest_supplement.json") for d in scope.supplement_dirs
    ]


def load_corpus(parts: list[tuple[Path, Path]], window: tuple[str, str] | None = None, withheld: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Eligible records in file order, plus an account of everything that isn't. With a window: only records published in it.
    Withheld records are dropped by Evidence ID before anything looks at their text."""
    eligible: dict[str, dict[str, Any] | None] = {}
    prepared_count = malformed = duplicates = not_in_manifest = 0
    excluded: Counter[str] = Counter()
    removed: set[str] = set()
    for prepared_path, manifest_path in parts:
        manifest = _manifest(manifest_path)
        seen: set[str] = set()
        for _, record in _jsonl(prepared_path):
            prepared_count += 1
            evidence_id = str((record or {}).get("evidence_id") or "").strip()
            if record is None or not evidence_id:
                malformed += 1
                continue
            if evidence_id in seen or evidence_id in eligible:
                duplicates += 1  # the first occurrence is used
                continue
            seen.add(evidence_id)
            if evidence_id in withheld:
                removed.add(evidence_id)
                continue
            decision = manifest.get(evidence_id)
            if decision is None:
                not_in_manifest += 1  # never assume eligibility
            elif decision.get("processing_eligibility") != ELIGIBLE:
                excluded[str(decision.get("processing_eligibility"))] += 1
            else:
                eligible[evidence_id] = record
        for evidence_id, decision in manifest.items():
            if decision.get("processing_eligibility") == ELIGIBLE and evidence_id not in seen and evidence_id not in eligible and evidence_id not in withheld:
                eligible[evidence_id] = None  # eligible, but its text is missing: reported as failed
    outside: Counter[str] = Counter()
    if window is not None:
        for evidence_id, record in list(eligible.items()):
            day = str((record or {}).get("publication_timestamp") or "")[:10]
            if record is not None and not window[0] <= day <= window[1]:
                outside["outside_date_window" if re.fullmatch(r"\d{4}-\d\d-\d\d", day) else "no_publication_date"] += 1
                del eligible[evidence_id]
    return {
        "not_in_date_window": dict(sorted(outside.items())), "withheld": {"listed": len(withheld), "found_and_removed": len(removed)},
        "eligible": eligible, "prepared_record_count": prepared_count, "malformed_line_count": malformed,
        "duplicate_record_count": duplicates, "not_in_privacy_manifest_count": not_in_manifest, "privacy_excluded": dict(sorted(excluded.items())),
    }


def privacy_problem(record: dict[str, Any]) -> str | None:
    """The same gates as every other classifier path, checked again on the record itself."""
    if str(record.get("evidence_id")) == REVIEW_8_EVIDENCE_ID:
        return "privacy_review_8"
    if record.get("record_type") != "customer_review":
        return "privacy_not_a_customer_review"
    if record.get("privacy_status") not in {"safe", "masked"} or record.get("privacy_review_required") is not False:
        return "privacy_review_required"
    if record.get("privacy_review_reasons"):
        return "privacy_review_reasons"
    text = record.get("text_masked")
    if isinstance(text, str) and contains_detectable_pii(text):
        return "privacy_residual_pii"
    return None


def load_reviewed(path: Path, rules: RuleSet) -> dict[str, dict[str, Any]]:
    """Evidence ID -> reviewed decision: {disposition, labels: [(category or "", excerpt)], note}. Missing file: none."""
    import csv

    if not path.exists():
        return {}
    found: dict[str, dict[str, Any]] = {}
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            items = list(csv.DictReader(handle))
    except (OSError, UnicodeError, csv.Error) as exc:
        raise RuleRunError(f"Cannot read {path.name}") from exc
    for number, item in enumerate(items, start=2):
        evidence_id, disposition = str(item.get("evidence_id") or ""), str(item.get("disposition") or "")
        label, excerpt = str(item.get("label") or ""), str(item.get("exact_excerpt") or "")
        entry = found.setdefault(evidence_id, {"disposition": disposition, "labels": [], "note": str(item.get("note") or "")})
        if not evidence_id.startswith("ev_") or disposition not in dispositions.DISPOSITIONS or entry["disposition"] != disposition:
            raise RuleRunError(f"{path.name} line {number}: invalid Evidence ID or disposition")
        if label and label not in rules.categories:
            raise RuleRunError(f"{path.name} line {number}: unknown category {label!r}")
        if disposition == "review_needed":
            if label or excerpt:
                raise RuleRunError(f"{path.name} line {number}: a queued record carries no label or excerpt")
            continue
        if not excerpt or (label, excerpt) in entry["labels"] or (label and label in {l for l, _ in entry["labels"]}):
            raise RuleRunError(f"{path.name} line {number}: missing or repeated excerpt or label")
        entry["labels"].append((label, excerpt))
    non_service = dispositions.non_service_categories(rules.categories)
    for evidence_id, entry in found.items():
        labels = {l for l, _ in entry["labels"] if l}
        expected = ("pain_point" if labels - non_service else "company_policy_concern") if labels else None
        if (expected or entry["disposition"]) != entry["disposition"] or (entry["disposition"] in ("pain_point", "company_policy_concern") and not labels):
            raise RuleRunError(f"{path.name}: {evidence_id} has labels that don't match its disposition")
    return found


def _apply_disposition(row: dict[str, Any], text: str, rating: float | None, rules: RuleSet, reviewed: dict[str, dict[str, Any]]) -> None:
    """The rules' disposition, replaced by a reviewed decision only where the rules leave the review unresolved."""
    name, reason, types = dispositions.disposition(row, rating, text, rules.spelling, dispositions.non_service_categories(rules.categories))
    row.update({"disposition": name, "disposition_reason": reason, "feedback_types": types, "label_source": dispositions.RULE,
                "reviewed_categories": [], "reviewed_evidence": [], "disposition_version": dispositions.VERSION})
    entry = reviewed.get(row["evidence_id"])
    if entry is None:
        return
    if name != "review_needed":
        row["reviewed_assignment_ignored"] = "the rules now resolve this review"
        return
    if entry["disposition"] == "review_needed":
        row.update({"label_source": dispositions.QUEUE, "disposition_reason": f"human review queue: {entry['note']}", "reviewer": dispositions.REVIEWER})
        return
    for label, excerpt in entry["labels"]:
        if excerpt not in text:
            raise RuleRunError(f"Reviewed excerpt not found in the masked text of {row['evidence_id']}")
    row.update({
        "disposition": entry["disposition"], "disposition_reason": "Claude-reviewed assignment", "label_source": dispositions.REVIEWED,
        "reviewer": dispositions.REVIEWER, "reviewed_categories": [label for label, _ in entry["labels"] if label],
        "reviewed_evidence": [{"category": label or None, "excerpt": excerpt} for label, excerpt in entry["labels"]],
    })


# ------------------------------------------------------------------ rows

def classify_row(evidence_id: str, record: dict[str, Any] | None, rules: RuleSet, scope: CorpusScope,
                 reviewed: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """One output row. It references the review by Evidence ID and text hash; the text is not copied."""
    if evidence_id in scope.withheld:
        raise RuleRunError(f"{evidence_id} is withheld and must never be classified")
    row: dict[str, Any] = {
        "evidence_id": evidence_id, "classification_method": METHOD, "provider": "local", "model": f"rules_{rules.version}",
        "rule_version": rules.version, "rules_sha256": rules.sha256,
        "categories": [], "candidate_categories": [], "evidence": [], "reasons": [], "requires_review": False,
    }
    error = "missing_prepared_record" if record is None else privacy_problem(record)
    if error is None and not isinstance(record.get("text_masked"), str):
        error = "missing_or_invalid_text"
    if record is not None:
        row.update({key: record.get(key) for key in ("source", "record_type", "rating", "publication_timestamp")})
    if error is None:
        try:
            row.update(classify_text(record["text_masked"], rules))
        except Exception as exc:  # one bad record must not hide the others
            error = f"classifier_error_{type(exc).__name__}"
    if error is not None:
        return {**row, "prediction_status": "error", "validation_status": "not_run", "classification_status": FAILED,
                "error_type": error, "reasons": [error], "disposition": FAILED, "disposition_reason": error, "label_source": dispositions.RULE,
                "feedback_types": [], "reviewed_categories": [], "reviewed_evidence": [], "disposition_version": dispositions.VERSION}
    row["text_sha256"] = hashlib.sha256(record["text_masked"].encode("utf-8")).hexdigest()
    start, end = scope.date_window
    row["in_date_window"] = start <= str(record.get("publication_timestamp") or "")[:10] <= end
    try:
        rating = float(record.get("rating"))
    except (TypeError, ValueError):
        rating = None
    if row["categories"] and rating is not None and rating >= 4:
        # The rating never changes the result; it only asks for a second look.
        row["reasons"] = [*row["reasons"], "complaint_with_high_rating"]
        row["requires_review"] = True
    row["prediction_status"] = "success"
    row["validation_status"] = "needs_review" if row["requires_review"] else "not_run"
    _apply_disposition(row, record["text_masked"], rating, rules, reviewed or {})
    return row


def _prior_timestamps(path: Path) -> dict[str, tuple[str, str]]:
    """Evidence ID -> (row without its timestamp, timestamp)."""
    if not path.exists():
        return {}
    found = {}
    for _, row in _jsonl(path):
        if row and row.get("evidence_id") and row.get("classified_at_utc"):
            found[str(row["evidence_id"])] = (_line({k: v for k, v in row.items() if k != "classified_at_utc"}), str(row["classified_at_utc"]))
    return found


def _line(row: dict[str, Any]) -> str:
    return json.dumps(row, ensure_ascii=False, sort_keys=True)


def load_prefilter(rules: RuleSet) -> tuple[RuleSet, dict[str, Any]]:
    """The faster rules and how they were made. Imported only here, so that --no-prefilter works without the module."""
    try:
        module = importlib.import_module("pipeline.rule_prefilter")
        return module.accelerate(rules), {"used": True, "name": module.NAME, "sha256": module.fingerprint()}
    except Exception as exc:  # speed only: whatever is wrong with it, stop before anything is written
        raise RuleRunError(f"The prefilter can't be used ({type(exc).__name__}: {exc}); run with --no-prefilter") from exc


def _rechecked(rows: list[dict[str, Any]]) -> list[int]:
    """Every 20th row, and each one that failed inside the classifier: that could be the prefilter's own error."""
    return [k for k, row in enumerate(rows) if k % RECHECK_EVERY == 0 or str(row.get("error_type") or "").startswith("classifier_error_")]


def classify_corpus(corpus: dict[str, Any], rules: RuleSet, scope: CorpusScope, *, fast: RuleSet | None = None,
                    reviewed: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """With the prefilter's rules (speed only), a sample is classified again without them; any difference stops the run."""
    extra = (reviewed,) if reviewed else ()
    rows = [classify_row(evidence_id, record, fast or rules, scope, *extra) for evidence_id, record in corpus["eligible"].items()]
    if fast is not None:
        items = list(corpus["eligible"].items())
        for k in _rechecked(rows):
            if classify_row(*items[k], rules, scope, *extra) != rows[k]:
                raise RuleRunError(f"The prefilter changed a result ({items[k][0]}); run with --no-prefilter")
    return rows


def disposition_summary(rows: list[dict[str, Any]], rules: RuleSet, reviewed: dict[str, dict[str, Any]], reviewed_sha256: str | None) -> dict[str, Any]:
    """Records per disposition and label counts, rule-based and Claude-reviewed kept apart."""
    non_service = dispositions.non_service_categories(rules.categories)
    by_source: dict[str, Counter[str]] = {}
    for row in rows:
        by_source.setdefault(row["label_source"], Counter())[row["disposition"]] += 1
    rule_labels = Counter(c for row in rows for c in row["categories"])
    reviewed_labels = Counter(c for row in rows for c in row["reviewed_categories"])
    ids = {row["evidence_id"] for row in rows}
    service = [set(row["categories"]) | set(row["reviewed_categories"]) for row in rows]
    return {
        "disposition_version": dispositions.VERSION,
        "disposition_counts": dict(sorted(Counter(row["disposition"] for row in rows).items())),
        "disposition_counts_by_label_source": {k: dict(sorted(v.items())) for k, v in sorted(by_source.items())},
        "human_review_queue_count": sum(row["disposition"] == "review_needed" for row in rows),
        "service_pain_point_record_count": sum(bool(s - non_service) for s in service),
        "records_with_two_or_more_service_labels": sum(len(s - non_service) > 1 for s in service),
        "label_counts": {
            "rule": dict(sorted(rule_labels.items())), "reviewed_assignment": dict(sorted(reviewed_labels.items())),
            "service_total": {"rule": sum(v for k, v in rule_labels.items() if k not in non_service),
                              "reviewed_assignment": sum(v for k, v in reviewed_labels.items() if k not in non_service)},
            "not_service": sorted(non_service),
        },
        "reviewed_assignments": {
            "file": REVIEWED_PATH.name, "sha256": reviewed_sha256, "reviewer": dispositions.REVIEWER, "records_in_file": len(reviewed),
            "applied": sum(row["label_source"] == dispositions.REVIEWED for row in rows),
            "kept_in_human_review_queue": sum(row["label_source"] == dispositions.QUEUE for row in rows),
            "ignored_because_the_rules_now_resolve_them": sum(bool(row.get("reviewed_assignment_ignored")) for row in rows),
            "not_in_this_run": len(set(reviewed) - ids),
            "excerpts_verified_in_masked_text": sum(len(row["reviewed_evidence"]) for row in rows),
        },
    }


def summarize(rows: list[dict[str, Any]], corpus: dict[str, Any], rules: RuleSet, scope: CorpusScope,
              reviewed: dict[str, dict[str, Any]] | None = None, reviewed_sha256: str | None = None) -> dict[str, Any]:
    """Counts only. Every eligible record is in exactly one of classified/ambiguous/unmatched/failed, and has one disposition."""
    eligible = len(corpus["eligible"])
    status = Counter(row["classification_status"] for row in rows)
    processed = eligible - status[FAILED]
    per_category = {
        category: {
            "name": rules.category_name(category), "theme_id": rules.categories[category].get("theme_id"),
            "classified": sum(category in row["categories"] for row in rows),
            "candidate_for_review": sum(category in row["candidate_categories"] for row in rows),
        } for category in rules.categories
    }
    hashes = Counter(row["text_sha256"] for row in rows if row.get("text_sha256"))
    complete = (len(rows) == eligible and len({r["evidence_id"] for r in rows}) == eligible and status[FAILED] == 0
                and corpus["malformed_line_count"] == 0 and corpus["not_in_privacy_manifest_count"] == 0)
    return {
        "checkpoint_type": "full_corpus_classification", "mode": METHOD, "provider": "local", "model": f"rules_{rules.version}",
        "run_identity": {"mode": METHOD, "rule_version": rules.version, "rules_sha256": rules.sha256},
        "run_status": "finished" if complete else "finished_with_problems", "stop_reason": "completed",
        "processing_complete": complete, "external_api_calls": 0,
        "eligible_record_count": eligible, "successfully_processed_count": processed,
        # Names shared with the other checkpoints.
        "successful_prediction_count": processed, "failed_prediction_count": status[FAILED], "not_attempted_count": eligible - len(rows),
        "classified_count": status[CLASSIFIED], "ambiguous_count": status[AMBIGUOUS], "unmatched_count": status[UNMATCHED],
        "failed_count": status[FAILED], "requires_review_count": sum(bool(row["requires_review"]) for row in rows),
        "multi_category_count": sum(len(row["categories"]) > 1 for row in rows),
        "per_category": per_category,
        "reason_counts": dict(sorted(Counter(reason.split(":")[0] for row in rows for reason in row["reasons"]).items())),
        "failed_by_type": dict(sorted(Counter(row["error_type"] for row in rows if row["classification_status"] == FAILED).items())),
        "in_date_window": {"date_window": list(scope.date_window), "eligible": sum(bool(r.get("in_date_window")) for r in rows),
                           "classified": sum(bool(r.get("in_date_window")) and r["classification_status"] == CLASSIFIED for r in rows)},
        "repeated_text": {"distinct_texts": len(hashes), "records_sharing_a_text": sum(n for n in hashes.values() if n > 1)},
        **{key: corpus[key] for key in ("prepared_record_count", "malformed_line_count", "duplicate_record_count",
                                        "not_in_privacy_manifest_count", "privacy_excluded", "not_in_date_window", "withheld")},
        "outputs": {"classifications": CLASSIFICATIONS_NAME, "checkpoint": CHECKPOINT_NAME},
        "interpretation": ("Rule-based predictions and Claude-reviewed assignments (not human-validated); neither is a validated finding "
                           "or customer prevalence. Reviews in the human review queue are not classified."),
        **disposition_summary(rows, rules, reviewed or {}, reviewed_sha256),
    }


# ------------------------------------------------------------------ output

def _write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def write_outputs(rows: list[dict[str, Any]], summary: dict[str, Any], output_dir: Path, now: str) -> None:
    path = output_dir / CLASSIFICATIONS_NAME
    prior = _prior_timestamps(path)
    lines = []
    for row in rows:
        before, stamp = prior.get(row["evidence_id"], ("", now))
        lines.append(_line({**row, "classified_at_utc": stamp if before == _line(row) else now}))
    _write_atomic(path, "".join(line + "\n" for line in lines))
    checkpoint = output_dir / CHECKPOINT_NAME
    updated = now
    try:
        old = json.loads(checkpoint.read_text(encoding="utf-8"))
        if {k: v for k, v in old.items() if k != "updated_at_utc"} == json.loads(json.dumps(summary)):
            updated = old["updated_at_utc"]
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    _write_atomic(checkpoint, json.dumps({**summary, "updated_at_utc": updated}, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def run(*, parts: list[tuple[Path, Path]] | None = None, output_dir: Path = OUTPUT_DIR, rules: RuleSet | None = None,
        scope: CorpusScope | None = None, write: bool = True, now: str | None = None, prefilter: bool = True,
        reviewed_path: Path | None = None) -> dict[str, Any]:
    """The reviewed assignments are read for the project's own corpus (or an explicit reviewed_path) only."""
    scope = scope or CorpusScope.from_config()
    snapshot = None if rules else RULES_PATH.read_bytes()
    rules = rules or load_rules()
    fast, used = load_prefilter(rules) if prefilter else (None, {"used": False, "name": None, "sha256": None})
    reviewed_path = reviewed_path or (REVIEWED_PATH if parts is None else None)
    reviewed = load_reviewed(reviewed_path, rules) if reviewed_path else {}
    reviewed_sha256 = hashlib.sha256(reviewed_path.read_bytes()).hexdigest() if reviewed_path and reviewed_path.exists() else None
    corpus = load_corpus(parts or corpus_parts(scope), scope.date_window, scope.withheld)
    rows = classify_corpus(corpus, rules, scope, fast=fast, reviewed=reviewed)
    summary = summarize(rows, corpus, rules, scope, reviewed, reviewed_sha256)
    if write:
        # How the run was executed. Kept out of the rows and the summary: the prefilter must not affect results.
        # Complete before the first write, and written last: it describes a run whose other files are all in place.
        provenance = json.dumps({
            "prefilter": used, "records_rechecked_without_prefilter": len(_rechecked(rows)) if prefilter else 0, "affects_results": False,
            "rules_sha256": rules.sha256, "python": platform.python_version(),
        }, indent=2, sort_keys=True) + "\n"
        rules_text = None if snapshot is None else snapshot.decode("utf-8")
        write_outputs(rows, summary, output_dir, now or datetime.now(timezone.utc).isoformat(timespec="seconds"))
        if rules_text is not None:  # so that stored rule IDs stay explainable after the rules change
            _write_atomic(output_dir / SNAPSHOT_NAME, rules_text)
        _write_atomic(output_dir / PROVENANCE_NAME, provenance)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local rule-based classification of the prepared corpus")
    parser.add_argument("--check", action="store_true", help="Classify in memory and write nothing")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--no-prefilter", action="store_true", help="Slower; same results")
    args = parser.parse_args(argv)
    try:
        summary = run(output_dir=args.output_dir, write=not args.check, prefilter=not args.no_prefilter)
    except (RuleRunError, RuleConfigError, RuntimeError) as exc:
        print(f"Stopped; nothing was written: {exc}")
        return 1
    print(f"Rules {summary['run_identity']['rule_version']} (sha256 {summary['run_identity']['rules_sha256'][:12]}); external API calls: 0")
    print(f"Prepared records: {summary['prepared_record_count']:,}; excluded for privacy: {sum(summary['privacy_excluded'].values()):,} {summary['privacy_excluded']}")
    print(f"Privacy-eligible but outside the date window {summary['in_date_window']['date_window']}: {summary['not_in_date_window']}")
    print(f"Withheld by Evidence ID, never classified: {summary['withheld']['found_and_removed']} found of {summary['withheld']['listed']} listed")
    print(f"Eligible: {summary['eligible_record_count']:,}; processed: {summary['successfully_processed_count']:,}; failed: {summary['failed_count']:,}")
    print(f"Classified: {summary['classified_count']:,}; ambiguous: {summary['ambiguous_count']:,}; unmatched: {summary['unmatched_count']:,}; "
          f"requiring review: {summary['requires_review_count']:,}")
    for item in summary["per_category"].values():
        print(f"   {item['name']}: {item['classified']:,} (plus {item['candidate_for_review']:,} candidates for review)")
    print("Dispositions (one per record): " + ", ".join(f"{k} {v:,}" for k, v in summary["disposition_counts"].items()))
    for source, counts in summary["disposition_counts_by_label_source"].items():
        print(f"   {source}: {sum(counts.values()):,} " + str(counts))
    applied = summary["reviewed_assignments"]
    print(f"Reviewed assignments ({applied['reviewer']}): applied {applied['applied']:,}; human review queue {applied['kept_in_human_review_queue']:,}; "
          f"ignored (rules now resolve) {applied['ignored_because_the_rules_now_resolve_them']}; not in this run {applied['not_in_this_run']}; "
          f"excerpts verified {applied['excerpts_verified_in_masked_text']:,}")
    print(f"Malformed lines: {summary['malformed_line_count']}; duplicate records: {summary['duplicate_record_count']}; "
          f"not in the privacy manifest: {summary['not_in_privacy_manifest_count']}")
    print(f"Processing complete: {'yes' if summary['processing_complete'] else 'NO'}")
    print("Nothing written (--check)" if args.check else f"Output: {args.output_dir / CLASSIFICATIONS_NAME}\n        {args.output_dir / CHECKPOINT_NAME}")
    return 0 if summary["processing_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
