"""Public pages: the same nine pages as the local dashboard, built only from public files.

Used when the private research data is absent (the public repository, a Streamlit Community Cloud deployment), or when
UC_DASHBOARD_MODE=public is set. Inputs: public_data/dashboard_snapshot.json (aggregate results of the stored run, written
locally by `python -m dashboard.public_snapshot`) and classification_rules.yaml. No review text, excerpt, Evidence ID,
per-review row or golden-set record is shown. Synthetic sentences are labelled as such and are never research evidence.
Nothing here calls a model or an API.
"""
from __future__ import annotations

from functools import partial
from typing import Any

import pandas as pd
import streamlit as st

from dashboard import pages, ui
from dashboard.public_snapshot import SNAPSHOT_PATH, frame, load_snapshot

PUBLIC_NOTE = (
    "**Public research view: aggregate results only.** This deployment shows counts and summaries from the stored local run. "
    "Customer review text, excerpts, Evidence IDs, per-review records and golden-set records are not published, so the review-level "
    "views are restricted (they work in the full local copy). Rule-based labels are predictions: **accuracy has not been measured**."
)
RESTRICTED = (
    "This view shows individual customer reviews in the full local copy. Masking alone does not make a review safe to publish, so no review "
    "text is included in this public deployment."
)
SYNTHETIC_LABEL = "Synthetic example written for this demonstration: not a customer review and not research evidence."
SYNTHETIC_EXAMPLES = [
    "The professional arrived two hours late and nobody informed me about the delay.",
    "I was charged extra at the end for parts I never agreed to.",
    "Customer care closed my complaint without solving it and my refund is still pending.",
    "The app keeps crashing whenever I try to reschedule a booking.",
    "Great cleaning and a very polite team, I will book again.",
    "The technician was not late this time.",
]


# ----------------------------------------------------------------------------------------------------------- shared
def _note() -> None:
    st.caption(PUBLIC_NOTE)


def _restricted(what: str) -> None:
    ui.pending(f"{RESTRICTED} {what}", title="Restricted in the public deployment")


def _table(stored: dict[str, Any], **kwargs: Any) -> None:
    st.dataframe(frame(stored), width="stretch", hide_index=True, **kwargs)


def _window(snap: dict[str, Any]) -> str:
    return " to ".join(snap.get("window") or []) or "within the agreed window"


def _terms(snap: dict[str, Any]) -> None:
    st.markdown(pages.TERMS.format(window=_window(snap)))


@st.cache_resource(show_spinner=False)
def _rules():
    from pipeline.rule_classifier import load_rules
    return load_rules()


def _classify(text: str) -> dict[str, Any]:
    from pipeline.rule_classifier import classify_text
    return classify_text(text, _rules())


def _category_names() -> dict[str, str]:
    return {key: item["name"] for key, item in _rules().categories.items()}


def _header(snap: dict[str, Any]) -> None:
    head = snap["header"]
    st.markdown('<div class="eyebrow">Urban Company / Research workspace</div>', unsafe_allow_html=True)
    st.title("What prevents the next booking?")
    st.markdown("A read-only discovery workspace for understanding barriers to another eligible booking within 90 days of a completed first booking.")
    st.markdown(
        f'<div class="context-strip">Eligible reviews: <b>{head["eligible"]:,}</b> · Processed by the local rules: <b>{head["processed"]:,}</b> '
        f'({head["rule_status_label"]}) · With a service pain point: <b>{head["with_service_pain_point"]:,}</b> (rule-based or Claude-reviewed, '
        f'not human-validated) · Human review queue: <b>{head["human_review_queue"]:,}</b> · Accuracy: <b>{head["validation_label"]}</b> '
        "(not independently measured) · Public reviews describe perceptions, not actual 90-day retention.</div>",
        unsafe_allow_html=True,
    )


def _category_caption(snap: dict[str, Any]) -> None:
    o = snap["overview"]
    st.caption(
        f"Each number is the count of in-scope records the rules assigned to that category. A record can carry several categories: the "
        f"{o['assignment_total']:,} assignments fall on {o['status']['classified']:,} classified records, {o['multi_category_records']:,} of them with two or more. "
        "So the categories do not add up to the classified total, and the shares add up to more than 100%. Company policy is listed but is not a "
        "service pain point. The Claude-reviewed column counts labels Claude gave to records the rules left ambiguous or unmatched; it is not "
        "human-validated and is not included in the rule-based counts. Rule-based labels are predictions: accuracy has not been measured."
    )


