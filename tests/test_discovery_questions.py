"""The discovery-question engine: evidence retrieval, statuses, traceability and scope. Prints no review text."""
from __future__ import annotations

import pytest

import pipeline.discovery_questions as dq
import pipeline.run_rule_classification as runner
from dashboard.redact import mask_names

HAVE_DATA = (runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME).exists() and runner.PREPARED_PATH.exists()
needs_data = pytest.mark.skipif(not HAVE_DATA, reason="stored results not available")


def _row(n, disposition="positive_feedback", rating=5, categories=(), reviewed=(), source="google_play", month="2026-09"):
    return {"evidence_id": f"ev_{n:032x}", "disposition": disposition, "rating": rating, "categories": list(categories),
            "reviewed_categories": list(reviewed), "source": source, "publication_timestamp": f"{month}-10", "label_source": "rule",
            "evidence": [], "reviewed_evidence": []}


def _corpus(texts: dict[int, str], **rows):
    built = [rows.get(f"r{n}") or _row(n) for n in texts]
    records = {f"ev_{n:032x}": {"evidence_id": f"ev_{n:032x}", "text_masked": t, "raw_relative_path": "data/raw/customer_feedback/google_play/x.csv"}
               for n, t in texts.items()}
    return dq.build_corpus(built, records, window=("2026-08-01", "2026-11-28"))


def test_queue_and_failed_records_are_set_aside_and_never_cited():
    corpus = _corpus({1: "the warranty was not honoured", 2: "the warranty was not honoured", 3: "warranty claim refused"},
                     r2=_row(2, disposition="review_needed"), r3=_row(3, disposition="failed"))
    assert [r["evidence_id"][-1] for r in corpus.rows] == ["1"]
    assert corpus.scope["human_review_queue_set_aside"] == 1 and corpus.scope["failed_set_aside"] == 1
    result = dq.answer(dq.QUESTIONS[0], corpus)
    assert {e["evidence_id"] for e in result["evidence"]} <= {r["evidence_id"] for r in corpus.rows}


def test_findings_use_signals_labels_and_their_filters():
    corpus = _corpus({1: "Highly recommend, the technician was very polite", 2: "never to use again, highly recommend nothing",
                      3: "they cancelled twice", 4: "I will recommend this to my friends and family", 5: "my neighbour told me about a local plumber"},
                     r3=_row(3, categories=["booking"], rating=1))
    q4 = next(q for q in dq.QUESTIONS if q.number == 4)
    rows = {f.key: dq._matches(corpus, f) for f in q4.findings}
    assert [r["evidence_id"][-1] for r in rows["r_professional"]] == ["1"]          # return intent AND praise; never-again excluded
    q6 = next(q for q in dq.QUESTIONS if q.number == 6)
    groups = {f.key: dq._matches(corpus, f) for f in q6.findings}
    assert "2" not in [r["evidence_id"][-1] for r in groups["return_group"]] and "2" in [r["evidence_id"][-1] for r in groups["non_return_group"]]
    q5 = next(q for q in dq.QUESTIONS if q.number == 5)
    found = {f.key: [r["evidence_id"][-1] for r in dq._matches(corpus, f)] for f in q5.findings}
    assert found["neighbours_family"] == ["5"] and found["local"] == ["5"]           # "recommend to my friends" is not who they turn to


def test_status_follows_the_evidence_and_the_question():
    answered = next(q for q in dq.QUESTIONS if q.best_status == dq.ANSWERED)
    partial = next(q for q in dq.QUESTIONS if q.best_status == dq.PARTIAL)
    assert dq._status(answered, 2) == dq.UNAVAILABLE and dq._status(answered, 10) == dq.PARTIAL and dq._status(answered, 500) == dq.ANSWERED
    assert dq._status(partial, 5000) == dq.PARTIAL       # never better than the corpus can support
    assert {q.number for q in dq.QUESTIONS if q.best_status == dq.ANSWERED} == {1, 4, 8}


def test_excerpts_come_from_the_record_and_skip_likely_names():
    text = "Booked a cleaning. The   fridge leakage issue returned within 7 days and support refused."
    corpus = _corpus({1: text, 2: "Zorvex Quillamji said the problem came back again after the visit"})
    finding = next(f for f in dq.QUESTIONS[0].findings if f.key == "recurrence")
    evidence = dq._evidence(corpus, finding, corpus.rows)
    assert [e["evidence_id"][-1] for e in evidence] == ["1"]                        # the second excerpt holds an unmasked-looking name
    core = evidence[0]["excerpt"].removeprefix("... ").removesuffix(" ...")
    assert core in mask_names(" ".join(text.split()))


def test_tied_pain_point_counts_have_a_fixed_order():
    from collections import Counter

    # Equal counts follow the rules-file order, whatever order the labels were counted in (they come from sets).
    for counts in (Counter({"quality": 6, "support": 6, "booking": 10}), Counter({"support": 6, "booking": 10, "quality": 6})):
        assert dq._most_common(counts, 3) == [("booking", 10), ("support", 6), ("quality", 6)]


