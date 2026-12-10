"""The public deployment mode: aggregate results only, no customer review text, all nine pages, no private file needed.

Tests without a requires_local_data marker run on a clean clone of the public repository (they read only
public_data/dashboard_snapshot.json and classification_rules.yaml). The marked ones compare the snapshot with the private
stored run and with every review text, and run only where that data is present.
"""
from __future__ import annotations

import os
import re

import pytest

import dashboard.data as dashboard_data
from dashboard import public_pages
from dashboard.public_snapshot import (FORBIDDEN_KEYS, SNAPSHOT_PATH, build_snapshot, load_snapshot, local_review_texts, privacy_problems,
                                       queue_reason_group, review_shingles, serialise)
from tests.local_data import PREPARED, REVIEWED_ASSIGNMENTS, WITHHELD_IDS, requires_local_data

ROOT = dashboard_data.ROOT
PAGES = [render.__name__ for render, _, _ in public_pages.PAGES]
RULE_RUN = "data/processed/classification_rule_based/full_corpus_classifications.jsonl"


def _snapshot():
    snap = load_snapshot()
    assert snap is not None, f"{SNAPSHOT_PATH} is missing or unreadable"
    return snap


def _render(name):
    from dashboard import public_pages, ui
    from dashboard.public_snapshot import load_snapshot

    ui.inject_css()
    getattr(public_pages, name)(load_snapshot())


def _page_text(app) -> str:
    parts = []
    for kind in ("markdown", "caption", "warning", "info", "error", "success", "title", "header", "subheader", "metric", "text_area"):
        for element in getattr(app, kind, []):
            parts.append(f"{getattr(element, 'label', '')} {getattr(element, 'value', '')}")
    for table in app.dataframe:
        parts.append(table.value.to_csv(index=False))
    return " ".join(parts)


# ------------------------------------------------------------------------------------------------ the public snapshot
def test_snapshot_is_present_and_passes_the_privacy_check():
    snap = _snapshot()
    assert privacy_problems(snap) == []
    text = SNAPSHOT_PATH.read_text(encoding="utf-8")
    assert not re.search(r"\bev_[0-9a-f]{6,}", text)
    assert not any(f'"{key}":' in text for key in FORBIDDEN_KEYS)
    assert all("evidence" not in answer for answer in snap["discovery"]["answers"])


def test_privacy_check_catches_review_text_ids_and_personal_information():
    review = "the plumber came very late and then asked for extra cash before starting any work"
    shingles = review_shingles([review])
    assert privacy_problems({"note": "he came very late and then asked for extra cash before starting"}, shingles)
    assert privacy_problems({"x": "see ev_0123456789abcdef"})
    assert privacy_problems({"excerpt": "anything"})
    assert privacy_problems({"x": "write to someone@example.com"})
    assert privacy_problems({"x": "folder supplement_20261128"}) == []  # a compact date is not an account number


def test_queue_reasons_lose_any_quoted_detail():
    assert queue_reason_group("human review queue: unclear: one word 'Bed'") == "unclear"
    assert queue_reason_group("human review queue: rating contradicts text: 'vv good' with 1 star") == "rating contradicts text"
    assert queue_reason_group("human review queue: unclear meaning ('changes ... 12 km')") == "unclear meaning"
    assert queue_reason_group("human review queue: 'quoted words' only") == "other"
    snap = _snapshot()
    assert not any("'" in reason for reason in snap["quality"]["human_review_queue"]["by_reason"])


def test_snapshot_keeps_the_caveats():
    snap = _snapshot()
    assert snap["header"]["validation_label"] == "Not validated"
    check = snap["quality"]["golden"]["development_check"]
    assert check["independent_validation"] is False and check["supports_performance_claims"] is False
    assert all(row["Status"] == "Hypothesis — not validated" for row in snap["opportunities"]["rows"])
    assert snap["external_api_calls"] == 0
    status = snap["overview"]["status"]
    assert sum(status.values()) == snap["overview"]["in_scope"] == snap["counts"]["successfully_processed_count"]


@requires_local_data(PREPARED, RULE_RUN, WITHHELD_IDS, REVIEWED_ASSIGNMENTS)
def test_snapshot_matches_the_stored_run_exactly():
    """Rebuilt from the stored run with the dashboard's own functions, the snapshot is byte-identical to the published file."""
    assert serialise(build_snapshot()) == SNAPSHOT_PATH.read_text(encoding="utf-8")


