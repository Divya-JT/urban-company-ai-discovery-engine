"""Independent, read-only audit of the stored rule-based results.

    python -m pipeline.audit_rule_outputs

Reads the prepared records, privacy manifests, rules and stored rows directly. It shares no
code with the classifier or the runner, so it can't repeat their mistakes. It checks
integrity and traceability only: passing says nothing about whether a label is right.
Exit code 0: no problem found. 1: problems found or inputs unreadable. Prints no review text.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
ELIGIBLE = "eligible_for_external_ai_processing"
STATUSES = ("classified", "ambiguous", "unmatched", "failed")
OUTCOMES = {"supports", "negated", "other_provider", "hypothetical", "weak_evidence", "contradicts"}
OUTPUT = Path("data") / "processed" / "classification_rule_based"
# Final dispositions, defined here again so that the audit does not depend on the code it checks.
DISPOSITIONS = ("pain_point", "company_policy_concern", "general_dissatisfaction", "feature_request", "positive_feedback",
                "neutral_feedback", "off_topic", "no_text", "review_needed")
RULE, REVIEWED, QUEUE = "rule", "reviewed_assignment", "none (human review queue)"
REVIEWER = "Claude-reviewed, not human-validated"


class AuditInputError(RuntimeError):
    """The inputs can't be read."""


def _rows(path: Path) -> list[dict[str, Any]]:
    try:
        found = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
    except (OSError, ValueError) as exc:
        raise AuditInputError(f"Cannot read {path.name}") from exc
    if not all(isinstance(item, dict) for item in found):
        raise AuditInputError(f"{path.name} holds a line that is not a record")
    return found


def _object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AuditInputError(f"Cannot read {path.name}") from exc
    if not isinstance(value, dict):
        raise AuditInputError(f"{path.name} is not an object")
    return value


def reconcile(parts: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]], window: tuple[str, str] | None = None,
              withheld: frozenset[str] = frozenset()) -> dict[str, dict[str, int]]:
    """Per input part: prepared records and what the privacy manifest decided about each. "eligible" also needs a date in the window and an ID that isn't withheld."""
    table: dict[str, dict[str, int]] = {}
    for name, (records, manifest) in parts.items():
        ids = [str(r.get("evidence_id") or "") for r in records]
        decisions = Counter(str((manifest.get(i) or {}).get("processing_eligibility", "no_decision")) for i in ids)
        hidden = sum(decisions_of == ELIGIBLE and i in withheld for i in ids for decisions_of in [(manifest.get(i) or {}).get("processing_eligibility")])
        outside = sum(str(r.get("evidence_id") or "") not in withheld and (manifest.get(str(r.get("evidence_id") or "")) or {}).get("processing_eligibility") == ELIGIBLE and not in_window(r, window) for r in records)
        decisions[ELIGIBLE] -= outside + hidden
        table[name] = {
            "prepared": len(records), "eligible": decisions.pop(ELIGIBLE, 0), **({"eligible_outside_window": outside} if window else {}), **({"withheld": hidden} if withheld else {}), **dict(sorted(decisions.items())),
            "duplicate_ids": len(ids) - len(set(ids)), "missing_ids": ids.count(""), "manifest_only": len(set(manifest) - set(ids)),
        }
    return table


def in_window(record: dict[str, Any], window: tuple[str, str] | None) -> bool:
    return window is None or window[0] <= str(record.get("publication_timestamp") or "")[:10] <= window[1]


def check_disposition(row: dict[str, Any], text: Any, categories: set[str], non_service: set[str]) -> list[str]:
    """Problems with one processed row's final disposition and, if any, its reviewed assignment."""
    found = []
    disposition, origin = row.get("disposition"), row.get("label_source")
    rule_labels, reviewed = set(row.get("categories") or ()), list(row.get("reviewed_categories") or ())
    labels = rule_labels | set(reviewed)
    service = labels - non_service
    if disposition not in DISPOSITIONS:
        return ["invalid_disposition"]
    if origin not in (RULE, REVIEWED, QUEUE):
        found.append("invalid_label_source")
    if set(reviewed) - categories or len(set(reviewed)) != len(reviewed):
        found.append("invalid_reviewed_label")
    if (disposition == "pain_point") != bool(service) or (disposition == "company_policy_concern") != bool(labels and not service):
        found.append("disposition_contradicts_labels")
    if row.get("classification_status") == "classified" and origin != RULE:
        found.append("rule_result_replaced_by_review")
    if origin == RULE and (reviewed or row.get("reviewed_evidence")):
        found.append("rule_row_with_reviewed_labels")
    if origin == QUEUE and (disposition != "review_needed" or labels or row.get("reviewer") != REVIEWER):
        found.append("queued_record_not_left_unresolved")
    if origin == REVIEWED:
        evidence = list(row.get("reviewed_evidence") or ())
        if row.get("reviewer") != REVIEWER or rule_labels or disposition == "review_needed" or not evidence:
            found.append("reviewed_assignment_incomplete")
        if any(not item.get("excerpt") or str(item["excerpt"]) not in str(text) for item in evidence):
            found.append("reviewed_excerpt_not_in_text")
        if {item.get("category") for item in evidence if item.get("category")} != set(reviewed):
            found.append("reviewed_label_without_excerpt")
    return found


