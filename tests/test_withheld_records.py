"""Withheld records never reach the classifier. Made-up IDs and texts; no golden file is read."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

import pipeline.audit_rule_outputs as audit
import pipeline.corpus_scope as corpus_scope
import pipeline.run_rule_classification as runner
from pipeline.corpus_scope import CorpusScope, load_withheld
from pipeline.errors import LLMConfigurationError
from tests.local_data import WITHHELD_IDS, requires_local_data

WINDOW = ("2026-08-01", "2026-11-28")
SECRET = "SECRET the plumber was rude"


def eid(k):
    return f"ev_{k:032x}"


HIDDEN = frozenset({eid(1), eid(3)})
SCOPE = CorpusScope(WINDOW, (), 1, HIDDEN)


def part(tmp_path, count=5, only_manifest=()):
    records = [{"evidence_id": eid(k), "source": "s", "record_type": "customer_review", "rating": 1.0, "publication_timestamp": "2026-09-01", "privacy_status": "safe",
                "privacy_review_required": False, "privacy_review_reasons": [], "text_masked": SECRET if eid(k) in HIDDEN else "They came late"} for k in range(count)]
    prepared, manifest = tmp_path / "p.jsonl", tmp_path / "m.json"
    prepared.write_text("".join(json.dumps(r) + "\n" for r in records if r["evidence_id"] not in only_manifest), encoding="utf-8")
    manifest.write_text(json.dumps({"records_by_evidence_id": {r["evidence_id"]: {"processing_eligibility": runner.ELIGIBLE} for r in records}}), encoding="utf-8")
    return [(prepared, manifest)]


@pytest.mark.parametrize("prefilter", [True, False])
def test_withheld_records_never_reach_the_engine_or_the_outputs(tmp_path, monkeypatch, prefilter):
    seen, real = [], runner.classify_text
    monkeypatch.setattr(runner, "classify_text", lambda text, rules: (seen.append(text), real(text, rules))[1])
    parts, out = part(tmp_path), tmp_path / "o"
    # old outputs hold the withheld records: they must disappear
    runner.run(parts=parts, output_dir=out, scope=replace(SCOPE, withheld=frozenset()), now="OLD", prefilter=prefilter)
    assert eid(1) in (out / runner.CLASSIFICATIONS_NAME).read_text(encoding="utf-8")
    seen.clear()
    summary = runner.run(parts=parts, output_dir=out, scope=SCOPE, now="T", prefilter=prefilter)
    assert summary["eligible_record_count"] == 3 and summary["withheld"] == {"listed": 2, "found_and_removed": 2} and summary["prepared_record_count"] == 5
    assert seen and not any("SECRET" in text for text in seen)
    for path in out.iterdir():
        assert not any(i in path.read_text(encoding="utf-8") for i in HIDDEN) and "SECRET" not in path.read_text(encoding="utf-8"), path.name


def test_the_row_classifier_itself_refuses(monkeypatch):
    monkeypatch.setattr(runner, "classify_text", lambda *a: pytest.fail("text was read"))
    with pytest.raises(runner.RuleRunError, match="withheld"):
        runner.classify_row(eid(1), {"text_masked": SECRET}, None, SCOPE)


def test_the_run_stops_before_writing_when_the_loader_lets_one_through(tmp_path, monkeypatch):
    real = runner.load_corpus
    monkeypatch.setattr(runner, "load_corpus", lambda parts, window, withheld: real(parts, window))
    with pytest.raises(runner.RuleRunError, match="withheld"):
        runner.run(parts=part(tmp_path), output_dir=tmp_path / "o", scope=SCOPE, now="T")
    assert not (tmp_path / "o").exists()


def test_a_withheld_record_without_text_is_not_reported_as_eligible(tmp_path):
    corpus = runner.load_corpus(part(tmp_path, only_manifest={eid(1)}), WINDOW, HIDDEN)
    assert set(corpus["eligible"]) == {eid(0), eid(2), eid(4)} and corpus["withheld"] == {"listed": 2, "found_and_removed": 1}


# ------------------------------------------------------------------ the list fails closed

@requires_local_data(WITHHELD_IDS)
def test_the_real_list_and_scope():
    scope = CorpusScope.from_config()
    assert len(scope.withheld) == 33 and runner.REVIEW_8_EVIDENCE_ID in scope.withheld and scope.expected_eligible_records == 8494 and scope.date_window == WINDOW


@pytest.mark.parametrize("content", [None, "", "x", "count: 1", "evidence_ids: []\ncount: 0", "count: 1\nevidence_ids: [ev_1]", f"count: 2\nevidence_ids: [{eid(1)}]",
                                     f"count: 2\nevidence_ids: [{eid(1)}, {eid(1)}]", f"count: 1\nevidence_ids: [{eid(1)}, {eid(1)}]", f"count: 1\nevidence_ids: {eid(1)}", f"count: '1'\nevidence_ids: [{eid(1)}]", f"count: true\nevidence_ids: [{eid(1)}]", ": ["])
def test_a_bad_list_is_refused(tmp_path, content):
    path = tmp_path / "w.yaml"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(LLMConfigurationError, match="withheld"):
        load_withheld(path)


def test_the_real_configuration_must_name_the_list_and_the_command_stops(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.yaml"
    text = corpus_scope.CONFIG_PATH.read_text(encoding="utf-8")
    monkeypatch.setattr(corpus_scope, "CONFIG_PATH", config)
    monkeypatch.setattr(CorpusScope, "from_config", classmethod(lambda cls, path=config, real=CorpusScope.from_config.__func__: real(cls, path)))
    for content in ("\n".join(line for line in text.split("\n") if "withheld_ids_file" not in line), text):  # not named; named but absent
        config.write_text(content, encoding="utf-8")
        assert runner.main(["--output-dir", str(tmp_path / "o")]) == 1
        assert "nothing was written" in capsys.readouterr().out and not (tmp_path / "o").exists()


# ------------------------------------------------------------------ the audit and the golden check

def test_the_audit_reports_a_withheld_record_in_the_outputs(tmp_path):
    parts = part(tmp_path)
    records = [json.loads(x) for x in parts[0][0].read_text().splitlines()]
    manifest = json.loads(parts[0][1].read_text())["records_by_evidence_id"]
    table = audit.reconcile({"x": (records, manifest)}, WINDOW, HIDDEN)["x"]
    assert (table["prepared"], table["eligible"], table["withheld"], table["eligible_outside_window"]) == (5, 3, 2, 0)
    runner.run(parts=parts, output_dir=tmp_path / "o", scope=replace(SCOPE, withheld=frozenset()), now="T")
    rows = [json.loads(x) for x in (tmp_path / "o" / runner.CLASSIFICATIONS_NAME).read_text().splitlines()]
    source = {r["evidence_id"]: r for r in records}
    problems = audit.check_rows(rows, source, set(source) - HIDDEN, {}, set(), HIDDEN)
    assert sorted(problems["withheld_record_in_output"]) == sorted(HIDDEN) and sorted(problems["ineligible_record_in_output"]) == sorted(HIDDEN)


def test_a_withheld_record_outside_the_window_is_counted_once(tmp_path):
    record = {"evidence_id": eid(1), "publication_timestamp": "2026-01-01"}
    table = audit.reconcile({"x": ([record], {eid(1): {"processing_eligibility": audit.ELIGIBLE}})}, WINDOW, HIDDEN)["x"]
    assert (table["eligible"], table["withheld"], table["eligible_outside_window"]) == (0, 1, 0)
