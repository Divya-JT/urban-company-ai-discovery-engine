"""The comparison with existing labels: reproducible, human and Claude parts kept apart, no accuracy, no review text."""
from __future__ import annotations

import csv
import json

import pytest

import pipeline.compare_existing_labels as cmp
import pipeline.run_rule_classification as runner

HAVE_DATA = (runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME).exists() and cmp.LABELS_PATH.exists()
pytestmark = pytest.mark.skipif(not HAVE_DATA, reason="stored results not available")


@pytest.fixture(scope="module")
def result():
    return cmp.compare()


def test_golden_part_reproduces_the_stored_development_check(result):
    a = result["part_a_human_golden_set"]
    stored = json.loads((cmp.RULE_EVAL_DIR / "rule_golden_metrics.json").read_text(encoding="utf-8"))
    assert a["reproduces_stored_development_check"]
    assert a["exact_category_agreement"]["count"] == stored["same_categories"] and a["exact_category_agreement"]["of"] == stored["eligible_record_count"]
    assert a["exact_agreement_records_with_a_barrier"]["count"] == stored["same_categories_among_records_with_a_barrier"]
    assert sum(a["breakdown"].values()) == a["records_compared"] == 32
    t = a["any_barrier_vs_any_service_category"]
    assert t["both_yes"] + t["human_yes_rules_no"] + t["human_no_rules_yes"] + t["both_no"] == 32


def test_no_accuracy_or_precision_is_reported(result):
    assert result["accuracy"] is None and "not been measured" in result["accuracy_statement"]
    for part in ("part_a_human_golden_set", "part_b_claude_reviewed"):
        assert result[part]["precision_recall_f1"] is None and result[part]["why_no_precision_recall_f1"]


def test_claude_part_is_separate_and_never_covers_classified_reviews(result):
    b = result["part_b_claude_reviewed"]
    assert "NOT ground truth" in b["label_source"] and "human" not in b["label_source"].split("(")[0].lower()
    assert b["rule_classified_records_with_a_claude_label"] == 0
    assert b["assigned"] + b["human_review_queue_without_label"] == b["records_in_file"] == 807
    assert b["ambiguous_with_claude_label"]["records"] + b["unmatched_with_claude_label"]["records"] == b["assigned"] == 728


def test_outputs_hold_no_review_text_and_are_written_once(result, tmp_path):
    cmp.write(result, tmp_path)
    cmp.write(result, tmp_path)                                  # identical: no-op
    golden_text = [r["text_masked"] for r in csv.DictReader(cmp.LABELS_PATH.open(encoding="utf-8-sig"))]
    written = "".join(p.read_text(encoding="utf-8") for p in tmp_path.iterdir())
    assert not any(len(t) > 30 and t[:30] in written for t in golden_text)
    assert "text_masked" not in written
    (tmp_path / "comparison_summary.json").write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        cmp.write(result, tmp_path)
