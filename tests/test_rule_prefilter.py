"""The prefilter may only save time. Made-up texts; no data files are read."""
from __future__ import annotations

import json
import random
import re
import subprocess
import sys
from dataclasses import replace

import pytest

import pipeline.rule_prefilter as prefilter
import pipeline.run_rule_classification as runner
from pipeline.corpus_scope import CorpusScope
from pipeline.rule_classifier import Normalized, _compile, classify_text, load_rules
from pipeline.rule_prefilter import _Gated, accelerate, combine

RULES = load_rules()
FAST = accelerate(RULES)
SCOPE = CorpusScope(("2026-08-01", "2026-11-28"), (), 1)
SENTENCES = [
    "The plumber arrived two hours late.", "No hidden charges", "App does not crash", "Zero customer support here", "They cancelled my booking without any notice",
    "customer care se baat kro vo sunte hi nahi", "bahut bekar service thi kal", "Very expensive and the technician was rude!!", "No refund, no reply; AI bot only", "ok", "", "\U0001F621",
    "He damaged the sofa and left stains", "unable to login, OTP not received", "not available in our area yet", "Prices are too high day by day", "froud company", "was on time", "Great work by staff",
    "They didn’t come today", "good app but slow", "PLEASE give option to pay later", "warranty not honoured", "untrained helpers", "asked me for cash", "they lied", "unsafe", "waste of money", "kept waiting 3 hours",
]
GROUPS = [r.patterns for r in RULES.rules] + list(RULES.counter_evidence.values())


def engine_patterns(*values):
    return _compile(list(values), {}, "test")


def texts():
    rng = random.Random(2)
    words = sorted({w for s in SENTENCES for w in Normalized(s, RULES.spelling).text.split()})
    return [Normalized(s, RULES.spelling).text for s in SENTENCES] + [" ".join(rng.choice(words) for _ in range(rng.randint(1, 18))) for _ in range(400)]


def test_every_rule_group_can_be_combined_and_matches_exactly_when_one_pattern_does():
    for group in GROUPS:
        combined = combine(group)
        assert combined is not None
        for text in texts():
            assert bool(combined.search(text)) == any(p.search(text) for p in group), (combined.pattern[:80], text)


@pytest.mark.parametrize("values", [("ab", "abc"), ("a|ab", "b c"), ("a", "a b", "a b c"), ("ab?c", "x{2,3}y"), ("a ~2 b", "c"), ("(?:a|b(?:c|d))e", "e")])
def test_combined_equals_any_on_random_text(values):
    group, rng = engine_patterns(*values), random.Random(1)
    combined = combine(group)
    for _ in range(20000):
        text = "".join(rng.choice("abcdexy  ,\n") for _ in range(rng.randint(0, 12)))
        assert bool(combined.search(text)) == any(p.search(text) for p in group), text


@pytest.mark.parametrize("patterns", [
    (), (re.compile("abc"),), (re.compile(r"(?<![^\W_])(?:(a)b)(?![^\W_])"),), (re.compile(r"(?<![^\W_])(?:ab)(?![^\W_])", re.I),),
    (re.compile(r"(?<![^\W_])(?:a)|(?:b)(?![^\W_])"),), (re.compile(r"(?<![^\W_])(?:a)(?![^\W_])"), re.compile("b")),
])
def test_unusual_patterns_are_not_combined_or_still_equal(patterns):
    combined = combine(patterns)
    if combined is not None:
        for text in ("a", "b", "ab", "xb", "ax", "a b", ""):
            assert bool(combined.search(text)) == any(p.search(text) for p in patterns), text
    else:
        assert prefilter._gated(patterns) is patterns  # they simply run


@pytest.mark.parametrize("value", ["a)|(?:b", "a|b)(?:c", "a)(?:b"])
def test_unbalanced_rule_text_is_never_combined(value):
    group = engine_patterns(value)  # the engine accepts it; the prefilter must leave it alone
    assert combine(group) is None and prefilter._gated(group) is group


