"""Page renderers for the Urban Company research dashboard.

Every number comes from the stored local rule-based run (data/processed/classification_rule_based/) and the
files it was built from. Nothing here calls a model or an API.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import pandas as pd
import streamlit as st

from dashboard.data import (
    ASSIGNMENT_COLUMN,
    OPPORTUNITY_SCORE_WEIGHTS,
    REVIEWED_COLUMN,
    DashboardData,
    category_assignment_table,
    classification_reconciliation,
    disposition_table,
    keyword_export_summary,
    labels_per_classified_record,
    missing_local_data,
    processed_evidence,
    status_counts,
    evaluation_frame,
    final_labels,
    non_service_categories,
    service_categories,
    indexed_rows,
    input_by_file,
    local_evidence_search,
    opportunity_scores,
    rating_counts,
    rule_breakdown,
    rule_examples,
    search_reviews,
    source_counts,
    unresolved_by_rating,
    unresolved_reasons,
    verified_excerpt,
)
from dashboard import ui
from dashboard.redact import mask_frame, mask_names


RULE_CAUTION = (
    "Counts are records with the pain point, from the local rules (rule-based predictions) or from Claude-reviewed assignments on reviews the "
    "rules left unresolved (not human-validated). Both are not independently validated, not customer prevalence, and show no cause. "
    "A review can have several pain points. Reviews in the human review queue are not counted."
)
DISPOSITION_MEANING = {
    "pain_point": "At least one service pain point, each traced to a rule and its exact wording, or to a Claude-reviewed excerpt.",
    "company_policy_concern": "Only a company-policy or worker-treatment concern; kept out of the service pain-point totals.",
    "general_dissatisfaction": "A short complaint that names no specific problem.",
    "feature_request": "Asks for a service, option or change.",
    "positive_feedback": "Praise or satisfaction.",
    "neutral_feedback": "'ok', 'average', 'fine'.",
    "off_topic": "Not about the customer's own experience (a partner's own account, a job, another kind of app).",
    "no_text": "No letters or digits.",
    "review_needed": "Human review queue: unclear text, text that contradicts its rating, or sensitive remarks. Not classified.",
    "failed": "Could not be processed.",
}

SEARCH_LENSES = {
    "Scheduling and availability": ["reschedule", "late", "booked", "availability", "slot", "delay"],
    "Service quality and conduct": ["poor", "quality", "unprofessional", "damage", "stain", "bad service"],
    "Charges and value": ["charge", "money", "price", "cost", "expensive", "refund"],
    "Support and recovery": ["support", "help", "complaint", "refund", "customer care", "resolution"],
    "Repeat or non-return language": ["again", "never", "recommend", "booking again", "switch", "return"],
}

# The one vocabulary used on every page: (label, checkpoint key, meaning).
RESULT_MEANING = [
    ("Classified", "classified", "The rules assigned at least one pain point and cite the exact wording that matched."),
    ("Ambiguous", "ambiguous", "Rule evidence was contradictory, conditional or too generic, so no pain point was assigned."),
    ("No matching rule", "unmatched", "No rule found usable evidence. Many of these reviews are positive or off-topic; some hold complaints "
                                      "the rules don't recognise. They are not placed in any pain point."),
    ("Failed", "failed", "The rule engine could not evaluate the review, so it has no result."),
]
TERMS = (
    "**Eligible**: passed the privacy check, published {window}, and not a golden-set record. "
    "**Processed**: the rule engine evaluated the review and stored one result for it. Processed does not mean a pain point was found. "
    "**Disposition**: every processed review has exactly one, from the rules or, where the rules left it unresolved, from a Claude-reviewed "
    "assignment (not human-validated); unclear reviews stay in the human review queue."
)


def _disposition_table(data: DashboardData) -> pd.DataFrame:
    table = disposition_table(data)
    if not table.empty:
        table["What it means"] = table["Disposition"].map(DISPOSITION_MEANING)
        table["Disposition"] = table["Disposition"].str.replace("_", " ").str.capitalize()
    return table


def _source_name(source: Any) -> str:
    return str(source).replace("_", " ").title()


def _count(data: DashboardData, key: str) -> int:
    return int(data.rule_checkpoint.get(key) or 0)


def _window(data: DashboardData) -> str:
    return " to ".join(data.corpus_scope.date_window) if data.corpus_scope else "within the agreed window"


def _terms(data: DashboardData) -> None:
    st.markdown(TERMS.format(window=_window(data)))


def _result_table(data: DashboardData) -> pd.DataFrame:
    """The four possible results of a processed review, with counts and their share of processed reviews."""
    processed = _count(data, "successfully_processed_count")
    rows = []
    for label, key, meaning in RESULT_MEANING:
        n = _count(data, f"{key}_count")
        rows.append([label, f"{n:,}", f"{n / processed:.1%}" if processed else "-", meaning])
    return pd.DataFrame(rows, columns=["Result", "Reviews", "Share of processed", "What it means"])


def _reconciliation_table(data: DashboardData) -> pd.DataFrame:
    """Prepared = eligible + outside the window + withheld + held for privacy review + excluded, for each input."""
    rows = []
    for name, item in (data.rule_audit.get("reconciliation") or {}).items():
        rows.append([name.replace("_", " "), item.get("prepared", 0), item.get("eligible", 0), item.get("eligible_outside_window", 0),
                     item.get("withheld", 0), item.get("requires_manual_review", 0), item.get("excluded", 0)])
    if rows:
        rows.append(["total", *[sum(r[i] for r in rows) for i in range(1, 7)]])
    return pd.DataFrame(rows, columns=["Input", "Prepared", "Eligible", "Outside the date window", "Withheld (golden set)", "Held for privacy review", "Excluded"])


LOCAL_DATA_MESSAGE = ("This copy of the project has no local data. The private research data (customer reviews, processed results and "
                      "evaluation files) is not included in the public repository, so this page has nothing to show. An empty page here "
                      "means the data is unavailable, not that a result is zero. See README, 'Data not included in this repository'.")


def _without_local_data() -> bool:
    """True, after saying so plainly, when the private local data is absent (a clean clone of the public repository)."""
    if not missing_local_data():
        return False
    ui.pending(LOCAL_DATA_MESSAGE, title="Local data not available")
    return True


def _rule_status_note(data: DashboardData) -> bool:
    """True when stored rule-based results can be shown."""
    if data.rule_rows and data.rule_checkpoint:
        return True
    if missing_local_data():
        ui.pending(LOCAL_DATA_MESSAGE, title="Local data not available")
    else:
        ui.pending("No rule-based results are stored yet. Run: python -m pipeline.run_rule_classification", title="Not run yet")
    return False


def _rule_example_cards(data: DashboardData, category: str, limit: int = 3) -> None:
    examples = rule_examples(data, category, limit)
    for item in examples:
        ui.quote_card(item["excerpt"], evidence_id=item["evidence_id"], source=_source_name(item["source"]),
                      label=f"{item['rule_id']} matched “{item['matched_phrase']}”")
    if not examples:
        st.caption("No privacy-safe example is available.")


def _classification_overview(data: DashboardData) -> None:
    """Section A: the rule status of every in-scope record, counted from the output rows."""
    status = status_counts(data)
    cards = st.columns(4)
    cards[0].metric("In-scope records", f"{len(data.rule_rows):,}", help="Every privacy-eligible review in the window, golden set withheld; each processed once.")
    cards[1].metric("Classified", f"{status['classified']:,}", help="The rules assigned at least one category, citing the exact wording.")
    cards[2].metric("Ambiguous", f"{status['ambiguous']:,}", help="Rule evidence was contradictory, conditional or too generic; no category assigned.")
    cards[3].metric("Unmatched", f"{status['unmatched']:,}", help="No rule found usable evidence; no category assigned.")
    if status["failed"]:
        st.warning(f"{status['failed']:,} records failed.")
    st.caption(
        f"Source: data/processed/classification_rule_based/full_corpus_classifications.jsonl (field classification_status), rules "
        f"{(data.rule_checkpoint.get('run_identity') or {}).get('rule_version', '?')}. Rule outcomes only: Claude-reviewed assignments "
        "do not change these four numbers."
    )


def _category_assignments(data: DashboardData) -> None:
    """Section B: record-to-category assignments by the rules, all nine categories."""
    table = category_assignment_table(data)
    status = status_counts(data)
    multi = int((labels_per_classified_record(data).query("`Categories on the record` >= 2")["Classified records"]).sum())
    st.dataframe(table.drop(columns=["Key"]), width="stretch", hide_index=True)
    st.caption(
        f"Each number is the count of in-scope records the rules assigned to that category. A record can carry several categories: the "
        f"{int(table[ASSIGNMENT_COLUMN].sum()):,} assignments fall on {status['classified']:,} classified records, {multi:,} of them with two or more. "
        "So the categories do not add up to the classified total, and the shares add up to more than 100%. Company policy is listed but is not a "
        "service pain point. The Claude-reviewed column counts labels Claude gave to records the rules left ambiguous or unmatched; it is not "
        "human-validated and is not included in the rule-based counts. Rule-based labels are predictions: accuracy has not been measured."
    )


def _reconciliation(data: DashboardData) -> None:
    table = classification_reconciliation(data)
    if table["Match"].all():
        st.success(f"All {len(table)} classification counts shown on this dashboard match the run summary.")
    else:
        st.error("Some counts differ from the run summary: " + ", ".join(table.loc[~table["Match"], "Count"]))
    st.dataframe(table, width="stretch", hide_index=True)
    st.caption("Recomputed from full_corpus_classifications.jsonl on every load and set against full_corpus_classification_checkpoint.json.")


def _evidence_inspection(data: DashboardData) -> None:
    """Section C: processed records with masked excerpts, Evidence IDs, sources, rule IDs, disposition and status."""
    categories = {item["name"]: key for key, item in data.rule_categories.items()}
    filters = st.columns(3)
    category_name = filters[0].selectbox("Rule-based category", ["Any (no category filter)", *categories])
    status = filters[1].selectbox("Rule status", ["Any", *[s for s in ("classified", "ambiguous", "unmatched") if status_counts(data)[s]]])
    sources = sorted({str(row.get("source")) for row in data.rule_rows})
    source = filters[2].selectbox("Source", ["Any", *sources], format_func=lambda s: s if s == "Any" else _source_label(s))
    category = categories.get(category_name)
    total, frame = processed_evidence(data, category=category, status=None if status == "Any" else status,
                                      source=None if source == "Any" else source, limit=200)
    st.caption(f"{total:,} processed records match; the first {min(total, 200):,} in Evidence ID order are shown (not picked for effect).")
    if frame.empty:
        st.info("No processed record matches these filters.")
        return
    st.dataframe(mask_frame(frame), width="stretch", hide_index=True, height=420)
    st.caption(
        "Masked text that passed the privacy check, with likely names hidden on screen. Matched rule IDs: rules whose wording matched; an outcome "
        "in brackets (negated, hypothetical, weak evidence, contradicts) means the match did not assign the category. Dataset: how the raw file "
        "was obtained; Claude-collected records are included."
    )


KEYWORD_EXPORT_NOTE = (
    "**Historical export, not a current finding.** `data/export/customer_themes.json` was written on 26 November 2026 by "
    "`run_final_text_analysis.py`, before the rule-based classification. It differs from the current results in both scope and method:\n"
    "- **Scope:** privacy-safe customer reviews of **all publication dates** from the prepared file as it stood on 23 November 2026 "
    "(10,966 reviews; Google Play, App Store and Trustpilot). It does **not** use the {in_scope:,} in-scope records, includes reviews published "
    "before the window and golden-set records, and has **no Claude-collected records** (collected 28 November).\n"
    "- **Method:** a review counts for a theme if its text contains any one of 12–16 keywords anywhere, with no context, negation or word "
    "boundaries (\"app\" also matches \"happy\"). Matches include praise.\n"
    "- **Overlap:** a review can count under several themes. The six counts add up to {total:,} but cover {unique:,} unique reviews; "
    "{overlap_in_scope:,} of them are in the current classification scope.\n"
    "- The counts below are exactly as stored in the export. They have **not** been recomputed: the prepared data was rebuilt on "
    "2 December 2026, so a rerun would give different numbers. They are leads, not validated prevalence, not opportunity scores, "
    "and not comparable with the rule-based category assignments."
)


def _keyword_themes(data: DashboardData) -> None:
    """Section D: the historical exploratory keyword export, kept apart from the current classification results."""
    if not data.themes:
        st.caption("The historical keyword export is not available.")
        return
    summary = keyword_export_summary(data)
    st.markdown(KEYWORD_EXPORT_NOTE.format(in_scope=len(data.rule_rows), total=summary["sum_of_theme_counts"], unique=summary["unique_reviews"],
                                           overlap_in_scope=summary["unique_reviews_in_classification_scope"]))
    st.dataframe(pd.DataFrame([{"Historical keyword theme (26 Nov 2026)": t.get("theme_name", "Unnamed"),
                                "Reviews containing a keyword (as stored)": t.get("supporting_review_count", 0)} for t in data.themes]),
                 width="stretch", hide_index=True)
    st.caption("Unique reviews in the export by source: " + ", ".join(f"{_source_label(k)} {v:,}" for k, v in summary["unique_reviews_by_source"].items()) + ".")


def _approach_rows(data: DashboardData) -> list[list[str]]:
    """The two classification approaches and what exists for each."""
    run = data.rule_checkpoint
    history = " · ".join(f"{item['folder']}: {item['successful']:,} of {item['eligible']:,}" for item in data.historical_runs) or "none"
    return [
        ["Local rule-based (used for every result)", data.rule_status.get("label", "Unknown"),
         f"{_count(data, 'successfully_processed_count'):,} of {_count(data, 'eligible_record_count'):,} eligible reviews processed; "
         f"{run.get('external_api_calls', 'unknown')} external API calls",
         "data/processed/classification_rule_based/"],
        ["API-based (LLM) classification", "Not run over the agreed scope; retired",
         f"Code kept in pipeline/ and locked. Earlier partial attempts, history only: {history}; golden set "
         f"{data.successful_count} of {data.eligible_count}. No API result is used anywhere on this dashboard.",
         "data/processed/full_corpus_classification*/ · data/evaluation/ai_*"],
    ]


def pipeline_status_rows(data: DashboardData) -> pd.DataFrame:
    """Status of every pipeline stage, computed from local artifacts only."""
    run, audit = data.rule_checkpoint, data.rule_audit
    totals = _reconciliation_table(data)
    total = totals.set_index("Input").loc["total"] if not totals.empty else {}
    audit_ok = bool(audit) and not audit.get("problems") and not audit.get("checkpoint_differences")
    rows = [
        ["1. Prepare and mask the evidence", "Complete" if _count(data, "prepared_record_count") else "Missing",
         f"{_count(data, 'prepared_record_count'):,} prepared records (canonical corpus and supplements)", "data/processed/"],
        ["2. Privacy check and scope", "Complete" if len(total) else "Unavailable",
         (f"{int(total['Eligible']):,} eligible · {int(total['Outside the date window']):,} outside the window · {int(total['Withheld (golden set)']):,} withheld · "
          f"{int(total['Held for privacy review']):,} held for privacy · {int(total['Excluded']):,} excluded") if len(total) else "-",
         "privacy manifests, config.yaml"],
        ["3. Rule-based classification", data.rule_status.get("label", "Unknown"),
         f"{_count(data, 'successfully_processed_count'):,} of {_count(data, 'eligible_record_count'):,} processed · {_count(data, 'classified_count'):,} with a rule-based label · "
         f"{_count(data, 'failed_count'):,} failed",
         "classification_rule_based/"],
        ["3b. Claude-reviewed assignments", "Applied (not human-validated)",
         f"{int((run.get('reviewed_assignments') or {}).get('applied') or 0):,} records the rules left unresolved, each with verified excerpts · "
         f"{int(run.get('human_review_queue_count') or 0):,} left in the human review queue",
         "classification_reviewed_assignments.csv"],
        ["4. Integrity audit", "Passed" if audit_ok else "Problems found" if audit else "Not run", "Recomputed from the files on every load", "pipeline/audit_rule_outputs.py"],
        ["5. Accuracy of the rules", "Not measured", "No independent labelled sample exists; the golden set is a development check only", "Quality & Evaluation page"],
        ["6. Opportunity areas", "Hypotheses — not scored or ranked", "Unvalidated evidence indicator only; validated scoring needs label accuracy and booking data", "Opportunity Areas page"],
        ["API-based classification", "Not run over the agreed scope; retired", "Earlier partial attempts are history only", "data/processed/full_corpus_classification*/"],
    ]
    return pd.DataFrame(rows, columns=["Stage", "Status", "Evidence", "Source"])


def _source_table(data: DashboardData) -> pd.DataFrame:
    """Processed reviews per source, with how each source's raw file was obtained (Claude-collected records named as such)."""
    sources = source_counts(data)
    if sources.empty:
        return pd.DataFrame(columns=["Source", "Dataset", "Processed reviews"])
    return pd.DataFrame({"Source": sources["source"].map(_source_label), "Dataset": sources["dataset"], "Processed reviews": sources["count"]})


