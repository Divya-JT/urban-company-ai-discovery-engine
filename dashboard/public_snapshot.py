"""Public-safe snapshot of the dashboard's aggregate results, for the public deployment.

The public repository has no customer data, so a deployed copy of the dashboard cannot read the stored rule-based run.
This module writes, from a local copy that has the private data, one JSON file of aggregate results:
public_data/dashboard_snapshot.json. The public pages (dashboard/public_pages.py) read only that file and the public rules.

Every number is taken from the same functions the local dashboard uses (dashboard.data and dashboard.pages), on the same
stored run; nothing is recalculated in a different way. What is left out: review text, excerpts and quotes, Evidence IDs,
per-review rows, golden-set records and annotations, and the wording of human-review-queue reasons (it can quote a review).

    python -m dashboard.public_snapshot            write public_data/dashboard_snapshot.json (needs the private local data)
    python -m dashboard.public_snapshot --check    rebuild in memory and compare with the stored file; write nothing

Both commands refuse to continue if the privacy check finds a problem.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "public_data" / "dashboard_snapshot.json"
SNAPSHOT_VERSION = 1

# Keys that would carry review text or point at single records; none may appear anywhere in the snapshot.
FORBIDDEN_KEYS = {"excerpt", "excerpts", "text", "text_masked", "evidence", "evidence_id", "evidence_ids", "quote", "quotes",
                  "reviewed_evidence", "matched_phrase", "in_input_but_set_aside", "disposition_reason", "supporting_evidence",
                  "customer_problem", "root_cause_or_hypothesis"}
EVIDENCE_ID = re.compile(r"\bev_[0-9a-f]{6,}", re.IGNORECASE)
SHINGLE_WORDS = 8  # a run of this many words shared with any review counts as review text
# Compact dates in folder and file names (20261128) look like account numbers to the personal-information detector.
COMPACT_DATE = re.compile(r"(?<!\d)20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)")


class SnapshotError(RuntimeError):
    """The snapshot can't be built, or it fails the privacy check."""


# ----------------------------------------------------------------------------------------------------------- helpers
def _plain(value: Any) -> Any:
    """JSON-safe Python value (numpy scalars to int/float/bool, NaN to None)."""
    if hasattr(value, "item") and not isinstance(value, (list, dict, str)):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def table(frame: pd.DataFrame) -> dict[str, Any]:
    """A DataFrame as {columns, rows}, keeping column order."""
    return {"columns": [str(c) for c in frame.columns], "rows": [[_plain(v) for v in row] for row in frame.itertuples(index=False, name=None)]}


def frame(stored: dict[str, Any]) -> pd.DataFrame:
    """The inverse of table()."""
    return pd.DataFrame(stored.get("rows") or [], columns=stored.get("columns") or [])


def queue_reason_group(reason: Any) -> str:
    """A human-review-queue reason without its detail (the detail can quote the review)."""
    text = str(reason or "").removeprefix("human review queue: ").strip()
    head = re.split(r"[:;(]", text, maxsplit=1)[0].strip()
    head = head.split(",")[0].strip()
    if not head or "'" in head or '"' in head or "‘" in head:
        return "other"
    return head


