"""Deterministic privacy helpers for local preparation and API payloads.

The raw source files remain the only location for original source text. Derived
records use masked text and never carry raw usernames or profile identifiers.
The name and address checks below are conservative heuristics for common
labelled formats. A regex match, or the absence of one, is not proof that every
personal name or street address has been identified.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit


@dataclass(frozen=True)
class _Detector:
    category: str
    pattern: re.Pattern[str]
    replacement: str
    requires_manual_review: bool = False
    review_reason: str | None = None


@dataclass(frozen=True)
class PiiMaskResult:
    """Masked text plus non-sensitive detection and review metadata."""

    masked_text: str
    categories: tuple[str, ...]
    review_required: bool = False
    review_reasons: tuple[str, ...] = ()
    baseline_detected: bool = False
    direct_detected: bool = False

    @property
    def detected(self) -> bool:
        return bool(self.categories)

    @property
    def privacy_status(self) -> str:
        """Return a status suitable for derived records and API gating."""
        if self.review_required:
            return "review_required"
        if self.detected:
            return "masked"
        return "safe"


_NAME_TOKEN = r"[A-Z][a-z]{2,}(?:['-][A-Z][a-z]{2,})?"

_BASELINE_DIRECT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
    re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)"),
    re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.I),
    re.compile(r"(?<!\d)(?:[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}|\d{8,})(?!\d)"),
    re.compile(r"\b(?:https?://|www\.)[^\s<>]+", re.I),
    re.compile(r"(?<!\w)@[A-Za-z0-9_][A-Za-z0-9_.-]{1,30}"),
)

_DETECTORS: tuple[_Detector, ...] = (
    _Detector(
        "email",
        re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
        "[EMAIL]",
    ),
    _Detector(
        "phone",
        re.compile(
            r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)|"
            r"(?<!\d)\+?1[\s.-]?\(?[2-9]\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"
        ),
        "[PHONE]",
    ),
    _Detector(
        "pan",
        re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.I),
        "[PAN]",
    ),
    _Detector(
        "account_like_number",
        re.compile(
            r"(?ix)\b(?:account(?:\s+(?:number|no\.?)|)|acct\.?|a/c|"
            r"aadhaar(?:\s+(?:number|no\.?)|))\s*[:#-]?\s*\d[\d -]{6,18}\d"
        ),
        "[ACCOUNT_NUMBER]",
    ),
    _Detector(
        "account_like_number",
        re.compile(r"(?<!\d)[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?!\d)"),
        "[ACCOUNT_NUMBER]",
    ),
    _Detector(
        "account_like_number",
        re.compile(r"(?<!\d)\d{8,18}(?!\d)"),
        "[ACCOUNT_NUMBER]",
    ),
    _Detector(
        "url",
        re.compile(r"\b(?:https?://|www\.)[^\s<>]+", re.I),
        "[URL]",
    ),
    _Detector(
        "social_handle",
        re.compile(r"(?<![\w@])@[A-Za-z0-9_][A-Za-z0-9_.-]{1,30}\b"),
        "[SOCIAL_HANDLE]",
    ),
    _Detector(
        "possible_personal_name",
        re.compile(
            r"(?i:\bmy\s+name\s+is\b|\bname\s*(?:is|:))\s*"
            + _NAME_TOKEN
            + r"(?:\s+"
            + _NAME_TOKEN
            + r"){0,2}"
        ),
        "[PERSON_NAME]",
        requires_manual_review=True,
        review_reason="heuristic_personal_name_detection",
    ),
    _Detector(
        "possible_personal_name",
        re.compile(
            r"(?i:\b(?:mr|mrs|ms|miss|dr)\.?)\s+"
            + _NAME_TOKEN
            + r"(?:\s+"
            + _NAME_TOKEN
            + r"){0,2}"
        ),
        "[PERSON_NAME]",
        requires_manual_review=True,
        review_reason="heuristic_personal_name_detection",
    ),
    _Detector(
        "possible_personal_name",
        re.compile(
            r"(?i:\b(?:technician|customer|reviewer|contact)\s*(?:name)?\s*[:=-]\s*)"
            + _NAME_TOKEN
            + r"(?:\s+"
            + _NAME_TOKEN
            + r"){0,2}"
        ),
        "[PERSON_NAME]",
        requires_manual_review=True,
        review_reason="heuristic_personal_name_detection",
    ),
    _Detector(
        "possible_street_address",
        re.compile(
            r"(?i:\b(?:address|location|residence)\s*(?:is|:)\s*)"
            r"\d{1,6}\s+[^.;\n]{3,100}"
        ),
        "[STREET_ADDRESS]",
        requires_manual_review=True,
        review_reason="heuristic_street_address_detection",
    ),
    _Detector(
        "possible_street_address",
        re.compile(
            r"\b\d{1,6}\s+[A-Za-z][A-Za-z0-9.'-]*(?:\s+[A-Za-z0-9.'-]+){0,6}\s+"
            r"(?:Road|Rd|Street|St|Avenue|Ave|Lane|Ln|Nagar|Colony|Sector|Layout|Cross|Main)\b"
            r"(?:[,\s]+[A-Za-z][A-Za-z0-9.'-]*){0,5}(?:\s+\d{6})?"
        ),
        "[STREET_ADDRESS]",
        requires_manual_review=True,
        review_reason="heuristic_street_address_detection",
    ),
)


def mask_pii(text: object) -> PiiMaskResult:
    """Mask common direct identifiers and flag uncertain name/address matches."""
    if text is None:
        return PiiMaskResult("", ())

    original = str(text)
    masked = original
    baseline_detected = any(pattern.search(original) for pattern in _BASELINE_DIRECT_PATTERNS)
    categories: list[str] = []
    review_reasons: list[str] = []
    for detector in _DETECTORS:
        if detector.pattern.search(masked):
            categories.append(detector.category)
            if detector.requires_manual_review and detector.review_reason:
                review_reasons.append(detector.review_reason)
            masked = detector.pattern.sub(detector.replacement, masked)

    if contains_detectable_pii(masked):
        review_reasons.append("detector_match_remains_after_masking")

    unique_categories = tuple(dict.fromkeys(categories))
    unique_reasons = tuple(dict.fromkeys(review_reasons))
    direct_detected = any(not category.startswith("possible_") for category in unique_categories)
    return PiiMaskResult(
        masked_text=masked,
        categories=unique_categories,
        review_required=bool(unique_reasons),
        review_reasons=unique_reasons,
        baseline_detected=baseline_detected,
        direct_detected=direct_detected,
    )


def contains_detectable_pii(text: object) -> bool:
    """Return whether any configured detector still matches supplied text."""
    if text is None:
        return False
    value = str(text)
    return any(detector.pattern.search(value) for detector in _DETECTORS)


def normalize_for_comparison(text: object) -> str:
    """Create a comparison key without storing or exposing original text."""
    if text is None:
        return ""
    value = re.sub(r"\s+", " ", str(text).strip().casefold())
    return value


def normalize_identifier(value: object) -> str:
    """Normalize an identifier for in-memory comparison only."""
    if value is None:
        return ""
    if isinstance(value, float) and value != value:
        return ""
    return re.sub(r"\s+", " ", str(value).strip().casefold())


def sanitize_source_url(value: object) -> str | None:
    """Keep a traceable public URL while removing query and fragment values."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if not parts.scheme or not parts.netloc:
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


SENSITIVE_METADATA_NAMES = frozenset(
    {
        "name",
        "full_name",
        "display_name",
        "author",
        "author_url",
        "profile_url",
        "consumer/displayName",
        "consumer/id",
        "consumer/imageUrl",
        "reviewerName",
        "userName",
        "_mobileRaw/consumer/displayName",
        "_mobileRaw/consumer/id",
    }
)