# ----------------------------------------------------------------------------------------------------------- pages
def render_overview(snap: dict[str, Any]) -> None:
    _header(snap)
    ui.page_title(
        "Key findings / overview",
        "Start with the evidence base, not a retention claim.",
        "Every eligible review is processed locally by fixed rules, with no AI model and no API, and gets one disposition. Reviews the rules left "
        "unresolved were read and assigned by Claude (not human-validated); unclear ones stay in a human review queue. Accuracy has not been measured.",
    )
    _note()
    o, status = snap["overview"], snap["overview"]["status"]
    st.markdown("#### A. Classification overview (rule-based)")
    cards = st.columns(4)
    cards[0].metric("In-scope records", f"{o['in_scope']:,}", help="Every privacy-eligible review in the window, golden set withheld; each processed once.")
    cards[1].metric("Classified", f"{status['classified']:,}", help="The rules assigned at least one category, citing the exact wording.")
    cards[2].metric("Ambiguous", f"{status['ambiguous']:,}", help="Rule evidence was contradictory, conditional or too generic; no category assigned.")
    cards[3].metric("Unmatched", f"{status['unmatched']:,}", help="No rule found usable evidence; no category assigned.")
    if status.get("failed"):
        st.warning(f"{status['failed']:,} records failed.")
    st.caption(f"From the stored run (rules {snap['source']['rule_version']}). Rule outcomes only: Claude-reviewed assignments do not change these four numbers. "
               "Coverage is not accuracy: a classified review is a rule-based prediction, not a confirmed pain point.")
    st.markdown("#### B. Rule-based category assignments")
    _table(o["category_table"])
    _category_caption(snap)

    d = o["dispositions"]
    st.markdown("#### Final disposition of every record (rules, then Claude-reviewed assignments for unresolved records)")
    cards = st.columns(4)
    cards[0].metric("Service pain point", f"{d['pain_point']:,}", help="Records with at least one service pain point (rule-based or Claude-reviewed).")
    cards[1].metric("Company policy", f"{d['company_policy_concern']:,}", help="Only a company-policy concern; not a service pain point.")
    cards[2].metric("Other dispositions", f"{d['other']:,}", help="Praise, requests, neutral, off-topic, short general complaints, no text.")
    cards[3].metric("Human review queue", f"{d['review_needed']:,}", help="Unclear or sensitive; not classified.")
    st.caption("Dispositions include Claude-reviewed assignments (not human-validated) on records the rules left unresolved; the rule-based "
               "counts in A and B do not.")
    _terms(snap)
    ui.research_note(
        "Research question: what prevents customers from making another eligible booking within 90 days "
        "of completing their first eligible booking? Public reviews can surface barriers and language around intent; "
        "they cannot calculate the actual repeat-booking rate."
    )
    tab_now, tab_corpus, tab_contract = st.tabs(["Results", "Data included", "Evidence rules"])
    with tab_now:
        st.markdown("#### Disposition of every processed review (one each)")
        _table(o["disposition_table"])
        st.markdown("#### Reconciliation with the stored run")
        recon = frame(o["count_reconciliation"])
        if not recon.empty and bool(recon["Match"].all()):
            st.success(f"All {len(recon)} classification counts match the run summary (checked when this snapshot was built).")
        else:
            st.error("Some counts differ from the run summary.")
        st.dataframe(recon, width="stretch", hide_index=True)
        st.markdown("#### Pipeline status (from the stored run)")
        _table(o["pipeline_status"])
    with tab_corpus:
        st.markdown("#### Classification input by raw file")
        _table(o["input_by_file"])
        st.caption(
            "Counts per raw file of the stored run. The supplied platform exports and the Claude-collected recent feedback are both in the input; "
            "the Claude-collected rows are those in the folder complaints_consumercomplaints_in. Claude's App Store product-page reviews and its other "
            "complaints were published before the window or held for privacy, so they are not in the input. The raw files themselves are private."
        )
        st.markdown("#### From prepared records to eligible reviews")
        _table(o["prepared_to_eligible"])
        st.caption(
            f"Window: {_window(snap)}. Withheld: the golden-set records, kept out of the corpus run. Held for privacy review: text that may still "
            "identify a person; it is not processed. Excluded: web pages that are not reviews, and review 8."
        )
        left, right = st.columns(2)
        sources = frame(o["sources"])
        with left:
            ui.chart_bar(sources.rename(columns={"Source": "source", "Processed reviews": "count"}), x="source", y="count",
                         title="Processed reviews by source", horizontal=True)
            st.dataframe(sources, width="stretch", hide_index=True)
        with right:
            ui.chart_bar(frame(o["ratings"]), x="rating", y="count", title="Star ratings of the processed reviews", color=ui.TEAL)
    with tab_contract:
        st.markdown("#### Evidence rules")
        st.write(
            "Counts are taken from the stored local run. Rule-based labels are predictions. In the full local copy every quote comes from masked text "
            "that passed the privacy gate and is linked to an Evidence ID and a rule ID; this public view publishes no quotes."
        )
        st.markdown("#### Scope guardrails")
        st.write(
            "This is a product-discovery tool. It does not calculate actual 90-day retention, identify individual churners, "
            "or infer repeat behaviour from sentiment, star rating, or complaint language alone."
        )