def _render_source_and_rating(data: DashboardData) -> None:
    left, right = st.columns(2)
    with left:
        sources = _source_table(data)
        ui.chart_bar(sources.rename(columns={"Source": "source", "Processed reviews": "count"}), x="source", y="count",
                     title="Processed reviews by source", horizontal=True)
        st.dataframe(sources, width="stretch", hide_index=True)
    with right:
        ratings = rating_counts(data)
        if not ratings.empty:
            ratings["rating"] = ratings["rating"].astype(int).astype(str)
        ui.chart_bar(ratings, x="rating", y="count", title="Star ratings of the processed reviews", color=ui.TEAL)


def render_overview(data: DashboardData) -> None:
    ui.header(data)  # the introduction appears on this page only
    ui.page_title(
        "Key findings / overview",
        "Start with the evidence base, not a retention claim.",
        "Every eligible review is processed locally by fixed rules, with no AI model and no API, and gets one disposition. Reviews the rules left "
        "unresolved were read and assigned by Claude (not human-validated); unclear ones stay in a human review queue. Accuracy has not been measured.",
    )
    if _without_local_data():
        return
    if not _rule_status_note(data):
        return
    st.markdown("#### A. Classification overview (rule-based)")
    _classification_overview(data)
    st.markdown("#### B. Rule-based category assignments")
    _category_assignments(data)

    disp = data.rule_checkpoint.get("disposition_counts") or {}
    other = sum(v for k, v in disp.items() if k not in ("pain_point", "company_policy_concern", "review_needed"))
    st.markdown("#### Final disposition of every record (rules, then Claude-reviewed assignments for unresolved records)")
    cards = st.columns(4)
    cards[0].metric("Service pain point", f"{int(disp.get('pain_point') or 0):,}", help="Records with at least one service pain point (rule-based or Claude-reviewed).")
    cards[1].metric("Company policy", f"{int(disp.get('company_policy_concern') or 0):,}", help="Only a company-policy concern; not a service pain point.")
    cards[2].metric("Other dispositions", f"{other:,}", help="Praise, requests, neutral, off-topic, short general complaints, no text.")
    cards[3].metric("Human review queue", f"{int(disp.get('review_needed') or 0):,}", help="Unclear or sensitive; not classified.")
    st.caption("Dispositions include Claude-reviewed assignments (not human-validated) on records the rules left unresolved; the rule-based "
               "counts in A and B do not.")
    _terms(data)

    ui.research_note(
        "Research question: what prevents customers from making another eligible booking within 90 days "
        "of completing their first eligible booking? Public reviews can surface barriers and language around intent; "
        "they cannot calculate the actual repeat-booking rate."
    )

    tab_now, tab_corpus, tab_contract = st.tabs(["Results", "Data included", "Evidence rules"])
    with tab_now:
        st.markdown("#### Disposition of every processed review (one each)")
        st.dataframe(_disposition_table(data), width="stretch", hide_index=True)
        st.markdown("#### Reconciliation with the stored run")
        _reconciliation(data)
        st.markdown("#### Pipeline status (computed from local artifacts)")
        st.dataframe(pipeline_status_rows(data), width="stretch", hide_index=True)
    with tab_corpus:
        st.markdown("#### Classification input by raw file")
        files = input_by_file(data)
        if files.empty:
            st.caption("No stored rule-based results to trace.")
        else:
            st.dataframe(files, width="stretch", hide_index=True)
            st.caption(
                "Traced by Evidence ID from the stored results to the prepared file and its raw source. The supplied platform exports and the "
                "Claude-collected recent feedback are both in the input; the Claude-collected rows are those in the folder "
                "complaints_consumercomplaints_in. Claude's App Store product-page reviews and its other complaints were published before the window "
                "or held for privacy, so they are not in the input."
            )
        if data.rule_audit.get("reconciliation"):
            st.markdown("#### From prepared records to eligible reviews")
            st.dataframe(_reconciliation_table(data), width="stretch", hide_index=True)
            st.caption(
                f"Window: {_window(data)}. Withheld: the golden-set records, kept out of the corpus run by Evidence ID (withheld_evidence_ids.yaml). "
                "Held for privacy review: text that may still identify a person; it is not processed. Excluded: web pages that are not reviews, and review 8."
            )
        _render_source_and_rating(data)
    with tab_contract:
        st.markdown("#### Evidence rules")
        st.write(
            "Counts on this dashboard are computed from the local artifacts. Rule-based labels are predictions. Quotes come from masked text that passed "
            "the privacy gate and are linked to Evidence IDs and rule IDs. Likely personal names are also hidden on screen, but that masking is "
            "heuristic: a name in an unusual form can still appear."
        )
        st.markdown("#### Scope guardrails")
        st.write(
            "This is a product-discovery tool. It does not calculate actual 90-day retention, identify individual churners, "
            "or infer repeat behaviour from sentiment, star rating, or complaint language alone."
        )


