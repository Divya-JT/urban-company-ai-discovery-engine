"""Offline tests of the local rule-based classification, its evaluation and its dashboard views.

Review texts here are made up. Outputs go to tmp_path; data/ is only read (tests/conftest.py).
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import dashboard.data as dashboard_data
import pipeline.evaluate_rules as evaluation
import pipeline.run_rule_classification as runner
from pipeline.corpus_scope import CorpusScope
from pipeline.legacy_llm import legacy_llm_enabled  # the real function; conftest patches the module attribute
from pipeline.rule_classifier import RULES_PATH, Normalized, RuleConfigError, classify_text, load_rules, parse_rules

ROOT = Path(__file__).resolve().parents[1]
RULES = load_rules()
SCOPE = CorpusScope(("2026-08-01", "2026-11-28"), (), 1)
NAMES = {
    "support": "Customer Support & Issue Resolution", "app": "App Usability & Service Discovery",
    "booking": "Booking, Scheduling & Arrival Reliability", "quality": "Service Quality & Incomplete Outcomes",
    "pricing": "Pricing & Unexpected Charges", "conduct": "Professional Conduct & Trust",
}
# Added in rules 1.2.0 (2026-12-02, approved): two service pain points and the separate company-policy category.
NEW_NAMES = {"device": "Own-brand Device Reliability", "packages": "Packages, Memberships & Minimum Orders",
             "policy": "Company Policy & Worker Treatment (not a service pain point)"}
ALL_NAMES = {**NAMES, **NEW_NAMES}
OUTPUTS_EXIST = runner.OUTPUT_DIR.exists() and runner.PREPARED_PATH.exists()


def classify(text):
    return classify_text(text, RULES)


def eid(number):
    return f"ev_{number:032x}"


def record(number, text="The technician arrived two hours late.", **changes):
    return {
        "evidence_id": eid(number), "source": "google_play", "record_type": "customer_review", "rating": 1.0,
        "publication_timestamp": "2026-09-01", "privacy_status": "safe", "privacy_review_required": False,
        "privacy_review_reasons": [], "text_masked": text, "username": "RAW USER", **changes,
    }


def corpus_files(tmp_path, records, decisions=None, raw_lines=()):
    prepared, manifest = tmp_path / "prepared.jsonl", tmp_path / "manifest.json"
    prepared.write_text("".join(json.dumps(r) + "\n" for r in records) + "".join(line + "\n" for line in raw_lines), encoding="utf-8")
    table = {r["evidence_id"]: {"processing_eligibility": "eligible_for_external_ai_processing"} for r in records}
    for key, value in (decisions or {}).items():
        table[key] = {"processing_eligibility": value}
    manifest.write_text(json.dumps({"records_by_evidence_id": table}), encoding="utf-8")
    return [(prepared, manifest)]


def run(tmp_path, parts, **changes):
    return runner.run(parts=parts, output_dir=tmp_path / "out", rules=RULES, scope=SCOPE, **{"now": "T1", **changes})


def rows(tmp_path):
    return [json.loads(line) for line in (tmp_path / "out" / runner.CLASSIFICATIONS_NAME).read_text(encoding="utf-8").splitlines()]


# ================================================================== categories and evidence

def test_the_categories_are_the_projects_own():
    assert {c: item["name"] for c, item in RULES.categories.items()} == ALL_NAMES
    # Company policy is reported apart from the service pain points; nothing else is.
    assert {c for c, item in RULES.categories.items() if item.get("service_pain_point") is False} == {"policy"}
    themes = ROOT / "data" / "export" / "customer_themes.json"
    if themes.exists():
        exported = {t["theme_id"]: t["theme_name"] for t in json.loads(themes.read_text(encoding="utf-8"))}
        # The earlier keyword export covers the original six categories only.
        assert exported == {RULES.categories[c]["theme_id"]: RULES.categories[c]["name"] for c in NAMES}


@pytest.mark.parametrize(("text", "category"), [
    ("No customer care number is listed anywhere.", "support"), ("Only a useless chatbot replies.", "support"),
    ("I still have not received my refund.", "support"), ("So far our issue is not resolved.", "support"), ("Worst customer support", "support"),
    ("The app keeps crashing.", "app"), ("Sadly the service is not available in our area", "app"), ("Unable to login", "app"), ("Their app is not user friendly for elders", "app"),
    ("The professional arrived 45 minutes late.", "booking"), ("Nobody came for the booking.", "booking"),
    ("They cancelled my booking at the last minute", "booking"), ("No slots available", "booking"), ("banda time pe nahi aata", "booking"),
    ("The technician damaged my AC.", "quality"), ("They did not clean the bathroom properly.", "quality"), ("Unskilled plumber", "quality"),
    ("The machine stopped working after the service", "quality"), ("Poor quality cleaning", "quality"),
    ("They charged extra money.", "pricing"), ("Hidden charges everywhere", "pricing"), ("Very expensive", "pricing"), ("They charged a cancellation fee", "pricing"),
    ("The beautician was rude.", "conduct"), ("Honestly this whole thing is a scam", "conduct"), ("Very unprofessional staff", "conduct"), ("I can't trust them", "conduct"),
])
def test_each_category_is_matched_with_evidence(text, category):
    result = classify(text)
    assert category in result["categories"] and result["classification_status"] == "classified"
    match = next(e for e in result["evidence"] if e["category"] == category and e["outcome"] == "supports")
    assert match["matched_phrase"] in text and any(rule.rule_id == match["rule_id"] for rule in RULES.rules)


def test_every_category_has_rules_and_every_rule_is_documented():
    raw = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    assert {r["category"] for r in raw["rules"]} == set(ALL_NAMES)
    for rule in raw["rules"]:
        assert {"id", "category", "strength", "priority", "description", "patterns"} <= set(rule), rule["id"]


def test_several_pain_points_in_one_review():
    assert classify("The app crashed and I was charged an unexpected fee.")["categories"] == ["app", "pricing"]
    result = classify("He came late, damaged the sofa and was rude. No customer support either!")
    assert set(result["categories"]) == {"booking", "quality", "conduct", "support"}


# Rules 1.1.0: wording found in reviews that 1.0.0 left unmatched (made-up sentences in the same forms).
@pytest.mark.parametrize(("text", "category"), [
    ("Two of my slots got cancelled this week.", "booking"),
    ("They cancel at the end moment every time.", "booking"),
    ("They keep cancelling slots after confirmation.", "booking"),
    ("They take too much charge for every visit.", "pricing"),
    ("Trapping customers with surge pricing.", "pricing"),
    ("Lately their prices have hit the roof.", "pricing"),
    ("They always quote high for electrical work.", "pricing"),
    ("The price goes up and down every single week.", "pricing"),
    ("Help through Ria is pathetic, it goes in loops.", "support"),
    ("The AI help is useless.", "support"),
    ("The app doesn't provide any service in our area now.", "app"),
    ("No service in my pin 600001.", "app"),
    ("There is zero support from them.", "support"),
    ("Zero quality control these days.", "quality"),
    ("Promised 2 hours, giving only 90 mins.", "quality"),
    ("Lately the service has started degrading badly.", "quality"),
])
def test_rules_1_1_0_cover_wording_left_unmatched_before(text, category):
    result = classify(text)
    assert category in result["categories"], result


@pytest.mark.parametrize(("text", "category"), [
    ("Requested cancellation at the end moment.", "booking"),  # who asked is unclear
    ("They declined to provide the service.", "quality"),  # a refusal, not declining quality
    ("Zero issues, the cleaning was great.", "quality"),
    ("Their charges are not high at all.", "pricing"),  # negated
    ("If there is surge pricing I may not book.", "pricing"),  # hypothetical
])
def test_rules_1_1_0_leave_unclear_wording_out(text, category):
    assert category not in classify(text)["categories"]


# ================================================================== context

@pytest.mark.parametrize("text", [
    "The professional was not late.", "The plumber wasn't rude", "The plumber wasn’t rude", "No hidden charges", "The app does not crash",
    "There was no delay", "Never overcharged me", "They came without any delay", "It is not a scam or fraud", "Good work without extra cost",
])
def test_negated_mentions_do_not_count(text):
    result = classify(text)
    assert result["categories"] == [] and result["classification_status"] == "unmatched"
    assert {e["outcome"] for e in result["evidence"]} == {"negated"} and any(r.startswith("negated:") for r in result["reasons"])


def test_negation_stays_in_its_own_clause():
    assert classify("The price was not a problem but the plumber was rude")["categories"] == ["conduct"]
    assert classify("Not late, rude")["categories"] == ["conduct"]


@pytest.mark.parametrize(("text", "category"), [
    ("Not only late but also rude", "conduct"), ("Never experienced such rude staff", "conduct"), ("No doubt they are fraud", "conduct"),
    ("None of the electricians arrive on time", "booking"), ("They never came", "booking"), ("Cancelled without any notice", "booking"),
    ("Charged me without providing any service", "pricing"),
])
def test_words_that_look_like_negation_but_are_not(text, category):
    assert category in classify(text)["categories"]


@pytest.mark.parametrize(("text", "category"), [
    ("He was on time last week but arrived late today", "booking"), ("Prices are reasonable. Prices are very high.", "pricing"),
    ("The plumber was polite, then he became rude", "conduct"), ("No delay last time. This time there was a delay.", "booking"),
])
def test_contradictory_statements_go_to_review(text, category):
    result = classify(text)
    assert result["categories"] == [] and result["classification_status"] == "ambiguous"
    assert category in result["candidate_categories"] and result["requires_review"] and f"contradictory_evidence:{category}" in result["reasons"]


def test_contradiction_shows_both_sides():
    evidence = classify("He was on time last week but arrived late today")["evidence"]
    assert {(e["outcome"], e["matched_phrase"]) for e in evidence} == {("supports", "arrived late"), ("contradicts", "was on time")}


@pytest.mark.parametrize("text", ["bad service", "Worst app", "Not satisfied", "unreliable", "waste of money"])
def test_generic_complaints_are_ambiguous_not_classified(text):
    result = classify(text)
    assert result["classification_status"] == "ambiguous" and result["categories"] == [] and result["requires_review"]
    assert result["reasons"][0].startswith("generic_complaint_only:")


def test_a_specific_complaint_outranks_a_generic_one():
    result = classify("Bad service. They charged extra money.")
    assert result["categories"] == ["pricing"] and result["candidate_categories"] == [] and not result["requires_review"]


def test_conditional_statements_and_other_providers_are_not_evidence():
    assert classify("If the professional is late you get money back")["classification_status"] == "ambiguous"
    result = classify("Unlike local vendors who overcharge, they are good")
    assert result["categories"] == [] and result["reasons"] == ["other_provider:pricing"]


@pytest.mark.parametrize("text", ["Great service", "ok", "Good", "bahut achha kaam kiya bhaiya ne", "expensive sofa cleaned well", "I joined late night", "InstaHelp is nice help",
                                  "We don't need deep cleaning this month", "no single stain or spot left behind"])
def test_unmatched_reviews_are_not_forced_into_a_category(text):
    result = classify(text)
    assert result["classification_status"] == "unmatched" and result["categories"] == [] == result["candidate_categories"]


@pytest.mark.parametrize("text", ["", "   ", "\n", "\U0001F621\U0001F44E", "...!!!"])
def test_empty_text(text):
    result = classify(text)
    assert result["classification_status"] == "unmatched" and result["reasons"] == ["empty_text"]


def test_unsupported_script_is_named_and_non_text_is_refused():
    assert classify("बहुत अच्छा")["reasons"] == ["script_not_covered_by_rules"]
    with pytest.raises(TypeError):
        classify(None)


@pytest.mark.parametrize(("text", "category"), [
    ("CUSTOMER CARE IS WORST THIS YEAR", "support"), ("froud company", "conduct"), ("profesional came laaaate.He was late", "booking"),
    ("costumer care no response", "support"), ("App.is.so.very.slow", "app") , ("VERY EXPENCIVE!!!", "pricing"), ("They didn’t come today", "booking"),
    ("rude,behavior", "conduct"),
])
def test_spelling_case_and_punctuation(text, category):
    if text == "App.is.so.very.slow":  # a full stop ends a sentence, so this is deliberately not joined
        assert classify(text)["categories"] == []
        return
    assert category in classify(text)["categories"]


def test_matched_phrases_are_the_exact_original_wording():
    text = "Booked… the  TECHNICIAN   didn’t   come!!"
    phrases = [e["matched_phrase"] for e in classify(text)["evidence"]]
    assert phrases and all(p in text for p in phrases)
    assert Normalized("Goood worsttt", {}).text == "good worst" and Normalized("Rs.500 at 9.30", {}).text == "rs 500 at 9 30"


def test_classification_is_deterministic():
    text = "Late, rude, expensive and the app crashed. No refund."
    assert json.dumps(classify(text)) == json.dumps(classify(text)) == json.dumps(classify_text(text, parse_rules(RULES_PATH.read_bytes())))


# ================================================================== rule configuration

def _config(**changes):
    base = {
        "version": "9", "categories": {"a": {"name": "A"}}, "terms": {"X": ["one", "two"]}, "negation": {"window": 3, "cues": ["not"]},
        "rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": ["<X> ~1 late"]}],
    }
    return yaml.safe_dump({**base, **changes}).encode()


def test_rule_terms_gaps_and_requirements():
    rules = parse_rules(_config())
    assert classify_text("one very late", rules)["categories"] == ["a"] and classify_text("one a b late", rules)["categories"] == []
    assert classify_text("one. late", rules)["categories"] == []  # never across sentences
    rule = {"id": "R1", "category": "a", "strength": "strong", "patterns": ["late"], "requires": ["came"], "exclude": ["late night"]}
    rules = parse_rules(_config(rules=[rule]))
    assert [bool(classify_text(t, rules)["categories"]) for t in ("came late", "late", "came late night", "late. came")] == [True, False, False, False]


@pytest.mark.parametrize("changes", [
    {"version": None}, {"categories": {}}, {"rules": []}, {"rules": [{"id": "R1", "category": "zzz", "strength": "strong", "patterns": ["x"]}]},
    {"rules": [{"id": "R1", "category": "a", "strength": "maybe", "patterns": ["x"]}]}, {"rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": []}]},
    {"rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": ["("]}]}, {"rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": ["<NOPE>"]}]},
    {"rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": ["x*"]}]}, {"rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": ["x ~3"]}]},
    {"rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": ["x"]}] * 2}, {"terms": {"X": [False]}}, {"negation": {"cues": [False]}},
    {"rules": [{"id": "R1", "category": "a", "strength": "strong", "patterns": ["x"], "contradicted_by": ["nope"]}]},
])
def test_invalid_rules_are_refused(changes):
    with pytest.raises(RuleConfigError):
        parse_rules(_config(**changes))


def test_missing_or_broken_rules_file(tmp_path):
    with pytest.raises(RuleConfigError):
        load_rules(tmp_path / "none.yaml")
    (tmp_path / "bad.yaml").write_text("a: [", encoding="utf-8")
    with pytest.raises(RuleConfigError):
        load_rules(tmp_path / "bad.yaml")


# ================================================================== corpus run

def test_run_accounts_for_every_record(tmp_path):
    records = [record(1), record(2, "bad service"), record(3, "Great"), record(4, ""), record(5, None), record(6, "He was rude. He was rude.")]
    summary = run(tmp_path, corpus_files(tmp_path, records))
    assert (summary["eligible_record_count"], summary["classified_count"], summary["ambiguous_count"], summary["unmatched_count"], summary["failed_count"]) == (6, 2, 1, 2, 1)
    assert summary["classified_count"] + summary["ambiguous_count"] + summary["unmatched_count"] + summary["failed_count"] == 6
    assert summary["successfully_processed_count"] == 5 and summary["failed_by_type"] == {"missing_or_invalid_text": 1}
    assert summary["processing_complete"] is False and summary["run_status"] == "finished_with_problems"
    found = {row["evidence_id"]: row for row in rows(tmp_path)}
    assert len(found) == len(rows(tmp_path)) == 6 and found[eid(5)]["prediction_status"] == "error"
    assert found[eid(6)]["categories"] == ["conduct"]


def test_rows_are_traceable_and_private(tmp_path):
    run(tmp_path, corpus_files(tmp_path, [record(1)]))
    (row,) = rows(tmp_path)
    assert row["evidence"][0] == {"rule_id": "BKG-01", "category": "booking", "strength": "strong", "outcome": "supports", "matched_phrase": "technician arrived two hours late"}
    assert row["rule_version"] == RULES.version and row["rules_sha256"] == RULES.sha256 and row["classification_method"] == "local_rule_based"
    assert row["classified_at_utc"] == "T1" and len(row["text_sha256"]) == 64 and row["in_date_window"] is True
    assert "text_masked" not in row and "RAW USER" not in json.dumps(row)


def test_rerun_is_byte_identical_and_never_duplicates(tmp_path):
    parts = corpus_files(tmp_path, [record(1), record(2, "Great")])
    run(tmp_path, parts)
    before = {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()}
    run(tmp_path, parts, now="T2")
    assert {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()} == before
    # A changed review gets a new timestamp; the other keeps its own.
    run(tmp_path, corpus_files(tmp_path, [record(1), record(2, "The app crashed")]), now="T3")
    assert [(r["evidence_id"], r["classified_at_utc"]) for r in rows(tmp_path)] == [(eid(1), "T1"), (eid(2), "T3")]


def test_duplicate_records_are_counted_once_and_shared_text_is_reported(tmp_path):
    summary = run(tmp_path, corpus_files(tmp_path, [record(1), record(1, "other text"), record(2, "Great"), record(3, "Great")]))
    assert summary["duplicate_record_count"] == 1 and summary["eligible_record_count"] == 3 and len(rows(tmp_path)) == 3
    assert rows(tmp_path)[0]["categories"] == ["booking"] and summary["repeated_text"] == {"distinct_texts": 2, "records_sharing_a_text": 2}


@pytest.mark.parametrize(("changes", "reason"), [
    ({"evidence_id": runner.REVIEW_8_EVIDENCE_ID}, "privacy_review_8"), ({"record_type": "web_page"}, "privacy_not_a_customer_review"),
    ({"privacy_review_required": True}, "privacy_review_required"), ({"privacy_status": "review_required"}, "privacy_review_required"),
    ({"privacy_review_reasons": ["x"]}, "privacy_review_reasons"), ({"text_masked": "He was late, call 9876543210"}, "privacy_residual_pii"),
])
def test_privacy_gates_hold_even_for_records_marked_eligible(tmp_path, changes, reason):
    summary = run(tmp_path, corpus_files(tmp_path, [record(1, **changes)]))
    (row,) = rows(tmp_path)
    assert summary["failed_by_type"] == {reason: 1} and row["categories"] == [] == row["evidence"] and "9876543210" not in json.dumps(row)


def test_privacy_exclusions_are_kept_out_and_counted(tmp_path):
    records = [record(1), record(2), record(3), record(4)]
    parts = corpus_files(tmp_path, records, {eid(2): "excluded", eid(3): "requires_manual_review"})
    table = json.loads(parts[0][1].read_text(encoding="utf-8"))
    del table["records_by_evidence_id"][eid(4)]
    table["records_by_evidence_id"][eid(9)] = {"processing_eligibility": "eligible_for_external_ai_processing"}
    parts[0][1].write_text(json.dumps(table), encoding="utf-8")
    summary = run(tmp_path, parts)
    assert summary["privacy_excluded"] == {"excluded": 1, "requires_manual_review": 1} and summary["not_in_privacy_manifest_count"] == 1
    assert {r["evidence_id"]: r["classification_status"] for r in rows(tmp_path)} == {eid(1): "classified", eid(9): "failed"}
    assert summary["failed_by_type"] == {"missing_prepared_record": 1} and not summary["processing_complete"]


def test_malformed_lines_are_counted_not_hidden(tmp_path):
    summary = run(tmp_path, corpus_files(tmp_path, [record(1)], raw_lines=["{broken", "[1]", '{"text_masked": "no id"}']))
    assert summary["malformed_line_count"] == 3 and summary["classified_count"] == 1 and not summary["processing_complete"]


def test_one_crashing_record_does_not_hide_the_others(tmp_path, monkeypatch):
    real = runner.classify_text
    monkeypatch.setattr(runner, "classify_text", lambda text, rules: 1 / 0 if text == "boom" else real(text, rules))
    summary = run(tmp_path, corpus_files(tmp_path, [record(1), record(2, "boom")]))
    assert summary["failed_by_type"] == {"classifier_error_ZeroDivisionError": 1} and summary["classified_count"] == 1


def test_unreadable_inputs_write_nothing(tmp_path, monkeypatch, capsys):
    with pytest.raises(runner.RuleRunError):
        run(tmp_path, [(tmp_path / "none.jsonl", tmp_path / "none.json")])
    monkeypatch.setattr(runner, "corpus_parts", lambda scope: [(tmp_path / "none.jsonl", tmp_path / "none.json")])
    assert runner.main(["--output-dir", str(tmp_path / "out")]) == 1 and "nothing was written" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


def test_check_mode_writes_nothing(tmp_path, monkeypatch, capsys):
    parts = corpus_files(tmp_path, [record(1)])
    monkeypatch.setattr(runner, "corpus_parts", lambda scope: parts)
    monkeypatch.setattr(runner.CorpusScope, "from_config", classmethod(lambda cls, path=None: SCOPE))  # made-up scope; no private list
    assert runner.main(["--check", "--output-dir", str(tmp_path / "out")]) == 0 and not (tmp_path / "out").exists()
    assert "Processing complete: yes" in capsys.readouterr().out


@pytest.mark.parametrize(("rating", "review"), [(5.0, True), (4, True), (3, False), (1, False), (None, False), ("n/a", False)])
def test_rating_never_changes_the_result_only_asks_for_review(tmp_path, rating, review):
    run(tmp_path, corpus_files(tmp_path, [record(1, rating=rating)]))
    (row,) = rows(tmp_path)
    assert row["categories"] == ["booking"] and row["classification_status"] == "classified" and row["requires_review"] is review


def test_the_run_touches_only_its_own_folder():
    assert runner.OUTPUT_DIR.name == "classification_rule_based" and evaluation.OUTPUT_DIR.name == "rule_based"
    source = (ROOT / "pipeline" / "run_rule_classification.py").read_text(encoding="utf-8")
    assert "active_run_paths" not in source


# ================================================================== the real corpus and stored results

@pytest.mark.skipif(not OUTPUTS_EXIST, reason="prepared corpus or stored results not available")
def test_stored_results_cover_the_whole_eligible_corpus_and_reproduce():
    summary = runner.run(write=False)
    stored = json.loads((runner.OUTPUT_DIR / runner.CHECKPOINT_NAME).read_text(encoding="utf-8"))
    assert summary["processing_complete"] and {k: v for k, v in stored.items() if k != "updated_at_utc"} == json.loads(json.dumps(summary))
    scope = CorpusScope.from_config()
    corpus = runner.load_corpus(runner.corpus_parts(scope), scope.date_window, scope.withheld)
    stored_rows = [row for _, row in runner._jsonl(runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME)]
    assert [r["evidence_id"] for r in stored_rows] == list(corpus["eligible"]) and len(stored_rows) == summary["eligible_record_count"]
    assert all(e["matched_phrase"] in corpus["eligible"][r["evidence_id"]]["text_masked"] for r in stored_rows for e in r["evidence"])



# ================================================================== golden-set evaluation

def golden_row(number, text, labels):
    return {"evidence_id": eid(number), "review_number": str(number), "source": "s", "text_masked": text, "repeat_barrier": labels}


def test_human_labels_map_to_categories():
    assert evaluation.human_categories("service_recovery|price_or_value", RULES) == ({"support", "pricing"}, [])
    assert evaluation.human_categories("professional_conduct|trust", RULES) == ({"conduct"}, [])
    assert evaluation.human_categories("unknown", RULES) == evaluation.human_categories("no_barrier_stated", RULES) == (set(), [])
    assert evaluation.human_categories("new_label", RULES) == (set(), ["new_label"])
    allowed = set(yaml.safe_load((ROOT / "codebook.yaml").read_text(encoding="utf-8"))["dimensions"]["repeat_barrier"]["allowed_labels"])
    mapped = {label for item in RULES.categories.values() for label in item["golden_labels"]}
    assert mapped | evaluation.NO_CATEGORY_LABELS == allowed


def test_multilabel_metrics_by_hand():
    m = evaluation.multilabel_metrics([{"a"}, {"a", "b"}, set(), {"b"}], [{"a"}, {"a"}, {"b"}, set()], ["a", "b", "c"])
    assert m["per_category"]["a"]["confusion"] == {"tp": 2, "fp": 0, "fn": 0, "tn": 2} and m["per_category"]["a"]["f1"] == 1.0
    assert m["per_category"]["b"]["confusion"] == {"tp": 0, "fp": 1, "fn": 2, "tn": 1} and m["per_category"]["b"]["precision"] == 0.0
    assert m["per_category"]["c"]["precision"] is None and m["per_category"]["c"]["recall"] is None  # undefined is not zero
    assert m["micro"] == {"tp": 2, "fp": 1, "fn": 2, "precision": 0.6667, "recall": 0.5, "f1": 0.5714}
    assert m["exact_match_ratio"] == 0.25 and m["hamming_loss"] == 0.25 and m["mean_jaccard"] == 0.375
    assert m["any_pain_point"]["confusion"] == {"tp": 2, "fp": 1, "fn": 1, "tn": 0}
    with pytest.raises(ValueError):
        evaluation.multilabel_metrics([set()], [], ["a"])


def _keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _keys(item)


def test_no_performance_score_is_ever_written_from_the_golden_set():
    result = evaluation.evaluate(RULES, ([golden_row(1, "They came late", "availability_or_convenience")], []))
    assert not {"precision", "recall", "f1", "accuracy", "confusion", "micro", "macro", "exact_match_ratio"} & set(_keys(result["metrics"]))
    stored = evaluation.OUTPUT_DIR / "rule_golden_metrics.json"
    if stored.exists():
        assert not {"precision", "recall", "f1", "strict"} & set(_keys(json.loads(stored.read_text(encoding="utf-8"))))


def test_evaluation_counts_and_limits():
    golden = [golden_row(1, "They came late", "availability_or_convenience"), golden_row(2, "bad service", "service_quality"),
              golden_row(3, "Great", "no_barrier_stated"), golden_row(4, "It looks like a scam to me", "unknown")]
    result = evaluation.evaluate(RULES, (golden, [{"review_number": "8", "evidence_id": "x", "reason": "privacy_excluded"}]))
    m = result["metrics"]
    assert (m["human_labelled_record_count"], m["eligible_record_count"], m["classified_count"], m["ambiguous_count"], m["unmatched_count"]) == (5, 4, 2, 1, 1)
    assert (m["same_categories"], m["different_categories"], m["records_with_a_mapped_barrier"], m["same_categories_among_records_with_a_barrier"]) == (2, 2, 2, 1)
    assert m["independent_validation"] is False and m["supports_performance_claims"] is False and m["label_task_matches_pain_points"] is False
    with pytest.raises(runner.RuleRunError, match="mapping"):
        evaluation.evaluate(RULES, ([golden_row(1, "x", "new_label")], []))


def test_golden_loading_excludes_and_explains(tmp_path):
    records = [record(1, "a"), record(2, "b"), record(3, "c"), record(4, "d", privacy_review_required=True)]
    (prepared, manifest), = corpus_files(tmp_path, records, {eid(2): "excluded"})
    labels = tmp_path / "labels.csv"
    data = [golden_row(1, "a", "unknown"), golden_row(2, "b", "trust"), golden_row(3, "different", "trust"), golden_row(4, "d", "trust"), golden_row(5, "e", "trust")]
    with labels.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    eligible, excluded = evaluation.load_golden(labels, prepared, manifest)
    assert [r["evidence_id"] for r in eligible] == [eid(1)]
    assert [x["reason"] for x in excluded] == ["privacy_excluded", "text_differs_from_prepared_record", "privacy_excluded", "not_in_prepared_corpus"]


@pytest.mark.skipif(not evaluation.LABELS_PATH.exists(), reason="golden set not available")
def test_real_golden_set_is_unchanged_and_matches_the_stored_evaluation(tmp_path):
    before = evaluation.LABELS_PATH.read_bytes()
    result = evaluation.evaluate()
    evaluation.write_outputs(result, tmp_path)
    assert evaluation.LABELS_PATH.read_bytes() == before
    metrics = result["metrics"]
    assert metrics["eligible_record_count"] + len(metrics["excluded_records"]) == len(list(csv.DictReader(evaluation.LABELS_PATH.open(encoding="utf-8-sig"))))
    assert [x["reason"] for x in metrics["excluded_records"]] == ["privacy_excluded"] and metrics["excluded_records"][0]["review_number"] == "8"
    if evaluation.OUTPUT_DIR.exists():
        for path in (p for p in tmp_path.iterdir() if p.is_file()):
            assert (evaluation.OUTPUT_DIR / path.name).read_bytes() == path.read_bytes(), path.name


# ================================================================== no model, no key, no network

NO_SDK = """
import sys, socket
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in {'groq', 'anthropic', 'openai', 'dotenv', 'httpx'} or name.startswith('google.genai'):
            raise ImportError(name + ' is blocked')