@requires_local_data(PREPARED, RULE_RUN, WITHHELD_IDS, REVIEWED_ASSIGNMENTS)
def test_snapshot_and_synthetic_examples_share_no_text_with_any_review():
    data = dashboard_data.load_dashboard_data()
    texts = local_review_texts(data)
    assert len(texts) > 10_000
    shingles = review_shingles(texts)
    assert privacy_problems(_snapshot(), shingles) == []
    normalised = {" ".join(re.findall(r"[a-z0-9]+", t.casefold())) for t in texts}
    for sentence in public_pages.SYNTHETIC_EXAMPLES:
        assert privacy_problems({"synthetic": sentence}, shingles) == []
        assert " ".join(re.findall(r"[a-z0-9]+", sentence.casefold())) not in normalised


@requires_local_data(PREPARED, RULE_RUN, WITHHELD_IDS, REVIEWED_ASSIGNMENTS)
def test_public_headline_numbers_equal_the_stored_run():
    data = dashboard_data.load_dashboard_data()
    snap, run = _snapshot(), data.rule_checkpoint
    assert snap["header"]["eligible"] == run["eligible_record_count"]
    assert snap["header"]["processed"] == run["successfully_processed_count"]
    assert snap["overview"]["status"] == dashboard_data.status_counts(data)
    assert snap["overview"]["dispositions"]["review_needed"] == run["disposition_counts"]["review_needed"]
    assert snap["quality"]["human_review_queue"]["records"] == run["human_review_queue_count"]


# ------------------------------------------------------------------------------------------------ the public pages
@pytest.mark.parametrize("page", PAGES)
def test_every_public_page_renders_results_without_private_data(page, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(dashboard_data, "LOCAL_DATA_PATHS", (ROOT / "data" / "processed" / "absent_for_this_test.jsonl",))
    app = AppTest.from_function(_render, kwargs={"name": page}, default_timeout=180).run()
    assert not app.exception, [item.message for item in app.exception]
    assert not app.error, [item.value for item in app.error]
    text = _page_text(app)
    assert "Public research view: aggregate results only" in text
    assert "accuracy has not been measured" in text
    assert "Local data not available" not in text
    assert not re.search(r"\bev_[0-9a-f]{6,}", text)
    assert len(app.dataframe) + len(app.metric) > 0  # real content, not only a notice


@pytest.mark.parametrize("page", ["render_ask", "render_evidence"])
def test_synthetic_examples_are_labelled_as_synthetic(page):
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_function(_render, kwargs={"name": page}, default_timeout=180).run()
    text = _page_text(app)
    assert "Synthetic example written for this demonstration: not a customer review and not research evidence." in text
    assert "Restricted in the public deployment" in text


def test_quality_page_reports_no_accuracy_figure():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_function(_render, kwargs={"name": "render_quality"}, default_timeout=180).run()
    text = _page_text(app)
    assert "No precision, recall, F1 or accuracy is reported" in text
    assert "not accuracy" in text
    assert not re.search(r"(?i)\b(accuracy|precision|recall|f1)\s*[:=]\s*\d", text)


def test_app_runs_in_public_mode(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("UC_DASHBOARD_MODE", "public")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180).run()
    assert not app.exception, [item.message for item in app.exception]
    assert not app.error, [item.value for item in app.error]
    assert [m.label for m in app.metric][:4] == ["In-scope records", "Classified", "Ambiguous", "Unmatched"]


def test_mode_follows_the_private_data_unless_forced(monkeypatch, tmp_path):
    import app

    monkeypatch.delenv("UC_DASHBOARD_MODE", raising=False)
    monkeypatch.setattr(app, "missing_local_data", lambda: ["data/processed/prepared_evidence.jsonl"])
    assert app.dashboard_mode() == "public"
    monkeypatch.setattr(app, "missing_local_data", lambda: [])
    assert app.dashboard_mode() == "local"
    monkeypatch.setenv("UC_DASHBOARD_MODE", "public")
    assert app.dashboard_mode() == "public"


def test_public_mode_reads_no_secret_or_environment_setting():
    for module in ("dashboard/public_pages.py", "dashboard/public_snapshot.py"):
        source = (ROOT / module).read_text(encoding="utf-8")
        assert "st.secrets" not in source and "os.environ" not in source and "getenv" not in source
    assert os.environ.get("UC_DASHBOARD_MODE", "") in ("", "public", "local")