RULE_COUNT_COLUMNS = ["Rule ID", "What it finds", "Reviews"]


def category_rule_counts(data: DashboardData) -> list[dict[str, Any]]:
    """For each category of the rules file: its rule-based count, its Claude-reviewed count and the reviews each supporting rule found."""
    result = []
    for category, item in data.rule_categories.items():
        counts = (data.rule_checkpoint.get("per_category") or {}).get(category, {})
        reviewed = sum(category in (row.get("reviewed_categories") or ()) for row in data.rule_rows)
        rule_counts = Counter(
            e["rule_id"] for row in data.rule_rows if category in (row.get("categories") or ())
            for e in {e["rule_id"]: e for e in row.get("evidence") or () if e.get("category") == category and e.get("outcome") == "supports"}.values()
        )
        result.append({"key": category, "name": item["name"], "classified": int(counts.get("classified") or 0), "reviewed": reviewed,
                       "rules": [[k, data.rule_descriptions.get(k, "Not in the current rules"), v] for k, v in sorted(rule_counts.items())]})
    return result


def render_pain_points(data: DashboardData) -> None:
    ui.page_title(
        "Customer pain points",
        "What could make another booking harder?",
        f"{len(data.rule_categories)} rule-based categories ({len(service_categories(data))} service pain points and company policy), from local "
        "rules: each match names its rule and exact wording. Claude-reviewed assignments (not human-validated) are shown separately.",
    )
    if _without_local_data():
        return
    if _rule_status_note(data):
        st.markdown("#### Rule-based category assignments")
        st.caption(RULE_CAUTION)
        table = category_assignment_table(data)
        service = table[table["Type"] == "Service pain point"]
        ui.chart_bar(service[["Category", ASSIGNMENT_COLUMN]].iloc[::-1], x=ASSIGNMENT_COLUMN, y="Category",
                     title="Rule-based assignments per service pain point (Claude-reviewed labels not included)", horizontal=True, color=ui.ORANGE)
        _category_assignments(data)
        st.caption(
            "Categories are listed in the fixed order of the rules file, not by importance. Their counts are not comparable as sizes of problems: "
            "the rules find some topics more easily than others, and their error rates are unknown."
        )
        st.markdown("#### Which rules found each category")
        for item in category_rule_counts(data):
            with st.expander(f"{item['name']} — {item['classified']:,} rule-based; separately {item['reviewed']:,} Claude-reviewed"):
                st.caption("Which rules found these reviews. Error rate unknown.")
                if item["rules"]:
                    st.dataframe(pd.DataFrame(item["rules"], columns=RULE_COUNT_COLUMNS), width="stretch", hide_index=True)
                _rule_example_cards(data, item["key"])
        st.caption("Examples are the first matching reviews in Evidence ID order, from the privacy-safe set; they are not picked for effect.")
        st.markdown("#### Evidence inspection")
        _evidence_inspection(data)

    st.markdown("#### Evidence search")
    st.caption(
        f"Searches the {len(data.safe_reviews):,} privacy-safe reviews of the canonical corpus (all publication dates) by keyword. "
        "It does not classify reviews or confirm customer pain points."
    )
    lens = st.selectbox("Evidence search lens", list(SEARCH_LENSES))
    matches = local_evidence_search(data, SEARCH_LENSES[lens], limit=25)
    all_matches = local_evidence_search(data, SEARCH_LENSES[lens], limit=len(data.safe_reviews))
    st.metric("Keyword-matched safe reviews", f"{len(all_matches):,}")
    ui.evidence_table(matches)

    st.divider()
    st.markdown("#### Historical exploratory keyword analysis (not current findings)")
    st.caption("A separate, older analysis with a different dataset scope and method. Nothing in it feeds the counts above.")
    with st.expander("Show the historical keyword export (26 Nov 2026)"):
        _keyword_themes(data)