# ----------------------------------------------------------------------------------------------------------- build
def build_snapshot(data: Any | None = None, discovery: dict[str, Any] | None = None) -> dict[str, Any]:
    """Aggregate results of the stored run, computed with the dashboard's own functions."""
    from dashboard import pages
    from dashboard.data import (ASSIGNMENT_COLUMN, category_assignment_table, classification_reconciliation, input_by_file,
                                keyword_export_summary, labels_per_classified_record, load_dashboard_data, missing_local_data,
                                rating_counts, rule_breakdown, service_categories, non_service_categories, status_counts,
                                unresolved_by_rating, unresolved_reasons)

    if data is None:
        absent = missing_local_data()
        if absent:
            raise SnapshotError("The snapshot is built from the private local data, which is missing: " + ", ".join(absent))
        data = load_dashboard_data()
    if not data.rule_rows or not data.rule_checkpoint:
        raise SnapshotError("No stored rule-based results to summarise. Run: python -m pipeline.run_rule_classification")
    if discovery is None:
        from pipeline.discovery_questions import cached_answers
        discovery = cached_answers()

    run, audit = data.rule_checkpoint, data.rule_audit
    status = status_counts(data)
    categories = category_assignment_table(data)
    service = categories[categories["Type"] == "Service pain point"]
    multi = int(labels_per_classified_record(data).query("`Categories on the record` >= 2")["Classified records"].sum())
    disp = run.get("disposition_counts") or {}
    identity = run.get("run_identity") or {}
    applied = run.get("reviewed_assignments") or {}
    reasons = unresolved_reasons(data)
    queue = [row for row in data.rule_rows if row.get("disposition") == "review_needed"]
    channels = rule_breakdown(data, "source")
    ratings = rating_counts(data)
    if not ratings.empty:
        ratings["rating"] = ratings["rating"].astype(int).astype(str)
    areas = {o.get("theme_id"): o for o in data.opportunities}
    per = run.get("per_category") or {}
    metrics = data.rule_metrics

    scope = json.loads(json.dumps(discovery.get("scope") or {}))
    claude = scope.get("claude_collected") or {}
    set_aside = claude.pop("in_input_but_set_aside", {}) or {}
    claude["set_aside_by_reason"] = dict(Counter(str(v) for v in set_aside.values()))
    answers = []
    for item in discovery.get("answers") or []:
        public = {k: v for k, v in item.items() if k != "evidence"}
        public["excerpts_not_published"] = len(item.get("evidence") or [])
        answers.append(public)

    return _plain({
        "snapshot_version": SNAPSHOT_VERSION,
        "source": {
            "rule_version": identity.get("rule_version"),
            "rules_sha256": identity.get("rules_sha256"),
            "run_updated_at_utc": run.get("updated_at_utc"),
            "discovery_inputs_fingerprint": discovery.get("inputs_fingerprint"),
            "built_by": "python -m dashboard.public_snapshot",
        },
        "window": list(data.corpus_scope.date_window) if data.corpus_scope else [],
        "header": {
            "eligible": int(run.get("eligible_record_count") or 0),
            "processed": int(run.get("successfully_processed_count") or 0),
            "rule_status_label": data.rule_status.get("label", "Unknown"),
            "validation_label": data.rule_status.get("validation_label", "Not validated"),
            "with_service_pain_point": int(disp.get("pain_point") or 0),
            "human_review_queue": int(disp.get("review_needed") or 0),
        },
        "counts": {k: int(run.get(k) or 0) for k in ("prepared_record_count", "eligible_record_count", "successfully_processed_count",
                                                      "classified_count", "ambiguous_count", "unmatched_count", "failed_count",
                                                      "multi_category_count", "human_review_queue_count")},
        "external_api_calls": run.get("external_api_calls"),
        "overview": {
            "in_scope": len(data.rule_rows),
            "status": status,
            "category_table": table(categories.drop(columns=["Key"])),
            "service_chart": table(service[["Category", ASSIGNMENT_COLUMN]]),
            "assignment_total": int(categories[ASSIGNMENT_COLUMN].sum()),
            "multi_category_records": multi,
            "dispositions": {"pain_point": int(disp.get("pain_point") or 0), "company_policy_concern": int(disp.get("company_policy_concern") or 0),
                             "other": int(sum(v for k, v in disp.items() if k not in ("pain_point", "company_policy_concern", "review_needed"))),
                             "review_needed": int(disp.get("review_needed") or 0)},
            "disposition_table": table(pages._disposition_table(data)),
            "count_reconciliation": table(classification_reconciliation(data)),
            "pipeline_status": table(pages.pipeline_status_rows(data)),
            "input_by_file": table(input_by_file(data)),
            "prepared_to_eligible": table(pages._reconciliation_table(data)),
            "sources": table(pages._source_table(data)),
            "ratings": table(ratings),
        },
        "pain_points": {
            "category_count": len(data.rule_categories),
            "service_category_count": len(service_categories(data)),
            "non_service_category_count": len(non_service_categories(data)),
            "rules_by_category": pages.category_rule_counts(data),
            "keyword_export": {**keyword_export_summary(data),
                               "themes": [[t.get("theme_name", "Unnamed"), t.get("supporting_review_count", 0)] for t in data.themes]},
        },
        "discovery": {"scope": scope, "answers": answers, "survey_and_interviews": discovery.get("survey_and_interviews")},
        "segments": {
            "by_channel": table(channels.rename(columns={c: pages._source_label(c) for c in channels.columns if c != "Pain point"})),
            "by_rating": table(rule_breakdown(data, "rating")),
        },
        "opportunities": {
            "rows": pages.opportunity_rows(data),
            "areas": [{"intervention": (areas.get((per.get(c) or {}).get("theme_id")) or {}).get("proposed_product_intervention"),
                       "outcome": (areas.get((per.get(c) or {}).get("theme_id")) or {}).get("expected_customer_outcome"),
                       "metrics": (areas.get((per.get(c) or {}).get("theme_id")) or {}).get("relevant_success_metrics") or []}
                      for c in service_categories(data)],
        },
        "quality": {
            "result_table": table(pages._result_table(data)),
            "reviewed_assignments": {k: int(applied.get(k) or 0) for k in ("applied", "excerpts_verified_in_masked_text",
                                                                            "kept_in_human_review_queue", "ignored_because_the_rules_now_resolve_them",
                                                                            "records_in_file")},
            "run_rows": [["State", data.rule_status.get("label", "Unknown")],
                         ["Eligible", f"{int(run.get('eligible_record_count') or 0):,}"],
                         ["Processed", f"{int(run.get('successfully_processed_count') or 0):,}"],
                         ["In more than one pain point", f"{int(run.get('multi_category_count') or 0):,}"],
                         ["Reviews sharing the same text with another", f"{int((run.get('repeated_text') or {}).get('records_sharing_a_text') or 0):,}"],
                         ["Rule version", f"{identity.get('rule_version')} ({str(identity.get('rules_sha256'))[:12]})"],
                         ["External API calls", str(run.get("external_api_calls", "Unavailable"))],
                         ["Last update (UTC)", str(run.get("updated_at_utc", "Unavailable"))]],
            "audit_passed": bool(audit) and not audit.get("problems") and not audit.get("checkpoint_differences"),
            "human_review_queue": {"records": len(queue), "by_reason": dict(sorted(Counter(queue_reason_group(r.get("disposition_reason")) for r in queue).items(),
                                                                                    key=lambda kv: (-kv[1], kv[0])))},
            "unresolved_by_rating": table(unresolved_by_rating(data)),
            "unresolved_reasons": table(reasons),
            "reason_mentions": int(sum((run.get("reason_counts") or {}).values())),
            "golden": {
                "labelled_records": len(data.labels),
                "codebook_fields": len(data.schema.get("dimensions") or {}),
                "usable_records": int(data.eligible_count),
                "why_not_an_evaluation": metrics.get("why_not_an_evaluation") or [],
                "development_check": {k: metrics.get(k) for k in ("eligible_record_count", "same_categories", "different_categories",
                                                                   "independent_validation", "supports_performance_claims", "label_field",
                                                                   "records_with_a_mapped_barrier", "records_without_a_barrier")},
                "adjudication": {k: data.adjudication.get(k) for k in ("records", "fields", "by_source", "prediction_kept_in_fields")},
                "retired_ai": {"predictions_run": data.golden_provenance.get("predictions_run"), "labelled": int(data.successful_count),
                               "eligible": int(data.eligible_count), "field_disagreements": len(data.disagreements),
                               "consistent": bool(data.golden_provenance.get("consistent"))},
            },
            "approach_rows": pages._approach_rows(data),
        },
        "how": {"steps": [list(step) for step in pages.how_steps(data)], "artifacts": pages.artifact_rows(data)},
    })