sys.meta_path.insert(0, Block())
real_connect = socket.socket.connect
def refuse(*a, **k): raise AssertionError('network used')
def local_only(self, address):  # asyncio on Windows connects to itself
    return real_connect(self, address) if address[0] in ('127.0.0.1', '::1') else refuse()
socket.socket.connect = local_only
socket.create_connection = refuse
"""


def _run_python(code, tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    return subprocess.run([sys.executable, "-B", "-c", NO_SDK + code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)


def test_classification_and_evaluation_run_without_sdk_key_or_network(tmp_path):
    code = f"""
from pathlib import Path
import pipeline.run_rule_classification as r, pipeline.evaluate_rules as e
from pipeline.rule_classifier import load_rules, classify_text
assert classify_text('They came late', load_rules())['categories'] == ['booking']
import dashboard.data, pipeline.ingest, pipeline.pre_live_privacy_audit, pipeline.prepare_supplement
print('OK')
"""
    done = _run_python(code, tmp_path)
    assert done.returncode == 0 and done.stdout.strip() == "OK", done.stderr


@pytest.mark.skipif(not runner.PREPARED_PATH.exists(), reason="prepared corpus not available")
def test_every_dashboard_page_renders_without_sdk_key_or_network(tmp_path):
    code = """
import socket
from streamlit.testing.v1 import AppTest
def page(name):
    from dashboard import pages, ui
    from dashboard.data import load_dashboard_data
    data = load_dashboard_data(); ui.inject_css(); ui.header(data); getattr(pages, name)(data)
