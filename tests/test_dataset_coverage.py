"""Titles, complaint-page extraction and the date window. Made-up texts; no data files are read."""
from __future__ import annotations

import json

import pandas as pd
import pytest

import pipeline.audit_rule_outputs as audit
import pipeline.extract_complaint_pages as pages
import pipeline.ingest as ingest
import pipeline.run_rule_classification as runner
from pipeline.corpus_scope import CorpusScope
from pipeline.ingest import compose_review_text
from pipeline.rule_classifier import classify_text, load_rules

WINDOW = ("2026-08-01", "2026-11-28")


# ------------------------------------------------------------------ title + body

@pytest.mark.parametrize("title,body,expected", [
    ("Bad app", "They came late", "Bad app\n\nThey came late"),
    (None, "They came late", "They came late"), ("", "They came late", "They came late"), ("  ", " They came late ", "They came late"),
    ("Bad app", None, "Bad app"), ("Bad app", "", "Bad app"), (None, None, ""), ("", "  ", ""),
    ("Very late", "very  LATE! Again.", "very  LATE! Again."),                    # case, spacing, punctuation
    ("“Very late…”", "It was: very late", "It was: very late"),
    ("late", "They came lately", "late\n\nThey came lately"),                     # whole words only
    ("The plumber arr…", "The plumber arrived drunk", "The plumber arrived drunk"),  # cut-off title
    ("The plumber arr...", "A plumber arrived", "The plumber arr...\n\nA plumber arrived"),
    ("बहुत खराब सेवा", "प्लम्बर देर से आया", "बहुत खराब सेवा\n\nप्लम्बर देर से आया"),
    ("बहुत खराब", "सेवा बहुत खराब है", "सेवा बहुत खराब है"),
    ("की", "का काम", "की\n\nका काम"),                                            # a vowel sign is part of the word
    ("😡😡", "Rude", "😡😡\n\nRude"), ("😡", "Rude 😡", "Rude 😡"),
    ("!!!", "Rude", "!!!\n\nRude"), ("!!!", "Rude!!!", "Rude!!!"),
    ("Café", "Cafe visit", "Café\n\nCafe visit"), ("ＡＢＣ", "abc app", "abc app"),
])
def test_compose(title, body, expected):
    assert compose_review_text(title, body) == expected


def test_a_title_never_joins_the_first_sentence():
    rules = load_rules()
    text = compose_review_text("No", "The plumber was rude")
    assert classify_text(text, rules)["categories"] == classify_text("The plumber was rude", rules)["categories"] != []


def prepare(tmp_path, monkeypatch, source, rows):
    monkeypatch.setattr(ingest, "ROOT", tmp_path)
    path = tmp_path / "data" / f"{source}.csv"
    path.parent.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)
    before = path.read_bytes()
    records, _ = ingest._prepare_csv_file(source, path, {})
    assert path.read_bytes() == before
    return records


APPLE = {"review_id": "r1", "updated": "2026-09-01T00:00:00Z", "scraped_at": "2026-11-22", "rating": 1, "author": "X"}


def test_apple_records_keep_both_fields_source_and_evidence_id(tmp_path, monkeypatch):
    with_title = prepare(tmp_path, monkeypatch, "apple_store", [{**APPLE, "title": "Bad “app” 😡", "text": "Came late"}])[0]
    without = prepare(tmp_path, monkeypatch, "apple_store", [{**APPLE, "title": None, "text": "Came late"}])[0]
    assert with_title["text_masked"] == "Bad “app” 😡\n\nCame late" and (with_title["title_masked"], with_title["body_masked"]) == ("Bad “app” 😡", "Came late")
    assert without["text_masked"] == "Came late" and without["title_masked"] == ""
    assert with_title["evidence_id"] == without["evidence_id"] == ingest.generate_evidence_id("apple_store", "data/apple_store.csv", "r1")
    for r in (with_title, without):
        assert r["source"] == "apple_store" and r["raw_relative_path"] == "data/apple_store.csv" and r["source_record_id"] == "r1"


def test_trustpilot_titles_are_used_and_missing_fields_are_safe(tmp_path, monkeypatch):
    base = {"publishedDate": "2026-09-01", "scrapedAt": "2026-11-22", "rating": 1, "url": "https://t.example/r", "consumer/id": "c"}
    rows = prepare(tmp_path, monkeypatch, "trustpilot", [{**base, "id": "a", "title": "Fraud", "text": "Took money"}, {**base, "id": "b", "title": "Only title", "text": None},
                                                         {**base, "id": "c", "title": None, "text": None}, {**base, "id": "d", "title": "Took money", "text": "They took money."}])
    assert [r["text_masked"] for r in rows] == ["Fraud\n\nTook money", "Only title", "", "They took money."] and {r["source"] for r in rows} == {"trustpilot"}