def render_pain_points(snap: dict[str, Any]) -> None:
    p = snap["pain_points"]
    ui.page_title(
        "Customer pain points",
        "What could make another booking harder?",
        f"{p['category_count']} rule-based categories ({p['service_category_count']} service pain points and company policy), from local "
        "rules: each match names its rule and exact wording. Claude-reviewed assignments (not human-validated) are shown separately.",
    )
    _note()
    st.markdown("#### Rule-based category assignments")
    st.caption(pages.RULE_CAUTION)
    chart = frame(snap["overview"]["service_chart"])
    ui.chart_bar(chart.iloc[::-1], x=chart.columns[1], y="Category",
                 title="Rule-based assignments per service pain point (Claude-reviewed labels not included)", horizontal=True, color=ui.ORANGE)
    _table(snap["overview"]["category_table"])
    _category_caption(snap)
    st.caption(
        "Categories are listed in the fixed order of the rules file, not by importance. Their counts are not comparable as sizes of problems: "
        "the rules find some topics more easily than others, and their error rates are unknown."
    )
    st.markdown("#### Which rules found each category")
    for item in p["rules_by_category"]:
        with st.expander(f"{item['name']} — {item['classified']:,} rule-based; separately {item['reviewed']:,} Claude-reviewed"):
            st.caption("Which rules found these reviews. Error rate unknown. Review examples are not published in the public view.")
            if item["rules"]:
                st.dataframe(pd.DataFrame(item["rules"], columns=pages.RULE_COUNT_COLUMNS), width="stretch", hide_index=True)
    st.markdown("#### Evidence inspection and evidence search")
    _restricted("To see how the rules treat a piece of text, use **Ask the Engine** or the synthetic demonstration on **Evidence Explorer**.")
    st.divider()
    st.markdown("#### Historical exploratory keyword analysis (not current findings)")
    st.caption("A separate, older analysis with a different dataset scope and method. Nothing in it feeds the counts above.")
    with st.expander("Show the historical keyword export (26 Nov 2026)"):
        k = p["keyword_export"]
        st.markdown(pages.KEYWORD_EXPORT_NOTE.format(in_scope=snap["overview"]["in_scope"], total=k["sum_of_theme_counts"],
                                                     unique=k["unique_reviews"], overlap_in_scope=k["unique_reviews_in_classification_scope"]))
        st.dataframe(pd.DataFrame(k["themes"], columns=["Historical keyword theme (26 Nov 2026)", "Reviews containing a keyword (as stored)"]),
                     width="stretch", hide_index=True)
        st.caption("Unique reviews in the export by source: " + ", ".join(f"{pages._source_label(s)} {n:,}" for s, n in k["unique_reviews_by_source"].items()) + ".")