def test_question_7_marks_unrecorded_dimensions_unavailable():
    corpus = _corpus({n: "I will book again, kids at home, Pune, cleaning was great" for n in range(1, 8)})
    result = dq.answer(next(q for q in dq.QUESTIONS if q.number == 7), corpus)
    dims = result["dimensions"]
    assert set(dims["unavailable"]) == {"city", "household type", "how the customer first found Urban Company"}
    assert set(dims["recorded_fields"]) == {"source platform", "star rating", "publication month"}
    assert "unavailable" in result["synthesis"] and result["status"] in (dq.PARTIAL, dq.UNAVAILABLE)


@needs_data
def test_real_answers_are_complete_traceable_and_scoped():
    result = dq.answer_all()
    corpus = dq.load_corpus()
    ids = {r["evidence_id"] for r in corpus.rows}
    assert [a["number"] for a in result["answers"]] == list(range(1, 9))
    assert all(a["status"] in (dq.ANSWERED, dq.PARTIAL, dq.UNAVAILABLE) and a["synthesis"] for a in result["answers"])
    assert {a["number"] for a in result["answers"] if a["status"] == dq.PARTIAL} >= {6, 7}     # stated intent only; dimensions missing
    for a in result["answers"]:
        cited = [e["evidence_id"] for e in a["evidence"]]
        assert len(cited) == len(set(cited)) and set(cited) <= ids
        for e in a["evidence"]:
            core = e["excerpt"].removeprefix("... ").removesuffix(" ...")
            assert core in mask_names(" ".join(corpus.text[e["evidence_id"]].split()))
    scope = result["scope"]
    assert scope["records_used_for_answers"] + scope["human_review_queue_set_aside"] + scope["failed_set_aside"] == scope["input_records"]
    claude = scope["claude_collected"]
    # Present in the input is not the same as used: the human review queue is set aside.
    assert claude["in_input"] == scope["by_source"].get("consumercomplaints_in", 0) > 0
    assert claude["used_for_answers"] == scope["used_by_source"].get("consumercomplaints_in", 0) == claude["in_input"] - len(claude["in_input_but_set_aside"])
    assert claude["prepared"] == claude["in_input"] + claude["not_in_input_total"] == sum(claude["collected_per_collection_logs"].values())
    assert claude["not_in_input"].get("consumercomplaints_in: held for privacy review, published inside the window") == 2
    assert claude["cited_as_an_excerpt"] <= claude["matched_by_at_least_one_finding"] <= claude["used_for_answers"]
    assert not any(i.startswith(("ev_59617185", "ev_c1512c1e")) for i in ids)
    # Every supplied source is in the answer corpus.
    assert {"google_play", "apple_store", "trustpilot", "mouthshut_page_extract", "consumercomplaints_in"} <= set(scope["used_by_source"])
    window = scope["window"]
    assert window[0] <= scope["used_published_range"][0] <= scope["used_published_range"][1] <= window[1]


@needs_data
def test_q8_describes_recurrence_without_claiming_prevalence():
    q8 = dq.answer_all()["answers"][7]
    assert "consistent" not in q8["synthesis"].lower() and "not prevalence" in q8["synthesis"]
    for f in q8["findings"]:
        months, of = f["recurrence"]["publication months"].split(" of ")
        assert int(months) <= int(of) and f["recurrence"]["tentative service groupings"].endswith(f"of {len(dq.SERVICE_CUES)}")
    only_big = [f["title"].lower() for f in q8["findings"] if f["recurrence"]["reviews from sources other than Google Play and the App Store"] == 0]
    assert all(title in q8["synthesis"] for title in only_big)


@needs_data
def test_saved_answers_are_the_current_run():
    import json

    if not dq.OUTPUT_PATH.exists():
        pytest.skip("no saved answers")
    saved = json.loads(dq.OUTPUT_PATH.read_text(encoding="utf-8"))
    assert saved.get("inputs_fingerprint") == dq.inputs_fingerprint(), "rerun: python -m pipeline.discovery_questions"
    assert saved == json.loads(json.dumps(dq.answer_all()))


@needs_data
def test_the_discovery_page_shows_all_eight_answers():
    from streamlit.testing.v1 import AppTest

    def page():
        from dashboard import pages
        from dashboard.data import load_dashboard_data

        pages.render_questions(load_dashboard_data())

    app = AppTest.from_function(page, default_timeout=180).run()
    assert not app.exception
    labels = [e.label for e in app.expander]
    assert len([l for l in labels if l.startswith("Q")]) == 8
    text = " ".join(str(e.value) for e in [*app.markdown, *app.caption, *app.info])
    assert "Not supplied yet" in text and "not validated" in text and "Claude-collected" in text
