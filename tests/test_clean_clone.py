"""A clean clone of the public repository has no private data. It must say so plainly, never fail with a bare
file-not-found error, and never show results. These tests use temporary paths only; no data file is read."""
from __future__ import annotations

import pytest

import dashboard.data as dashboard_data
import pipeline.validate_golden_set as validate_golden_set
from pipeline.corpus_scope import load_withheld
from pipeline.errors import LLMConfigurationError
from tests.local_data import missing, requires_local_data


def test_missing_local_data_lists_exactly_the_absent_inputs(tmp_path, monkeypatch):
    present, absent = tmp_path / "present.jsonl", tmp_path / "absent.jsonl"
    present.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(dashboard_data, "ROOT", tmp_path)
    monkeypatch.setattr(dashboard_data, "LOCAL_DATA_PATHS", (present, absent))
    assert dashboard_data.missing_local_data() == ["absent.jsonl"]
    absent.write_text("{}\n", encoding="utf-8")
    assert dashboard_data.missing_local_data() == []


def _page_without_data():
    from dashboard import pages, ui
    from dashboard.data import load_dashboard_data

    data = load_dashboard_data()
    ui.status_warnings(data)
    pages.render_overview(data)


def test_dashboard_says_plainly_that_local_data_is_missing(monkeypatch):
    from streamlit.testing.v1 import AppTest

    absent = dashboard_data.ROOT / "data" / "processed" / "absent_for_this_test.jsonl"  # never exists
    monkeypatch.setattr(dashboard_data, "LOCAL_DATA_PATHS", (absent,))
    app = AppTest.from_function(_page_without_data, default_timeout=120)
    app.run()
    assert not app.exception, [item.message for item in app.exception]
    warnings = " ".join(str(item.value) for item in app.warning)
    assert "Local data not available" in warnings and "data/processed/absent_for_this_test.jsonl" in warnings
    rendered = " ".join(str(item.value) for item in [*app.markdown, *app.caption])
    assert "No counts are shown" in rendered and "Eligible reviews:" not in rendered


PAGES = ["render_overview", "render_pain_points", "render_questions", "render_segments", "render_opportunities", "render_ask",
         "render_evidence", "render_quality", "render_how"]


def _one_page(name):
    from dashboard import pages, ui
    from dashboard.data import load_dashboard_data

    data = load_dashboard_data()
    ui.status_warnings(data)
    getattr(pages, name)(data)


@pytest.mark.parametrize("page", PAGES)
def test_without_local_data_every_page_shows_nothing_but_the_explanation(monkeypatch, page):
    """No metric, chart or table, so that no zero can be read as a finding; one notice and one panel instead."""
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(dashboard_data, "LOCAL_DATA_PATHS", (dashboard_data.ROOT / "data" / "processed" / "absent_for_this_test.jsonl",))
    app = AppTest.from_function(_one_page, kwargs={"name": page}, default_timeout=120)
    app.run()
    assert not app.exception, [item.message for item in app.exception]
    warnings = [str(item.value) for item in app.warning]
    assert len(warnings) == 1 and "Local data not available" in warnings[0]
    assert not app.metric and not app.dataframe and not app.table
    assert any("Local data not available" in str(item.value) and "not that a result is zero" in str(item.value) for item in app.markdown)


def test_a_missing_withheld_list_is_reported_as_private_local_data(tmp_path):
    with pytest.raises(LLMConfigurationError, match="private local data"):
        load_withheld(tmp_path / "withheld_evidence_ids.yaml")


def test_a_missing_golden_file_is_reported_as_private_local_data(tmp_path):
    with pytest.raises(FileNotFoundError, match="private local data"):
        validate_golden_set._read_csv(tmp_path / "golden_set_human_labels.csv")


def test_the_skip_helper_names_what_is_missing():
    assert missing("tests/local_data.py", "no/such/file.csv") == ["no/such/file.csv"]
    mark = requires_local_data("no/such/file.csv")
    assert mark.args == (True,) and "no/such/file.csv" in mark.kwargs["reason"]
    assert requires_local_data("tests/local_data.py").args == (False,)
