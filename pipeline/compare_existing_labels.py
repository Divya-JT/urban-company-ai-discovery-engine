"""Compare the frozen rule-based classifier with every label that already exists in the project. No new data.

    python -m pipeline.compare_existing_labels [--check]

Part A uses the HUMAN golden-set labels (development data, a related but different task).
Part B uses the CLAUDE-reviewed assignments (not human-validated; written by the assistant that also wrote the rules).
The two parts are never pooled, and neither yields an accuracy rate: no independent human-labelled test set exists.
Only Evidence IDs and labels are written; no review text. No network, no model, no API.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

from pipeline.evaluate_rules import LABELS_PATH, OUTPUT_DIR as RULE_EVAL_DIR, human_categories, load_golden
from pipeline.rule_classifier import AMBIGUOUS, CLASSIFIED, UNMATCHED, classify_text, load_rules
from pipeline.run_rule_classification import CLASSIFICATIONS_NAME, OUTPUT_DIR, REVIEWED_PATH

ROOT = Path(__file__).resolve().parents[1]
FROZEN_FINGERPRINT = "6084a005432a3bec4f54f742361d8880880cbe0870ff2184bfa7d0b440b8227a"
RESULTS_DIR = ROOT / "data" / "evaluation" / "existing_label_comparison_20261207"


def _pct(n: int, d: int) -> dict[str, Any]:
    return {"count": n, "of": d, "percent": None if d == 0 else round(100 * n / d, 1)}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------ Part A: human golden set

def golden_comparison(rules=None) -> dict[str, Any]:
    """Frozen rules vs the human repeat_barrier labels, mapped to categories (the mapping in classification_rules.yaml)."""
    rules = rules or load_rules()
    eligible, excluded = load_golden()
    mapped_categories = [c for c, item in rules.categories.items() if item.get("golden_labels")]   # six of nine have a counterpart
    service = [c for c in rules.categories if rules.categories[c].get("service_pain_point", True)]
    records, kinds = [], Counter()
    for row in eligible:
        human, _ = human_categories(row["repeat_barrier"], rules)
        result = classify_text(row["text_masked"], rules)
        rule = set(result["categories"])
        rule_mapped = rule & set(mapped_categories)
        if human == rule:
            kind = "both_found_the_same_categories" if human else "both_found_nothing"
        elif not human:
            kind = "rules_found_a_category_human_label_has_no_barrier"
        elif not rule:
            kind = "rules_ambiguous_candidate_matches" if result["classification_status"] == AMBIGUOUS and human <= set(result["candidate_categories"]) else \
                "rules_ambiguous" if result["classification_status"] == AMBIGUOUS else "rules_found_nothing"
        elif rule < human:
            kind = "rules_found_some_of_the_human_categories"
        elif human < rule:
            kind = "rules_found_the_human_categories_plus_others"
        elif human & rule:
            kind = "partial_overlap"
        else:
            kind = "different_categories"
        kinds[kind] += 1
        records.append({"review_number": row["review_number"], "evidence_id": row["evidence_id"], "source": row.get("source", ""),
                        "human_repeat_barrier": row["repeat_barrier"], "human_mapped_categories": "|".join(c for c in rules.categories if c in human),
                        "rule_status": result["classification_status"], "rule_categories": "|".join(result["categories"]),
                        "rule_candidates": "|".join(result["candidate_categories"]), "same_categories": human == rule, "comparison": kind,
                        "_human": human, "_rule_mapped": rule_mapped, "_rule_service": rule & set(service)})
    n = len(records)
    with_barrier = [r for r in records if r["_human"]]
    without = [r for r in records if not r["_human"]]
    same = sum(r["same_categories"] for r in records)
    # Record level: any mapped barrier (human) vs any service category (rules).
    table = Counter((bool(r["_human"]), bool(r["_rule_service"])) for r in records)
    two_by_two = {"both_yes": table[(True, True)], "human_yes_rules_no": table[(True, False)],
                  "human_no_rules_yes": table[(False, True)], "both_no": table[(False, False)]}
    # Label level, over the six categories that have a golden counterpart.
    human_labels = sum(len(r["_human"]) for r in records)
    rule_labels = sum(len(r["_rule_mapped"]) for r in records)
    shared = sum(len(r["_human"] & r["_rule_mapped"]) for r in records)
    per_category = {c: {"human": sum(c in r["_human"] for r in records), "rules": sum(c in r["_rule_mapped"] for r in records),
                        "both": sum(c in r["_human"] and c in r["_rule_mapped"] for r in records)} for c in mapped_categories}
    stored = {r["evidence_id"]: r for r in csv.DictReader((RULE_EVAL_DIR / "rule_golden_predictions.csv").open(encoding="utf-8"))}
    reproduces_stored = all(stored.get(r["evidence_id"], {}).get("rule_categories") == r["rule_categories"] for r in records) and len(stored) == n
    return {
        "label_source": "human (golden_set_human_labels.csv, field repeat_barrier; adjudication kept every human repeat_barrier value)",
        "records_labelled": n + len(excluded), "records_compared": n, "excluded": excluded,
        "exact_category_agreement": _pct(same, n),
        "exact_agreement_records_with_a_barrier": _pct(sum(r["same_categories"] for r in with_barrier), len(with_barrier)),
        "exact_agreement_records_without_a_barrier": _pct(sum(r["same_categories"] for r in without), len(without)),
        "breakdown": dict(kinds),
        "any_barrier_vs_any_service_category": {**two_by_two, "agreement": _pct(two_by_two["both_yes"] + two_by_two["both_no"], n)},
        "label_overlap_six_mapped_categories": {"human_labels": human_labels, "rule_labels": rule_labels, "shared": shared,
                                                "human_labels_also_found_by_rules": _pct(shared, human_labels),
                                                "rule_labels_also_in_human_label": _pct(shared, rule_labels)},
        "per_category_counts": per_category,
        "reproduces_stored_development_check": reproduces_stored,
        "precision_recall_f1": None,
        "why_no_precision_recall_f1": [
            "Development data: the rules were written with these reviews in view.",
            "Different task: the human field records barriers to rebooking, not pain points; three categories (device, packages, policy) "
            "have no counterpart and the mapping of the other six is approximate.",
            f"Too small: {n} reviews, {len(with_barrier)} with a barrier; one review moves a rate by about {round(100 / max(1, len(with_barrier)))} points.",
        ],
        "_records": records,
    }


# ------------------------------------------------------------------ Part B: Claude-reviewed assignments

def claude_comparison() -> dict[str, Any]:
    """Rule output vs Claude's reading on the reviews the rules left unresolved. Not ground truth."""
    with REVIEWED_PATH.open(encoding="utf-8") as handle:
        reviewed_ids = {r["evidence_id"] for r in csv.DictReader(handle)}
    rows = [json.loads(line) for line in (OUTPUT_DIR / CLASSIFICATIONS_NAME).read_text(encoding="utf-8").splitlines() if line.strip()]
    corpus_status = Counter(r["classification_status"] for r in rows)
    reviewed = [r for r in rows if r["evidence_id"] in reviewed_ids]
    assigned = [r for r in reviewed if r["label_source"] == "reviewed_assignment"]
    queue = [r for r in reviewed if r["label_source"] != "reviewed_assignment"]
    status = Counter(r["classification_status"] for r in reviewed)
    ambiguous = [r for r in assigned if r["classification_status"] == AMBIGUOUS]
    unmatched = [r for r in assigned if r["classification_status"] == UNMATCHED]
    service = {"support", "app", "booking", "quality", "pricing", "conduct", "device", "packages"}

    def kind(r: dict[str, Any]) -> str:
        claude, candidates = set(r["reviewed_categories"]), set(r["candidate_categories"])
        if not claude:
            return "claude_no_category"
        if claude == candidates:
            return "same_categories"
        if claude & candidates:
            return "partial_overlap"
        return "different_categories"

    records = [{"evidence_id": r["evidence_id"], "rule_status": r["classification_status"], "rule_categories": "|".join(r["categories"]),
                "rule_candidates": "|".join(r["candidate_categories"]), "claude_disposition": r["disposition"] if r["label_source"] == "reviewed_assignment" else "",
                "claude_categories": "|".join(r["reviewed_categories"]), "label_source": r["label_source"],
                "comparison": kind(r) if r in ambiguous else ("claude_service_pain_point" if set(r["reviewed_categories"]) & service else "claude_no_service_category")
                if r["label_source"] == "reviewed_assignment" else "human_review_queue_no_label"} for r in reviewed]
    return {
        "label_source": "Claude-reviewed assignments (classification_reviewed_assignments.csv): not human-validated, written by the "
                        "assistant that also wrote the rules; NOT ground truth",
        "records_in_file": len(reviewed), "assigned": len(assigned), "human_review_queue_without_label": len(queue),
        "rule_status_of_reviewed_records": dict(status),
        "rule_classified_records_with_a_claude_label": sum(r["classification_status"] == CLASSIFIED for r in assigned),
        "consequence": f"None of the {corpus_status[CLASSIFIED]:,} reviews the rules classified has a Claude label, so these labels cannot check any "
                       "category the rules assigned.",
        "ambiguous_with_claude_label": {"records": len(ambiguous), **Counter(kind(r) for r in ambiguous),
                                        "candidate_agreement": _pct(sum(kind(r) == "same_categories" for r in ambiguous), len(ambiguous))},
        "unmatched_with_claude_label": {"records": len(unmatched),
                                        "claude_found_a_service_pain_point": _pct(sum(bool(set(r["reviewed_categories"]) & service) for r in unmatched), len(unmatched)),
                                        "claude_dispositions": dict(Counter(r["disposition"] for r in unmatched))},
        "claude_dispositions_all_assigned": dict(Counter(r["disposition"] for r in assigned)),
        "precision_recall_f1": None,
        "why_no_precision_recall_f1": [
            "Claude's labels are not human-validated and are not independent of the rules (same author, same period).",
            "They exist only for reviews the rules left unresolved (ambiguous or unmatched), not a random sample, and for none the rules classified.",
        ],
        "_records": records,
    }