@pytest.mark.parametrize("pattern", [re.compile(r"(?<![^\W_])(?:(a)b)(?![^\W_])"), re.compile(r"(?<![^\W_])(?:ab)(?![^\W_])", re.I), re.compile("abc")])
def test_groups_flags_and_other_shapes_are_never_combined(pattern):
    assert combine((pattern,)) is None


def test_only_public_regex_features_are_used():
    from pathlib import Path

    source = Path(prefilter.__file__).read_text(encoding="utf-8")
    assert "_parser" not in source and "sre_" not in source and "from re import" not in source


def test_results_are_identical_on_sentences_and_random_mixtures():
    rng = random.Random(3)
    for text in SENTENCES + [rng.choice(("", " ", ". ", ", ", " but ")).join(rng.sample(SENTENCES, rng.randint(2, 6))) for _ in range(600)]:
        assert classify_text(text, FAST) == classify_text(text, RULES), text


def test_order_repetition_and_equal_texts_do_not_matter():
    once = [classify_text(t, FAST) for t in SENTENCES]
    again = [classify_text(t, FAST) for t in reversed(SENTENCES)][::-1]
    assert once == again == [classify_text(t, RULES) for t in SENTENCES]
    for _ in range(3):
        assert classify_text("".join(["He ", "was ", "rude"]), FAST) == classify_text("He was rude", RULES)


def test_identity_of_the_rules_is_kept():
    assert FAST.version == RULES.version and FAST.sha256 == RULES.sha256 and FAST.categories is RULES.categories and list(FAST.counter_evidence) == list(RULES.counter_evidence)
    for a, b in zip(RULES.rules, FAST.rules):
        assert (a.rule_id, a.category, a.strength, a.priority, a.negatable, a.contradicted_by) == (b.rule_id, b.category, b.strength, b.priority, b.negatable, b.contradicted_by)
        assert a.requires is b.requires and a.exclude is b.exclude and [p.pattern for p in a.patterns] == [p.pattern for p in b.patterns]
    assert not any(isinstance(p, _Gated) for r in RULES.rules for p in r.patterns)  # the original is untouched


def test_when_nothing_can_be_combined_everything_still_runs(monkeypatch):
    monkeypatch.setattr(prefilter, "combine", lambda patterns: None)
    plain = accelerate(RULES)
    assert not any(isinstance(p, _Gated) for r in plain.rules for p in r.patterns)
    assert classify_text(SENTENCES[0], plain) == classify_text(SENTENCES[0], RULES)


# ------------------------------------------------------------------ the runner's self-check and provenance

def corpus(tmp_path, count=45):
    records = [{"evidence_id": f"ev_{k:032x}", "source": "s", "record_type": "customer_review", "rating": 1.0, "publication_timestamp": "2026-09-01", "privacy_status": "safe",
                "privacy_review_required": False, "privacy_review_reasons": [], "text_masked": SENTENCES[k % len(SENTENCES)]} for k in range(1, count + 1)]
    prepared, manifest = tmp_path / "p.jsonl", tmp_path / "m.json"
    prepared.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    manifest.write_text(json.dumps({"records_by_evidence_id": {r["evidence_id"]: {"processing_eligibility": "eligible_for_external_ai_processing"} for r in records}}), encoding="utf-8")
    return [(prepared, manifest)]


def run(tmp_path, name, **kw):
    return runner.run(parts=corpus(tmp_path), output_dir=tmp_path / name, rules=RULES, scope=SCOPE, now="T", **kw)


def test_results_are_byte_identical_with_and_without_the_prefilter(tmp_path):
    assert run(tmp_path, "fast") == run(tmp_path, "plain", prefilter=False)
    for name in (runner.CLASSIFICATIONS_NAME, runner.CHECKPOINT_NAME):
        assert (tmp_path / "fast" / name).read_bytes() == (tmp_path / "plain" / name).read_bytes()


