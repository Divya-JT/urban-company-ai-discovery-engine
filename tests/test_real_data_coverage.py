"""Checks on the real data: every supplied and collected dataset reaches the input, records stay traceable, sources are preserved.

Prints no review text. Skipped where the data isn't present (for example in a fresh clone).
"""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

import pipeline.audit_rule_outputs as audit
import pipeline.run_rule_classification as runner
from pipeline.corpus_scope import ROOT, CorpusScope

RAW = ROOT / "data" / "raw" / "customer_feedback"
PROCESSED = ROOT / "data" / "processed"
EVALUATION = ROOT / "data" / "evaluation"
HAVE_DATA = (PROCESSED / "prepared_evidence.jsonl").exists() and (runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME).exists() and RAW.exists()
needs_data = pytest.mark.skipif(not HAVE_DATA, reason="prepared corpus or stored results not available")

# Files that must never change (golden set, its comparison and the completed adjudication). SHA-256 as of 2026-12-02.
PRESERVED = {
    "golden_set_human_labels.csv": "3a0d490eede78fe12d5e607629344e0078d8a8205f9e6d95acecdce94cf75366",
    "ai_predictions_golden_set.csv": "18f7ab6f806f66ba763abc4a93eba8b9c9d01aacdd2d0072c18fd5c2ab3e79e1",
    "ai_disagreement_report.csv": "95ec5d897a3ebe7f7854cffa8ba2b2ab19992c6a061af4a0b8c1e149f6c5a110",
    "golden_set_comparison_rebuilt.csv": "dc3214640d13d90ee18b2203bebcec0217ec6755cab637b2aa4e6320ee577cba",
    "golden_set_comparison_rebuilt_mapping.csv": "8ff8673e3a0dfbcc09fef43d71fc0164e4ba4cb6b2933a4dcdbd1fa14edcc1dd",
    "golden_set_adjudicated.csv": "1ba907e61e15df889cfcff24407f8a145c25205f1d9f152f5e20b5ed9d87a196",
}
# Which collection group each raw folder belongs to, and the source name its records carry.
GROUPS = {"google_play": ("user", {"google_play"}), "apple_store": ("user", {"apple_store"}), "trustpilot": ("user", {"trustpilot"}),
          "complaints": ("user (collector of the page crawl unresolved)", {"complaints", "mouthshut_page_extract", "consumercomplaints_listing_extract"}),
          "complaints_consumercomplaints_in": ("Claude", {"consumercomplaints_in"}), "apple_store_web": ("Claude", {"apple_store_web"})}


def jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


@pytest.fixture(scope="module")
def corpus():
    scope = CorpusScope.from_config()
    records, decisions = [], {}
    for prepared, manifest in runner.corpus_parts(scope):
        records += jsonl(prepared)
        decisions |= json.loads(manifest.read_text(encoding="utf-8"))["records_by_evidence_id"]
    rows = jsonl(runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME)
    loaded = runner.load_corpus(runner.corpus_parts(scope), scope.date_window, scope.withheld)
    return scope, records, decisions, rows, loaded


@needs_data
def test_every_raw_feedback_file_is_known_and_reaches_preparation(corpus):
    _, records, _, _, _ = corpus
    folders = sorted({p.parent.name for p in RAW.rglob("*.csv")})
    assert folders and set(folders) <= set(GROUPS), f"a raw folder without a mapping: {sorted(set(folders) - set(GROUPS))}"
    by_path = Counter(r["raw_relative_path"] for r in records)
    for path in RAW.rglob("*.csv"):
        assert by_path[path.relative_to(ROOT).as_posix()] > 0, f"{path.name} has no prepared record"
    with_rows = sum(1 for p in RAW.rglob("*.csv") for _ in csv.reader(p.open(encoding="utf-8-sig", newline=""))) - len(folders)
    assert with_rows > 0


@needs_data
def test_both_collection_groups_are_in_the_classification_input(corpus):
    scope, records, decisions, rows, loaded = corpus
    sources = Counter(r["source"] for r in loaded["eligible"].values())
    for folder, (group, names) in GROUPS.items():
        if folder in {"complaints", "apple_store_web"}:
            continue  # page records are never reviews; Claude's 8 product-page reviews all predate the window
        assert sum(sources[n] for n in names) > 0, f"no record of {folder} ({group}) is in the input"
    assert set(scope.supplement_dirs) >= {"data/processed/supplement_20261128"}
    for directory in scope.supplement_dirs:
        assert (ROOT / directory / "prepared_evidence_supplement.jsonl").exists(), directory