# ------------------------------------------------------------------ output

def compare() -> dict[str, Any]:
    rules = load_rules()
    if rules.sha256 != FROZEN_FINGERPRINT:
        raise RuntimeError("The rules differ from the frozen version 1.2.0; this comparison describes the frozen rules only")
    golden, claude = golden_comparison(rules), claude_comparison()
    sources = {
        "used_human_reference": ["data/evaluation/golden_set_human_labels.csv (repeat_barrier, 32 eligible of 33)"],
        "used_claude_comparison": ["classification_reviewed_assignments.csv (728 assigned, 79 queue)"],
        "not_usable": {
            "data/evaluation/ai_predictions_golden_set.csv": "labels from the retired LLM classifier: machine output, not a reference",
            "data/evaluation/evaluation_sample.csv (67 rows outside the golden set)": "no labels filled in",
            "human review queue (79 records)": "no label exists",
            "data/evaluation/rule_based/withdrawn_20261201/": "withdrawn scores of rules 1.0.0",
            "golden-set fields other than repeat_barrier": "no counterpart in the rules' output (journey stage, sentiment, outcome, etc.)",
        },
    }
    return {
        "report": "comparison_with_existing_labels", "date": "2026-12-07", "rules": {"version": rules.version, "fingerprint": rules.sha256},
        "external_api_calls": 0, "new_data_created_or_collected": False, "sources": sources,
        "input_hashes": {"golden_set_human_labels.csv": _sha(LABELS_PATH), "classification_reviewed_assignments.csv": _sha(REVIEWED_PATH),
                         "full_corpus_classifications.jsonl": _sha(OUTPUT_DIR / CLASSIFICATIONS_NAME)},
        "part_a_human_golden_set": {k: v for k, v in golden.items() if not k.startswith("_")},
        "part_b_claude_reviewed": {k: v for k, v in claude.items() if not k.startswith("_")},
        "accuracy": None,
        "accuracy_statement": "Classification accuracy has not been measured: no independent, human-labelled test set exists.",
        "_golden_records": golden["_records"], "_claude_records": claude["_records"],
    }