# ----------------------------------------------------------------------------------------------------------- privacy
def _walk(value: Any, path: str = "") -> Iterable[tuple[str, str, Any]]:
    """(path, key, value) for every key and leaf in the snapshot."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield path, str(k), None
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _walk(v, f"{path}[{i}]")
    else:
        yield path, "", value


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def review_shingles(texts: Iterable[str]) -> set[tuple[str, ...]]:
    """Every run of SHINGLE_WORDS words in the review texts."""
    found: set[tuple[str, ...]] = set()
    for text in texts:
        words = _words(str(text or ""))
        found.update(tuple(words[i:i + SHINGLE_WORDS]) for i in range(len(words) - SHINGLE_WORDS + 1))
    return found


def privacy_problems(snapshot: dict[str, Any], shingles: set[tuple[str, ...]] | None = None) -> list[str]:
    """Reasons the snapshot is not safe to publish (empty when it is)."""
    from pipeline.privacy import contains_detectable_pii

    problems = []
    for path, key, value in _walk(snapshot):
        if key and key.casefold() in FORBIDDEN_KEYS:
            problems.append(f"{path}: forbidden key '{key}'")
        for text in (key, value if isinstance(value, str) else None):
            if not text:
                continue
            if EVIDENCE_ID.search(text):
                problems.append(f"{path}: contains an Evidence ID")
            if contains_detectable_pii(COMPACT_DATE.sub("DATE", text)):
                problems.append(f"{path}: contains detectable personal information")
            if shingles:
                words = _words(text)
                if any(tuple(words[i:i + SHINGLE_WORDS]) in shingles for i in range(len(words) - SHINGLE_WORDS + 1)):
                    problems.append(f"{path}: shares {SHINGLE_WORDS} consecutive words with a review")
    return problems


def local_review_texts(data: Any) -> list[str]:
    """All masked review texts of the local copy (canonical corpus and supplements), for the shingle check."""
    texts = list(data.prepared.get("text_masked", pd.Series(dtype=str)).fillna("").astype(str)) if not data.prepared.empty else []
    for directory in (data.corpus_scope.supplement_dirs if data.corpus_scope else ()):
        path = ROOT / directory / "prepared_evidence_supplement.jsonl"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    texts.append(str(json.loads(line).get("text_masked") or ""))
    return texts


# ----------------------------------------------------------------------------------------------------------- read/write
def load_snapshot(path: Path = SNAPSHOT_PATH) -> dict[str, Any] | None:
    """The stored snapshot, or None when it is missing or unreadable."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) and value.get("snapshot_version") == SNAPSHOT_VERSION else None


