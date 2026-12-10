"""The single-reviewer reference evaluation: sampling, weights, blind sheets, label checks, refusals and metrics.

All review data here is synthetic and written to tmp_path. Nothing under data/ is read for writing.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from openpyxl import load_workbook

import pipeline.evaluate_independent as ev
from pipeline import ingest
from pipeline.privacy import contains_detectable_pii
from pipeline.rule_classifier import load_rules

ROOT = Path(__file__).resolve().parents[1]
SMALL = {s: 3 for s in ev.STRATA}           # forces real sampling on a small synthetic frame

PHRASES = [
    "The professional came two hours late and then the booking was cancelled.",
    "They added hidden extra charges and I was overcharged for the service.",
    "Customer support never replied to my complaint and the issue is still unresolved.",
    "The app keeps crashing whenever I try to pay.",
    "The technician was rude and very unprofessional.",
    "The cleaning was very poor and the work was not done properly.",
    "The Native water purifier they installed is leaking and not working.",
    "Very nice and polite person, happy with everything.",
    "service was bad",
    "Okay.",
]


def _gp_rows(n_per_phrase: int = 4) -> list[dict[str, str]]:
    rows, index = [], 0
    for p, phrase in enumerate(PHRASES):
        for k in range(n_per_phrase):
            index += 1
            rows.append({"appId": "x", "appVersion": "1", "country": "in", "date": f"2026-12-{5 + (index % 15):02d}T10:00:00.000Z",
                         "lang": "en", "rating": str(1 + (index % 5)), "replyDate": "", "replyText": "", "reviewId": f"gp-{index}",
                         "scrapedAt": "2026-12-26T00:00:00.000Z", "text": f"{phrase} Visit number {k + 1} for item {p}.",
                         "thumbsUp": "0", "userName": f"User {index}"})
    for k in range(4):                     # identical text: one group per cell
        index += 1
        rows.append({**rows[0], "reviewId": f"gp-{index}", "text": "Good service", "rating": "5", "userName": f"User {index}"})
    rows.append({**rows[0], "reviewId": "gp-old", "date": "2026-12-01T10:00:00.000Z"})          # before the window
    rows.append({**rows[0], "reviewId": "gp-late", "date": "2026-12-30T10:00:00.000Z"})         # after the cutoff
    rows.append({**rows[0], "reviewId": "gp-seen"})                                            # already in production
    rows.append({**rows[0], "reviewId": "gp-pii", "text": "Call me on 9876543210 or write to test.person@example.com, the plumber never came."})
    return rows


def _apple_rows() -> list[dict[str, str]]:
    return [{"app_category": "x", "app_id": "1", "app_name": "UC", "app_version": "1", "author": f"A{i}", "author_url": "",
             "country": "in", "developer": "x", "is_edited": "False", "rating": str(1 + i % 5), "review_id": f"ap-{i}",
             "scraped_at": "2026-12-26T00:00:00Z", "text": f"{PHRASES[i % len(PHRASES)]} Apple note {i}.", "title": "Review",
             "updated": f"2026-12-{4 + i:02d}T08:00:00Z", "vote_count": "0", "vote_sum": "0"} for i in range(12)]


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _project(root: Path, monkeypatch) -> ev.Paths:
    production = root / "data" / "processed" / "prepared_evidence.jsonl"
    production.parent.mkdir(parents=True)
    production.write_text(json.dumps({"source": "google_play", "source_record_id": "gp-seen"}) + "\n", encoding="utf-8")
    raw = root / "data" / "raw" / "evaluation_independent_v1"
    _write_csv(raw / "google_play" / "export.csv", _gp_rows())
    _write_csv(raw / "apple_store" / "export.csv", _apple_rows())
    monkeypatch.setattr(ingest, "ROOT", root)
    return ev.Paths(root)


def _fill(path: Path, decide, labelled_on: str) -> None:
    """Fill a workbook as a reviewer would; decide(evidence_id) -> dict of field values."""
    book = load_workbook(path)
    sheet = book["Labels"]
    header = [c.value for c in sheet[1]]
    for row in sheet.iter_rows(min_row=2):
        values = decide(row[1].value)
        for column, value in {**values, "labelled_on": labelled_on}.items():
            if column in header:
                row[header.index(column)].value = value
    book.save(path)


def _labels_like_rules(paths: ev.Paths, flip: set[str] = frozenset(), unsure: set[str] = frozenset()):
    predictions = {p["evidence_id"]: p for p in ev._read_jsonl(paths.predictions)}

    def decide(eid):
        categories = set(predictions[eid]["categories"])
        if eid in flip:
            categories = {"quality"} if categories != {"quality"} else set()
        values = {c: ("Y" if c in categories else None) for c in ev.CATEGORIES}
        if eid in unsure:
            values["support"] = "?"
        return {"is_customer_review": "yes", "service_complaint": "yes" if categories else "no", **values,
                "no_category_reason": None if categories else "none_relevant"}
    return decide


def _run_to_sample(root: Path, monkeypatch) -> ev.Paths:
    paths = _project(root, monkeypatch)
    ev.prepare(paths, "2026-12-24")
    ev.sample(paths, allocation=SMALL)
    return paths


# ------------------------------------------------------------------ frozen rules, categories, isolation

def test_frozen_fingerprint_is_the_current_rules_and_categories_match():
    rules = load_rules()
    assert rules.sha256 == ev.FROZEN_FINGERPRINT and rules.version == ev.FROZEN_VERSION == "1.2.0"
    assert tuple(rules.categories) == ev.CATEGORIES and set(ev.RARITY_ORDER) == set(ev.CATEGORIES)
    assert [c for c in ev.CATEGORIES if not rules.categories[c].get("service_pain_point", True)] == ["policy"]
    assert ev.WINDOW_START == "2026-12-03" > ev.RULES_LAST_CHANGED > ev.LATEST_PROJECT_REVIEW_DATE


def test_evaluation_folders_can_never_feed_production():
    paths = ev.Paths()
    production_raw = ROOT / "data" / "raw" / "customer_feedback"
    assert not paths.raw.resolve().is_relative_to(production_raw.resolve())
    assert all(not paths.raw.resolve().is_relative_to(Path(d).resolve()) for d in ingest.SOURCE_DIRECTORIES.values())
    config = (ROOT / "config.yaml").read_text(encoding="utf-8")
    assert "evaluation_independent" not in config and "independent_v1" not in config
    assert not list(production_raw.rglob("*evaluation_independent*"))


def test_status_reads_only(tmp_path):
    lines = ev.status(ev.Paths(tmp_path))
    assert len(lines) == 8 and all(line.startswith("[ ]") for line in lines)
    assert not any(tmp_path.iterdir())


def test_missing_exports_are_reported_not_invented(tmp_path, monkeypatch):
    (tmp_path / "data" / "processed").mkdir(parents=True)
    (tmp_path / "data" / "processed" / "prepared_evidence.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setattr(ingest, "ROOT", tmp_path)
    with pytest.raises(ev.EvaluationInputMissing):
        ev.prepare(ev.Paths(tmp_path))
    assert not (tmp_path / "data" / "evaluation").exists()


# ------------------------------------------------------------------ strata, allocation, weights

def test_every_review_gets_exactly_one_stratum():
    assert ev.assign_stratum("classified", ["booking", "quality"], 1) == "classified:quality"      # rarest wins
    assert ev.assign_stratum("classified", ["support", "device", "pricing"], 5) == "classified:device"
    assert ev.assign_stratum("classified", ["policy", "app"], None) == "classified:policy"
    assert ev.assign_stratum("ambiguous", [], 2) == "ambiguous"
    assert ev.assign_stratum("unmatched", [], 3) == ev.LOW_RATING
    assert ev.assign_stratum("unmatched", [], 4) == ev.assign_stratum("unmatched", [], None) == ev.HIGH_OR_NO_RATING
    with pytest.raises(ev.EvaluationError):
        ev.assign_stratum("failed", [], 1)


def test_allocation_is_proportional_with_census_for_small_cells():
    assert ev.allocate(20, {"google_play": 300, "apple_store": 40, "other_sources": 2}) == {"other_sources": 2, "google_play": 18, "apple_store": 2}
    assert ev.allocate(20, {"google_play": 300, "apple_store": 2}) == {"google_play": 19, "apple_store": 1}   # never zero
    assert ev.allocate(60, {"google_play": 30, "apple_store": 10}) == {"google_play": 30, "apple_store": 10}  # census
    assert ev.allocate(20, {"google_play": 500}) == {"google_play": 20}


def _items(n: int = 120) -> list[dict]:
    items = []
    for i in range(n):
        status = ("classified", "ambiguous", "unmatched")[i % 3]
        categories = [("booking", "quality", "support")[i % 3]] if status == "classified" else []
        if status == "classified" and i % 7 == 0:
            categories.append("device")                     # multi-label
        text = "same text" if i % 10 == 0 else f"text {i}"
        items.append({"evidence_id": f"ev_{i:032x}", "text_key": text, "source": ("google_play", "apple_store", "trustpilot")[i % 3 if i % 11 else 2],
                      "rating": 1 + i % 5, "classification_status": status, "categories": categories})
    return items


def test_sample_probabilities_weights_and_groups_are_valid_and_reproducible():
    built = ev.build_sample(_items(), "seed-a", SMALL)
    assert ev.validate_sample(built["frame"], built["manifest"]) == []
    frame = {r["evidence_id"]: r for r in built["frame"]}
    assert len(frame) == 120                                              # every review exactly once
    for cell in built["cells"]:
        rows = [r for r in built["frame"] if r["cell"] == cell["cell"]]
        drawn = [m for m in built["manifest"] if m["cell"] == cell["cell"]]
        assert len(drawn) == cell["sampled"] and 1 <= cell["sampled"] <= cell["groups"]
        assert sum(1 / m["selection_probability"] for m in drawn) == pytest.approx(cell["groups"])
        assert sum(m["weight"] for m in drawn) >= len(drawn) and all(0 < r["selection_probability"] <= 1 for r in rows)
        if cell["source_group"] == ev.OTHER_SOURCES:
            assert cell["sampled"] == cell["groups"]                       # census
    grouped = [r for r in built["frame"] if r["group_size"] > 1]
    assert grouped and all(len({frame[r["group_representative"]]["cell"], r["cell"]}) == 1 for r in grouped)
    assert ev.build_sample(_items(), "seed-a", SMALL) == built
    assert ev.build_sample(_items(), "seed-b", SMALL)["manifest"] != built["manifest"]


def test_sample_validation_catches_broken_weights():
    built = ev.build_sample(_items(), "seed-a", SMALL)
    broken = [dict(m) for m in built["manifest"]]
    broken[0]["weight"] = broken[0]["weight"] * 2
    assert any("weight" in p for p in ev.validate_sample(built["frame"], broken))
    frame = [dict(r) for r in built["frame"]]
    frame[0]["selection_probability"] = 0.0
    assert ev.validate_sample(frame, built["manifest"])


# ------------------------------------------------------------------ preparation, privacy, blind sheet

def test_prepare_applies_window_overlap_and_privacy(tmp_path, monkeypatch):
    paths = _project(tmp_path, monkeypatch)
    record = ev.prepare(paths, "2026-12-24")
    reasons = record["exclusion_and_hold_reasons"]
    assert reasons["published_before_window"] == 1 and reasons["published_after_cutoff"] == 1
    assert reasons["seen_in_production_corpus"] == 1
    prepared = ev._read_jsonl(paths.prepared)
    assert all(not contains_detectable_pii(r["text_masked"]) or r["evidence_id"] in
               {e for e, d in ev._read_json(paths.privacy)["records_by_evidence_id"].items() if d["status"] != ev.ELIGIBLE} for r in prepared)
    raw = (paths.raw / "google_play" / "export.csv").read_text(encoding="utf-8")
    assert "9876543210" in raw and "9876543210" not in paths.prepared.read_text(encoding="utf-8")
    assert "User 1" not in paths.prepared.read_text(encoding="utf-8")          # reviewer names are never kept
    assert not (tmp_path / "data" / "raw" / "customer_feedback").exists()
    assert sorted(p.name for p in (tmp_path / "data" / "processed").iterdir()) == ["prepared_evidence.jsonl"]


def test_privacy_flagged_records_are_held_and_never_sampled(tmp_path, monkeypatch):
    paths = _project(tmp_path, monkeypatch)
    ev.prepare(paths, "2026-12-24")
    record = next(r for r in ev._read_jsonl(paths.prepared) if r["source"] == "google_play" and r["text_masked"].startswith("The app"))
    flagged = {**record, "privacy_status": "review_required", "privacy_review_required": True, "privacy_review_reasons": ["possible_name"]}
    status, reasons = ev.decide(flagged, "2026-12-24", set(), set())
    assert status == ev.HELD and reasons
    assert ev.decide(record, "2026-12-24", set(), set()) == (ev.ELIGIBLE, [])
    assert ev.decide(record, "2026-12-24", {(record["source"], record["source_record_id"])}, set())[1] == ["seen_in_production_corpus"]


def test_blind_sheet_shows_only_id_text_and_label_fields(tmp_path, monkeypatch):
    paths = _run_to_sample(tmp_path, monkeypatch)
    book = load_workbook(paths.sheet)
    assert book.sheetnames == ["Instructions", "Labels"]
    sheet = book["Labels"]
    assert [c.value for c in sheet[1]] == ev.SHEET_COLUMNS
    everything = " ".join(str(v) for ws in book for row in ws.iter_rows(values_only=True) for v in row if v is not None)
    assert not re.search(r"\b[A-Z]{3}-\d{2}\b", everything)                        # no rule IDs
    # The header check above already proves there is no source, date, rating, status or prediction column.
    for hidden in ("classified", "unmatched", "google_play", "apple_store", "2026-12-0", "weight", "stratum", "candidate", "low_rating"):
        assert hidden not in everything.lower(), hidden
    texts = [row[2] for row in sheet.iter_rows(min_row=2, values_only=True)]
    assert texts and not any(contains_detectable_pii(t) for t in texts)
    manifest = ev._read_csv(paths.manifest)
    assert sorted(row[1] for row in sheet.iter_rows(min_row=2, values_only=True)) == sorted(m["evidence_id"] for m in manifest)
    assert list(paths.reviewer.iterdir()) == [paths.sheet]                         # predictions live elsewhere
    assert paths.predictions.parent == paths.sealed != paths.reviewer


def test_outputs_are_reproducible(tmp_path, monkeypatch):
    first = _run_to_sample(tmp_path / "a", monkeypatch)
    second = _run_to_sample(tmp_path / "b", monkeypatch)
    for name in ("prepared", "privacy", "collection", "predictions", "frame", "manifest", "frame_summary"):
        assert getattr(first, name).read_bytes() == getattr(second, name).read_bytes(), name
    monkeypatch.setattr(ingest, "ROOT", first.root)     # preparation refuses a mismatched project root
    ev.prepare(first, "2026-12-24")                     # rerun: identical content, nothing changes
    ev.sample(first, allocation=SMALL)
    with pytest.raises(ev.EvaluationError):
        ev.prepare(first, "2026-12-20")                 # different content is never overwritten


def test_sampling_refuses_changed_rules(tmp_path, monkeypatch):
    paths = _project(tmp_path, monkeypatch)
    ev.prepare(paths, "2026-12-24")
    monkeypatch.setattr(ev, "FROZEN_FINGERPRINT", "0" * 64)
    with pytest.raises(ev.FrozenRulesChanged):
        ev.sample(paths, allocation=SMALL)
    assert not paths.sheet.exists()


# ------------------------------------------------------------------ labels, second look, repeat

def test_label_rows_are_validated():
    good = {"evidence_id": "ev_x", "row_no": 1, "is_customer_review": "Yes", "service_complaint": "no", "booking": "y",
            "no_category_reason": None, "language_issue": None, "labelled_on": "2026-12-28"}
    clean, problems = ev.normalise_label_row(good)
    assert not problems and clean["booking"] == "Y" and clean["is_customer_review"] == "yes"
    assert ev.normalise_label_row({**good, "no_category_reason": "ambiguous"})[1]           # Y and a reason
    assert ev.normalise_label_row({**good, "booking": None})[1]                            # no Y and no reason
    assert ev.normalise_label_row({**good, "booking": "maybe"})[1]
    assert ev.normalise_label_row({**good, "labelled_on": "soon"})[1]
    assert ev.normalise_label_row({**good, "service_complaint": None})[1]


def test_incomplete_or_edited_sheets_are_refused(tmp_path, monkeypatch):
    paths = _run_to_sample(tmp_path, monkeypatch)
    with pytest.raises(ev.EvaluationInputMissing):
        ev.import_labels(paths)                                     # nothing labelled yet
    assert not paths.first_pass.exists()
    book = load_workbook(paths.sheet)
    book["Labels"]["C2"].value = "changed text"
    book.save(paths.sheet)
    with pytest.raises(ev.EvaluationError, match="changed"):
        ev.import_labels(paths)


def test_full_flow_second_look_repeat_and_score(tmp_path, monkeypatch):
    paths = _run_to_sample(tmp_path, monkeypatch)
    sample_ids = [m["evidence_id"] for m in ev._read_csv(paths.manifest)]
    with pytest.raises(ev.EvaluationInputMissing):
        ev.score(paths, min_support=1, replicates=20)               # no labels: no metrics
    unsure = {sample_ids[0]}
    _fill(paths.sheet, _labels_like_rules(paths, flip=set(sample_ids[1:4]), unsure=unsure), "2026-12-28")
    result = ev.import_labels(paths)
    assert result["rows_with_uncertain_cells"] == 1 and paths.second_sheet.exists() and not paths.reference.exists()
    with pytest.raises(ev.EvaluationInputMissing):
        ev.score(paths, min_support=1, replicates=20)
    second = load_workbook(paths.second_sheet)
    assert [c.value for c in second["Labels"][1]] == ev.SECOND_LOOK_COLUMNS
    second["Labels"]["D2"].value = "U"                              # support: the ? becomes unresolved
    second.save(paths.second_sheet)
    ev.import_second_look(paths)
    reference = {r["evidence_id"]: r for r in ev._read_csv(paths.reference)}
    assert reference[sample_ids[0]]["support"] == "U" and set(reference) == set(sample_ids)
    plan = ev.repeat_sheet(paths)
    assert plan["earliest_allowed_date"] == "2027-01-04" and plan["reviews"] == min(ev.REPEAT_SIZE, len(sample_ids))
    assert "2026-12-28" not in json.dumps([row for row in load_workbook(paths.repeat_sheet)["Labels"].iter_rows(values_only=True)])
    _fill(paths.repeat_sheet, _labels_like_rules(paths), "2026-12-30")
    with pytest.raises(ev.EvaluationInputMissing, match="gap"):
        ev.import_repeat(paths)                                     # too soon
    book = load_workbook(paths.repeat_sheet)
    for row in book["Labels"].iter_rows(min_row=2):
        row[-1].value = "2027-01-05"
    book.save(paths.repeat_sheet)
    consistency = ev.import_repeat(paths)
    assert consistency["reviews"] == plan["reviews"] and consistency["first_pass_is_the_reference"]
    assert "not inter-reviewer agreement" in consistency["meaning"]

    summary = ev.score(paths, min_support=1, replicates=30)
    assert summary["headline"] is None and "not ground truth" in summary["description"].lower()
    assert "policy" not in summary["per_category"] and summary["company_policy_reported_separately"]["service_pain_point"] is False
    assert "policy" not in summary["service_averages"]["categories_included"]
    for name, entry in summary["per_category"].items():
        assert ("weighted" in entry) == entry["rates_reported"] == (name in summary["categories_with_rates"])
    errors = ev._read_csv(paths.errors)
    assert errors and all(not contains_detectable_pii(e["masked_excerpt"]) for e in errors)
    assert {e["evidence_id"] for e in errors} >= set(sample_ids[1:4]) - {sample_ids[0]}
    for name in ("summary", "confusion", "errors", "metadata"):
        assert getattr(paths, name).exists()
    assert ev.score(paths, min_support=1, replicates=30) == summary            # reproducible: same bytes, no rewrite

    monkeypatch.setattr(ev, "FROZEN_FINGERPRINT", "0" * 64)
    with pytest.raises(ev.FrozenRulesChanged):
        ev.score(paths, min_support=1, replicates=30)


def test_scoring_refuses_tampered_or_unsafe_inputs(tmp_path, monkeypatch):
    paths = _run_to_sample(tmp_path, monkeypatch)
    _fill(paths.sheet, _labels_like_rules(paths), "2026-12-28")
    ev.import_labels(paths)
    with pytest.raises(ev.EvaluationInputMissing, match="repeat"):
        ev.score(paths, min_support=1, replicates=10)              # the repeat check is required by default
    monkeypatch.setattr(ev, "privacy_problem", lambda record: "privacy_review_required")
    with pytest.raises(ev.EvaluationError, match="privacy"):
        ev.score(paths, min_support=1, replicates=10, require_repeat=False)
    monkeypatch.undo()
    monkeypatch.setattr(ingest, "ROOT", tmp_path)
    paths.manifest.write_bytes(paths.manifest.read_bytes().replace(b"\n", b"\r\n", 1))
    with pytest.raises(ev.EvaluationError, match="differs"):
        ev.score(paths, min_support=1, replicates=10, require_repeat=False)


def test_rare_categories_get_counts_only_below_the_threshold(tmp_path, monkeypatch):
    paths = _run_to_sample(tmp_path, monkeypatch)
    _fill(paths.sheet, _labels_like_rules(paths), "2026-12-28")
    ev.import_labels(paths)
    summary = ev.score(paths, replicates=10, require_repeat=False)              # default minimum of 30
    assert summary["categories_with_rates"] == [] and summary["service_averages"]["categories_included"] == []
    assert all("weighted" not in e and "fewer than 30" in e["note"].lower() for e in summary["per_category"].values())
    assert summary["intra_reviewer_consistency"] == {"status": "not done"}


# ------------------------------------------------------------------ metric arithmetic

def _row(eid, weight, status, predicted=(), human=(), candidates=(), unresolved=(), scored=True, complaint=None):
    return ev.Row(eid, "c|google_play", weight, status, frozenset(predicted), frozenset(candidates), frozenset(human),
                  frozenset(unresolved), scored, bool(human) if complaint is None else complaint)


def test_weighted_counts_and_status_treatment_by_hand():
    rows = [_row("a", 2, "classified", {"booking"}, {"booking"}),
            _row("b", 1, "classified", {"booking"}, ()),
            _row("c", 3, "unmatched", (), {"booking"}),                       # missed complaint: false negative
            _row("d", 1, "ambiguous", (), {"booking"}, candidates={"booking"}),
            _row("e", 5, "unmatched", (), (), scored=False),                    # not scored at all
            _row("f", 4, "classified", {"booking"}, (), unresolved={"booking"})]  # unresolved: left out of booking only
    counts = ev._counts(rows, "booking")
    assert (counts["tp"], counts["fp"], counts["fn"]) == (2, 1, 4) and (counts["utp"], counts["ufp"], counts["ufn"]) == (1, 1, 2)
    assert ev._weighted_scores(counts) == {"precision": 0.6667, "recall": 0.3333, "f1": 0.4444}
    accepted = ev._counts(rows, "booking", "candidates")
    assert (accepted["tp"], accepted["fp"], accepted["fn"]) == (3, 1, 3)
    table = ev._complaint_table(rows, ["booking"])
    assert (table["tp"], table["fn"], table["fp"]) == (2, 4, 1 + 4)


def test_averages_match_the_tested_multilabel_helper_when_unweighted():
    from pipeline.evaluate_rules import multilabel_metrics
    human = [{"a"}, {"a", "b"}, set(), {"b"}]
    predicted = [{"a"}, {"a"}, {"b"}, set()]
    rows = [_row(str(i), 1, "classified", p, h) for i, (h, p) in enumerate(zip(human, predicted))]
    expected = multilabel_metrics(human, predicted, ["a", "b"])
    mine = ev._averages(rows, ["a", "b"], weighted=False)
    assert mine["micro"] == {k: expected["micro"][k] for k in ("precision", "recall", "f1")}
    assert mine["macro"] == expected["macro"]


def test_cohen_kappa_by_hand():
    assert ev.cohen_kappa([True, True, False, False], [True, False, False, False]) == 0.5
    assert ev.cohen_kappa([True, True], [True, True]) is None                  # chance agreement is 1
    assert ev.cohen_kappa(["yes", "no", "yes"], ["yes", "no", "yes"]) == 1.0


def test_bootstrap_is_seeded_and_brackets_the_estimate():
    rows = [_row(str(i), 1 + i % 3, "classified" if i % 2 else "unmatched", {"booking"} if i % 2 else (), {"booking"} if i % 3 else ())
            for i in range(60)]
    estimate = lambda sample: ev.point_estimates(sample, ["booking"], ["booking"])  # noqa: E731
    first = ev.bootstrap(rows, estimate, 200, "s")
    assert first == ev.bootstrap(rows, estimate, 200, "s")
    point = estimate(rows)["booking.precision"]
    assert first["booking.precision"]["low"] <= point <= first["booking.precision"]["high"]
