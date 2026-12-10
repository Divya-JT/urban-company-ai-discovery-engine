"""Deterministic rules for the 90-day discovery dataset export.

Two kinds of export fields are kept strictly separate:

* MODEL-DERIVED fields (service_category, booking_journey_stage,
  repeat_signal, off_app_alternative, sentiment_polarity) are a fixed,
  documented mapping from the existing classifier's codebook labels. The
  classifier prompt is NOT changed to produce them.
* EXPORT-ONLY fields (city_or_tier, household_type, bias_bucket, plus the
  privacy masking of flat numbers) come from conservative text/source rules
  that return "Unknown" (or the documented default) unless the text states
  the value explicitly.

Every allowed value below is copied verbatim from the task specification.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

# ------------------------------------------------------------------ allowed values
EXPORT_COLUMNS = (
    "record_id", "source_id", "source_platform", "source_url", "post_date", "verbatim_text",
    "service_category", "is_instahelp", "booking_journey_stage", "repeat_signal",
    "off_app_alternative", "city_or_tier", "household_type", "sentiment_polarity", "bias_bucket",
)
SOURCE_PLATFORMS = ("App Store", "Play Store", "Trustpilot", "Complaint Forum", "Reddit", "X/Twitter",
                    "YouTube", "Shareholder Letter/Transcript", "Other Forum")
SERVICE_CATEGORIES = ("Salon/Spa", "Appliance Repair", "Cleaning/Pest Control", "Plumbing/Electrical/Carpentry",
                      "Painting", "Multi-Category/General", "Corporate/Macro")
JOURNEY_STAGES = ("First-Time Anchor Experience", "Repeat Booking (<90 Days)", "Churned / Switched to Local",
                  "Redo / Warranty / Refund Issue", "Unmet Need / Pre-Booking", "Macro Benchmark")
REPEAT_SIGNALS = ("Explicit Repeat", "Explicit Non-Repeat", "Silent Churn Proxy", "Neutral/Unclear")
OFF_APP_ALTERNATIVES = ("Local Technician", "Direct UC Partner Poaching", "Neighbour/Family Referral",
                        "Apartment WhatsApp/MyGate", "Competitor App", "None Mentioned")
HOUSEHOLD_TYPES = ("Bachelor/Renter", "Nuclear Family", "Multi-Generational", "Unknown")
SENTIMENTS = ("Positive", "Neutral", "Negative", "Mixed")
BIAS_BUCKETS = ("Complaint Portal Skew", "Organic Discussion", "Silent Churn Signal", "Official Corporate Disclosure")

# Project source name -> export source_platform.
SOURCE_PLATFORM_BY_SOURCE = {
    "google_play": "Play Store",
    "apple_store": "App Store",
    "apple_store_web": "App Store",
    "trustpilot": "Trustpilot",
    "consumercomplaints_in": "Complaint Forum",
    "corporate_disclosure": "Shareholder Letter/Transcript",
}
# Public listing URL used when a platform exposes no per-review URL.
LISTING_URL_BY_SOURCE = {
    "google_play": "https://play.google.com/store/apps/details?id=com.urbanclap.urbanclap",
    "apple_store": "https://apps.apple.com/in/app/urban-company/id1032480595",
    "apple_store_web": "https://apps.apple.com/in/app/urban-company/id1032480595",
}
COMPLAINT_PORTAL_SOURCES = {"consumercomplaints_in", "trustpilot"}

# ------------------------------------------------------------------ privacy masking
# Flat / house / unit numbers, e.g. "Flat 302", "flat no. B-1204", "H.No 45",
# "Tower C 1103", "at BS-42". Applied to exported text (and to newly collected
# records before classification); the shared privacy module is unchanged.
_FLAT_PATTERNS = (
    re.compile(r"(?i)\b(?:flat|house|villa|plot|apartment|apt|door|unit|room)\s*(?:no\.?|number|num|#)?\s*[:.#-]?\s*[A-Z]{0,2}\s?[-/]?\s?\d{1,5}[A-Z]?\b"),
    re.compile(r"(?i)\bh\.?\s?no\.?\s*[:.#-]?\s*[A-Z]{0,2}[-/]?\d{1,5}[A-Z]?\b"),
    re.compile(r"(?i)\b(?:tower|block|wing)\s*[A-Z0-9]{1,3}\s*[,-]?\s*(?:flat\s*)?\d{2,5}\b"),
    re.compile(r"(?i)(?<=\bat\s)[A-Z]{1,3}\s?-\s?\d{1,4}\b"),
)
FLAT_MASK = "[FLAT_NO]"


def mask_flat_numbers(text: str) -> str:
    for pattern in _FLAT_PATTERNS:
        text = pattern.sub(FLAT_MASK, text)
    return text


# ------------------------------------------------------------------ export-only fields
# Explicitly named Indian cities -> canonical display name.
_CITY_ALIASES = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "mumbai": "Mumbai", "bombay": "Mumbai",
    "navi mumbai": "Navi Mumbai", "thane": "Thane", "delhi": "Delhi", "new delhi": "Delhi",
    "gurgaon": "Gurugram", "gurugram": "Gurugram", "noida": "Noida", "greater noida": "Greater Noida",
    "ghaziabad": "Ghaziabad", "faridabad": "Faridabad", "hyderabad": "Hyderabad", "secunderabad": "Secunderabad",
    "chennai": "Chennai", "madras": "Chennai", "kolkata": "Kolkata", "calcutta": "Kolkata", "pune": "Pune",
    "ahmedabad": "Ahmedabad", "jaipur": "Jaipur", "chandigarh": "Chandigarh", "mohali": "Mohali",
    "lucknow": "Lucknow", "indore": "Indore", "bhopal": "Bhopal", "nagpur": "Nagpur", "surat": "Surat",
    "vadodara": "Vadodara", "baroda": "Vadodara", "kochi": "Kochi", "cochin": "Kochi", "coimbatore": "Coimbatore",
    "visakhapatnam": "Visakhapatnam", "vizag": "Visakhapatnam", "bhubaneswar": "Bhubaneswar",
    "dehradun": "Dehradun", "ludhiana": "Ludhiana", "mysore": "Mysuru", "mysuru": "Mysuru",
    "thiruvananthapuram": "Thiruvananthapuram", "trivandrum": "Thiruvananthapuram", "goa": "Goa",
    "patna": "Patna", "kanpur": "Kanpur", "ranchi": "Ranchi", "raipur": "Raipur", "guwahati": "Guwahati",
}
_CITY_PATTERN = re.compile(r"(?i)\b(" + "|".join(sorted((re.escape(k) for k in _CITY_ALIASES), key=len, reverse=True)) + r")\b")


def city_or_tier(text: str) -> str:
    """City only if explicitly named; several different cities -> Unknown."""
    cities = {_CITY_ALIASES[m.group(1).lower()] for m in _CITY_PATTERN.finditer(text or "")}
    return cities.pop() if len(cities) == 1 else "Unknown"


_HOUSEHOLD_RULES = (
    ("Multi-Generational", re.compile(r"(?i)\b(joint family|in-?laws? (?:live|living|stay|staying) with|my (?:elderly |old )?parents and (?:my |our )?(?:kids|children|wife|husband)|grand(?:parents|mother|father) (?:live|living|stay|staying) with (?:us|me)|three generations)\b")),
    ("Nuclear Family", re.compile(r"(?i)\b(?:my|our) (?:wife|husband|spouse) and (?:our |my |two |three )?(?:kids|children|son|daughter|baby|toddler)s?\b")),
    ("Bachelor/Renter", re.compile(r"(?i)\b(i am a bachelor|i'?m a bachelor|bachelor (?:pad|flat|living)|i live alone|living alone|my (?:flat|room)mates?|my landlord|i am a tenant|i'?m a tenant|as a tenant|rented (?:flat|house|apartment|room)|my pg\b|in a pg\b)")),
)


def household_type(text: str) -> str:
    """Only explicit self-descriptions; conflicting matches -> Unknown."""
    matches = {label for label, pattern in _HOUSEHOLD_RULES if pattern.search(text or "")}
    return matches.pop() if len(matches) == 1 else "Unknown"


def bias_bucket(source: str, repeat_signal: str | None) -> str:
    """Precedence: corporate > silent-churn signal > complaint portal > organic."""
    if source == "corporate_disclosure":
        return "Official Corporate Disclosure"
    if repeat_signal == "Silent Churn Proxy":
        return "Silent Churn Signal"
    if source in COMPLAINT_PORTAL_SOURCES:
        return "Complaint Portal Skew"
    return "Organic Discussion"


# ------------------------------------------------------------------ model-derived mapping
SERVICE_CATEGORY_BY_LABEL = {
    "beauty": "Salon/Spa",
    "appliance_repair": "Appliance Repair",
    "cleaning": "Cleaning/Pest Control",
    "pest_control": "Cleaning/Pest Control",
    "plumbing": "Plumbing/Electrical/Carpentry",
    "electrical": "Plumbing/Electrical/Carpentry",
    "repairs": "Plumbing/Electrical/Carpentry",  # codebook: general home repair not covered elsewhere
    "painting": "Painting",
    "other": "Multi-Category/General",
    "unknown": "Multi-Category/General",
}
_COMPETITOR_APP = re.compile(r"(?i)\b(housejoy|justdial|just dial|snabbit|pronto|nobroker|no broker|helper4u|bro4u|yes madam|yesmadam|zimmber|mr\.? right|sulekha)\b")
_PARTNER_POACHING = re.compile(
    r"(?i)\b(?:professional|technician|partner|beautician|plumber|electrician|cleaner|he|she|they)\b[^.]{0,60}"
    r"\b(?:offered|asked|told|suggested|gave)\b[^.]{0,60}"
    r"\b(?:outside (?:the )?app|off the app|without (?:the )?app|directly|his number|her number|personal number|direct booking|cash)\b"
)
_APARTMENT_GROUP = re.compile(r"(?i)\b(mygate|my gate app|apartment (?:whatsapp|group)|society (?:whatsapp|group)|rwa group|whatsapp group)\b")


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    if not value:
        return []
    return [part.strip() for part in str(value).split("|") if part.strip()]


def is_instahelp(labels: dict[str, Any], text: str) -> bool:
    """Excluded when the classifier labels the record InstaHelp."""
    return str(labels.get("service_category", "")) == "instahelp"


def map_service_category(labels: dict[str, Any]) -> str:
    return SERVICE_CATEGORY_BY_LABEL.get(str(labels.get("service_category", "unknown")), "Multi-Category/General")


def map_repeat_signal(labels: dict[str, Any]) -> str:
    evidence = str(labels.get("repeat_evidence", "unknown"))
    alternatives = set(_as_list(labels.get("alternative_behaviour")))
    if evidence == "explicit_repeat":
        return "Explicit Repeat"
    if evidence in {"explicit_non_return", "explicit_switch"}:
        return "Explicit Non-Repeat"
    if alternatives & {"used_local_technician", "asked_neighbour_or_family", "used_whatsapp_recommendation", "used_another_provider"}:
        return "Silent Churn Proxy"
    return "Neutral/Unclear"


def map_off_app_alternative(labels: dict[str, Any], text: str) -> str:
    alternatives = set(_as_list(labels.get("alternative_behaviour")))
    if _PARTNER_POACHING.search(text or ""):
        return "Direct UC Partner Poaching"
    if "used_whatsapp_recommendation" in alternatives or (_APARTMENT_GROUP.search(text or "") and alternatives - {"unknown"}):
        return "Apartment WhatsApp/MyGate"
    if "asked_neighbour_or_family" in alternatives:
        return "Neighbour/Family Referral"
    if "used_local_technician" in alternatives:
        return "Local Technician"
    if "used_another_provider" in alternatives and _COMPETITOR_APP.search(text or ""):
        return "Competitor App"
    return "None Mentioned"


def map_journey_stage(labels: dict[str, Any]) -> str:
    response = str(labels.get("customer_response", "unknown"))
    evidence = str(labels.get("repeat_evidence", "unknown"))
    stage = str(labels.get("journey_stage", "unknown"))
    alternatives = set(_as_list(labels.get("alternative_behaviour")))
    if response == "requested_refund_or_recovery":
        return "Redo / Warranty / Refund Issue"
    if evidence == "explicit_switch" or response == "switched" or alternatives & {"used_local_technician", "used_another_provider"}:
        return "Churned / Switched to Local"
    if evidence == "explicit_repeat" or response == "rebooked":
        return "Repeat Booking (<90 Days)"
    if stage in {"need_recognition", "consideration", "service_discovery"} or response in {"considering_booking", "delayed_or_avoided"} or alternatives & {"did_not_book", "delayed_service"}:
        return "Unmet Need / Pre-Booking"
    return "First-Time Anchor Experience"


def map_sentiment(labels: dict[str, Any]) -> str:
    value = str(labels.get("sentiment", "unknown"))
    return {"positive": "Positive", "negative": "Negative", "mixed": "Mixed", "neutral": "Neutral"}.get(value, "Neutral")


def validate_export_row(row: dict[str, Any]) -> list[str]:
    """Return allowed-value violations for one export row (empty list = valid)."""
    issues = []
    checks: Iterable[tuple[str, tuple[str, ...]]] = (
        ("source_platform", SOURCE_PLATFORMS), ("service_category", SERVICE_CATEGORIES),
        ("booking_journey_stage", JOURNEY_STAGES), ("repeat_signal", REPEAT_SIGNALS),
        ("off_app_alternative", OFF_APP_ALTERNATIVES), ("household_type", HOUSEHOLD_TYPES),
        ("sentiment_polarity", SENTIMENTS), ("bias_bucket", BIAS_BUCKETS),
    )
    for column, allowed in checks:
        if row.get(column) not in allowed:
            issues.append(f"{column}={row.get(column)!r}")
    if row.get("is_instahelp") != "FALSE":
        issues.append("is_instahelp must be FALSE for included rows")
    if list(row) != list(EXPORT_COLUMNS):
        issues.append("column order")
    return issues
