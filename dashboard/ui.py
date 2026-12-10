"""Shared visual language for the Urban Company research dashboard."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.data import DashboardData, missing_local_data
from dashboard.redact import mask_frame, mask_names


INK = "#172033"
MUTED = "#667085"
BLUE = "#1769E0"
TEAL = "#0F8B78"
ORANGE = "#C85A17"
PURPLE = "#7656C7"
PALE = "#F5F7FB"
LINE = "#E3E8F0"
GREY = "#98A2B3"


def inject_css() -> None:
    st.markdown(
        f"""
        <style>
        :root {{ --ink:{INK}; --muted:{MUTED}; --blue:{BLUE}; --line:{LINE}; --pale:{PALE}; }}
        html, body, [data-testid="stAppViewContainer"] {{ background:#ffffff; color:var(--ink); }}
        .block-container {{ max-width:1220px; padding-top:3.8rem; padding-bottom:4rem; }}
        h1 {{ color:var(--ink); font-size:2.55rem !important; letter-spacing:-.04em; line-height:1.1 !important; }}
        h2, h3 {{ color:var(--ink); letter-spacing:-.02em; }}
        [data-testid="stTopNav"] {{ border-bottom:1px solid var(--line); }}
        [data-testid="stTopNav"] a {{ font-weight:650; }}
        .eyebrow {{ color:var(--blue); font-size:.73rem; font-weight:800; letter-spacing:.12em; text-transform:uppercase; margin-bottom:.45rem; }}
        .subtitle {{ color:var(--muted); font-size:1.05rem; line-height:1.55; max-width:60rem; margin-bottom:1.25rem; }}
        .context-strip {{ background:var(--pale); border:1px solid var(--line); border-radius:12px; padding:.75rem 1rem; color:#475467; font-size:.88rem; }}
        .pending {{ background:#FFF8ED; border:1px solid #F3D7A2; border-radius:12px; padding:1rem 1.1rem; color:#7A4B08; margin:.75rem 0 1.2rem; }}
        .research-note {{ background:#F4F8FF; border-left:4px solid var(--blue); border-radius:4px; padding:.75rem 1rem; color:#344054; margin:.6rem 0 1.1rem; }}
        .quote-source {{ color:var(--muted); font-size:.78rem; margin-top:.35rem; }}
        .small-label {{ color:var(--muted); font-size:.78rem; text-transform:uppercase; letter-spacing:.08em; font-weight:750; }}
        [data-testid="stMetric"] {{ border:1px solid var(--line); border-radius:12px; padding:.85rem 1rem; background:#fff; }}
        [data-testid="stMetricValue"] {{ color:var(--ink); }}
        [data-testid="stDataFrame"] {{ border:1px solid var(--line); border-radius:10px; }}
        @media (max-width: 700px) {{ h1 {{ font-size:1.9rem !important; }} .block-container {{ padding-top:2.9rem; }} }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def header(data: DashboardData) -> None:
    st.markdown('<div class="eyebrow">Urban Company / Research workspace</div>', unsafe_allow_html=True)
    st.title("What prevents the next booking?")
    st.markdown(
        "A read-only discovery workspace for understanding barriers to another eligible booking "
        "within 90 days of a completed first booking.",
        unsafe_allow_html=False,
    )
    if missing_local_data():
        st.caption("No counts are shown: this copy of the project has no local data (see the notice above).")
        return
    run = data.rule_checkpoint
    eligible = int(run.get("eligible_record_count") or 0)
    processed = int(run.get("successfully_processed_count") or 0)
    disp = run.get("disposition_counts") or {}
    labelled = int(disp.get("pain_point") or 0)
    queue = int(disp.get("review_needed") or 0)
    st.markdown(
        f'<div class="context-strip">Eligible reviews: <b>{eligible:,}</b> · Processed by the local rules: <b>{processed:,}</b> '
        f'({data.rule_status.get("label", "Unknown")}) · With a service pain point: <b>{labelled:,}</b> (rule-based or Claude-reviewed, '
        f'not human-validated) · Human review queue: <b>{queue:,}</b> · '
        f'Accuracy: <b>{data.rule_status.get("validation_label", "Not validated")}</b> (not independently measured) · '
        "Public reviews describe perceptions, not actual 90-day retention.</div>",
        unsafe_allow_html=True,
    )


def status_warnings(data: DashboardData) -> None:
    """Problems that make results unusable; shown on every page."""
    absent = missing_local_data()
    if absent:
        st.warning(
            "**Local data not available.** This copy of the project contains no customer data: raw feedback, processed datasets, "
            "evaluation files, the withheld-ID list and the Claude-reviewed assignments are excluded from the public repository "
            "for privacy. The pages below therefore show no results, and any zero or empty value here is not a finding. "
            f"Missing: {', '.join(absent)}. See README, 'Data not included in this repository'."
        )
        return  # the rule-run checks below describe stored data, which this copy does not have
    for problem in data.rule_status.get("problems", []):
        st.warning(f"Rule-based results are not usable as they are. {problem}")


def page_title(eyebrow: str, title: str, subtitle: str) -> None:
    st.markdown(f'<div class="eyebrow">{eyebrow}</div>', unsafe_allow_html=True)
    st.header(title)
    st.markdown(f'<div class="subtitle">{subtitle}</div>', unsafe_allow_html=True)


def pending(message: str, *, title: str = "Analysis pending") -> None:
    st.markdown(
        f'<div class="pending"><b>{title}</b><br>{message}</div>',
        unsafe_allow_html=True,
    )


def research_note(message: str) -> None:
    st.markdown(f'<div class="research-note">{message}</div>', unsafe_allow_html=True)


def chart_bar(
    frame: pd.DataFrame,
    *,
    x: str,
    y: str,
    title: str = "",
    color: str = BLUE,
    horizontal: bool = False,
    height: int = 320,
) -> None:
    if frame.empty:
        st.caption("No data is available for this view.")
        return
    if horizontal:
        chart = px.bar(frame, x=x, y=y, orientation="h", text=x, title=title, color_discrete_sequence=[color])
    else:
        chart = px.bar(frame, x=x, y=y, text=y, title=title, color_discrete_sequence=[color])
    chart.update_layout(
        height=height,
        margin=dict(l=10, r=10, t=45 if title else 12, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=INK),
        showlegend=False,
    )
    chart.update_xaxes(showgrid=False, zeroline=False)
    chart.update_yaxes(showgrid=False, zeroline=False)
    st.plotly_chart(chart, width="stretch", config={"displayModeBar": False})


def chart_donut(frame: pd.DataFrame, *, names: str, values: str, title: str) -> None:
    if frame.empty:
        st.caption("No data is available for this view.")
        return
    chart = px.pie(frame, names=names, values=values, hole=.62, title=title,
                   color_discrete_sequence=[BLUE, TEAL, ORANGE, PURPLE, GREY])
    chart.update_layout(
        height=300,
        margin=dict(l=10, r=10, t=45, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        font=dict(color=INK),
        legend=dict(orientation="h", y=-.08),
    )
    st.plotly_chart(chart, width="stretch", config={"displayModeBar": False})


def quote_card(text: str, *, evidence_id: str, source: str, label: str = "Source evidence") -> None:
    with st.container(border=True):
        st.markdown(f'<div class="small-label">{mask_names(label)}</div>', unsafe_allow_html=True)
        st.write(f'"{mask_names(text)}"')
        st.markdown(
            f'<div class="quote-source">{source} · <code>{evidence_id}</code></div>',
            unsafe_allow_html=True,
        )


def evidence_table(frame: pd.DataFrame, *, limit: int = 100) -> None:
    if frame.empty:
        st.info("No matching evidence.")
        return
    columns = [
        column
        for column in ("evidence_id", "source", "rating", "text_masked", "match_terms")
        if column in frame.columns
    ]
    st.dataframe(mask_frame(frame[columns].head(limit)), width="stretch", hide_index=True, height=430)


def status_label(status: str) -> str:
    labels = {
        "success": "Success",
        "error": "Failed",
        "not_evaluated": "Not evaluated",
        "mocked": "Mocked",
    }
    return labels.get(str(status), str(status).replace("_", " ").title())


def safe_value(value: Any, fallback: str = "Unavailable") -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return fallback
    text = str(value).strip()
    return text or fallback