@needs_data
def test_record_identity_and_completeness(corpus):
    scope, records, decisions, rows, loaded = corpus
    ids = [r["evidence_id"] for r in records]
    assert len(ids) == len(set(ids)) and set(decisions) == set(ids)
    out = [r["evidence_id"] for r in rows]
    assert out == list(loaded["eligible"]) and len(out) == len(set(out)) == scope.expected_eligible_records
    assert not set(out) & scope.withheld and loaded["withheld"]["found_and_removed"] == len(scope.withheld & set(ids))
    by_id = {r["evidence_id"]: r for r in records}
    window = scope.date_window
    for row in rows:
        record = by_id[row["evidence_id"]]
        assert decisions[row["evidence_id"]]["processing_eligibility"] == runner.ELIGIBLE and runner.privacy_problem(record) is None
        assert window[0] <= str(record["publication_timestamp"])[:10] <= window[1] and row["source"] == record["source"]
        assert row["classification_status"] in {"classified", "ambiguous", "unmatched", "failed"}
        assert row["text_sha256"] == hashlib.sha256(record["text_masked"].encode("utf-8")).hexdigest()
    checkpoint = json.loads((runner.OUTPUT_DIR / runner.CHECKPOINT_NAME).read_text(encoding="utf-8"))
    assert checkpoint["processing_complete"] and checkpoint["failed_count"] == 0 and checkpoint["eligible_record_count"] == len(rows)


@needs_data
def test_independent_audit_finds_no_problem():
    report = audit.audit()
    assert report["problems"] == {} and report["checkpoint_differences"] == []


@needs_data
def test_raw_files_are_unchanged_since_preparation():
    inventory = json.loads((PROCESSED / "file_inventory.json").read_text(encoding="utf-8"))["files"]
    for item in inventory:
        path = ROOT / item["relative_path"]
        assert path.exists() and path.stat().st_size == item["file_size_bytes"], item["relative_path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"], item["relative_path"]


@pytest.mark.parametrize("name", sorted(PRESERVED))
def test_golden_and_adjudication_files_are_unchanged(name):
    path = EVALUATION / name
    if not path.exists():
        pytest.skip(f"{name} not available")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == PRESERVED[name]


def test_the_adjudication_keeps_the_rebuilt_comparison_columns():
    adjudicated, comparison = EVALUATION / "golden_set_adjudicated.csv", EVALUATION / "golden_set_comparison_rebuilt.csv"
    if not (adjudicated.exists() and comparison.exists()):
        pytest.skip("adjudication files not available")
    a = list(csv.DictReader(adjudicated.open(encoding="utf-8", newline="")))
    c = list(csv.DictReader(comparison.open(encoding="utf-8", newline="")))
    assert len(a) == len(c) == 33 and all({k: x[k] for k in y} == y for x, y in zip(a, c))
    from dashboard.data import adjudication_summary

    summary = adjudication_summary(adjudicated)
    assert summary["records"] == 33 and summary["by_source"].get("prediction") == 7 and summary["prediction_missing_records"] == 1


@needs_data
def test_dashboard_input_table_traces_every_processed_review_to_its_raw_file(corpus):
    from dashboard.data import COLLECTION_GROUPS, input_by_file, load_dashboard_data

    scope, records, _, rows, _ = corpus
    table = input_by_file(load_dashboard_data())
    assert int(table["Processed"].sum()) == len(rows) == scope.expected_eligible_records
    assert "not traced" not in set(table["Raw file"]) and "Unknown" not in set(table["How it was obtained"])
    assert set(COLLECTION_GROUPS) == set(GROUPS)
    # The Claude-collected recent feedback is in the input, and the table counts exactly its stored rows.
    claude = table[table["How it was obtained"].str.startswith("Claude-collected")]
    paths = {r["evidence_id"]: r["raw_relative_path"] for r in records}
    stored = Counter((paths[r["evidence_id"]], r["disposition"]) for r in rows if "/complaints_consumercomplaints_in/" in paths[r["evidence_id"]])
    assert sum(stored.values()) > 0 and int(claude["Processed"].sum()) == sum(stored.values())
    assert int(claude["Service pain point"].sum()) == sum(n for (_, name), n in stored.items() if name == "pain_point")
    assert int(claude["Human review queue"].sum()) == sum(n for (_, name), n in stored.items() if name == "review_needed")
    # Every processed row falls in exactly one of the table's disposition columns.
    assert (table["Service pain point"] + table["Company policy"] + table["Other dispositions"] + table["Human review queue"] == table["Processed"]).all()