def test_provenance_is_a_separate_file_and_is_deterministic(tmp_path):
    run(tmp_path, "fast")
    path = tmp_path / "fast" / runner.PROVENANCE_NAME
    first, value = path.read_bytes(), json.loads(path.read_text(encoding="utf-8"))
    assert value["prefilter"] == {"used": True, "name": prefilter.NAME, "sha256": prefilter.fingerprint()}
    assert value["records_rechecked_without_prefilter"] == 3 and value["affects_results"] is False and value["rules_sha256"] == RULES.sha256
    run(tmp_path, "fast")
    assert path.read_bytes() == first
    run(tmp_path, "plain", prefilter=False)
    assert json.loads((tmp_path / "plain" / runner.PROVENANCE_NAME).read_text(encoding="utf-8"))["prefilter"] == {"used": False, "name": None, "sha256": None}


def test_a_wrong_prefilter_aborts_before_anything_is_written(tmp_path, monkeypatch, capsys):
    broken = replace(RULES, rules=tuple(replace(r, patterns=(re.compile("zzzz"),)) for r in RULES.rules))
    monkeypatch.setattr(prefilter, "accelerate", lambda rules: broken)
    with pytest.raises(runner.RuleRunError, match="prefilter"):
        run(tmp_path, "out")
    assert not (tmp_path / "out").exists()
    run(tmp_path, "out", prefilter=False)  # the fallback still works, and does not use the prefilter
    assert '"categories": ["booking"]' in (tmp_path / "out" / runner.CLASSIFICATIONS_NAME).read_text(encoding="utf-8")
    monkeypatch.setattr(runner, "corpus_parts", lambda scope: corpus(tmp_path))
    monkeypatch.setattr(runner.CorpusScope, "from_config", classmethod(lambda cls, path=None: SCOPE))  # made-up scope; no private list
    assert runner.main(["--output-dir", str(tmp_path / "x")]) == 1 and "nothing was written" in capsys.readouterr().out and not (tmp_path / "x").exists()
    assert runner.main(["--output-dir", str(tmp_path / "x"), "--no-prefilter"]) == 0


def test_the_first_record_and_every_twentieth_are_rechecked(tmp_path, monkeypatch):
    seen = []
    real = runner.classify_row
    monkeypatch.setattr(runner, "classify_row", lambda i, r, rules, s: (seen.append(i) if rules is RULES else None, real(i, r, rules, s))[1])
    run(tmp_path, "out")
    assert seen == [f"ev_{k:032x}" for k in (1, 21, 41)]


# ------------------------------------------------------------------ failures of the prefilter, and the order of writing

def listing(folder):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}


def failing(error):
    def fail(*args, **kw):
        raise error
    return fail


BROKEN = {
    "import": lambda m: m.setitem(sys.modules, "pipeline.rule_prefilter", None),
    "accelerate": lambda m: m.setattr(prefilter, "accelerate", failing(re.error("bad pattern"))),
    "accelerate_type": lambda m: m.setattr(prefilter, "accelerate", failing(TypeError("x"))),
    "fingerprint": lambda m: m.setattr(prefilter, "fingerprint", failing(OSError("unreadable"))),
    "missing_name": lambda m: m.delattr(prefilter, "NAME"),
    "self_check": lambda m: m.setattr(prefilter, "accelerate", lambda r: replace(r, rules=())),
    "while_classifying": lambda m: m.setattr(prefilter._Gate, "open", failing(ValueError("x"))),
}


@pytest.mark.parametrize("kind", BROKEN)
@pytest.mark.parametrize("arguments", [[], ["--check"]])
def test_a_broken_prefilter_reports_cleanly_and_leaves_outputs_alone(kind, arguments, tmp_path, monkeypatch, capsys):
    parts = corpus(tmp_path)
    monkeypatch.setattr(runner, "corpus_parts", lambda scope: parts)
    monkeypatch.setattr(runner.CorpusScope, "from_config", classmethod(lambda cls, path=None: SCOPE))  # made-up scope; no private list
    out, new = tmp_path / "out", tmp_path / "new"
    assert runner.main(["--output-dir", str(out)]) == 0
    before = listing(out)
    capsys.readouterr()
    BROKEN[kind](monkeypatch)
    assert runner.main(["--output-dir", str(out), *arguments]) == 1
    printed = capsys.readouterr()
    assert printed.out.startswith("Stopped; nothing was written: The prefilter") and "--no-prefilter" in printed.out and "Traceback" not in printed.out + printed.err
    assert listing(out) == before
    assert runner.main(["--output-dir", str(new), *arguments]) == 1 and not new.exists()
    assert runner.main(["--output-dir", str(new), "--no-prefilter"]) == 0  # the fallback does not depend on any of it
    assert (new / runner.SNAPSHOT_NAME).read_bytes() == before[runner.SNAPSHOT_NAME][0]