def check_rows(rows: list[dict[str, Any]], source: dict[str, dict[str, Any]], eligible: set[str], rules: dict[str, dict[str, Any]],
               categories: set[str], withheld: frozenset[str] = frozenset(), non_service: set[str] = frozenset()) -> dict[str, list[str]]:
    """Problem name -> Evidence IDs. Empty when every row is complete, eligible and traceable."""
    problems: dict[str, list[str]] = {}

    def note(name: str, evidence_id: str, wrong: bool = True) -> None:
        if wrong:
            problems.setdefault(name, []).append(evidence_id)

    ids = [str(r.get("evidence_id") or "") for r in rows]
    for evidence_id, count in Counter(ids).items():
        note("duplicate_row", evidence_id, count > 1)
        note("withheld_record_in_output", evidence_id, evidence_id in withheld)
        note("row_without_source_record", evidence_id, evidence_id not in source)
        note("ineligible_record_in_output", evidence_id, evidence_id in source and evidence_id not in eligible)
    for evidence_id in sorted(eligible - set(ids)):
        note("eligible_record_missing_from_output", evidence_id)
    for row, evidence_id in zip(rows, ids):
        record = source.get(evidence_id)
        if record is None:
            continue
        status, labels, candidates = row.get("classification_status"), list(row.get("categories") or ()), list(row.get("candidate_categories") or ())
        note("invalid_status", evidence_id, status not in STATUSES)
        note("invalid_label", evidence_id, bool((set(labels) | set(candidates)) - categories))
        note("repeated_label", evidence_id, len(set(labels)) != len(labels) or bool(set(labels) & set(candidates)))
        for key in ("rule_version", "rules_sha256", "classified_at_utc", "classification_method"):
            note(f"missing_{key}", evidence_id, not row.get(key))
        if status == "failed":
            note("failed_row_with_labels", evidence_id, bool(labels or candidates or row.get("reviewed_categories")))
            note("failed_row_without_reason", evidence_id, not row.get("error_type"))
            note("failed_row_with_a_disposition", evidence_id, row.get("disposition") != "failed")
            continue
        for problem in check_disposition(row, record.get("text_masked"), categories, set(non_service)):
            note(problem, evidence_id)
        text = record.get("text_masked")
        note("text_changed_since_classification", evidence_id,
             not isinstance(text, str) or hashlib.sha256(text.encode("utf-8")).hexdigest() != row.get("text_sha256"))
        note("metadata_differs_from_source", evidence_id, any(row.get(k) != record.get(k) for k in ("source", "record_type", "rating", "publication_timestamp")))
        note("not_a_customer_review", evidence_id, record.get("record_type") != "customer_review")
        note("privacy_review_still_required", evidence_id, record.get("privacy_review_required") is not False)
        expected = "classified" if labels else "ambiguous" if candidates else "unmatched"
        note("status_contradicts_labels", evidence_id, status in STATUSES and status != expected)
        note("no_reason_given", evidence_id, status != "classified" and not row.get("reasons"))
        note("candidate_not_flagged_for_review", evidence_id, bool(candidates) and not row.get("requires_review"))
        supported, mentioned = set(), set()
        for item in row.get("evidence") or ():
            rule_id, category = str(item.get("rule_id")), item.get("category")
            mentioned.add(category)
            if item.get("outcome") == "supports":
                supported.add(category)
            note("evidence_not_in_text", evidence_id, not item.get("matched_phrase") or str(item["matched_phrase"]) not in str(text))
            note("unknown_outcome", evidence_id, item.get("outcome") not in OUTCOMES)
            if not rule_id.startswith("COUNTER:"):
                rule = rules.get(rule_id)
                note("unknown_rule", evidence_id, rule is None)
                note("rule_of_another_category", evidence_id, rule is not None and rule.get("category") != category)
                note("weak_rule_assigned_a_label", evidence_id, rule is not None and rule.get("strength") == "weak" and item.get("outcome") == "supports")
        note("label_without_evidence", evidence_id, bool(set(labels) - supported))
        note("candidate_without_evidence", evidence_id, bool(set(candidates) - mentioned))
        note("evidence_without_label", evidence_id, bool(supported - set(labels) - set(candidates)))
    return problems