@needs_data
def test_every_input_record_has_one_disposition_and_reviewed_assignments_are_traceable(corpus):
    """Rule-based results and Claude-reviewed assignments stay apart; the queue stays unclassified; excerpts match the masked text."""
    import pipeline.dispositions as dispositions

    scope, records, _, rows, loaded = corpus
    text = {r["evidence_id"]: r.get("text_masked") or "" for r in records}
    assert len({r["evidence_id"] for r in rows}) == len(rows) == len(loaded["eligible"])
    assert all(r["disposition"] in dispositions.DISPOSITIONS for r in rows)
    origin = Counter(r["label_source"] for r in rows)
    assert set(origin) <= {dispositions.RULE, dispositions.REVIEWED, dispositions.QUEUE}
    for r in rows:
        if r["label_source"] == dispositions.REVIEWED:
            assert r["reviewer"] == dispositions.REVIEWER and not r["categories"] and r["classification_status"] != "classified"
            assert r["reviewed_evidence"] and all(item["excerpt"] in text[r["evidence_id"]] for item in r["reviewed_evidence"])
        elif r["label_source"] == dispositions.QUEUE:
            assert r["disposition"] == "review_needed" and not r["categories"] and not r["reviewed_categories"]
        else:
            assert not r["reviewed_categories"] and not r["reviewed_evidence"]
    checkpoint = json.loads((runner.OUTPUT_DIR / runner.CHECKPOINT_NAME).read_text(encoding="utf-8"))
    assert checkpoint["reviewed_assignments"]["applied"] == origin[dispositions.REVIEWED]
    assert checkpoint["human_review_queue_count"] == origin[dispositions.QUEUE] == sum(r["disposition"] == "review_needed" for r in rows)
    # Company policy is never counted as a service pain point.
    assert all(r["disposition"] != "pain_point" or (set(r["categories"]) | set(r["reviewed_categories"])) - {"policy"} for r in rows)
    # The two in-window Claude-collected complaints held for privacy are not classified.
    held = {"ev_59617185", "ev_c1512c1e"}
    assert not {r["evidence_id"][:11] for r in rows} & held


@needs_data
def test_unresolved_reason_table_counts_reviews_while_the_checkpoint_counts_mentions(corpus):
    from dashboard.data import load_dashboard_data, unresolved_reasons

    _, _, _, rows, _ = corpus
    status = Counter(r["classification_status"] for r in rows)
    table = unresolved_reasons(load_dashboard_data())
    unmatched, ambiguous = table[table["Result"] == "No matching rule"], table[table["Result"] == "Ambiguous"]
    # Every review with no matching rule has exactly one reason, so its rows add up to the reviews.
    assert int(unmatched["Reviews"].sum()) == status["unmatched"] == int(unmatched["Reviews with this result"].iloc[0])
    assert all(len({x.split(":")[0] for x in r["reasons"]}) == 1 for r in rows if r["classification_status"] == "unmatched")
    # An ambiguous review can have several reasons; each row counts distinct reviews.
    assert int(ambiguous["Reviews with this result"].iloc[0]) == status["ambiguous"] and int(ambiguous["Reviews"].max()) <= status["ambiguous"]
    # The checkpoint's reason_counts counts mentions on all processed reviews, which is why it is larger than the unresolved total.
    checkpoint = json.loads((runner.OUTPUT_DIR / runner.CHECKPOINT_NAME).read_text(encoding="utf-8"))
    assert sum(checkpoint["reason_counts"].values()) == sum(len(r["reasons"]) for r in rows) > status["unmatched"] + status["ambiguous"]


def test_the_introduction_is_on_key_findings_only():
    from streamlit.testing.v1 import AppTest

    def page(name):
        from dashboard import pages
        from dashboard.data import load_dashboard_data

        getattr(pages, name)(load_dashboard_data())

    if not HAVE_DATA:
        pytest.skip("stored results not available")
    titles = {}
    for name in ("render_overview", "render_pain_points", "render_quality", "render_how"):
        app = AppTest.from_function(page, kwargs={"name": name}, default_timeout=120).run()
        assert not app.exception, name
        titles[name] = [t.value for t in app.title]
    assert titles["render_overview"] == ["What prevents the next booking?"]
    assert all(not titles[n] for n in ("render_pain_points", "render_quality", "render_how"))