STATUS_ICON = {"answered": "Answered", "partially answered": "Partially answered", "unavailable": "Unavailable"}


DISCOVERY_SOURCES = {  # display name, how the dataset was obtained
    "google_play": ("Google Play", "Supplied"), "apple_store": ("Apple App Store", "Supplied"), "trustpilot": ("Trustpilot", "Supplied"),
    "mouthshut_page_extract": ("MouthShut (from the supplied page crawl)", "Supplied"),
    "consumercomplaints_in": ("ConsumerComplaints.in", "Claude-collected"), "apple_store_web": ("App Store product page", "Claude-collected"),
}


def _source_label(source: str) -> str:
    return DISCOVERY_SOURCES.get(source, (_source_name(source), ""))[0]


def _discovery_scope(scope: dict[str, Any]) -> None:
    claude = scope.get("claude_collected") or {}
    excluded = scope.get("exclusions_before_input") or {}
    cards = st.columns(4)
    cards[0].metric("Reviews used for the answers", f"{int(scope.get('records_used_for_answers') or 0):,}")
    cards[1].metric("Processed reviews in the input", f"{int(scope.get('input_records') or 0):,}")
    cards[2].metric("Human review queue (set aside)", f"{int(scope.get('human_review_queue_set_aside') or 0):,}")
    cards[3].metric("Claude-collected: used / in input", f"{int(claude.get('used_for_answers') or 0):,} / {int(claude.get('in_input') or 0):,}")
    used = scope.get("used_by_source") or {}
    st.dataframe(pd.DataFrame([{"Source": _source_label(k), "Dataset": DISCOVERY_SOURCES.get(k, ("", "Unknown"))[1], "In the input": v,
                                "Used for the answers": used.get(k, 0)} for k, v in (scope.get("by_source") or {}).items()]),
                 width="stretch", hide_index=True)
    window = scope.get("window") or []
    st.caption(
        f"Window {' to '.join(window)}. Reviews in the input were published {' to '.join(scope.get('input_published_range') or [])}; reviews used for the "
        f"answers {' to '.join(scope.get('used_published_range') or [])}. Not in the input at all: records held for privacy review "
        f"({(excluded.get('privacy_excluded') or {}).get('requires_manual_review', 0)}), excluded records ({(excluded.get('privacy_excluded') or {}).get('excluded', 0)}), "
        f"eligible records outside the window ({sum((excluded.get('not_in_date_window') or {}).values()):,}) and golden-set records "
        f"({(excluded.get('withheld') or {}).get('found_and_removed', 0)})."
    )
    st.markdown("**Claude-collected recent feedback**")
    st.dataframe(pd.DataFrame([
        ["Collected (collection logs)", sum((claude.get("collected_per_collection_logs") or {}).values()), ", ".join(f"{k} {v}" for k, v in (claude.get("collected_per_collection_logs") or {}).items())],
        ["Prepared", claude.get("prepared", 0), ", ".join(f"{_source_label(k)} {v}" for k, v in (claude.get("prepared_by_source") or {}).items())],
        ["Not in the input", claude.get("not_in_input_total", 0), "reasons below"],
        *[[f"  – {_source_label(key.split(': ', 1)[0])}", n, key.split(": ", 1)[-1]] for key, n in (claude.get("not_in_input") or {}).items()],
        ["In the input", claude.get("in_input", 0), f"published {' to '.join(claude.get('input_published_range') or [])}"],
        ["In the input but set aside", len(claude.get("in_input_but_set_aside") or {}), ", ".join(f"{k[:11]} ({v})" for k, v in (claude.get("in_input_but_set_aside") or {}).items())],
        ["Used for the answers", claude.get("used_for_answers", 0), f"published {' to '.join(claude.get('used_published_range') or [])}"],
        ["Matched by at least one finding", claude.get("matched_by_at_least_one_finding", 0), ""],
        ["Cited as an excerpt", claude.get("cited_as_an_excerpt", 0), ""],
    ], columns=["Stage", "Records", "Detail"]), width="stretch", hide_index=True)