def serialise(snapshot: dict[str, Any]) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=1, sort_keys=False) + "\n"


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="compare a fresh build with the stored file; write nothing")
    args = parser.parse_args(list(argv) if argv is not None else None)
    from dashboard.data import load_dashboard_data, missing_local_data

    absent = missing_local_data()
    if absent:
        print("Needs the private local data, which is missing: " + ", ".join(absent))
        return 2
    data = load_dashboard_data()
    snapshot = build_snapshot(data)
    problems = privacy_problems(snapshot, review_shingles(local_review_texts(data)))
    if problems:
        print("Privacy check failed; nothing written:\n  " + "\n  ".join(problems[:50]))
        return 1
    text = serialise(snapshot)
    if args.check:
        stored = SNAPSHOT_PATH.read_text(encoding="utf-8") if SNAPSHOT_PATH.exists() else None
        if stored != text:
            print(f"{SNAPSHOT_PATH.relative_to(ROOT).as_posix()} differs from the stored run. Rebuild it: python -m dashboard.public_snapshot")
            return 1
        print(f"{SNAPSHOT_PATH.relative_to(ROOT).as_posix()} matches the stored run; privacy check passed.")
        return 0
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {SNAPSHOT_PATH.relative_to(ROOT).as_posix()} ({len(text.encode('utf-8')):,} bytes); privacy check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