def test_google_play_is_unchanged_and_titles_are_masked(tmp_path, monkeypatch):
    g = prepare(tmp_path, monkeypatch, "google_play", [{"reviewId": "g", "date": "2026-09-01", "scrapedAt": "2026-11-22", "rating": 1, "userName": "u", "text": "Late", "title": "ignored"}])[0]
    assert g["text_masked"] == "Late" and "title_masked" not in g
    a = prepare(tmp_path, monkeypatch, "apple_store", [{**APPLE, "title": "Call 9876543210", "text": "Late"}])[0]
    assert "9876543210" not in json.dumps(a) and a["privacy_status"] == "masked"
    b = prepare(tmp_path, monkeypatch, "apple_store", [{**APPLE, "title": "Mr Zorvex was rude", "text": "Late"}])[0]
    assert b["privacy_review_required"] is True and "Zorvex" not in json.dumps(b)


# ------------------------------------------------------------------ complaint pages

LIKE = "![](https://www.mouthshut.com/Images/like-icon.svg)![](https://www.mouthshut.com/Images/like-hover.svg)\n\nLike\n\n"
USER = "[![](https://x/no_gender.jpg)](https://www.mouthshut.com/secretuser)\n\nIndia\n\n"


def review(slug, date, body, title="A title"):
    return f"{USER}**[{title}](https://www.mouthshut.com/review/{slug})**\n\n{date}\n\n{body}\n\n{LIKE}"


def ms_page(*reviews):
    return {"url": "https://www.mouthshut.com/product-reviews/x?a=1", "markdown": "# Reviews\n\n" + "".join(reviews) + "Write your review on\n\nUrban Company\n\n1 Bad", "crawl/loadedTime": "T"}


def cc_page(*blocks, url="https://www.consumercomplaints.in/urban/page/2"):
    return {"url": url, "markdown": "# Complaints\n\n### File a complaint\n\nIt is free!\n\nSUBMIT A COMPLAINT\n\n" + "".join(f"{b}\n\nHelpful\n\n" for b in blocks), "crawl/loadedTime": "T"}


def decide(rows, existing=()):
    items, _ = pages.extract(rows)
    records = pages.prepare(items, "data/raw/x.csv", list(existing))
    return records, {r["evidence_id"]: pages.supplement_decision(r) for r in records}


def test_mouthshut_reviews_are_separated_dated_and_attributed():
    records, decisions = decide([ms_page(review("s1", "Sep 25, 2026 01:16 PM (via [Mobile](https://m/x))", "Worst\\_ever **service**.", "Title \\& one"), review("s2", "Aug 01, 2026 03:40 AM", "Came late"))])
    assert [(r["source_record_id"], r["publication_timestamp"]) for r in records] == [("s1", "2026-09-25"), ("s2", "2026-08-01")]
    assert records[1]["text_masked"] == "A title\n\nCame late" and records[0]["body_masked"] == "Worst_ever service."
    for r in records:
        assert r["source"] == pages.MOUTHSHUT and r["source_url"].startswith("https://www.mouthshut.com/review/s") and r["source_page_url"] == "https://www.mouthshut.com/product-reviews/x"
        assert decisions[r["evidence_id"]]["processing_eligibility"] == runner.ELIGIBLE and "secretuser" not in json.dumps(r) and "Write your review" not in json.dumps(r)


@pytest.mark.parametrize("date,flag", [("13 days ago", "relative_publication_date"), ("20 days ago (via [Mobile](https://m/x))", "relative_publication_date"),
                                       ("Jul 31, 2026 11:00 PM", "outside_date_window"), ("Nov 29, 2026 01:00 AM", "outside_date_window")])
def test_relative_and_outside_dates_are_never_classified(date, flag):
    records, decisions = decide([ms_page(review("s", date, "Came late"))])
    assert records[0]["supplement_flags"] == [flag] and decisions[records[0]["evidence_id"]]["processing_eligibility"] == "excluded"
    assert flag == "outside_date_window" or records[0]["publication_timestamp"] is None


def test_unexpected_structure_is_left_alone():
    broken = f"{USER}**[T](https://www.mouthshut.com/review/s)**\n\nsome text instead of a date\n\nBody\n\n{LIKE}"
    merged = f"{USER}**[T](https://www.mouthshut.com/review/a)**\n\nSep 05, 2026 03:40 AM\n\nBody\n\n{review('b', 'Sep 06, 2026 03:40 AM', 'Other')}"
    unfinished = f"{USER}**[T](https://www.mouthshut.com/review/z)**\n\nSep 05, 2026 03:40 AM\n\nBody"
    for text in (broken, merged, unfinished):
        assert pages.extract([ms_page(text)])[0] == []
    for url in ("https://www.consumercomplaints.in/x/customer-care", "https://other.example/x"):
        assert pages.extract([{"url": url, "markdown": "# Contacts\n\nFAQ text\n\nHelpful\n", "crawl/loadedTime": "T"}])[0] == []


def test_listing_blocks_are_recorded_but_undated_so_never_classified():
    records, decisions = decide([cc_page("**Address:** 1 Secret Lane\n\nThey took my money and...", "|     |\n| --- |\n| **Address:** 2 Hidden Road |\n| **Website:** w |\n\nShort one", "Text\n\nView replies")])
    assert len(records) == 3 and all(decisions[r["evidence_id"]]["processing_eligibility"] == "excluded" and r["publication_timestamp"] is None for r in records)
    assert [r["supplement_flags"] for r in records] == [["no_publication_date", "truncated_excerpt"], ["no_publication_date"], ["no_publication_date", "may_contain_company_reply"]]
    assert records[0]["text_masked"].startswith("They took") and records[1]["text_masked"] == "Short one" and "It is free" not in json.dumps(records) and "Hidden" not in json.dumps(records)