def _discovery_answer(item: dict[str, Any]) -> None:
    st.markdown(f"**Answer.** {item['synthesis']}")
    st.caption(f"Status: {STATUS_ICON.get(item['status'], item['status'])}. {item.get('status_basis', '')}")
    findings = item.get("findings") or []
    if findings:
        st.markdown("**Findings** (reviews whose text matches the finding; a review can match several)")
        st.dataframe(pd.DataFrame([{
            "Finding": f["title"], "Reviews": f["records"], "Share of reviews used": f"{f['share_of_records_used']:.1%}",
            "1-2 stars": f["rating"].get("1-2 stars", 0), "3 stars": f["rating"].get("3 stars", 0), "4-5 stars": f["rating"].get("4-5 stars", 0),
            "Sources": ", ".join(f"{_source_name(k)} {v}" for k, v in f["sources"].items()),
            **({"Where it recurs (not prevalence)": ", ".join(f"{k}: {v}" for k, v in f["recurrence"].items())} if "recurrence" in f else {}),
        } for f in findings]), width="stretch", hide_index=True)
    if item.get("comparison"):
        st.markdown("**Comparison of the stated groups** (what each group's reviews mention; statements, not verified bookings)")
        st.dataframe(pd.DataFrame(item["comparison"]), width="stretch", hide_index=True)
    dims = item.get("dimensions")
    if dims:
        for field_name, table in dims["recorded_fields"].items():
            st.markdown(f"**By {field_name}** (recorded field)")
            st.dataframe(pd.DataFrame(table).fillna(0).astype(int), width="stretch")
        tentative = dims["tentative_text_derived"]
        st.markdown("**By service category** (tentative: inferred from words in the review)")
        st.dataframe(pd.DataFrame(tentative["service category (words in the review; tentative)"]).fillna(0).astype(int), width="stretch")
        st.markdown("**Unavailable comparisons**")
        st.dataframe(pd.DataFrame([{"Dimension": k, "Why unavailable": v} for k, v in dims["unavailable"].items()]), width="stretch", hide_index=True)
        st.caption(
            f"Tentative text cues, shown only as counts and never compared: city named in {tentative['city named in the text (tentative; not compared)']:,} reviews; "
            + ", ".join(f"{k} {v:,}" for k, v in tentative["household cues in the text (tentative; not compared)"].items())
            + f"; acquisition wording in {tentative['acquisition cues in the text (tentative; not compared)']:,}."
        )
    evidence = item.get("evidence") or []
    if evidence:
        st.markdown("**Evidence** (masked excerpts; Evidence IDs trace to the stored run)")
        st.dataframe(mask_frame(pd.DataFrame([{
            "Finding": e["finding"], "Excerpt": e["excerpt"], "Evidence ID": e["evidence_id"], "Source": _source_name(e["source"]),
            "Rating": e["rating"], "Published": e["published"], "Pain points": ", ".join(e["labels"]) or "none", "Decided by": e["label_source"],
        } for e in evidence])), width="stretch", hide_index=True)
    st.markdown("**Limitations:** " + " ".join(item.get("limitations") or []))
    st.markdown("**Data that would answer it fully:** " + " ".join(item.get("data_needed") or []))


def render_questions(data: DashboardData) -> None:
    ui.page_title(
        "Discovery questions",
        "What the collected reviews say about booking again.",
        "Each answer is built locally from the collected reviews: evidence is retrieved by explicit text signals and stored pain-point labels, "
        "counted, and shown with masked excerpts. Exploratory: not validated, not representative of all customers, not causal, and no review "
        "shows whether a customer actually booked again.",
    )
    if _without_local_data():
        return
    if not _rule_status_note(data):
        return
    from pipeline.discovery_questions import cached_answers

    result = cached_answers()
    st.markdown("#### Corpus used")
    _discovery_scope(result.get("scope") or {})
    st.markdown("#### The eight questions")
    st.dataframe(pd.DataFrame([{"Q": a["number"], "Question": a["question"], "Status": STATUS_ICON.get(a["status"], a["status"]),
                                "Reviews speaking to it": a.get("reviews_speaking_to_question", 0)} for a in result["answers"]]),
                 width="stretch", hide_index=True)
    st.caption(result["answers"][0].get("interpretation_note", "") if result["answers"] else "")
    for item in result["answers"]:
        with st.expander(f"Q{item['number']}. {item['question']} ({STATUS_ICON.get(item['status'], item['status'])})", expanded=item["number"] == 1):
            _discovery_answer(item)
    st.markdown("#### Survey and interview evidence (kept separate)")
    st.info("Not supplied yet. When added, survey and interview evidence will be shown here on its own and never pooled with review counts; "
            "the review-based answers above do not depend on it.")


def render_segments(data: DashboardData) -> None:
    ui.page_title(
        "Customer segments",
        "Understand feedback contexts without inventing customer personas.",
        "The reviews record where feedback was posted and the reviewer's star rating. They do not record who the customer is, so no customer segment is built here.",
    )
    if _without_local_data():
        return
    st.markdown("#### What the data can and can't segment by")
    st.dataframe(
        pd.DataFrame([
            ["Collection channel", "Available", "Where the review was posted; not who the customer is"],
            ["Star rating", "Available", "The reviewer's own rating; not loyalty or value"],
            ["Pain point", "Available (rule-based prediction)", "A topic in the text; not a customer group"],
            ["Demographics, household, income, tenure, booking history", "Not in the data", "Public reviews don't record them"],
            ["First-time or repeat customer, churn", "Not in the data", "Must not be inferred from complaints"],
        ], columns=["Dimension", "Availability", "What it tells us"]),
        width="stretch", hide_index=True,
    )
    st.markdown("#### Pain points by feedback context")
    if _rule_status_note(data):
        st.caption(RULE_CAUTION + " Differences between columns reflect who posts where and how many reviews each channel has.")
        st.markdown("**By collection channel** (reviews classified)")
        channels = rule_breakdown(data, "source")
        st.dataframe(channels.rename(columns={c: _source_label(c) for c in channels.columns if c != "Pain point"}), width="stretch", hide_index=True)
        st.caption("Rule-based assignments per channel; ConsumerComplaints.in is the Claude-collected recent feedback.")
        st.markdown("**By star rating** (reviews classified)")
        st.dataframe(rule_breakdown(data, "rating"), width="stretch", hide_index=True)

    st.markdown("#### Processed reviews by collection channel")
    sources = _source_table(data)
    if not sources.empty:
        ui.chart_donut(sources, names="Source", values="Processed reviews", title="Processed reviews by channel")
        st.dataframe(sources.rename(columns={"Source": "Channel"}), width="stretch", hide_index=True)
    else:
        st.info("No stored rule-based results are available.")


def render_opportunities(data: DashboardData) -> None:
    ui.page_title(
        "Opportunity areas",
        "Opportunity hypotheses, one per pain point.",
        "Each area is a product hypothesis, not a validated opportunity. No area is scored or ranked: the only evidence is rule-based "
        "predictions with unknown accuracy, from public reviews.",
    )
    if _without_local_data():
        return
    if not _rule_status_note(data):
        return
    per = data.rule_checkpoint.get("per_category") or {}
    areas = {o.get("theme_id"): o for o in data.opportunities}
    rows = opportunity_rows(data)
    st.markdown("#### Opportunity hypotheses and their evidence")
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption(
        f"Listed in the fixed order of the rules file, not by importance. Evidence source: the {_count(data, 'successfully_processed_count'):,} processed reviews "
        "of the stored rule-based run. Excluded: reviews with no matching rule or ambiguous results, golden-set records, records held for privacy review, "
        "and reviews outside the window. A review can count in several areas. Channels: the number of sources the classified reviews come from. "
        "Reviews classified is the rule-based assignment count of the pain point (the same numbers as Key Findings, section B); Claude-reviewed "
        "labels are not included."
    )
    st.caption(
        "Opportunity names and intervention ideas come from data/export/product_opportunities.json. That file's keyword-match counts and ranks "
        "belong to the historical keyword analysis and are neither shown nor used here."
    )
    st.markdown("#### What the evidence indicator is, and is not")
    st.markdown(EVIDENCE_INDICATOR_TEXT)
    st.markdown("#### Evidence still needed before scoring or ranking")
    st.markdown(EVIDENCE_NEEDED_TEXT)
    st.markdown("#### Opportunity areas")
    for category, row in zip(service_categories(data), rows):
        area = areas.get((per.get(category) or {}).get("theme_id")) or {}
        with st.expander(f"{row['Opportunity area']} — hypothesis; {row['Reviews classified']:,} reviews classified"):
            if area:
                st.markdown(f"**Intervention idea (hypothesis):** {area.get('proposed_product_intervention', '-')}")
                st.markdown(f"**Hoped-for outcome (untested):** {area.get('expected_customer_outcome', '-')}")
                st.markdown(f"**Metrics to consider:** {', '.join(area.get('relevant_success_metrics') or []) or '-'}")
            st.markdown("**Evidence (rule matches):**")
            _rule_example_cards(data, category, limit=2)