def check_checkpoint(checkpoint: dict[str, Any], rows: list[dict[str, Any]], table: dict[str, dict[str, int]]) -> list[str]:
    """Differences between the stored summary and the files it summarizes."""
    status = Counter(r.get("classification_status") for r in rows)
    expected = {
        "prepared_record_count": sum(t["prepared"] for t in table.values()), "eligible_record_count": sum(t["eligible"] for t in table.values()),
        "successfully_processed_count": len(rows) - status["failed"], "requires_review_count": sum(bool(r.get("requires_review")) for r in rows),
        **{f"{name}_count": status[name] for name in STATUSES},
    }
    wrong = [f"{key}: summary {checkpoint.get(key)}, files {value}" for key, value in expected.items() if checkpoint.get(key) != value]
    for category, item in (checkpoint.get("per_category") or {}).items():
        for key, field in (("classified", "categories"), ("candidate_for_review", "candidate_categories")):
            actual = sum(category in (r.get(field) or ()) for r in rows)
            if item.get(key) != actual:
                wrong.append(f"{category}.{key}: summary {item.get(key)}, files {actual}")
    if sum(status[name] for name in STATUSES) != len(rows) or len(rows) != expected["eligible_record_count"]:
        wrong.append(f"{len(rows)} rows do not add up to {expected['eligible_record_count']} eligible records")
    if {r.get("rules_sha256") for r in rows} - {(checkpoint.get("run_identity") or {}).get("rules_sha256")}:
        wrong.append("rows and summary come from different rules")
    dispositions = dict(sorted(Counter(r.get("disposition") for r in rows).items()))
    if checkpoint.get("disposition_counts") != dispositions:
        wrong.append(f"disposition_counts: summary {checkpoint.get('disposition_counts')}, files {dispositions}")
    if sum(dispositions.values()) != len(rows):
        wrong.append("dispositions do not add up to the rows")
    by_source: dict[str, Counter[str]] = {}
    for r in rows:
        by_source.setdefault(str(r.get("label_source")), Counter())[str(r.get("disposition"))] += 1
    if checkpoint.get("disposition_counts_by_label_source") != {k: dict(sorted(v.items())) for k, v in sorted(by_source.items())}:
        wrong.append("disposition_counts_by_label_source differs from the files")
    if checkpoint.get("human_review_queue_count") != dispositions.get("review_needed", 0):
        wrong.append(f"human_review_queue_count: summary {checkpoint.get('human_review_queue_count')}, files {dispositions.get('review_needed', 0)}")
    return wrong