def _discovery_scope(scope: dict[str, Any]) -> None:
    claude = scope.get("claude_collected") or {}
    excluded = scope.get("exclusions_before_input") or {}
    cards = st.columns(4)
    cards[0].metric("Reviews used for the answers", f"{int(scope.get('records_used_for_answers') or 0):,}")
    cards[1].metric("Processed reviews in the input", f"{int(scope.get('input_records') or 0):,}")
    cards[2].metric("Human review queue (set aside)", f"{int(scope.get('human_review_queue_set_aside') or 0):,}")
    cards[3].metric("Claude-collected: used / in input", f"{int(claude.get('used_for_answers') or 0):,} / {int(claude.get('in_input') or 0):,}")
    used = scope.get("used_by_source") or {}
    st.dataframe(pd.DataFrame([{"Source": pages._source_label(k), "Dataset": pages.DISCOVERY_SOURCES.get(k, ("", "Unknown"))[1], "In the input": v,
                                "Used for the answers": used.get(k, 0)} for k, v in (scope.get("by_source") or {}).items()]),
                 width="stretch", hide_index=True)
    st.caption(
        f"Window {' to '.join(scope.get('window') or [])}. Reviews in the input were published {' to '.join(scope.get('input_published_range') or [])}; "
        f"reviews used for the answers {' to '.join(scope.get('used_published_range') or [])}. Not in the input at all: records held for privacy review "
        f"({(excluded.get('privacy_excluded') or {}).get('requires_manual_review', 0)}), excluded records ({(excluded.get('privacy_excluded') or {}).get('excluded', 0)}), "
        f"eligible records outside the window ({sum((excluded.get('not_in_date_window') or {}).values()):,}) and golden-set records "
        f"({(excluded.get('withheld') or {}).get('found_and_removed', 0)})."
    )
    st.markdown("**Claude-collected recent feedback**")
    set_aside = claude.get("set_aside_by_reason") or {}
    st.dataframe(pd.DataFrame([
        ["Collected (collection logs)", sum((claude.get("collected_per_collection_logs") or {}).values()), ", ".join(f"{k} {v}" for k, v in (claude.get("collected_per_collection_logs") or {}).items())],
        ["Prepared", claude.get("prepared", 0), ", ".join(f"{pages._source_label(k)} {v}" for k, v in (claude.get("prepared_by_source") or {}).items())],
        ["Not in the input", claude.get("not_in_input_total", 0), "reasons below"],
        *[[f"  – {pages._source_label(key.split(': ', 1)[0])}", n, key.split(": ", 1)[-1]] for key, n in (claude.get("not_in_input") or {}).items()],
        ["In the input", claude.get("in_input", 0), f"published {' to '.join(claude.get('input_published_range') or [])}"],
        ["In the input but set aside", sum(set_aside.values()), ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in set_aside.items())],
        ["Used for the answers", claude.get("used_for_answers", 0), f"published {' to '.join(claude.get('used_published_range') or [])}"],
        ["Matched by at least one finding", claude.get("matched_by_at_least_one_finding", 0), ""],
        ["Cited as an excerpt (local copy only)", claude.get("cited_as_an_excerpt", 0), ""],
    ], columns=["Stage", "Records", "Detail"]), width="stretch", hide_index=True)


def render_questions(snap: dict[str, Any]) -> None:
    ui.page_title(
        "Discovery questions",
        "What the collected reviews say about booking again.",
        "Each answer is built locally from the collected reviews: evidence is retrieved by explicit text signals and stored pain-point labels and "
        "counted. Exploratory: not validated, not representative of all customers, not causal, and no review shows whether a customer actually "
        "booked again.",
    )
    _note()
    result = snap["discovery"]
    st.markdown("#### Corpus used")
    _discovery_scope(result.get("scope") or {})
    st.markdown("#### The eight questions")
    st.dataframe(pd.DataFrame([{"Q": a["number"], "Question": a["question"], "Status": pages.STATUS_ICON.get(a["status"], a["status"]),
                                "Reviews speaking to it": a.get("reviews_speaking_to_question", 0)} for a in result["answers"]]),
                 width="stretch", hide_index=True)
    st.caption(result["answers"][0].get("interpretation_note", "") if result["answers"] else "")
    for item in result["answers"]:
        with st.expander(f"Q{item['number']}. {item['question']} ({pages.STATUS_ICON.get(item['status'], item['status'])})", expanded=item["number"] == 1):
            pages._discovery_answer(item)  # the public copy has no "evidence" list, so no excerpt is rendered
            if item.get("excerpts_not_published"):
                st.caption(f"{item['excerpts_not_published']} masked review excerpts support this answer in the full local copy; they are not published here.")
    st.markdown("#### Survey and interview evidence (kept separate)")
    st.info("Not supplied yet. When added, survey and interview evidence will be shown here on its own and never pooled with review counts; "
            "the review-based answers above do not depend on it.")


