"""Urban Company AI Discovery Engine Streamlit entrypoint.

Two modes, same nine pages:
- local: the full private research data is present; every page reads the stored run (unchanged behaviour).
- public: the private data is absent (the public repository, Streamlit Community Cloud); the pages read the aggregate
  file public_data/dashboard_snapshot.json and show no customer review text.
UC_DASHBOARD_MODE=public or =local forces a mode; by default the mode follows whether the private data is present.
"""

from __future__ import annotations

import os
from functools import partial

import streamlit as st

from dashboard import pages, ui
from dashboard.data import load_dashboard_data, missing_local_data


st.set_page_config(
    page_title="Urban Company Discovery Engine",
    page_icon="UC",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def dashboard_mode() -> str:
    """'public' or 'local'."""
    forced = os.environ.get("UC_DASHBOARD_MODE", "").strip().lower()
    if forced in ("public", "local"):
        return forced
    return "public" if missing_local_data() else "local"


def main() -> None:
    if dashboard_mode() == "public":
        from dashboard import public_pages

        public_pages.run()
        return
    data = load_dashboard_data()
    ui.inject_css()
    ui.status_warnings(data)

    if data.errors:
        with st.expander("Artifact read warnings", expanded=False):
            for error in data.errors:
                st.warning(error)
    if data.prepared.empty:
        st.error("The prepared evidence artifact is unavailable. The dashboard cannot continue.")
        st.stop()

    navigation = [
        st.Page(partial(pages.render_overview, data), title="Key Findings", url_path="key-findings", default=True),
        st.Page(partial(pages.render_pain_points, data), title="Pain Points", url_path="pain-points"),
        st.Page(partial(pages.render_questions, data), title="Discovery Questions", url_path="discovery-questions"),
        st.Page(partial(pages.render_segments, data), title="Customer Segments", url_path="customer-segments"),
        st.Page(partial(pages.render_opportunities, data), title="Opportunity Areas", url_path="opportunities"),
        st.Page(partial(pages.render_ask, data), title="Ask the Engine", url_path="ask-the-engine"),
        st.Page(partial(pages.render_evidence, data), title="Evidence Explorer", url_path="evidence-explorer"),
        st.Page(partial(pages.render_quality, data), title="Quality & Evaluation", url_path="quality-evaluation"),
        st.Page(partial(pages.render_how, data), title="How It Works", url_path="how-it-works"),
    ]
    page = st.navigation(navigation, position="top")
    page.run()


if __name__ == "__main__":
    main()
