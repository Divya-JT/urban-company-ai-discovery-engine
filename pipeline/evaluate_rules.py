"""Development check of the local rules against the golden set. NOT an evaluation.

    python -m pipeline.evaluate_rules [--check]

The golden set cannot support a performance claim for these rules:
  * it was read while the rules were written, and some patterns copy its wording;
  * it has no pain-point label. ``repeat_barrier`` records barriers to rebooking, a different
    task, and about half of its eligible records carry no barrier at all;
  * every category has at most a handful of examples.
So only agreement counts are written, to find records worth reading. No accuracy, precision,
recall or F1 is calculated from it. ``multilabel_metrics`` is kept for a future independent
sample that is labelled directly with the rule categories (nine in rules 1.2.0). The labels are only read.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
from typing import Any

from pipeline.corpus_scope import ROOT
from pipeline.evaluation import load_codebook
from pipeline.rule_classifier import AMBIGUOUS, CLASSIFIED, METHOD, UNMATCHED, RuleSet, classify_text, load_rules
from pipeline.run_rule_classification import MANIFEST_PATH, PREPARED_PATH, _jsonl, _manifest, _write_atomic, ELIGIBLE, RuleRunError, privacy_problem

EVALUATION_DIR = ROOT / "data" / "evaluation"
LABELS_PATH = EVALUATION_DIR / "golden_set_human_labels.csv"
OUTPUT_DIR = EVALUATION_DIR / "rule_based"
NO_CATEGORY_LABELS = frozenset({"unknown", "no_barrier_stated"})
MIN_SUPPORT = 10


def human_categories(value: str, rules: RuleSet) -> tuple[set[str], list[str]]:
    """(mapped categories, label values that have no mapping)."""
    mapping = {label: category for category, item in rules.categories.items() for label in item.get("golden_labels") or ()}
    labels = [part.strip() for part in str(value or "").split("|") if part.strip()]
    return {mapping[x] for x in labels if x in mapping}, [x for x in labels if x not in mapping and x not in NO_CATEGORY_LABELS]


def load_golden(labels_path: Path = LABELS_PATH, prepared_path: Path = PREPARED_PATH, manifest_path: Path = MANIFEST_PATH) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """(eligible rows, excluded rows with the reason). Uses the privacy gates of the corpus."""
    try:
        with labels_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except OSError as exc:
        raise RuleRunError(f"Cannot read {labels_path.name}") from exc
    if not rows or not {"evidence_id", "review_number", "text_masked", "repeat_barrier"} <= set(rows[0]):
        raise RuleRunError("The golden set lacks a required column")
    ids = [row["evidence_id"] for row in rows]
    if len(set(ids)) != len(ids):
        raise RuleRunError("The golden set has duplicate Evidence IDs")
    prepared = {str(r.get("evidence_id")): r for _, r in _jsonl(prepared_path) if r}
    manifest = _manifest(manifest_path)
    allowed = set(load_codebook()["dimensions"]["repeat_barrier"]["allowed_labels"])
    eligible, excluded = [], []
    for row in rows:
        record = prepared.get(row["evidence_id"])
        labels = [x.strip() for x in row["repeat_barrier"].split("|") if x.strip()]
        reason = ("not_in_prepared_corpus" if record is None
                  else "privacy_excluded" if manifest.get(row["evidence_id"], {}).get("processing_eligibility") != ELIGIBLE or privacy_problem(record)
                  else "text_differs_from_prepared_record" if row["text_masked"] not in (record.get("text_masked"), record.get("body_masked"))
                  else "no_human_label" if not labels
                  else "label_outside_codebook" if set(labels) - allowed else None)
        if reason:
            excluded.append({"review_number": row["review_number"], "evidence_id": row["evidence_id"], "reason": reason})
        else:
            eligible.append(row)
    return eligible, excluded


def _ratio(numerator: int, denominator: int) -> float | None:
    """None when undefined; an undefined score is not a zero."""
    return None if denominator == 0 else round(numerator / denominator, 4)


def _scores(tp: int, fp: int, fn: int) -> dict[str, float | None]:
    return {"precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn), "f1": _ratio(2 * tp, 2 * tp + fp + fn)}


def multilabel_metrics(human: list[set[str]], predicted: list[set[str]], categories: list[str]) -> dict[str, Any]:
    """For a future independent sample labelled with the rule categories (nine in rules 1.2.0); not used on the golden set."""
    if len(human) != len(predicted):
        raise ValueError("human and predicted differ in length")
    per: dict[str, Any] = {}
    for category in categories:
        pairs = [(category in h, category in p) for h, p in zip(human, predicted)]
        tp, fp, fn, tn = (pairs.count(x) for x in ((True, True), (False, True), (True, False), (False, False)))
        per[category] = {"confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn}, "support": tp + fn, "predicted": tp + fp,
                         "enough_support_to_judge": tp + fn >= MIN_SUPPORT, **_scores(tp, fp, fn)}
    totals = [sum(item["confusion"][key] for item in per.values()) for key in ("tp", "fp", "fn")]

    def macro(key: str) -> float | None:
        values = [item[key] for item in per.values()]
        defined = [v for v in values if v is not None]
        return round(sum(defined) / len(defined), 4) if defined else None

    count = len(human)
    jaccard = [1.0 if not (h | p) else len(h & p) / len(h | p) for h, p in zip(human, predicted)]
    some = [(bool(h), bool(p)) for h, p in zip(human, predicted)]
    return {
        "record_count": count, "per_category": per,
        "micro": {**dict(zip(("tp", "fp", "fn"), totals)), **_scores(*totals)},
        "macro": {key: macro(key) for key in ("precision", "recall", "f1")},
        "macro_note": "mean over the categories where the score is defined",
        "exact_match_ratio": _ratio(sum(h == p for h, p in zip(human, predicted)), count),
        "hamming_loss": _ratio(sum(len(h ^ p) for h, p in zip(human, predicted)), count * len(categories)),
        "mean_jaccard": round(sum(jaccard) / count, 4) if count else None,
        "any_pain_point": {"confusion": {"tp": some.count((True, True)), "fp": some.count((False, True)),
                                         "fn": some.count((True, False)), "tn": some.count((False, False))},
                           **_scores(some.count((True, True)), some.count((False, True)), some.count((True, False)))},
    }


def evaluate(rules: RuleSet | None = None, golden: tuple[list[dict[str, str]], list[dict[str, str]]] | None = None) -> dict[str, Any]:
    rules = rules or load_rules()
    eligible, excluded = golden if golden is not None else load_golden()
    categories = list(rules.categories)
    rows, unmapped = [], []
    for row in eligible:
        wanted, unknown = human_categories(row["repeat_barrier"], rules)
        unmapped += unknown
        result = classify_text(row["text_masked"], rules)
        predicted = set(result["categories"])
        rows.append({
            "evidence_id": row["evidence_id"], "review_number": row["review_number"], "source": row.get("source", ""),
            "human_repeat_barrier": row["repeat_barrier"], "mapped_categories": "|".join(c for c in categories if c in wanted),
            "rule_categories": "|".join(result["categories"]), "rule_candidates": "|".join(result["candidate_categories"]),
            "classification_status": result["classification_status"], "agreement": "same" if wanted == predicted else "differs",
            "only_in_human_label": "|".join(c for c in categories if c in wanted - predicted),
            "only_in_rules": "|".join(c for c in categories if c in predicted - wanted),
            "rule_ids": "|".join(dict.fromkeys(e["rule_id"] for e in result["evidence"])), "reasons": "|".join(result["reasons"]),
        })
    if unmapped:
        raise RuleRunError(f"Golden labels without a category mapping: {sorted(set(unmapped))}")
    states = [row["classification_status"] for row in rows]
    with_barrier = [row for row in rows if row["mapped_categories"]]
    metrics = {
        "report": "rule_development_check", "independent_validation": False, "supports_performance_claims": False,
        "classification_method": METHOD, "rule_version": rules.version, "rules_sha256": rules.sha256, "external_api_calls": 0,
        "human_labelled_record_count": len(rows) + len(excluded), "eligible_record_count": len(rows), "excluded_records": excluded,
        "label_field": "repeat_barrier", "label_task_matches_pain_points": False,
        "category_mapping": {c: list(rules.categories[c].get("golden_labels") or ()) for c in categories},
        "records_with_a_mapped_barrier": len(with_barrier), "records_without_a_barrier": len(rows) - len(with_barrier),
        "same_categories": sum(r["agreement"] == "same" for r in rows), "different_categories": sum(r["agreement"] != "same" for r in rows),
        "same_categories_among_records_with_a_barrier": sum(r["agreement"] == "same" for r in with_barrier),
        "classified_count": states.count(CLASSIFIED), "ambiguous_count": states.count(AMBIGUOUS), "unmatched_count": states.count(UNMATCHED),
        "why_not_an_evaluation": [
            "Used in development: the rules were written with these reviews in view, and some patterns copy their wording.",
            "Different task: repeat_barrier records barriers to rebooking, not pain points; the mapping to the six categories is an approximation.",
            f"Too small: {len(rows)} records, {len(with_barrier)} with any barrier.",
            "Most agreement comes from records without a barrier, where finding nothing counts as agreement.",
        ],
    }
    return {"metrics": metrics, "rows": rows}


def _csv(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    if rows:
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return buffer.getvalue()


def write_outputs(result: dict[str, Any], output_dir: Path = OUTPUT_DIR) -> None:
    _write_atomic(output_dir / "rule_golden_predictions.csv", _csv(result["rows"]))
    _write_atomic(output_dir / "rule_golden_disagreements.csv", _csv([r for r in result["rows"] if r["agreement"] != "match"]))
    _write_atomic(output_dir / "rule_golden_metrics.json", json.dumps(result["metrics"], ensure_ascii=False, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Development check of the local rules on the golden set (not an evaluation)")
    parser.add_argument("--check", action="store_true", help="Write nothing")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args(argv)
    try:
        result = evaluate()
    except (RuleRunError, ValueError) as exc:
        print(f"Stopped; nothing was written: {exc}")
        return 1
    if not args.check:
        write_outputs(result, args.output_dir)
    m = result["metrics"]
    print(f"Development check, NOT an evaluation. Records: {m['eligible_record_count']} of {m['human_labelled_record_count']}; rules {m['rule_version']}; external API calls: 0")
    print(f"Same categories as the mapped human label: {m['same_categories']}; different: {m['different_categories']} "
          f"(with a barrier: {m['same_categories_among_records_with_a_barrier']} same of {m['records_with_a_mapped_barrier']})")
    for line in m["why_not_an_evaluation"]:
        print(f"Why: {line}")
    if not args.check:
        print(f"Output: {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
