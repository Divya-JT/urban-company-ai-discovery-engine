"""Regression tests for verified integrity defects (2026-11-27 review).

All tests are offline: they use tmp_path and read-only access to existing
local artifacts. No network request is made.
"""

from __future__ import annotations

import pytest

from dashboard import data as dashboard_data


# --------------------------------------------------------------------------
# stop_reason None is a missing status, never a completed or abstained run
# --------------------------------------------------------------------------

BASE = {"eligible_record_count": 100, "successful_prediction_count": 19, "failed_prediction_count": 0, "not_attempted_count": 81}


def test_interrupted_checkpoint_with_none_stop_reason_is_not_complete():
    status = dashboard_data.full_corpus_status({**BASE, "stop_reason": None})
    assert status["state"] == "interrupted"
    assert "missing status" in status["explanation"]
    assert "not a model result" in status["explanation"]


@pytest.mark.parametrize(
    ("checkpoint", "state"),
    [
        ({**BASE, "stop_reason": "aborted_KeyboardInterrupt", "run_status": "aborted"}, "aborted"),
        ({**BASE, "stop_reason": "batch_complete", "run_status": "finished", "mode": "live"}, "partial"),
        ({**BASE, "successful_prediction_count": 100, "not_attempted_count": 0, "stop_reason": "completed", "run_status": "finished", "mode": "live"}, "complete"),
        ({}, "not_started"),
    ],
)
def test_full_corpus_states(checkpoint, state):
    assert dashboard_data.full_corpus_status(checkpoint)["state"] == state


# --------------------------------------------------------------------------
# Canonical golden-set files must come from one run
# --------------------------------------------------------------------------

def test_provenance_detects_predictions_and_metrics_from_different_runs(tmp_path):
    runs = tmp_path / "validation_runs"
    for run, predictions, metrics in (("run_live_a", "pred-a", "metrics-a"), ("run_live_b", "pred-b", "metrics-b")):
        (runs / run).mkdir(parents=True)
        (runs / run / "ai_predictions_golden_set.csv").write_text(predictions, encoding="utf-8")
        (runs / run / "ai_evaluation_metrics.json").write_text(metrics, encoding="utf-8")
    canonical_predictions = tmp_path / "pred.csv"
    canonical_metrics = tmp_path / "metrics.json"
    canonical_predictions.write_text("pred-a", encoding="utf-8")
    canonical_metrics.write_text("metrics-b", encoding="utf-8")
    mixed = dashboard_data.golden_provenance(canonical_predictions, canonical_metrics, runs, current_run_id="live_a")
    assert mixed == {
        "predictions_run": "live_a", "metrics_run": "live_b", "current_run": "live_a",
        "consistent": False, "metrics_are_current": False, "predictions_are_current": True,
    }
    canonical_metrics.write_text("metrics-a", encoding="utf-8")
    assert dashboard_data.golden_provenance(canonical_predictions, canonical_metrics, runs, current_run_id="live_a")["consistent"] is True



# --------------------------------------------------------------------------
# Every dashboard page renders from the existing local artifacts
# --------------------------------------------------------------------------

PAGES = ["render_overview", "render_pain_points", "render_questions", "render_segments", "render_opportunities",
         "render_ask", "render_evidence", "render_quality", "render_how"]


def _render_page(page: str) -> None:
    from dashboard import pages, ui
    from dashboard.data import load_dashboard_data

    loaded = load_dashboard_data()
    ui.inject_css()
    ui.header(loaded)
    getattr(pages, page)(loaded)


@pytest.mark.parametrize("page", PAGES)
def test_every_dashboard_page_renders_without_exceptions(page):
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_function(_render_page, kwargs={"page": page}, default_timeout=120)
    app.run()
    assert not app.exception, [item.message for item in app.exception]
    rendered = " ".join(str(element.value) for element in [*app.markdown, *app.caption, *app.warning, *app.error, *app.info])
    loaded = dashboard_data.load_dashboard_data()
    # Only meaningful when the stored golden-set files exist (they are private local data, absent from a clean clone).
    golden_files_present = dashboard_data.PREDICTIONS_PATH.exists() and dashboard_data.METRICS_PATH.exists()
    if page == "render_quality" and golden_files_present and not loaded.golden_provenance.get("consistent"):
        assert "Canonical golden-set artifacts come from different runs" in rendered
    # Stale hard-coded validation counts must not reappear.
    assert "Validation classified 21 as valid" not in rendered
