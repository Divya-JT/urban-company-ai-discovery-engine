"""Urban Company AI Discovery Engine Streamlit entrypoint."""

from __future__ import annotations

from functools import partial

import streamlit as st

from dashboard import pages, ui
from dashboard.data import load_dashboard_data


st.set_page_config(
    page_title="Urban Company Discovery Engine",
    page_icon="UC",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def main() -> None:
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