EVIDENCE_INDICATOR_TEXT = (
    f"**Evidence indicator = 100 × ({OPPORTUNITY_SCORE_WEIGHTS['reach_index']} × reach + {OPPORTUNITY_SCORE_WEIGHTS['low_rating_share']} × low-rating share)**, "
    "from 0 to 100.\n\n"
    "- **Reach**: reviews classified in this pain point, divided by the reviews classified in the largest pain point.\n"
    "- **Low-rating share**: of those reviews with a star rating, the share rated 1 or 2 stars (the reviewer's own rating, not a severity measure).\n"
    "- It summarises how much unvalidated review evidence an area has. It is **not** a validated opportunity score, a priority or an impact "
    "estimate, and it is not used to order the areas."
)
EVIDENCE_NEEDED_TEXT = (
    "1. **Accuracy of the rule labels**: a fresh random sample of processed reviews, labelled independently, to measure how often each pain point is right "
    "and how many complaints the rules miss.\n"
    "2. **Link to repeat booking**: Urban Company's own booking data (first booking, next booking within 90 days) for customers who report each problem. "
    "Public reviews cannot provide it.\n"
    "3. **Severity, feasibility and effort**: product and operations assessment of each intervention.\n\n"
    "Until then, the evidence indicator can only suggest which hypotheses to validate first."
)


def opportunity_rows(data: DashboardData) -> list[dict[str, Any]]:
    """One row per service pain point, in the fixed order of the rules file (not an order of importance)."""
    indicator = opportunity_scores(data)
    per = data.rule_checkpoint.get("per_category") or {}
    areas = {o.get("theme_id"): o for o in data.opportunities}
    rows = []
    for category in service_categories(data):  # company policy is not a service pain point
        item, theme = indicator[category], (per.get(category) or {}).get("theme_id")
        rows.append({
            "Opportunity area": (areas.get(theme) or {}).get("opportunity_name", data.rule_categories[category]["name"]),
            "Pain point": data.rule_categories[category]["name"],
            "Status": "Hypothesis — not validated",
            "Reviews classified": item["matched"],
            "Rated 1-2 stars": f"{item['low_rated']:,} of {item['rated']:,}",
            "Evidence indicator": item["score"],
            "Channels": item["sources"],
        })
    return rows


def render_ask(data: DashboardData) -> None:
    ui.page_title(
        "Ask the Engine",
        "Ask a research question and get the evidence queue.",
        "This local mode deliberately performs deterministic evidence retrieval only. It does not call any AI model or API, or turn a small hit list into a causal claim.",
    )
    if _without_local_data():
        return
    examples = list(SEARCH_LENSES) + ["Which sources are represented in the prepared corpus?"]
    with st.form("ask_form"):
        question = st.text_input("Research question", value=examples[0], max_chars=240)
        submitted = st.form_submit_button("Retrieve evidence", type="primary")
    if not submitted:
        st.info("Try a research question above. Results will show matched masked records and Evidence IDs.")
        return

    lowered = question.casefold()
    selected_lens = next((name for name in SEARCH_LENSES if name.casefold() in lowered), None)
    if selected_lens:
        terms = SEARCH_LENSES[selected_lens]
    else:
        terms = [token for token in re.findall(r"[a-z0-9]{4,}", lowered) if token not in {"what", "which", "does", "from", "with", "within"}]
    matches = local_evidence_search(data, terms, limit=30)
    all_matches = local_evidence_search(data, terms, limit=len(data.safe_reviews))
    gates = st.columns(4)
    gates[0].success("Scope\n\nResearch-only")
    gates[1].success(f"Evidence\n\n{len(all_matches):,} matches") if len(all_matches) >= 5 else gates[1].warning(f"Evidence\n\n{len(all_matches):,} matches")
    gates[2].success("Citations\n\nEvidence IDs")
    gates[3].success("Numbers\n\nComputed in code")
    ui.research_note(
        "Answer mode: deterministic keyword retrieval. A match is a lead for analysis, not proof of a repeat-booking barrier, "
        "cause, or population rate."
    )
    st.metric("Matched privacy-safe records", f"{len(all_matches):,}")
    ui.evidence_table(matches)
    for row in matches.head(4).to_dict("records"):
        ui.quote_card(
            str(row.get("text_masked", ""))[:500],
            evidence_id=str(row.get("evidence_id", "")),
            source=_source_name(row.get("source", "")),
            label="Retrieved masked evidence",
        )


def _render_selected_evidence(data: DashboardData, evidence_id: str, *, golden: bool = False) -> None:
    safe = indexed_rows(data.safe_reviews).get(evidence_id, {})
    if not safe:
        st.warning("The selected record is not available in the privacy-safe browse set.")
        return
    rule_row = next((row for row in data.rule_rows if row.get("evidence_id") == evidence_id), None)
    st.markdown("#### Masked source evidence")
    st.write(mask_names(safe.get("text_masked", "")))
    meta = st.columns(4)
    meta[0].metric("Source", _source_label(str(safe.get("source", ""))))
    meta[1].metric("Rating", ui.safe_value(safe.get("rating")))
    meta[2].metric("Rule status", str(rule_row.get("classification_status", "-")).capitalize() if rule_row else "Not processed")
    meta[3].metric("Disposition", str(rule_row.get("disposition", "-")).replace("_", " ").capitalize() if rule_row else "Not processed")

    if rule_row:
        names = {key: item["name"] for key, item in data.rule_categories.items()}
        st.write(f"Pain points: **{', '.join(names.get(c, c) for c in sorted(final_labels(rule_row))) or 'none'}** · "
                 f"decided by: **{rule_row.get('label_source', 'rule')}** · {rule_row.get('disposition_reason', '')}")
        if rule_row.get("reviewed_evidence"):
            st.caption("Claude-reviewed assignment, not human-validated. Each label is supported by this exact excerpt of the masked text:")
            st.dataframe(mask_frame(pd.DataFrame(rule_row["reviewed_evidence"]).rename(columns={"category": "Category", "excerpt": "Exact excerpt"})),
                         width="stretch", hide_index=True)
        if rule_row.get("evidence"):
            evidence = mask_frame(pd.DataFrame(rule_row["evidence"]))
            evidence["why"] = evidence["rule_id"].map(lambda v: data.rule_descriptions.get(v, "Positive statement that contradicts a match" if str(v).startswith("COUNTER:") else "Not in the current rules"))
            st.dataframe(
                evidence.rename(columns={"rule_id": "Rule ID", "category": "Category", "strength": "Strength", "outcome": "Outcome", "matched_phrase": "Matched phrase", "why": "What the rule finds"}),
                width="stretch", hide_index=True,
            )
        st.caption(f"Reasons: {', '.join(rule_row.get('reasons') or ()) or 'none'} · rules {rule_row.get('rule_version')} · processed {rule_row.get('classified_at_utc')}")
    elif not golden:
        st.caption("Not processed: published outside the window, withheld as a golden-set record, or otherwise not eligible.")

    if golden:
        human = indexed_rows(data.labels).get(evidence_id, {})
        prediction = indexed_rows(data.predictions).get(evidence_id, {})
        dimensions = list((data.schema.get("dimensions") or {}).keys())
        st.markdown("#### Human labels and the retired AI classifier's labels")
        st.caption(f"Review {ui.safe_value(human.get('review_number'))}. Withheld from the rule-based corpus run.")
        st.dataframe(pd.DataFrame([{"Field": d, "Human label": ui.safe_value(human.get(d)), "Retired AI label": ui.safe_value(prediction.get(d))} for d in dimensions]),
                     width="stretch", hide_index=True)
        excerpt = verified_excerpt(str(safe.get("text_masked", "")), human.get("supporting_evidence_excerpt"))
        if excerpt:
            ui.quote_card(excerpt, evidence_id=evidence_id, source=_source_name(safe.get("source", "")), label="Human annotation")