def test_an_error_inside_the_prefilter_never_becomes_a_failed_row(tmp_path, monkeypatch):
    target = 7  # not one of every twentieth
    real = runner.classify_text
    monkeypatch.setattr(runner, "classify_text", lambda text, rules: failing(ValueError("x"))() if rules is not RULES and text == SENTENCES[target + 1] else real(text, rules))
    with pytest.raises(runner.RuleRunError, match="changed a result"):
        run(tmp_path, "out")
    assert not (tmp_path / "out").exists()


def test_a_row_that_fails_either_way_is_kept_and_counted(tmp_path, monkeypatch):
    real = runner.classify_text
    monkeypatch.setattr(runner, "classify_text", lambda text, rules: failing(ValueError("x"))() if text == SENTENCES[8] else real(text, rules))
    assert run(tmp_path, "fast")["failed_count"] == run(tmp_path, "plain", prefilter=False)["failed_count"] == 2
    assert json.loads((tmp_path / "fast" / runner.PROVENANCE_NAME).read_text(encoding="utf-8"))["records_rechecked_without_prefilter"] == 5


def test_the_module_is_imported_only_when_it_is_used():
    code = ("import sys, pipeline.run_rule_classification as r, pipeline.evaluate_rules; assert 'pipeline.rule_prefilter' not in sys.modules; "
            "sys.modules['pipeline.rule_prefilter'] = None; r.load_corpus = lambda *a: {'eligible': {}}; r.summarize = lambda *a: {}; "
            "from pipeline.corpus_scope import CorpusScope; "  # made-up scope; no private list
            "r.run(write=False, prefilter=False, scope=CorpusScope(('2026-08-01', '2026-11-28'), (), 1)); print('fine')")
    done = subprocess.run([sys.executable, "-c", code], cwd=runner.ROOT, capture_output=True, text=True)
    assert done.stdout.strip() == "fine", done.stderr


def test_provenance_is_written_last_and_prepared_first(tmp_path, monkeypatch):
    parts, order = corpus(tmp_path), []
    real = runner._write_atomic
    monkeypatch.setattr(runner, "_write_atomic", lambda path, content: (order.append(path.name), real(path, content))[1])
    monkeypatch.setattr(runner.platform, "python_version", lambda: (order.append("prepared"), "3")[1])
    runner.run(parts=parts, output_dir=tmp_path / "out", scope=SCOPE, now="T")
    assert order == ["prepared", runner.CLASSIFICATIONS_NAME, runner.CHECKPOINT_NAME, runner.SNAPSHOT_NAME, runner.PROVENANCE_NAME]


@pytest.mark.parametrize("name,kept", [(runner.CLASSIFICATIONS_NAME, 0), (runner.CHECKPOINT_NAME, 1), (runner.SNAPSHOT_NAME, 2), (runner.PROVENANCE_NAME, 3)])
def test_a_failed_write_never_leaves_provenance_for_an_unfinished_run(name, kept, tmp_path, monkeypatch):
    parts, real = corpus(tmp_path), runner._write_atomic
    monkeypatch.setattr(runner, "_write_atomic", lambda path, content: failing(OSError("disk"))() if path.name == name else real(path, content))
    with pytest.raises(OSError, match="disk"):
        runner.run(parts=parts, output_dir=tmp_path / "out", scope=SCOPE, now="T")
    out = tmp_path / "out"
    assert (len(list(out.iterdir())) if out.exists() else 0) == kept and not (out / runner.PROVENANCE_NAME).exists()