def render_segments(snap: dict[str, Any]) -> None:
    ui.page_title(
        "Customer segments",
        "Understand feedback contexts without inventing customer personas.",
        "The reviews record where feedback was posted and the reviewer's star rating. They do not record who the customer is, so no customer segment is built here.",
    )
    _note()
    st.markdown("#### What the data can and can't segment by")
    st.dataframe(pd.DataFrame([
        ["Collection channel", "Available", "Where the review was posted; not who the customer is"],
        ["Star rating", "Available", "The reviewer's own rating; not loyalty or value"],
        ["Pain point", "Available (rule-based prediction)", "A topic in the text; not a customer group"],
        ["Demographics, household, income, tenure, booking history", "Not in the data", "Public reviews don't record them"],
        ["First-time or repeat customer, churn", "Not in the data", "Must not be inferred from complaints"],
    ], columns=["Dimension", "Availability", "What it tells us"]), width="stretch", hide_index=True)
    st.markdown("#### Pain points by feedback context")
    st.caption(pages.RULE_CAUTION + " Differences between columns reflect who posts where and how many reviews each channel has.")
    st.markdown("**By collection channel** (reviews classified)")
    _table(snap["segments"]["by_channel"])
    st.caption("Rule-based assignments per channel; ConsumerComplaints.in is the Claude-collected recent feedback.")
    st.markdown("**By star rating** (reviews classified)")
    _table(snap["segments"]["by_rating"])
    st.markdown("#### Processed reviews by collection channel")
    sources = frame(snap["overview"]["sources"])
    ui.chart_donut(sources, names="Source", values="Processed reviews", title="Processed reviews by channel")
    st.dataframe(sources.rename(columns={"Source": "Channel"}), width="stretch", hide_index=True)


def render_opportunities(snap: dict[str, Any]) -> None:
    ui.page_title(
        "Opportunity areas",
        "Opportunity hypotheses, one per pain point.",
        "Each area is a product hypothesis, not a validated opportunity. No area is scored or ranked: the only evidence is rule-based "
        "predictions with unknown accuracy, from public reviews.",
    )
    _note()
    rows = snap["opportunities"]["rows"]
    st.markdown("#### Opportunity hypotheses and their evidence")
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption(
        f"Listed in the fixed order of the rules file, not by importance. Evidence source: the {snap['counts']['successfully_processed_count']:,} processed reviews "
        "of the stored rule-based run. Excluded: reviews with no matching rule or ambiguous results, golden-set records, records held for privacy review, "
        "and reviews outside the window. A review can count in several areas. Channels: the number of sources the classified reviews come from. "
        "Reviews classified is the rule-based assignment count of the pain point (the same numbers as Key Findings, section B); Claude-reviewed "
        "labels are not included."
    )
    st.caption("Opportunity names and intervention ideas come from the project's opportunity export. Its historical keyword-match counts and ranks "
               "are neither shown nor used here.")
    st.markdown("#### What the evidence indicator is, and is not")
    st.markdown(pages.EVIDENCE_INDICATOR_TEXT)
    st.markdown("#### Evidence still needed before scoring or ranking")
    st.markdown(pages.EVIDENCE_NEEDED_TEXT)
    st.markdown("#### Opportunity areas")
    for row, area in zip(rows, snap["opportunities"]["areas"]):
        with st.expander(f"{row['Opportunity area']} — hypothesis; {row['Reviews classified']:,} reviews classified"):
            if area.get("intervention"):
                st.markdown(f"**Intervention idea (hypothesis):** {area['intervention']}")
                st.markdown(f"**Hoped-for outcome (untested):** {area.get('outcome') or '-'}")
                st.markdown(f"**Metrics to consider:** {', '.join(area.get('metrics') or []) or '-'}")
            st.caption("Evidence: the rule-based counts above. Review examples are not published in the public view.")