def audit(root: Path = ROOT) -> dict[str, Any]:
    processed = root / "data" / "processed"
    try:
        config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
        rule_file = yaml.safe_load((root / "classification_rules.yaml").read_text(encoding="utf-8"))
        supplements = list((config.get("corpus_scope") or {}).get("supplement_dirs") or ())
        days = [str(day) for day in (config.get("corpus_scope") or {}).get("date_window") or ()]
        window = (days[0], days[1]) if len(days) == 2 else None
        hold = yaml.safe_load((root / config["corpus_scope"]["withheld_ids_file"]).read_text(encoding="utf-8"))
        withheld = frozenset(hold["evidence_ids"])
        if len(withheld) != hold["count"] or len(hold["evidence_ids"]) != hold["count"]:
            raise KeyError("count")
        rules = {r["id"]: r for r in rule_file["rules"]}
        categories = set(rule_file["categories"])
        non_service = {name for name, item in rule_file["categories"].items() if (item or {}).get("service_pain_point") is False}
    except (OSError, yaml.YAMLError, AttributeError, KeyError, TypeError) as exc:
        raise AuditInputError("Cannot read config.yaml, classification_rules.yaml or the list of withheld records") from exc
    parts = {"canonical": (_rows(processed / "prepared_evidence.jsonl"),
                           _object(processed / "privacy_exclusion_manifest.json").get("records_by_evidence_id") or {})}
    for directory in supplements:
        folder = root / directory
        parts[folder.name] = (_rows(folder / "prepared_evidence_supplement.jsonl"),
                              _object(folder / "privacy_exclusion_manifest_supplement.json").get("records_by_evidence_id") or {})
    rows, checkpoint = _rows(root / OUTPUT / "full_corpus_classifications.jsonl"), _object(root / OUTPUT / "full_corpus_classification_checkpoint.json")
    source: dict[str, dict[str, Any]] = {}
    eligible: set[str] = set()
    shared = 0
    for records, manifest in parts.values():
        for record in records:
            evidence_id = str(record.get("evidence_id") or "")
            shared += evidence_id in source
            source.setdefault(evidence_id, record)
            if (manifest.get(evidence_id) or {}).get("processing_eligibility") == ELIGIBLE and in_window(record, window) and evidence_id not in withheld:
                eligible.add(evidence_id)
    table = reconcile(parts, window, withheld)
    status = Counter(r.get("classification_status") for r in rows)
    texts = Counter(r.get("text_sha256") for r in rows)
    return {
        "reconciliation": table, "ids_in_more_than_one_part_or_repeated": shared, "row_count": len(rows),
        "status": {name: status[name] for name in STATUSES}, "problems": check_rows(rows, source, eligible, rules, categories, withheld, non_service),
        "dispositions": dict(sorted(Counter(r.get("disposition") for r in rows).items())),
        "dispositions_by_label_source": {k: dict(sorted(Counter(r.get("disposition") for r in rows if r.get("label_source") == k).items()))
                                         for k in sorted({str(r.get("label_source")) for r in rows})},
        "checkpoint_differences": check_checkpoint(checkpoint, rows, table),
        "in_date_window": sum(bool(r.get("in_date_window")) for r in rows),
        "rows_sharing_a_text": sum(n for n in texts.values() if n > 1),
    }


@lru_cache(maxsize=2)
def _cached(root: str, key: tuple[tuple[str, int, int], ...]) -> dict[str, Any]:
    return audit(Path(root))


def cached_audit(root: Path = ROOT) -> dict[str, Any]:
    """The audit, repeated only when one of its input files changes."""
    files = [root / "config.yaml", root / "classification_rules.yaml", root / "withheld_evidence_ids.yaml", *(root / "data" / "processed").glob("*.json*"),
             *(root / "data" / "processed").glob("supplement_*/*.json*"), *(root / OUTPUT).glob("*.json*")]
    return _cached(str(root), tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(files) if p.exists()))


def main() -> int:
    try:
        report = audit()
    except AuditInputError as exc:
        print(f"Audit not possible: {exc}")
        return 1
    for name, item in report["reconciliation"].items():
        print(f"{name}: " + ", ".join(f"{k} {v:,}" for k, v in item.items()))
    print(f"Rows: {report['row_count']:,} = " + " + ".join(f"{v:,} {k}" for k, v in report["status"].items()))
    print(f"Dispositions: {sum(report['dispositions'].values()):,} rows = " + ", ".join(f"{k} {v:,}" for k, v in report["dispositions"].items()))
    for name, counts in report["dispositions_by_label_source"].items():
        print(f"   {name}: {sum(counts.values()):,} {counts}")
    print(f"In the agreed date window: {report['in_date_window']:,}; rows sharing their text with another row: {report['rows_sharing_a_text']:,}; "
          f"IDs repeated across inputs: {report['ids_in_more_than_one_part_or_repeated']}")
    for name, ids in sorted(report["problems"].items()):
        print(f"PROBLEM {name}: {len(ids)} (e.g. {', '.join(ids[:3])})")
    for line in report["checkpoint_differences"]:
        print(f"PROBLEM summary: {line}")
    found = bool(report["problems"] or report["checkpoint_differences"] or report["ids_in_more_than_one_part_or_repeated"])
    print("Problems found." if found else "No integrity problem found. This does not show that the labels are right.")
    return int(found)


if __name__ == "__main__":
    raise SystemExit(main())
