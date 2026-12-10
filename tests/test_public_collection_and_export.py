"""Offline tests for public collection, supplement preparation and the 90-day export.

No network: HTTP is faked; protected data is only read (tests/conftest.py fails
the session if anything under data/ changes).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import pipeline.collect_public as collect
from pipeline import export_rules as rules
from pipeline.corporate_passages import passage_decision, split_passages
from pipeline.export_discovery_dataset import build_rows
from pipeline.prepare_supplement import build_supplement_records, supplement_decision


# ------------------------------------------------------------------ export rules

@pytest.mark.parametrize("text", ["Flat 302 had a leak", "flat no. B-1204 in my society", "H.No 45 near the park",
                                  "Tower C 1103 cleaning", "work at BS-42 Malibu Towne", "apartment #17 painting"])
def test_flat_numbers_are_masked(text):
    masked = rules.mask_flat_numbers(text)
    assert rules.FLAT_MASK in masked
    assert not any(ch.isdigit() for ch in masked.replace(rules.FLAT_MASK, ""))


def test_flat_mask_leaves_prices_and_counts_alone():
    text = "Paid 499 for 2 hours of cleaning in 2026"
    assert rules.mask_flat_numbers(text) == text


def test_city_only_when_exactly_one_explicit_city():
    assert rules.city_or_tier("Booked a plumber in Bangalore last week") == "Bengaluru"
    assert rules.city_or_tier("Moved from Pune to Mumbai") == "Unknown"
    assert rules.city_or_tier("The technician was late") == "Unknown"


def test_household_type_requires_explicit_statement():
    assert rules.household_type("I live alone so I booked a cleaning") == "Bachelor/Renter"
    assert rules.household_type("my wife and kids loved the salon service") == "Nuclear Family"
    assert rules.household_type("we are a joint family of nine") == "Multi-Generational"
    assert rules.household_type("Great service, will book again") == "Unknown"
    assert rules.household_type("I live alone but my wife and kids visit") == "Unknown"  # conflicting -> Unknown


def test_bias_bucket_precedence():
    assert rules.bias_bucket("corporate_disclosure", "Silent Churn Proxy") == "Official Corporate Disclosure"
    assert rules.bias_bucket("consumercomplaints_in", "Silent Churn Proxy") == "Silent Churn Signal"
    assert rules.bias_bucket("consumercomplaints_in", "Neutral/Unclear") == "Complaint Portal Skew"
    assert rules.bias_bucket("google_play", "Explicit Repeat") == "Organic Discussion"


def test_model_label_mapping_uses_only_allowed_values():
    labels = {"service_category": "repairs", "repeat_evidence": "unknown", "customer_response": "unknown",
              "journey_stage": "post_service", "alternative_behaviour": ["used_local_technician"], "sentiment": "unknown"}
    assert rules.map_service_category(labels) == "Plumbing/Electrical/Carpentry"
    assert rules.map_repeat_signal(labels) == "Silent Churn Proxy"
    assert rules.map_journey_stage(labels) == "Churned / Switched to Local"
    assert rules.map_off_app_alternative(labels, "found a local guy") == "Local Technician"
    assert rules.map_sentiment(labels) == "Neutral"


@pytest.mark.parametrize(("labels", "stage"), [
    ({"customer_response": "requested_refund_or_recovery", "repeat_evidence": "explicit_repeat"}, "Redo / Warranty / Refund Issue"),
    ({"repeat_evidence": "explicit_repeat"}, "Repeat Booking (<90 Days)"),
    ({"journey_stage": "consideration"}, "Unmet Need / Pre-Booking"),
    ({"journey_stage": "post_service"}, "First-Time Anchor Experience"),
])
def test_journey_stage_rule_order(labels, stage):
    assert rules.map_journey_stage(labels) == stage


def test_off_app_rules():
    assert rules.map_off_app_alternative({}, "The technician offered to come directly for cash next time") == "Direct UC Partner Poaching"
    assert rules.map_off_app_alternative({"alternative_behaviour": ["used_another_provider"]}, "switched to Snabbit") == "Competitor App"
    assert rules.map_off_app_alternative({"alternative_behaviour": ["used_another_provider"]}, "went elsewhere") == "None Mentioned"
    assert rules.map_off_app_alternative({"alternative_behaviour": ["used_whatsapp_recommendation"]}, "") == "Apartment WhatsApp/MyGate"


def test_instahelp_exclusion_follows_classifier_label():
    assert rules.is_instahelp({"service_category": "instahelp"}, "") is True
    assert rules.is_instahelp({"service_category": "cleaning"}, "insta help mentioned") is False


# ------------------------------------------------------------------ collection (fake HTTP)

class FakeResponse:
    def __init__(self, status, text="", content=None):
        self.status_code, self.text = status, text
        self.content = content if content is not None else text.encode()


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls, self.headers = routes, [], {}

    def get(self, url, timeout):
        self.calls.append(url)
        return self.routes.get(url, FakeResponse(404))


@pytest.fixture
def no_delay(monkeypatch):
    monkeypatch.setattr(collect, "REQUEST_DELAY_SECONDS", 0)


def _fetcher(routes):
    fetcher = collect.PoliteFetcher()
    fetcher.session = FakeSession(routes)
    return fetcher


def test_robots_disallow_is_respected_without_fetching(no_delay):
    fetcher = _fetcher({"https://x.test/robots.txt": FakeResponse(200, "User-agent: *\nDisallow: /")})
    with pytest.raises(collect.CollectionBlocked, match="disallows"):
        fetcher.get("https://x.test/page")
    assert "https://x.test/page" not in fetcher.session.calls


def test_robots_4xx_means_unavailable_and_allowed_rfc9309(no_delay):
    fetcher = _fetcher({"https://s3.test/robots.txt": FakeResponse(403), "https://s3.test/doc.pdf": FakeResponse(200, "%PDF")})
    assert fetcher.get("https://s3.test/doc.pdf").status_code == 200


def test_robots_5xx_blocks_and_page_403_blocks(no_delay):
    with pytest.raises(collect.CollectionBlocked):
        _fetcher({"https://a.test/robots.txt": FakeResponse(503)}).get("https://a.test/x")
    with pytest.raises(collect.CollectionBlocked, match="403"):
        _fetcher({"https://b.test/robots.txt": FakeResponse(200, ""), "https://b.test/x": FakeResponse(403)}).get("https://b.test/x")


COMPLAINT_HTML = """<h1>Urban Company - Cleaning not done</h1>
<meta itemprop="datePublished" content="2026-09-02T00:00:00+0300"><meta itemprop="name" content="someone@example.com">
<div itemprop="reviewBody"><table class="custom-fields"><tr><td><b>Location:</b> 12 MG Road, Pune</td></tr></table><br>
The cleaner left halfway.<br>I want a refund.<div itemprop="publisher"><meta itemprop="name" content="Consumer Complaints"></div></div>"""


def test_complaint_parser_keeps_body_and_drops_author_and_address_fields():
    row = collect.parse_complaint_page(COMPLAINT_HTML, "https://www.consumercomplaints.in/urban-company-cleaning-c3550000")
    assert row["complaint_id"] == "3550000"
    assert row["date_published"].startswith("2026-09-02")
    assert "The cleaner left halfway." in row["text"] and "refund" in row["text"]
    assert "example.com" not in json.dumps(row) and "MG Road" not in row["text"]


def test_apple_page_parser_reads_embedded_reviews():
    page = '<script type="application/json">{"data":[{"$kind":"Review","id":"77","date":"2026-09-10T00:00:00Z","rating":4,"title":"Good","contents":"Nice salon at home","reviewerName":"X"}]}</script>'
    (review,) = collect.parse_apple_app_page(page)
    assert review == {"review_id": "77", "date": "2026-09-10T00:00:00Z", "rating": 4, "title": "Good", "text": "Nice salon at home", "is_developer_response": False}


# ------------------------------------------------------------------ supplement

def _raw(source, **row):
    row.setdefault("_raw_relative_path", f"data/raw/customer_feedback/{source}/fixture.csv")
    return row


def test_supplement_flags_window_duplicates_and_masks_flats():
    existing = [{"evidence_id": "ev_existing", "record_type": "customer_review", "text_masked": "Exactly the same review text that already exists in the corpus"}]
    raw = {"consumercomplaints_in": [
        _raw("c", complaint_id="1", url="u1", date_published="2026-09-01", title="Leak", text="Flat 302 still leaking after repair, plumber never came back", collected_at_utc="t"),
        _raw("c", complaint_id="2", url="u2", date_published="2026-06-01", title="", text="Old complaint about painting quality issues at home", collected_at_utc="t"),
        _raw("c", complaint_id="3", url="u3", date_published="2026-09-03", title="", text="Exactly the same review text that already exists in the corpus", collected_at_utc="t"),
    ]}
    records = build_supplement_records(raw, existing)
    by_id = {r["source_record_id"]: r for r in records}
    assert "[FLAT_NO]" in by_id["1"]["text_masked"] and "302" not in by_id["1"]["text_masked"]
    assert "outside_date_window" in by_id["2"]["supplement_flags"]
    assert by_id["3"]["duplicate_of"] == "ev_existing" and by_id["3"]["duplicate_status"] == "retained"
    decisions = {r["source_record_id"]: supplement_decision(r)["processing_eligibility"] for r in records}
    assert decisions == {"1": "eligible_for_external_ai_processing", "2": "excluded", "3": "excluded"}



# ------------------------------------------------------------------ corporate passages

def test_corporate_passage_rules():
    assert passage_decision("Repeat rates among customers in our core home services such as cleaning and beauty improved again this quarter, with ratings stable.")[0]
    assert passage_decision("InstaHelp grew rapidly as more customers adopted quick housekeeping in new cities this quarter, with strong order growth.")[1] == "instahelp_primary"
    assert passage_decision("Our core business ex-InstaHelp delivered higher customer repeat rates across beauty and cleaning categories this quarter.")[0]
    assert len(split_passages("A. " * 600)) > 1


# ------------------------------------------------------------------ export

def _inputs():
    review = {"evidence_id": "ev_r", "source": "google_play", "record_type": "customer_review", "source_record_id": "r1",
              "publication_timestamp": "2026-09-05T10:00:00", "text_masked": "Salon at home was great, booking again", "source_url": None}
    insta = dict(review, evidence_id="ev_i", source_record_id="r2", text_masked="Maid from insta help was late")
    old = dict(review, evidence_id="ev_o", source_record_id="r3", publication_timestamp="2026-06-01")
    eligible = {"processing_eligibility": "eligible_for_external_ai_processing"}
    corporate = {"evidence_id": "ev_c", "source_id": "letter#p3-s1", "source_url": "https://ir/letter.pdf", "post_date": "2026-10-16",
                 "text": "Repeat customers in home services grew", "raw_relative_path": "r", "collected_at_utc": "t", "page": 3, "post_date_basis": "stated"}
    return {"records": [(review, eligible), (insta, eligible), (old, eligible)], "corporate": [corporate]}


def test_final_export_requires_predictions():
    with pytest.raises(RuntimeError, match="--final requires"):
        build_rows(_inputs(), {}, final=True)


def test_final_export_rows_are_valid_and_exclude_instahelp():
    predictions = {
        "ev_r": {"prediction_status": "success", "codebook_labels": {"service_category": "beauty", "repeat_evidence": "explicit_repeat", "sentiment": "positive"}},
        "ev_i": {"prediction_status": "success", "codebook_labels": {"service_category": "instahelp"}},
    }
    rows, provenance, tally = build_rows(_inputs(), predictions, final=True)
    assert [r["record_id"] for r in rows] == ["UC_0001", "UC_0002"]
    review = next(r for r in rows if r["source_platform"] == "Play Store")
    assert review["service_category"] == "Salon/Spa" and review["repeat_signal"] == "Explicit Repeat"
    assert review["source_url"] == rules.LISTING_URL_BY_SOURCE["google_play"]
    corporate = next(r for r in rows if r["source_platform"] == "Shareholder Letter/Transcript")
    assert (corporate["service_category"], corporate["booking_journey_stage"], corporate["bias_bucket"]) == ("Corporate/Macro", "Macro Benchmark", "Official Corporate Disclosure")
    assert all(not rules.validate_export_row(r) for r in rows)
    assert tally["google_play"]["excluded_instahelp"] == 1 and tally["google_play"]["excluded_outside_window"] == 1
    assert {p["evidence_id"] for p in provenance} == {"ev_r", "ev_c"}