def render_evidence(data: DashboardData) -> None:
    ui.page_title(
        "Evidence explorer",
        "Trace every view back to masked source text.",
        "Browse privacy-safe reviews and see the rule result for each one. Review 8 and all records held for privacy review are excluded from selectable text.",
    )
    if _without_local_data():
        return
    corpus_tab, evaluation_tab = st.tabs(["Reviews", "Golden-set records"])
    with corpus_tab:
        safe_ids = set(data.safe_reviews.get("evidence_id", pd.Series(dtype=str)).astype(str))
        outside = sum(1 for row in data.rule_rows if str(row.get("evidence_id")) not in safe_ids)
        st.caption(
            f"Browse set: {len(data.safe_reviews):,} privacy-safe reviews of the canonical corpus, all publication dates. "
            f"Reviews outside the window have no rule result. {outside:,} processed reviews (the supplement records, including the Claude-collected "
            "ones) are not in this browse set; they can be inspected under Pain Points → Evidence inspection."
        )
        filters = st.columns(3)
        sources = ["All sources"] + sorted({_source_name(value) for value in data.safe_reviews.get("source", [])})
        source_choice = filters[0].selectbox("Source", sources)
        rating_choice = filters[1].selectbox("Rating", ["All ratings", "1", "2", "3", "4", "5"])
        query = filters[2].text_input("Text search", placeholder="e.g. support, reschedule, refund")
        raw_source = "All sources" if source_choice == "All sources" else source_choice.lower().replace(" ", "_")
        filtered = search_reviews(data, query=query, source=raw_source, rating=rating_choice)
        st.caption(f"{len(filtered):,} privacy-safe reviews match the current filters.")
        if len(filtered) > 250:
            st.info("Narrow the search to enable a focused Evidence ID selection.")
        options = filtered.head(250)["evidence_id"].astype(str).tolist() if not filtered.empty else []
        if options:
            selected = st.selectbox("Select an Evidence ID", options)
            _render_selected_evidence(data, selected)
        else:
            st.info("No privacy-safe records match the current filters.")
    with evaluation_tab:
        st.caption("The golden set: human-labelled reviews used as a development check. They are withheld from the corpus run (see Quality & Evaluation).")
        frame = evaluation_frame(data)
        if frame.empty:
            st.info("No eligible golden-set records are available.")
            return
        options = frame["evidence_id"].astype(str).tolist()
        review_lookup = frame.set_index("evidence_id")["review_number"].to_dict()
        selected = st.selectbox("Golden-set Evidence ID", options, format_func=lambda value: f"{value} (Review {review_lookup.get(value, 'n/a')})")
        _render_selected_evidence(data, selected, golden=True)


def render_quality(data: DashboardData) -> None:
    ui.page_title(
        "Quality & evaluation",
        "Are the stored results complete, consistent and how accurate are they?",
        "This page answers three questions: did the run process every eligible review, do the stored files agree with each other, and what is known "
        "about accuracy. No precision, recall, F1 or accuracy is reported, because no independent labelled sample exists.",
    )
    if _without_local_data():
        return
    metrics, run, provenance = data.rule_metrics, data.rule_checkpoint, data.golden_provenance
    run_tab, golden_tab, approach_tab = st.tabs(["Run and integrity", "Golden set", "Approaches and history"])
    with run_tab:
        if _rule_status_note(data):
            _terms(data)
            st.markdown("#### Final dispositions (one per record)")
            st.dataframe(_disposition_table(data), width="stretch", hide_index=True)
            applied = run.get("reviewed_assignments") or {}
            st.caption(
                f"Claude-reviewed assignments (not human-validated): {int(applied.get('applied') or 0):,} records the rules left unresolved, "
                f"{int(applied.get('excerpts_verified_in_masked_text') or 0):,} exact excerpts verified in the masked text; "
                f"{int(applied.get('kept_in_human_review_queue') or 0):,} records left in the human review queue. Where the rules resolve a review, "
                f"no reviewed assignment is used ({int(applied.get('ignored_because_the_rules_now_resolve_them') or 0):,} ignored). Some held-out reviews "
                "influenced rule changes, so the held-out half is not independent validation; no accuracy score is reported."
            )
            st.markdown("#### Rule outcome before reviewed assignments")
            st.dataframe(_result_table(data), width="stretch", hide_index=True)
            rows = [
                ["State", data.rule_status.get("label", "Unknown")],
                ["Eligible", f"{_count(data, 'eligible_record_count'):,}"],
                ["Processed", f"{_count(data, 'successfully_processed_count'):,}"],
                ["In more than one pain point", f"{_count(data, 'multi_category_count'):,}"],
                ["Reviews sharing the same text with another", f"{int((run.get('repeated_text') or {}).get('records_sharing_a_text') or 0):,}"],
                ["Rule version", f"{(run.get('run_identity') or {}).get('rule_version')} ({str((run.get('run_identity') or {}).get('rules_sha256'))[:12]})"],
                ["External API calls", str(run.get("external_api_calls", "Unavailable"))],
                ["Last update (UTC)", str(run.get("updated_at_utc", "Unavailable"))],
            ]
            st.dataframe(pd.DataFrame(rows, columns=["Field", "Value"]), width="stretch", hide_index=True)
            st.markdown("#### Integrity audit (recomputed from the files)")
            if (data.rule_audit.get("problems") or {}) or data.rule_audit.get("checkpoint_differences"):
                st.error("The stored results fail the integrity audit. Run: python -m pipeline.audit_rule_outputs")
            else:
                st.success("Every eligible review has exactly one result; every pain point traces to a rule and to exact wording; all totals match. "
                           "This shows the files are consistent, not that the labels are right.")
            st.dataframe(_reconciliation_table(data), width="stretch", hide_index=True)
            queue = [row for row in data.rule_rows if row.get("disposition") == "review_needed"]
            st.markdown(f"#### Human review queue ({len(queue):,} records, not classified)")
            st.dataframe(pd.DataFrame([{"Evidence ID": row["evidence_id"], "Source": row.get("source"), "Reason": row.get("disposition_reason")} for row in queue]),
                         width="stretch", hide_index=True, height=260)
            st.markdown("#### Rule outcome by star rating (before reviewed assignments)")
            st.dataframe(unresolved_by_rating(data), width="stretch", hide_index=True)
            st.caption(
                "These are the rules' own results: reviews the rules did not classify. Most with no matching rule are rated 4-5 stars (praise or "
                "off-topic); each now has a disposition from the rules, a Claude-reviewed assignment, or the human review queue."
            )
            st.markdown("#### Why the rules found no pain point")
            reasons = unresolved_reasons(data)
            st.dataframe(reasons, width="stretch", hide_index=True)
            totals = {label: int(reasons.loc[reasons["Result"] == label, "Reviews with this result"].max() or 0) for label in ("No matching rule", "Ambiguous")} if not reasons.empty else {}
            mentions = sum((run.get("reason_counts") or {}).values())
            st.caption(
                f"Counts are reviews. Each review with no matching rule has exactly one reason. An ambiguous review can have several (for example generic "
                f"wording for two pain points), so its reason rows can add up to more than {totals.get('Ambiguous', 0):,}. The run summary's reason_counts "
                f"({mentions:,}) is different: it counts every reason mention on all {_count(data, 'successfully_processed_count'):,} processed reviews, "
                "including notes on classified reviews such as a complaint with a 4-5 star rating. Rules can miss unusual wording, other languages and sarcasm."
            )
    with golden_tab:
        st.markdown("#### What the golden set is")
        st.markdown(
            f"- **Contains:** {len(data.labels)} public reviews from the collected platform files, labelled by a person on "
            f"{len((data.schema.get('dimensions') or {}))} fields of the project codebook (for example the barrier to rebooking). "
            f"{data.eligible_count} are usable; review 8 is excluded for privacy.\n"
            "- **Used for:** a development check while the rules were written, and earlier to score the retired AI classifier. "
            "Its records are withheld from the corpus run, so they are not counted twice.\n"
            "- **Why it is not an independent evaluation:**\n"
            + "".join(f"    - {line}\n" for line in metrics.get("why_not_an_evaluation") or ["The development check has not been run: python -m pipeline.evaluate_rules"])
        )
        st.caption("So the accuracy of the rules is unknown. Measuring it would need a fresh random sample, labelled by people who have not seen the rules' answers.")
        if metrics:
            st.markdown("#### Development check (agreement counts, not accuracy)")
            cards = st.columns(3)
            cards[0].metric("Usable records", str(metrics.get("eligible_record_count")))
            cards[1].metric("Same pain points as the mapped human label", str(metrics.get("same_categories")))
            cards[2].metric("Different", str(metrics.get("different_categories")))
            if not data.rule_golden.empty:
                with st.expander("Records where the rules and the mapped human label differ"):
                    differs = data.rule_golden[data.rule_golden["agreement"] != "same"]
                    st.dataframe(differs[[c for c in ("review_number", "evidence_id", "human_repeat_barrier", "mapped_categories", "rule_categories",
                                                      "classification_status", "rule_ids") if c in differs.columns]], width="stretch", hide_index=True)
        record = data.adjudication
        if record.get("records"):
            st.markdown("#### Adjudication record")
            st.caption(
                f"golden_set_adjudicated.csv records, for {record['records']} records and {record['fields']} fields, which value a person kept where the human "
                "label and the retired AI label differed. Where the AI value was kept "
                f"({', '.join(record.get('prediction_kept_in_fields') or []) or 'no field'}) the result is not independent, so this file is never used "
                "to score a classifier. The original human labels are unchanged."
            )
            by_source = record.get("by_source") or {}
            st.dataframe(pd.DataFrame([[k, v] for k, v in sorted(by_source.items())], columns=["Value kept came from", "Fields"]), width="stretch", hide_index=True)
    with approach_tab:
        st.markdown("#### Classification approaches")
        st.dataframe(pd.DataFrame(_approach_rows(data), columns=["Approach", "Status", "What exists", "Folder"]), width="stretch", hide_index=True)
        st.caption(
            f"The retired AI classifier (run {provenance.get('predictions_run') or 'unidentified'}) labelled {data.successful_count} of {data.eligible_count} "
            f"golden records; {len(data.disagreements)} field-level disagreements with the human labels are stored in ai_disagreement_report.csv. "
            "No accuracy figure is shown for it: the approach was retired and 32 records are too few for a reliable rate."
        )
        if not provenance.get("consistent"):
            st.caption("Note: the stored AI golden-set predictions and metrics come from different runs.")
        st.markdown("#### Pipeline stages")
        st.dataframe(pipeline_status_rows(data), width="stretch", hide_index=True)