def _csv(rows: list[dict[str, Any]]) -> bytes:
    rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def write(result: dict[str, Any], directory: Path = RESULTS_DIR) -> None:
    """Write once: identical content is a no-op, different content is refused."""
    files = {"comparison_summary.json": (json.dumps({k: v for k, v in result.items() if not k.startswith("_")}, ensure_ascii=False,
                                                    indent=2, sort_keys=True) + "\n").encode("utf-8"),
             "golden_set_record_comparison.csv": _csv(result["_golden_records"]),
             "claude_reviewed_record_comparison.csv": _csv(result["_claude_records"])}
    for name, data in files.items():
        path = directory / name
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(f"{path.name} exists with different content; it is never overwritten")
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = directory / name
        if not path.exists():
            temporary = path.with_name(name + ".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the frozen rules with existing labels (no new data, no API)")
    parser.add_argument("--check", action="store_true", help="compute and print, write nothing")
    args = parser.parse_args(argv)
    result = compare()
    a, b = result["part_a_human_golden_set"], result["part_b_claude_reviewed"]
    print(f"A. Human golden set: same categories {a['exact_category_agreement']}; with a barrier {a['exact_agreement_records_with_a_barrier']}")
    print(f"   any barrier vs any service category: {a['any_barrier_vs_any_service_category']}")
    print(f"   label overlap: {a['label_overlap_six_mapped_categories']}")
    print(f"   breakdown: {a['breakdown']}; reproduces stored check: {a['reproduces_stored_development_check']}")
    print(f"B. Claude-reviewed: {b['rule_status_of_reviewed_records']}; classified with a Claude label: {b['rule_classified_records_with_a_claude_label']}")
    print(f"   ambiguous: {b['ambiguous_with_claude_label']}")
    print(f"   unmatched: {b['unmatched_with_claude_label']}")
    print(result["accuracy_statement"])
    if not args.check:
        write(result)
        print(f"Written: {RESULTS_DIR.relative_to(ROOT).as_posix()}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