def _classification_view(text: str) -> None:
    result = _classify(text)
    names = _category_names()
    cols = st.columns(3)
    cols[0].metric("Rule status", str(result["classification_status"]).capitalize())
    cols[1].metric("Pain points", ", ".join(names.get(c, c) for c in result["categories"]) or "none")
    cols[2].metric("Needs a person", "Yes" if result.get("requires_review") else "No")
    descriptions = {rule.rule_id: rule.description for rule in _rules().rules}
    if result["evidence"]:
        st.dataframe(pd.DataFrame([{"Rule ID": e["rule_id"], "Category": names.get(e["category"], e["category"]), "Strength": e["strength"],
                                    "Outcome": e["outcome"], "Matched wording (from the text above)": e["matched_phrase"],
                                    "What the rule finds": descriptions.get(e["rule_id"], "Positive statement that contradicts a match")}
                                   for e in result["evidence"]]), width="stretch", hide_index=True)
    else:
        st.caption("No rule matched this text.")
    if result.get("candidate_categories"):
        st.caption("Candidate (not assigned): " + ", ".join(names.get(c, c) for c in result["candidate_categories"]))
    if result.get("reasons"):
        st.caption("Reasons: " + ", ".join(result["reasons"]))


def render_ask(snap: dict[str, Any]) -> None:
    ui.page_title(
        "Ask the Engine",
        "See how the fixed rules read a piece of text.",
        "In the full local copy this page retrieves matching masked reviews by keyword. Here it runs the same local rule classifier on text you "
        "type. It does not call any AI model or API, and it stores nothing.",
    )
    _note()
    _restricted("Keyword retrieval over the collected reviews is available only in the full local copy.")
    st.markdown("#### Try the rules on your own text")
    st.caption("Write a sentence as a customer might. The text is classified in memory with classification_rules.yaml and is not stored. "
               "The result shows how the rules work; it is not a research finding. The full pipeline also applies dispositions and "
               "Claude-reviewed assignments, which are not part of this demonstration.")
    with st.form("public_ask_form"):
        text = st.text_area("Text to classify", value=SYNTHETIC_EXAMPLES[0], max_chars=600, height=90)
        submitted = st.form_submit_button("Classify with the rules", type="primary")
    if submitted or text:
        if text.strip() == SYNTHETIC_EXAMPLES[0]:
            st.caption(f"Default text: {SYNTHETIC_LABEL}")
        _classification_view(text)


def render_evidence(snap: dict[str, Any]) -> None:
    ui.page_title(
        "Evidence explorer",
        "How a single review becomes a rule result.",
        "In the full local copy this page traces every count to masked review text, its Evidence ID and the rule that matched. "
        "Here the same view is shown on synthetic sentences, together with the full rule catalogue.",
    )
    _note()
    _restricted("Golden-set records and their human annotations are private as well.")
    st.markdown("#### Synthetic demonstration (not customer reviews)")
    st.warning("Every sentence below was written for this demonstration. None is a customer review, and none is research evidence.")
    names = _category_names()
    rows = []
    for sentence in SYNTHETIC_EXAMPLES:
        result = _classify(sentence)
        rows.append({"Synthetic sentence": sentence, "Rule status": result["classification_status"],
                     "Pain points": ", ".join(names.get(c, c) for c in result["categories"]) or "none",
                     "Rules (outcome)": ", ".join(f"{e['rule_id']} ({e['outcome']})" for e in result["evidence"]) or "none"})
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    choice = st.selectbox("Inspect a synthetic sentence", SYNTHETIC_EXAMPLES)
    st.caption(SYNTHETIC_LABEL)
    st.write(f'"{choice}"')
    _classification_view(choice)
    st.markdown("#### Rule catalogue (classification_rules.yaml)")
    rules = _rules()
    category = st.selectbox("Category", list(rules.categories), format_func=lambda key: names.get(key, key))
    st.dataframe(pd.DataFrame([{"Rule ID": r.rule_id, "Strength": r.strength, "What it finds": r.description} for r in rules.rules if r.category == category]),
                 width="stretch", hide_index=True)
    st.caption(f"{len(rules.rules)} rules in {len(rules.categories)} categories, rules version {snap['source']['rule_version']}. Strong rules can assign a "
               "category on their own; weak rules need support and otherwise leave the review ambiguous.")