def render_how(data: DashboardData) -> None:
    ui.page_title(
        "How it works / limitations",
        "A research instrument, not a retention calculator.",
        "How public reviews become the counts on this dashboard, and what they can't show.",
    )
    if _without_local_data():
        return
    st.markdown("#### Pipeline")
    steps = how_steps(data)
    cols = st.columns(len(steps))
    for col, (number, title, detail) in zip(cols, steps):
        with col:
            with st.container(border=True):
                st.markdown(f"**{number}**")
                st.markdown(f"#### {title}")
                st.write(detail)

    st.markdown("#### Classification approaches")
    st.dataframe(pd.DataFrame(_approach_rows(data), columns=["Approach", "Status", "What exists", "Folder"]), width="stretch", hide_index=True)

    st.markdown("#### Connected artifacts")
    st.dataframe(pd.DataFrame(artifact_rows(data), columns=["Artifact", "Observed content", "Role"]), width="stretch", hide_index=True)
    st.markdown("#### Limitations")
    for limitation in LIMITATIONS:
        st.markdown(f"- {limitation}")


LIMITATIONS = [
    "Public reviews over-represent vocal customers and complaints; they are not a random sample, and they cannot give an actual 90-day repeat-booking rate.",
    "A negative review is not proof of non-return; positive sentiment is not proof of repeat booking.",
    "Rule-based labels are predictions with unknown accuracy. Rules miss unusual wording, sarcasm and most non-English text, and can match out of context.",
    "Some reviews are by employees or about other topics; the rules don't separate them from customer complaints.",
    "Opportunity areas are hypotheses. Their evidence indicator uses only unvalidated rule matches and star ratings; severity, repeat-booking impact and feasibility are not measured.",
    "No page calls an AI model or an external API.",
]


def how_steps(data: DashboardData) -> list[tuple[str, str, str]]:
    """The five pipeline steps with their counts from the stored run."""
    return [
        ("01", "Prepare", f"Raw feedback files become {_count(data, 'prepared_record_count'):,} masked records with stable Evidence IDs."),
        ("02", "Scope", f"A privacy check, the window {_window(data)} and the golden-set withholding leave {_count(data, 'eligible_record_count'):,} eligible reviews."),
        ("03", "Classify", f"Fixed local rules process every eligible review ({_count(data, 'successfully_processed_count'):,}). No AI model, no API, no key."),
        ("04", "Review & audit", "Reviews the rules left unresolved carry Claude-reviewed assignments with exact excerpts (not human-validated) "
                                 "or stay in a human review queue. An independent script recomputes every count; it checks consistency, not accuracy."),
        ("05", "Hypothesise", "Each pain point becomes an opportunity hypothesis with its evidence; nothing is scored or ranked. Every quote traces to an Evidence ID and a rule."),
    ]


def artifact_rows(data: DashboardData) -> list[list[str]]:
    """The stored artifacts the dashboard reads, with what each holds."""
    return [
        ["classification_rules.yaml", f"{len(service_categories(data))} service pain points + {len(non_service_categories(data))} company-policy category", "The rules"],
        ["classification_reviewed_assignments.csv", f"{int((data.rule_checkpoint.get('reviewed_assignments') or {}).get('records_in_file') or 0):,} records", "Claude-reviewed decisions with exact excerpts (not human-validated); includes the human review queue"],
        ["classification_rule_based/full_corpus_classifications.jsonl", f"{len(data.rule_rows):,} rows", "One result per processed review, with evidence"],
        ["classification_rule_based/full_corpus_classification_checkpoint.json", data.rule_status.get("label", "Unknown"), "Run summary; source of the headline counts"],
        ["prepared_evidence.jsonl + supplement folders", f"{_count(data, 'prepared_record_count'):,} prepared records", "Masked input"],
        ["golden_set_human_labels.csv", f"{len(data.labels)} records", "Development check only; withheld from the run"],
        ["rule_based/rule_golden_metrics.json", "Agreement counts", "Development check, not an evaluation"],
        ["data/export/customer_themes.json", f"{len(data.themes)} keyword themes", "Historical exploratory keyword analysis (26 Nov 2026): different scope and method; not current findings"],
        ["data/export/product_opportunities.json", f"{len(data.opportunities)} areas", "Opportunity names and hypotheses only; its keyword counts and ranks are not used"],
    ]