def test_privacy_flags_hold_a_record_for_review():
    records, decisions = decide([ms_page(review("s", "Sep 25, 2026 01:16 PM", "Mr Zorvex Quillam was rude, call 9876543210"))])
    assert decisions[records[0]["evidence_id"]]["processing_eligibility"] == "requires_manual_review"
    assert "Zorvex" not in json.dumps(records) and "9876543210" not in json.dumps(records)


def test_evidence_ids_are_unique_and_stable():
    rows = [cc_page("Same", "Same", "Other"), cc_page("Same", url="https://www.consumercomplaints.in/urban/page/3"), ms_page(review("s", "Sep 25, 2026 01:16 PM", "X"))]
    first, second = decide(rows)[0], decide(rows)[0]
    assert [r["evidence_id"] for r in first] == [r["evidence_id"] for r in second] and len({r["evidence_id"] for r in first}) == 5


def test_duplicates_are_found_across_sources_and_kept():
    long = "The technician arrived three hours late and then broke the kitchen tap before leaving the house"
    existing = [{"evidence_id": "ev_a", "record_type": "customer_review", "source": "google_play", "text_masked": f"A title\n\n{long}"},
                {"evidence_id": "ev_b", "record_type": "customer_review", "source": "consumercomplaints_in", "text_masked": f"Heading\n\n{long.upper()} and more text that the listing cut off"},
                {"evidence_id": "ev_p", "record_type": "web_page", "source": "complaints", "text_masked": long}]
    records, decisions = decide([ms_page(review("s", "Sep 25, 2026 01:16 PM", long)), cc_page(long + "...", "Unique text of another customer about a refund")], existing)
    assert [r.get("duplicate_of") for r in records] == ["ev_a", "ev_b", None] and len(records) == 3
    assert decisions[records[0]["evidence_id"]]["processing_eligibility"] == "excluded"


# ------------------------------------------------------------------ the window in the actual loader and in the audit

def part(tmp_path, dates):
    records = [{"evidence_id": f"ev_{k:032x}", "source": "s", "record_type": "customer_review", "rating": 1.0, "publication_timestamp": d, "privacy_status": "safe",
                "privacy_review_required": False, "privacy_review_reasons": [], "text_masked": "The plumber was rude"} for k, d in enumerate(dates)]
    prepared, manifest = tmp_path / "p.jsonl", tmp_path / "m.json"
    prepared.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    manifest.write_text(json.dumps({"records_by_evidence_id": {r["evidence_id"]: {"processing_eligibility": runner.ELIGIBLE} for r in records}}), encoding="utf-8")
    return [(prepared, manifest)], records


def test_the_loader_keeps_only_the_window_and_accounts_for_the_rest(tmp_path):
    parts, records = part(tmp_path, ["2026-07-31T23:59:59+00:00", "2026-08-01", "2026-11-28T23:59:59+00:00", "2026-11-29", None, "", "soon"])
    corpus = runner.load_corpus(parts, WINDOW)
    assert list(corpus["eligible"]) == [records[1]["evidence_id"], records[2]["evidence_id"]] and corpus["not_in_date_window"] == {"no_publication_date": 3, "outside_date_window": 2}
    assert len(runner.load_corpus(parts)["eligible"]) == 7
    summary = runner.run(parts=parts, output_dir=tmp_path / "o", scope=CorpusScope(WINDOW, (), 1), now="T")
    assert summary["eligible_record_count"] == 2 and summary["processing_complete"] and summary["not_in_date_window"] == corpus["not_in_date_window"]


def test_the_audit_applies_the_same_window(tmp_path):
    _, records = part(tmp_path, ["2026-07-31", "2026-08-01", None])
    manifest = {r["evidence_id"]: {"processing_eligibility": audit.ELIGIBLE} for r in records}
    table = audit.reconcile({"x": (records, manifest)}, WINDOW)["x"]
    assert (table["prepared"], table["eligible"], table["eligible_outside_window"]) == (3, 1, 2)
    assert audit.reconcile({"x": (records, manifest)})["x"]["eligible"] == 3


def test_eligible_record_without_text_is_still_reported(tmp_path):
    parts, _ = part(tmp_path, ["2026-08-01"])
    manifest = json.loads(parts[0][1].read_text())
    manifest["records_by_evidence_id"]["ev_gone"] = {"processing_eligibility": runner.ELIGIBLE}
    parts[0][1].write_text(json.dumps(manifest))
    assert runner.load_corpus(parts, WINDOW)["eligible"]["ev_gone"] is None


def test_the_page_itself_is_never_the_duplicate():
    text = "They took the money for the booking and nobody came to the house on the day"
    records, _ = decide([cc_page(text)], [{"evidence_id": "ev_p", "record_type": "web_page", "source": "complaints", "text_masked": text}])
    assert "duplicate_of" not in records[0]