def render_quality(snap: dict[str, Any]) -> None:
    ui.page_title(
        "Quality & evaluation",
        "Are the stored results complete, consistent and how accurate are they?",
        "This page answers three questions: did the run process every eligible review, do the stored files agree with each other, and what is known "
        "about accuracy. No precision, recall, F1 or accuracy is reported, because no independent labelled sample exists.",
    )
    _note()
    q = snap["quality"]
    run_tab, golden_tab, approach_tab = st.tabs(["Run and integrity", "Golden set", "Approaches and history"])
    with run_tab:
        _terms(snap)
        st.markdown("#### Final dispositions (one per record)")
        _table(snap["overview"]["disposition_table"])
        a = q["reviewed_assignments"]
        st.caption(
            f"Claude-reviewed assignments (not human-validated): {a['applied']:,} records the rules left unresolved, "
            f"{a['excerpts_verified_in_masked_text']:,} exact excerpts verified in the masked text; "
            f"{a['kept_in_human_review_queue']:,} records left in the human review queue. Where the rules resolve a review, "
            f"no reviewed assignment is used ({a['ignored_because_the_rules_now_resolve_them']:,} ignored). Some held-out reviews "
            "influenced rule changes, so the held-out half is not independent validation; no accuracy score is reported."
        )
        st.markdown("#### Rule outcome before reviewed assignments")
        _table(q["result_table"])
        st.dataframe(pd.DataFrame(q["run_rows"], columns=["Field", "Value"]), width="stretch", hide_index=True)
        st.markdown("#### Integrity audit (when this snapshot was built)")
        if q["audit_passed"]:
            st.success("Every eligible review has exactly one result; every pain point traces to a rule and to exact wording; all totals match. "
                       "This shows the files are consistent, not that the labels are right.")
        else:
            st.error("The stored results failed the integrity audit when this snapshot was built.")
        _table(snap["overview"]["prepared_to_eligible"])
        queue = q["human_review_queue"]
        st.markdown(f"#### Human review queue ({queue['records']:,} records, not classified)")
        st.dataframe(pd.DataFrame(list(queue["by_reason"].items()), columns=["Reason (grouped)", "Records"]), width="stretch", hide_index=True)
        st.caption("Reasons are grouped; the detailed wording, the records and their Evidence IDs are not published because they can quote a review.")
        st.markdown("#### Rule outcome by star rating (before reviewed assignments)")
        _table(q["unresolved_by_rating"])
        st.caption(
            "These are the rules' own results: reviews the rules did not classify. Most with no matching rule are rated 4-5 stars (praise or "
            "off-topic); each now has a disposition from the rules, a Claude-reviewed assignment, or the human review queue."
        )
        st.markdown("#### Why the rules found no pain point")
        reasons = frame(q["unresolved_reasons"])
        st.dataframe(reasons, width="stretch", hide_index=True)
        ambiguous = int(reasons.loc[reasons["Result"] == "Ambiguous", "Reviews with this result"].max() or 0) if not reasons.empty else 0
        st.caption(
            f"Counts are reviews. Each review with no matching rule has exactly one reason. An ambiguous review can have several (for example generic "
            f"wording for two pain points), so its reason rows can add up to more than {ambiguous:,}. The run summary's reason_counts "
            f"({q['reason_mentions']:,}) is different: it counts every reason mention on all {snap['counts']['successfully_processed_count']:,} processed reviews, "
            "including notes on classified reviews such as a complaint with a 4-5 star rating. Rules can miss unusual wording, other languages and sarcasm."
        )
    with golden_tab:
        g = q["golden"]
        st.markdown("#### What the golden set is")
        st.markdown(
            f"- **Contains:** {g['labelled_records']} public reviews from the collected platform files, labelled by a person on "
            f"{g['codebook_fields']} fields of the project codebook (for example the barrier to rebooking). "
            f"{g['usable_records']} are usable; review 8 is excluded for privacy.\n"
            "- **Used for:** a development check while the rules were written, and earlier to score the retired AI classifier. "
            "Its records are withheld from the corpus run, so they are not counted twice.\n"
            "- **Why it is not an independent evaluation:**\n"
            + "".join(f"    - {line}\n" for line in g["why_not_an_evaluation"])
        )
        st.caption("So the accuracy of the rules is unknown. Measuring it would need a fresh random sample, labelled by people who have not seen the rules' answers.")
        check = g["development_check"]
        st.markdown("#### Development check (agreement counts, not accuracy)")
        cards = st.columns(3)
        cards[0].metric("Usable records", str(check.get("eligible_record_count")))
        cards[1].metric("Same pain points as the mapped human label", str(check.get("same_categories")))
        cards[2].metric("Different", str(check.get("different_categories")))
        st.caption("Agreement on a development set that shaped the rules; not accuracy, precision, recall or F1. The individual golden-set records "
                   "and their labels are private and not published.")
        adj = g["adjudication"]
        if adj.get("records"):
            st.markdown("#### Adjudication record")
            st.caption(
                f"The adjudication file records, for {adj['records']} records and {adj['fields']} fields, which value a person kept where the human "
                "label and the retired AI label differed. Where the AI value was kept "
                f"({', '.join(adj.get('prediction_kept_in_fields') or []) or 'no field'}) the result is not independent, so this file is never used "
                "to score a classifier. The original human labels are unchanged."
            )
            st.dataframe(pd.DataFrame([[k, v] for k, v in sorted((adj.get("by_source") or {}).items())], columns=["Value kept came from", "Fields"]),
                         width="stretch", hide_index=True)
    with approach_tab:
        st.markdown("#### Classification approaches")
        st.dataframe(pd.DataFrame(q["approach_rows"], columns=["Approach", "Status", "What exists", "Folder"]), width="stretch", hide_index=True)
        ai = q["golden"]["retired_ai"]
        st.caption(
            f"The retired AI classifier (run {ai.get('predictions_run') or 'unidentified'}) labelled {ai['labelled']} of {ai['eligible']} "
            f"golden records; {ai['field_disagreements']} field-level disagreements with the human labels are stored locally. "
            "No accuracy figure is shown for it: the approach was retired and 32 records are too few for a reliable rate."
        )
        st.markdown("#### Pipeline stages")
        _table(snap["overview"]["pipeline_status"])