for name in ['render_overview','render_pain_points','render_questions','render_segments','render_opportunities','render_ask','render_evidence','render_quality','render_how']:
    app = AppTest.from_function(page, kwargs={'name': name}, default_timeout=120).run()
    assert not app.exception, (name, [x.message for x in app.exception])
print('OK')
"""
    done = _run_python(code, tmp_path)
    assert done.returncode == 0 and done.stdout.strip().endswith("OK"), done.stderr[-3000:]


def test_core_requirements_hold_no_llm_package():
    core = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert not any(name in core for name in ("groq", "anthropic", "openai", "genai", "dotenv"))


def test_paid_commands_are_locked_by_default(tmp_path, monkeypatch):
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert config["classification"] == {"method": "local_rule_based", "rules_file": "classification_rules.yaml", "allow_legacy_llm_runs": False}
    assert legacy_llm_enabled() is False and legacy_llm_enabled(tmp_path / "none.yaml") is False
    for text, expected in (("classification: {allow_legacy_llm_runs: true}", True), ("classification: {allow_legacy_llm_runs: 'yes'}", False), ("a: [", False), ("classification: x", False)):
        (tmp_path / "c.yaml").write_text(text, encoding="utf-8")
        assert legacy_llm_enabled(tmp_path / "c.yaml") is expected



# ================================================================== dashboard data

def _status(checkpoint=None, count=2, metrics=None, sha="s", row_sha="s"):
    checkpoint = {"eligible_record_count": 2, "processing_complete": True, "run_identity": {"rules_sha256": "s"}, **(checkpoint or {})}
    return dashboard_data.rule_status(checkpoint, [{"evidence_id": str(i), "rules_sha256": row_sha} for i in range(count)], metrics or {}, sha)


def test_rule_status_never_calls_partial_or_outdated_results_complete():
    assert _status()["state"] == "complete" and _status()["evaluation"] == "not_run" and _status()["problems"] == []
    assert _status(count=1)["state"] == "partial" and _status({"processing_complete": False})["state"] == "partial"
    assert _status(sha="new")["state"] == "stale" and _status(row_sha="other")["state"] == "partial"
    assert dashboard_data.rule_status({}, [], {}, "s")["state"] == "not_started"
    assert _status(metrics={"rules_sha256": "s"})["evaluation"] == "current" and _status(metrics={"rules_sha256": "old"})["evaluation"] == "stale"
    assert _status({"eligible_record_count": 0}, count=0)["state"] == "partial"


@pytest.mark.skipif(not OUTPUTS_EXIST, reason="stored results not available")
def test_dashboard_examples_are_traceable_and_privacy_safe():
    data = dashboard_data.load_dashboard_data()
    assert data.rule_status["state"] == "complete" and data.rule_status["evaluation"] == "current"
    safe = dashboard_data.indexed_rows(data.safe_reviews)
    for category in data.rule_categories:
        examples = dashboard_data.rule_examples(data, category)
        assert len(examples) == 3
        for item in examples:
            assert item["matched_phrase"] in item["excerpt"] and item["matched_phrase"] in safe[item["evidence_id"]]["text_masked"]
    table = dashboard_data.rule_breakdown(data, "source")
    for _, line in table.iterrows():
        category = next(c for c, item in data.rule_categories.items() if item["name"] == line["Pain point"])
        assert sum(v for k, v in line.items() if k != "Pain point") == data.rule_checkpoint["per_category"][category]["classified"]


@pytest.mark.skipif(not OUTPUTS_EXIST, reason="stored results not available")
@pytest.mark.parametrize("missing", [True, False])
def test_dashboard_pages_with_and_without_rule_results(monkeypatch, tmp_path, missing):
    from streamlit.testing.v1 import AppTest

    if missing:
        for name in ("RULE_CHECKPOINT_PATH", "RULE_CLASSIFICATIONS_PATH", "RULE_METRICS_PATH", "RULE_GOLDEN_PATH"):
            monkeypatch.setattr(dashboard_data, name, tmp_path / "none")

    def page(name):
        from dashboard import pages, ui
        from dashboard.data import load_dashboard_data

        data = load_dashboard_data()
        ui.status_warnings(data)  # as app.py does on every page
        getattr(pages, name)(data)

    for name in ("render_overview", "render_pain_points", "render_questions", "render_segments", "render_opportunities", "render_quality", "render_how"):
        app = AppTest.from_function(page, kwargs={"name": name}, default_timeout=120).run()
        assert not app.exception, (name, [x.message for x in app.exception])
        text = " ".join(str(e.value) for e in [*app.markdown, *app.caption, *app.warning, *app.info])
        if missing:
            assert "No rule-based run exists" in text
        elif name == "render_pain_points":
            assert "not independently validated" in text and "not customer prevalence" in text and "matched “" in text and "Error rate unknown" in text
        elif name == "render_quality":
            assert "No precision, recall, F1 or accuracy is reported" in text + " ".join(str(e.value) for e in app.error)


# ================================================================== independent audit

from copy import deepcopy  # noqa: E402

import pandas as pd  # noqa: E402

import pipeline.audit_rule_outputs as audit  # noqa: E402
from dashboard.redact import MASK, mask_frame, mask_names  # noqa: E402

RAW_RULES = {r["id"]: r for r in yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))["rules"]}


@pytest.fixture
def project(tmp_path):
    """A small project on disk with a canonical corpus, a supplement and a finished run."""
    processed = tmp_path / "data" / "processed"
    supplement = processed / "supplement_x"
    supplement.mkdir(parents=True)
    (tmp_path / "config.yaml").write_text("corpus_scope: {supplement_dirs: [data/processed/supplement_x], withheld_ids_file: withheld_evidence_ids.yaml}", encoding="utf-8")
    (tmp_path / "withheld_evidence_ids.yaml").write_text(f"count: 1\nevidence_ids: [{eid(999)}]", encoding="utf-8")
    (tmp_path / "classification_rules.yaml").write_bytes(RULES_PATH.read_bytes())
    good = "eligible_for_external_ai_processing"
    main = [record(1), record(2, "bad service"), record(3, "Great"), record(4, "Nobody came")]
    extra = [record(5, "The app crashed"), record(6, "old")]
    decisions = {eid(1): good, eid(2): good, eid(3): good, eid(4): "requires_manual_review"}

    def write(records, prepared, manifest, table):
        prepared.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        manifest.write_text(json.dumps({"records_by_evidence_id": {k: {"processing_eligibility": v} for k, v in table.items()}}), encoding="utf-8")
        return prepared, manifest

    parts = [write(main, processed / "prepared_evidence.jsonl", processed / "privacy_exclusion_manifest.json", decisions),
             write(extra, supplement / "prepared_evidence_supplement.jsonl", supplement / "privacy_exclusion_manifest_supplement.json", {eid(5): good, eid(6): "excluded"})]
    runner.run(parts=parts, output_dir=tmp_path / audit.OUTPUT, rules=RULES, scope=SCOPE, now="T1")
    return tmp_path


def _edit(project, change, name=runner.CLASSIFICATIONS_NAME):
    path = project / audit.OUTPUT / name
    if name.endswith("jsonl"):
        items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        items = change(items) or items
        path.write_text("".join(json.dumps(r) + "\n" for r in items), encoding="utf-8")
    else:
        value = json.loads(path.read_text(encoding="utf-8"))
        change(value)
        path.write_text(json.dumps(value), encoding="utf-8")


def test_audit_reconciles_canonical_and_supplement_and_finds_nothing(project):
    report = audit.audit(project)
    assert report["reconciliation"]["canonical"]["prepared"] == 4 and report["reconciliation"]["canonical"]["eligible"] == 3
    assert report["reconciliation"]["supplement_x"]["eligible"] == 1 and report["reconciliation"]["supplement_x"]["excluded"] == 1
    for item in report["reconciliation"].values():
        assert item["prepared"] == item["eligible"] + item.get("requires_manual_review", 0) + item.get("excluded", 0)
    assert report["row_count"] == 4 == sum(report["status"].values()) and report["problems"] == {} and report["checkpoint_differences"] == []


@pytest.mark.parametrize(("change", "problem"), [
    (lambda rows: rows + [deepcopy(rows[0])], "duplicate_row"),
    (lambda rows: rows[1:], "eligible_record_missing_from_output"),
    (lambda rows: rows + [{**deepcopy(rows[0]), "evidence_id": eid(4)}], "ineligible_record_in_output"),
    (lambda rows: rows + [{**deepcopy(rows[0]), "evidence_id": eid(99)}], "row_without_source_record"),
    (lambda rows: rows[0].update(categories=["made_up"]), "invalid_label"),
    (lambda rows: rows[0].update(categories=["booking", "booking"]), "repeated_label"),
    (lambda rows: rows[0].update(categories=["booking", "pricing"]), "label_without_evidence"),
    (lambda rows: rows[0].update(evidence=[]), "label_without_evidence"),
    (lambda rows: rows[0].update(categories=[], classification_status="unmatched", reasons=["x"]), "evidence_without_label"),
    (lambda rows: rows[0].update(classification_status="ambiguous"), "status_contradicts_labels"),
    (lambda rows: rows[0].update(classification_status="odd"), "invalid_status"),
    (lambda rows: rows[0]["evidence"][0].update(matched_phrase="never written"), "evidence_not_in_text"),
    (lambda rows: rows[0]["evidence"][0].update(rule_id="ZZZ-1"), "unknown_rule"),
    (lambda rows: rows[0]["evidence"][0].update(rule_id="PRC-01"), "rule_of_another_category"),
    (lambda rows: rows[1]["evidence"][0].update(outcome="supports"), "weak_rule_assigned_a_label"),
    (lambda rows: rows[0]["evidence"][0].update(outcome="odd"), "unknown_outcome"),
    (lambda rows: rows[0].update(text_sha256="0"), "text_changed_since_classification"),
    (lambda rows: rows[0].update(rating=5), "metadata_differs_from_source"),
    (lambda rows: rows[0].update(rule_version=""), "missing_rule_version"),
    (lambda rows: rows[2].update(reasons=[]), "no_reason_given"),
    (lambda rows: rows[1].update(requires_review=False), "candidate_not_flagged_for_review"),
    (lambda rows: rows[1].update(evidence=[]), "candidate_without_evidence"),
    (lambda rows: rows[0].update(classification_status="failed"), "failed_row_with_labels"),
])
def test_audit_finds_each_integrity_problem(project, change, problem):
    _edit(project, change)
    report = audit.audit(project)
    assert problem in report["problems"], report["problems"]


@pytest.mark.parametrize("change", [
    lambda c: c.update(classified_count=99), lambda c: c.update(eligible_record_count=99), lambda c: c["per_category"]["booking"].update(classified=99),
    lambda c: c.update(requires_review_count=99), lambda c: c["run_identity"].update(rules_sha256="other"),
])
def test_audit_finds_a_summary_that_differs_from_the_files(project, change):
    _edit(project, change, runner.CHECKPOINT_NAME)
    assert audit.audit(project)["checkpoint_differences"]


def test_audit_sees_a_changed_source_and_a_changed_privacy_decision(project):
    manifest = project / "data" / "processed" / "privacy_exclusion_manifest.json"
    table = json.loads(manifest.read_text(encoding="utf-8"))
    table["records_by_evidence_id"][eid(1)]["processing_eligibility"] = "excluded"
    manifest.write_text(json.dumps(table), encoding="utf-8")
    assert audit.audit(project)["problems"] == {"ineligible_record_in_output": [eid(1)]}


def test_audit_refuses_unreadable_input_and_prints_no_review_text(project, monkeypatch, capsys):
    monkeypatch.setattr(audit, "audit", lambda root=None, real=audit.audit: real(project))
    assert audit.main() == 0 and "arrived" not in capsys.readouterr().out
    _edit(project, lambda rows: rows[0].update(text_sha256="0"))
    assert audit.main() == 1 and "PROBLEM text_changed_since_classification: 1" in capsys.readouterr().out
    (project / audit.OUTPUT / runner.CLASSIFICATIONS_NAME).write_text("{broken", encoding="utf-8")
    assert audit.main() == 1 and "not possible" in capsys.readouterr().out


def test_audit_is_independent_of_the_code_it_checks():
    source = (ROOT / "pipeline" / "audit_rule_outputs.py").read_text(encoding="utf-8")
    assert "from pipeline" not in source and "import pipeline" not in source


def test_cached_audit_notices_a_change(project):
    assert audit.cached_audit(project)["problems"] == {}
    _edit(project, lambda rows: rows[:-1])
    assert "eligible_record_missing_from_output" in audit.cached_audit(project)["problems"]


def test_integrity_problems_stop_the_dashboard_from_calling_results_complete():
    good = {"problems": {}, "checkpoint_differences": []}
    call = lambda report: dashboard_data.rule_status(  # noqa: E731
        {"eligible_record_count": 1, "processing_complete": True, "run_identity": {"rules_sha256": "s"}}, [{"evidence_id": "a", "rules_sha256": "s"}], {}, "s", report)
    assert call(good)["state"] == "complete" and call(good)["validation_label"] == "Not validated"
    assert call({**good, "problems": {"duplicate_row": ["a"]}})["state"] == "partial"
    assert call({**good, "checkpoint_differences": ["x"]})["state"] == "partial"


def test_rules_snapshot_is_stored_with_a_default_run_only(tmp_path, monkeypatch):
    parts = corpus_files(tmp_path, [record(1)])
    runner.run(parts=parts, output_dir=tmp_path / "a", scope=SCOPE, now="T")
    assert (tmp_path / "a" / runner.SNAPSHOT_NAME).read_text(encoding="utf-8") == RULES_PATH.read_text(encoding="utf-8")
    runner.run(parts=parts, output_dir=tmp_path / "b", rules=RULES, scope=SCOPE, now="T")
    assert not (tmp_path / "b" / runner.SNAPSHOT_NAME).exists()


@pytest.mark.skipif(not OUTPUTS_EXIST, reason="stored results not available")
def test_real_results_pass_the_audit_and_the_dashboard_shows_the_same_numbers():
    from streamlit.testing.v1 import AppTest

    report = audit.audit()
    assert report["problems"] == {} and report["checkpoint_differences"] == [] and report["ids_in_more_than_one_part_or_repeated"] == 0
    assert report["row_count"] == sum(t["eligible"] for t in report["reconciliation"].values()) == sum(report["status"].values())
    assert (runner.OUTPUT_DIR / runner.SNAPSHOT_NAME).read_text(encoding="utf-8") == RULES_PATH.read_text(encoding="utf-8")

    def page(name):
        from dashboard import pages
        from dashboard.data import load_dashboard_data

        getattr(pages, name)(load_dashboard_data())

    app = AppTest.from_function(page, kwargs={"name": "render_overview"}, default_timeout=120).run()
    assert not app.exception
    shown = {m.label: m.value for m in app.metric}
    stored = [row for _, row in runner._jsonl(runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME)]
    from collections import Counter

    # A. Classification overview: rule status of every in-scope record, straight from the output rows.
    status = Counter(r["classification_status"] for r in stored)
    assert shown["In-scope records"] == f"{report['row_count']:,}" == f"{len(stored):,}"
    for label, key in (("Classified", "classified"), ("Ambiguous", "ambiguous"), ("Unmatched", "unmatched")):
        assert shown[label] == f"{status[key]:,}"
    assert status["classified"] + status["ambiguous"] + status["unmatched"] + status.get("failed", 0) == len(stored)
    disp = Counter(r["disposition"] for r in stored)
    assert sum(disp.values()) == report["row_count"] and report["dispositions"] == dict(sorted(disp.items()))
    assert shown["Service pain point"] == f"{disp['pain_point']:,}" and shown["Company policy"] == f"{disp['company_policy_concern']:,}"
    assert shown["Human review queue"] == f"{disp['review_needed']:,}"
    assert shown["Other dispositions"] == f"{report['row_count'] - disp['pain_point'] - disp['company_policy_concern'] - disp['review_needed']:,}"
    tables = [d.value for d in app.dataframe]
    # B. All nine categories, rule-based record-to-category assignments; Claude-reviewed labels separate and never added in.
    from dashboard.data import ASSIGNMENT_COLUMN, REVIEWED_COLUMN

    assignments = next(t for t in tables if ASSIGNMENT_COLUMN in t.columns)
    assert list(assignments["Category"]) == [item["name"] for item in RULES.categories.values()]
    checkpoint = json.loads((runner.OUTPUT_DIR / runner.CHECKPOINT_NAME).read_text(encoding="utf-8"))
    for category, item in RULES.categories.items():
        line = assignments[assignments["Category"] == item["name"]].iloc[0]
        assert line[ASSIGNMENT_COLUMN] == sum(category in r["categories"] for r in stored) == checkpoint["per_category"][category]["classified"]
        assert line[REVIEWED_COLUMN] == sum(category in r.get("reviewed_categories", ()) for r in stored)
        assert line["Type"].startswith("Company policy") == (item.get("service_pain_point") is False)
    assert assignments[ASSIGNMENT_COLUMN].sum() == sum(len(r["categories"]) for r in stored) > status["classified"]  # several labels per record
    assert all(r["classification_status"] == "classified" for r in stored if r["categories"])
    reconciliation = next(t for t in tables if "Run summary" in t.columns)
    assert reconciliation["Match"].all() and len(reconciliation) == 7 + len(RULES.categories) + 3
    assert not any("candidate" in str(c).lower() for t in tables for c in t.columns)
    counts = next(t for t in tables if "Held for privacy review" in t.columns).set_index("Input").loc["total"]
    assert counts["Prepared"] == counts["Eligible"] + counts["Outside the date window"] + counts["Withheld (golden set)"] + counts["Held for privacy review"] + counts["Excluded"]
    assert counts["Eligible"] == report["row_count"]
    dispositions = next(t for t in tables if "What it means" in t.columns)
    assert dispositions["Records"].sum() == report["row_count"]
    assert (dispositions["Rule-based"] + dispositions["Claude-reviewed"] + dispositions["Human review queue"] == dispositions["Records"]).all()
    queue = dispositions[dispositions["Disposition"] == "Review needed"].iloc[0]
    assert queue["Records"] == queue["Human review queue"] == disp["review_needed"] and queue["Rule-based"] == queue["Claude-reviewed"] == 0


@pytest.mark.skipif(not OUTPUTS_EXIST, reason="stored results not available")
def test_pain_points_page_separates_current_results_evidence_and_the_historical_keyword_export():
    from streamlit.testing.v1 import AppTest

    def page():
        from dashboard import pages
        from dashboard.data import load_dashboard_data

        pages.render_pain_points(load_dashboard_data())

    app = AppTest.from_function(page, default_timeout=180).run()
    assert not app.exception
    tables = [d.value for d in app.dataframe]
    stored = [row for _, row in runner._jsonl(runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME)]
    # C. Evidence inspection: Evidence IDs, source and dataset, rule IDs, status, disposition, masked excerpt; first rows in Evidence ID order.
    inspection = next(t for t in tables if "Matched rule IDs" in t.columns)
    assert {"Evidence ID", "Source", "Dataset", "Rule status", "Disposition", "Decided by", "Masked excerpt"} <= set(inspection.columns)
    assert list(inspection["Evidence ID"]) == sorted(r["evidence_id"] for r in stored)[: len(inspection)]
    # D. The historical keyword export: its stored counts, labelled as historical, never presented as current findings.
    themes = json.loads((ROOT / "data" / "export" / "customer_themes.json").read_text(encoding="utf-8"))
    historical = next(t for t in tables if "Historical keyword theme (26 Nov 2026)" in t.columns)
    assert list(historical["Reviews containing a keyword (as stored)"]) == [t["supporting_review_count"] for t in themes]
    text = " ".join(str(e.value) for e in [*app.markdown, *app.caption])
    assert "not current findings" in text and "have **not** been recomputed" in text and "no Claude-collected records" in text.replace("**", "")


@pytest.mark.skipif(not OUTPUTS_EXIST, reason="stored results not available")
def test_evidence_inspection_covers_every_processed_record_including_claude_collected():
    data = dashboard_data.load_dashboard_data()
    assert set(data.processed_texts) == {r["evidence_id"] for r in data.rule_rows}
    total, frame = dashboard_data.processed_evidence(data, source="consumercomplaints_in", limit=50)
    assert total == sum(r["source"] == "consumercomplaints_in" for r in data.rule_rows) > 0
    assert set(frame["Dataset"]) == {"Claude-collected recent feedback (28 Nov 2026)"} and frame["Masked excerpt"].str.len().gt(0).all()
    for category in data.rule_categories:
        total, frame = dashboard_data.processed_evidence(data, category=category, limit=5)
        assert total == data.rule_checkpoint["per_category"][category]["classified"]
        assert (frame["Rule status"] == "classified").all()
    sources = dashboard_data.source_counts(data)
    assert sources["count"].sum() == len(data.rule_rows)
    assert sources.loc[sources["source"] == "consumercomplaints_in", "dataset"].tolist() == ["Claude-collected recent feedback (28 Nov 2026)"]


@pytest.mark.skipif(not OUTPUTS_EXIST, reason="stored results not available")
def test_no_page_shows_accuracy_and_opportunities_are_unranked_hypotheses_with_a_reproducible_indicator():
    from streamlit.testing.v1 import AppTest

    def page(name):
        from dashboard import pages, ui
        from dashboard.data import load_dashboard_data

        data = load_dashboard_data()
        ui.header(data)
        getattr(pages, name)(data)

    for name in ("render_overview", "render_pain_points", "render_questions", "render_segments", "render_opportunities", "render_how"):
        app = AppTest.from_function(page, kwargs={"name": name}, default_timeout=120).run()
        columns = {str(c).lower() for d in app.dataframe for c in d.value.columns}
        assert not any(word in c for c in columns for word in ("precision", "recall", "f1", "accuracy", "rank", "order")), (name, columns)
        text = " ".join(str(e.value) for e in [*app.markdown, *app.caption])
        assert "Every eligible review is classified" not in text and "Not validated" in text
    app = AppTest.from_function(page, kwargs={"name": "render_opportunities"}, default_timeout=120).run()
    table = next(d.value for d in app.dataframe if "Opportunity area" in d.value.columns)
    service = {c: item for c, item in RULES.categories.items() if item.get("service_pain_point") is not False}
    assert list(table["Pain point"]) == [item["name"] for item in service.values()]  # fixed order, not ranked; no company policy
    assert set(table["Status"]) == {"Hypothesis — not validated"} and not any("score" in str(c).lower() for c in table.columns)
    stored = [row for _, row in runner._jsonl(runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME)]
    largest = max(sum(c in r["categories"] for r in stored) for c in service)
    for category, item in service.items():
        line = table[table["Pain point"] == item["name"]].iloc[0]
        rated = [r["rating"] for r in stored if category in r["categories"] and r.get("rating") is not None]
        expected = round(100 * (0.5 * line["Reviews classified"] / largest + 0.5 * sum(x <= 2 for x in rated) / len(rated)), 1)
        assert line["Reviews classified"] == sum(category in r["categories"] for r in stored) and line["Evidence indicator"] == expected
    from collections import Counter

    stored_status = Counter(r["classification_status"] for r in stored)
    unresolved = dashboard_data.unresolved_by_rating(dashboard_data.load_dashboard_data())
    assert unresolved["No matching rule"].sum() == stored_status["unmatched"] and unresolved["Ambiguous"].sum() == stored_status["ambiguous"]


# ================================================================== names on screen (made-up names)

@pytest.mark.parametrize(("text", "expected"), [
    ("Technician Xavian Qorbel was late", f"Technician {MASK} was late"), ("Mr. Xavian came", f"Mr. {MASK} came"),
    ("a plumber named Xavian damaged it", f"a plumber named {MASK} damaged it"), ("Great service by Xavian Qorbel", f"Great service by {MASK}"),
    ("the helper is Xavian", f"the helper is {MASK}"), ("thanks Xavian Qorbel", f"thanks {MASK}"),
])
def test_common_name_forms_are_hidden(text, expected):
    assert mask_names(text) == expected


@pytest.mark.parametrize("text", [
    "The professional Was late", "service by Urban Company", "Technician came late", "professional Never came", "ev_0123456789abcdef", "Customer Care Support", "from Urban Company Service", "",
])
def test_ordinary_text_is_not_masked(text):
    assert mask_names(text) == text


def test_masking_frames_and_cards_never_changes_the_data():
    frame = pd.DataFrame({"evidence_id": ["ev_1"], "text": ["Technician Xavian came"], "n": [1], "flag": [True], "none": [None]})
    shown = mask_frame(frame)
    assert shown.loc[0, "text"] == f"Technician {MASK} came" and frame.loc[0, "text"] == "Technician Xavian came" and shown.loc[0, "n"] == 1
    assert mask_names(None) == ""


def test_every_text_view_of_the_dashboard_masks_names(monkeypatch):
    from streamlit.testing.v1 import AppTest

    def views():
        import pandas as pd
        from dashboard import ui

        ui.quote_card("Technician Xavian came", evidence_id="ev_1", source="s", label="matched Technician Xavian")
        ui.evidence_table(pd.DataFrame({"evidence_id": ["ev_1"], "source": ["s"], "rating": [1], "text_masked": ["Mr Xavian came"]}))

    app = AppTest.from_function(views).run()
    shown = " ".join(str(e.value) for e in app.markdown) + app.dataframe[0].value.to_string()
    assert "Xavian" not in shown and shown.count(MASK) == 3
    source = (ROOT / "dashboard" / "pages.py").read_text(encoding="utf-8")
    assert 'st.write(str(safe.get("text_masked"' not in source and "mask_frame(pd.DataFrame(rule_row" in source