def render_how(snap: dict[str, Any]) -> None:
    ui.page_title(
        "How it works / limitations",
        "A research instrument, not a retention calculator.",
        "How public reviews become the counts on this dashboard, and what they can't show.",
    )
    _note()
    st.markdown("#### Pipeline")
    steps = snap["how"]["steps"]
    cols = st.columns(len(steps))
    for col, (number, title, detail) in zip(cols, steps):
        with col:
            with st.container(border=True):
                st.markdown(f"**{number}**")
                st.markdown(f"#### {title}")
                st.write(detail)
    st.markdown("#### Classification approaches")
    st.dataframe(pd.DataFrame(snap["quality"]["approach_rows"], columns=["Approach", "Status", "What exists", "Folder"]), width="stretch", hide_index=True)
    st.markdown("#### Connected artifacts (local copy)")
    st.dataframe(pd.DataFrame(snap["how"]["artifacts"], columns=["Artifact", "Observed content", "Role"]), width="stretch", hide_index=True)
    st.caption(f"All of these are private and stay local except classification_rules.yaml. This deployment reads {SNAPSHOT_PATH.parent.name}/{SNAPSHOT_PATH.name}, "
               "an aggregate summary of them built with `python -m dashboard.public_snapshot`.")
    st.markdown("#### Limitations")
    for limitation in [*pages.LIMITATIONS,
                       "This public deployment shows aggregates only: review text, excerpts, Evidence IDs and golden-set records stay private."]:
        st.markdown(f"- {limitation}")


# ----------------------------------------------------------------------------------------------------------- app
PAGES = [
    (render_overview, "Key Findings", "key-findings"),
    (render_pain_points, "Pain Points", "pain-points"),
    (render_questions, "Discovery Questions", "discovery-questions"),
    (render_segments, "Customer Segments", "customer-segments"),
    (render_opportunities, "Opportunity Areas", "opportunities"),
    (render_ask, "Ask the Engine", "ask-the-engine"),
    (render_evidence, "Evidence Explorer", "evidence-explorer"),
    (render_quality, "Quality & Evaluation", "quality-evaluation"),
    (render_how, "How It Works", "how-it-works"),
]


def run() -> None:
    """The public app: the nine pages from the public snapshot."""
    ui.inject_css()
    snap = load_snapshot()
    if snap is None:
        st.error(f"The public data file {SNAPSHOT_PATH.parent.name}/{SNAPSHOT_PATH.name} is missing or unreadable, and the private local data "
                 "is not present. Build it from a local copy that has the data: python -m dashboard.public_snapshot")
        st.stop()
    navigation = [st.Page(partial(render, snap), title=title, url_path=path, default=i == 0) for i, (render, title, path) in enumerate(PAGES)]
    st.navigation(navigation, position="top").run()
