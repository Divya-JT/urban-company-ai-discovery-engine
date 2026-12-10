"""Answer the eight discovery questions from the collected reviews. Local and deterministic: no model, no API.

    python -m pipeline.discovery_questions          (prints the status of each answer and writes data/processed/discovery/discovery_answers.json)

Evidence base: the stored rule-based run (data/processed/classification_rule_based/) and the masked text of the same records.
Only processed, privacy-eligible, in-window reviews are used; the human review queue (disposition review_needed) is left out,
and records held for privacy review, golden-set records and records outside the window are never in the input.

How an answer is made: each question has a few findings. A finding is a set of reviews selected by explicit text signals (regular
expressions on the masked text, listed below) and/or by stored pain-point labels. The answer reports how many reviews match each
finding, how they split by star rating, source and month, and shows masked excerpts with their Evidence IDs. The plain-language
synthesis is built from those numbers.

What the numbers are NOT: text signals are exploratory keyword matches, not validated classifications. Counts are reviews that
mention something, not the share of customers it applies to, and they show no cause. Nothing here shows that a reviewer actually
booked again or did not: reviews hold no booking history.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from pipeline.corpus_scope import PROCESSED_DIR, ROOT, CorpusScope

OUTPUT_PATH = PROCESSED_DIR / "discovery" / "discovery_answers.json"
VERSION = "1.0.0"
ANSWERED, PARTIAL, UNAVAILABLE = "answered", "partially answered", "unavailable"
CLAUDE_FOLDERS = {"complaints_consumercomplaints_in", "apple_store_web"}
EXCERPTS_PER_FINDING = 3
MIN_FOR_ANSWER = 30      # fewer matching reviews than this: at most partially answered
MIN_FOR_ANY = 5          # fewer than this: unavailable

# ------------------------------------------------------------------ text signals (on lower-case, whitespace-collapsed masked text)
SIGNALS: dict[str, str] = {
    "warranty": r"warrant\w*|guarantee",
    "recurrence": r"(?:same|again (?:the )?(?:same )?)(?:problem|issue)|came back|(?:problem|issue|fault|leak\w*) (?:\w+ ){0,3}(?:again|returned|persist\w*|still)|stopped working (?:again|after)",
    "after_service_contact": r"after (?:the )?service|after sales|follow ?up|re-?visit|revisit",
    "bill_vs_quote": r"hidden charges?|(?:bill|charged?|amount|quote\w*)\b.{0,60}\b(?:after (?:the )?(?:service|work|booking)|differ\w*|more than (?:shown|quoted|mentioned))|(?:shown?|showed|quoted?) .{0,40} but .{0,30}(?:charged|paid|pay|bill)",
    "refund": r"refund\w*",
    "continuity": r"same (?:person|professional|lady|guy|maid|beautician|helper|technician|girl|cleaner|therapist|expert|partner)|send (?:him|her|them|this \w+) (?:again|next time)|next time (?:also |please |pl |pls )?(?:send|book|prefer)|prefer(?:red)? (?:him|her|the same)|want again this|favou?rite (?:professional|beautician|helper|maid|partner)|(?:regular|usual|trained|selected) (?:cleaner|maid|helper|house ?help|beautician|professional)|blocks? those options|new face each time|changed my regular",
    "repeat_use": r"regular(?:ly)? (?:customer|user|use)|using (?:it |this |uc |urban company )?(?:regularly|since|for (?:the last |last )?\d+ (?:years?|months?))|since \d{4}|for (?:the last |last )?(?:\d+|many|several|few) years|(?:always|every time) (?:use|book|prefer|go)|go[- ]to app|loyal (?:customer|user)|repeat (?:customer|user|booking)",
    "lapse": r"\b(?:earlier|initially|used to|before)\b.{0,80}\b(?:now|nowadays|these days|but)\b|day by day|getting worse|not (?:the same|anymore|any more)|has (?:become|got|gotten) (?:worse|worst|poor|pathetic|expensive)|deteriorat\w*|degrad\w*|was (?:a )?good (?:company|app|service) but",
    "local_provider": r"\blocal (?:plumber|electrician|technician|vendor|guy|maid|shop|service|mechanic|carpenter|person|people|ones|repair\w*)|road ?side|bilding k niche|offline (?:shop|people|vendor)|outside (?:service|vendor|technician|plumber|electrician)|my own (?:plumber|electrician|maid|technician)|nearby (?:shop|technician|vendor)",
    "other_app": r"snabbit|snabit|pronto|yes ?madam|housejoy|no ?broker|justdial|just dial|salontym|just ?life|other apps?|another app",
    "regular_help": r"(?:my |our )(?:regular |daily |usual |own )?(?:maid|maids|bai|cook|house ?help|domestic help)|kaamwali",
    "whatsapp": r"\bwhatsapp\b",
    "neighbours_family": r"neighbou?rs?|family|relatives?|friends?|word of mouth",
    "recommend_to_others": r"(?:recommend|refer|tell|suggest|share)\w* (?:\w+ ){0,5}(?:friends?|family|neighbou?rs?|relatives?|others|everyone)",
    "brand_service": r"authori[sz]ed (?:service|centre|center|dealer)|service cent(?:er|re)|brand'?s? (?:own )?(?:service|technician)",
    "diy": r"by (?:my)?self|did it (?:my)?self|on my own|myself",
    "off_app": r"(?:his|her|their|personal) (?:number|contact|mobile)|call (?:him|her|them) directly|directly (?:call|contact|book)|book (?:him|her|them) (?:directly|personally)|outside (?:the )?app|off (?:the )?app|without (?:the )?app",
    "urgent": r"\burgent(?:ly)? (?:need\w*|requirement|help|service|basis|work|repair|booking)|\burgently\b|in urgent need|emergency (?:need|repair|service|help|situation|leave|booking)|when there'?s an emergency|same day|asap|right away",
    "regular_help_absent": r"(?:maid|maids|bai|help|cook|helper)s? (?:\w+ ){0,3}(?:on leave|took (?:a )?(?:leave|off)|take off|absent|not coming)|when my (?:regular )?(?:maid|help)",
    "event": r"festival|diwali|holi|ganpati|ganesh|wedding|guests?|party|function|puja|pooja",
    "schedule": r"every (?:month|week)|monthly|weekly|once a (?:month|year|week)|regular (?:cleaning|service)|subscription|seasonal|before (?:summer|winter|monsoon)",
    "breakdown": r"(?:\bac\b|fridge|refrigerator|washing machine|machine|purifier|\bro\b|geyser|fan|light|tap|motor|tv|chimney|inverter|lock|switch|appliance|pipe|flush|commode|sink|drain|wiring) (?:\w+ ){0,4}(?:stopped working|not working|not cooling|broke\w*|leak\w*|damaged|faulty)|not cooling|no cooling|clog\w*|short circuit|water leak\w*",
    "moving": r"shifting|moving (?:in|out|house|home)|new (?:house|home|flat|apartment)|moved (?:in|into)|tenant|vacat\w*",
    "return_intent": r"will (?:definitely |surely |sure )?(?:book|use|call|recommend|refer) (?:again|them|uc|urban|it)?|book(?:ing)? again|use (?:it |them )?again|definitely (?:recommend|book|use)|highly recommend",
    "non_return": r"never (?:again|use|book)|never to (?:use|book)|(?:won'?t|will not|wont|not going to) (?:use|book|recommend)|uninstall\w*(?! and (?:re)?install)|deleted? (?:the |this )?app|switch(?:ed|ing)? to|lost (?:a|one) customer|not (?:be )?using (?:it|this|uc|urban)",
    "praise_professional": r"(?:professional|technician|beautician|helper|maid|staff|person|guy|lady|expert|therapist|electrician|plumber|carpenter)s? (?:was|were|is|are) (?:very |so |really |extremely )?(?:good|polite|professional|skilled|knowledgeable|excellent|nice|punctual|courteous|well behaved|hard ?working|efficient)",
    "punctual": r"on time|punctual\w*|timely|arrived early|before time",
    "convenience": r"convenien\w*|hassle[- ]free|easy to book|saves? (?:my )?time|one stop|doorstep|all services",
    "price_fair": r"reasonable|affordable|value for money|worth (?:the|it)|fair price|cheaper than",
    "trust_safety": r"\btrust\w*|safe\b|safety|verified|background check|genuine",
    "availability_gap": r"not available|unavailable|no slots?|slots? (?:not|are full|full)|high demand|not getting (?:any )?(?:slot|professional|helper|maid)",
    "price_drift": r"(?:loyal|existing|regular|old) (?:customer|user)s?.{0,80}(?:price|charge|rate|offer|discount)|(?:price|charge|rate)s?.{0,40}(?:increas\w*|hike\w*|rais\w*|up and down|chang\w*)|(?:new|first[- ]time) (?:user|customer)s?.{0,40}(?:offer|discount)|charging (?:me )?more because",
    "cancellation": r"cancel\w*|reschedul\w*|no[- ]show|didn'?t (?:come|show)|never (?:came|showed)",
    "human_support": r"(?:no|not|never|can'?t|cannot|unable to) (?:\w+ ){0,3}(?:talk|speak|reach|connect|contact) (?:\w+ ){0,3}(?:human|person|agent|customer care|support|anyone)|only (?:a )?(?:bot|chat ?bot|ai)\b|(?:bot|chat ?bot)\b (?:\w+ ){0,4}(?:useless|loop|repeat\w*|not understand|doesn'?t understand)",
    "package_flex": r"(?:single|one|1) (?:bathroom|washroom)|minimum (?:order|booking|2|two)|pack(?:age)? (?:\w+ ){0,3}expir\w*|validity|extend (?:the )?time|45 min\w*",
}
# Text-derived, tentative dimensions (never a structured field).
SERVICE_CUES = {
    "cleaning & house help": r"clean\w*|maid|insta ?help|house ?help|bathroom|kitchen|sofa|pest",
    "repair & installation": r"\bac\b|repair|plumb\w*|electric\w*|carpent\w*|install\w*|washing machine|fridge|refrigerator|geyser|chimney|\bro\b|purifier",
    "beauty & wellness": r"salon|spa\b|facial|wax\w*|massage|beaut\w*|haircut|hair cut|pedicure|manicure|makeup|threading",
}
CITY_CUES = r"\b(?:delhi|new delhi|mumbai|bombay|bangalore|bengaluru|hyderabad|chennai|kolkata|pune|gurgaon|gurugram|noida|ghaziabad|faridabad|ahmedabad|jaipur|lucknow|chandigarh|indore|kochi|coimbatore|surat|nagpur|bhopal|thane|navi mumbai|vizag|visakhapatnam|mysuru|mysore|trivandrum)\b"
HOUSEHOLD_CUES = {
    "children mentioned": r"\b(?:kids?|child|children|baby|toddler|son|daughter)\b",
    "older family members mentioned": r"\b(?:mother|father|parents|elderly|old age|senior citizen|grand(?:mother|father|parents))\b",
    "working household mentioned": r"working (?:women|woman|professionals?|couple|mother|parents)|office|work from home",
    "living alone mentioned": r"\bbachelors?\b|live alone|living alone|stay alone",
}
ACQUISITION_CUES = r"first time (?:user|booking|using|customer)|new user|referr\w*|advert\w*|instagram|youtube|google search|(?:friend|neighbou?r)s? (?:told|suggested|recommended)"
_COMPILED = {k: re.compile(v) for k, v in SIGNALS.items()}

# Capitalised words that are not personal names; an excerpt with any other mid-sentence capitalised word is skipped
# in favour of another record, so that names the masking missed are not shown.
_ALLOWED_CAPS = {
    "I", "I'm", "I've", "I'll", "UC", "Urban", "Company", "Clap", "UrbanClap", "Insta", "Help", "InstaHelp", "Instahelp", "AC", "RO", "Native", "India",
    "Indian", "Google", "Play", "App", "Store", "OTP", "AI", "Ria", "Riya", "Snabbit", "Pronto", "Yes", "Madam", "WhatsApp", "Diwali", "Holi", "Gold", "Plus",
    "Luxe", "Prime", "Rs", "PM", "AM", "OK", "GST", "PCB", "TV", "LED", "UPI", "COD", "SOS", "NoBroker", "No", "Broker", "Very", "The", "This", "It", "They",
    "We", "My", "Not", "Worst", "Bad", "Good", "Great", "Excellent", "Best", "Please", "Pathetic", "Service", "Services", "Customer", "Support", "Care",
    "Booking", "Booked", "Book", "Cleaning", "Bathroom", "Kitchen", "Sofa", "Salon", "Spa", "Massage", "Facial", "Urgent", "Never", "Do", "Don't", "Dont",
    "Will", "If", "But", "And", "Also", "After", "Before", "When", "Why", "What", "How", "Even", "Now", "Today", "Yesterday", "Earlier", "Then",
    "So", "All", "Totally", "Highly", "Really", "Thank", "Thanks", "Disappointed", "Extremely", "Terrible", "Horrible", "Useless", "Waste", "Money",
    "Time", "Price", "Prices", "Charges", "Refund", "Warranty", "Professional", "Professionals", "Technician", "Maid", "Helper", "Partner", "Experience",
    "Overall", "Recently", "Again", "Same", "Some", "Many", "One", "Two", "Three", "First", "Second", "Last", "Next", "Once", "Every", "Is", "Was", "Are",
    "Were", "You", "Your", "Their", "There", "These", "Those", "That", "Such", "Only", "Just", "Hi", "Hello", "Dear", "Team", "Ji", "Bhai", "Sir",
    *(c.title() for c in ("delhi", "mumbai", "bangalore", "bengaluru", "hyderabad", "chennai", "kolkata", "pune", "gurgaon", "gurugram", "noida", "jaipur")),
}


# ------------------------------------------------------------------ question definitions

@dataclass(frozen=True)
class Finding:
    key: str
    title: str
    meaning: str                         # what the reviews in this finding say, in plain language
    signals: tuple[str, ...] = ()        # any of these text signals
    labels: tuple[str, ...] = ()         # or any of these stored pain-point labels (rule-based or Claude-reviewed)
    within: tuple[str, ...] = ()         # and the review must also match one of these signals (a sub-population)
    unless: tuple[str, ...] = ()         # and must not match these (wording that only looks like the finding)


@dataclass(frozen=True)
class Question:
    number: int
    text: str
    best_status: str                     # the most this corpus can support, and why
    basis: str
    findings: tuple[Finding, ...]
    limitations: tuple[str, ...]
    data_needed: tuple[str, ...]
    special: str | None = None           # "compare" (Q6) or "dimensions" (Q7)


QUESTIONS: tuple[Question, ...] = (
    Question(
        1, "What do customers expect once a booking is complete?", ANSWERED,
        "Reviewers describe what they expected to happen after the visit, mostly when it did not happen.",
        (
            Finding("recurrence", "The problem stays fixed", "the fault or dirt returned soon after the visit, or the problem was never solved", ("recurrence",)),
            Finding("warranty", "Warranty or guarantee honoured", "a promised warranty or guarantee should cover a repeat visit", ("warranty",)),
            Finding("follow_up", "Reachable follow-up after the visit", "after the visit they expect someone to answer, revisit or follow up", ("after_service_contact", "human_support")),
            Finding("bill", "Final bill matches what was shown", "the final amount should match the price shown or quoted before the work", ("bill_vs_quote",)),
            Finding("refund", "Refunds completed when a booking fails", "money paid for a cancelled or failed booking should come back", ("refund",)),
            Finding("continuity", "The same trusted professional next time", "a professional who did well should be available again", ("continuity",)),
        ),
        ("Expectations are inferred from complaints far more than from satisfied reviews; satisfied customers rarely describe their expectations.",),
        ("Interviews with customers whose service went well, about what they expected afterwards.",),
    ),
    Question(
        2, "How do customers decide that a home service is needed, and when?", PARTIAL,
        "Reviews mention what triggered the booking, but rarely how or when the decision was made or whether it was planned.",
        (
            Finding("breakdown", "Something broke or stopped working", "an appliance or fitting failed, so the need was immediate", ("breakdown",)),
            Finding("urgent", "An urgent or same-day need", "the need was urgent, often with no time to look elsewhere", ("urgent",)),
            Finding("regular_absent", "Cover when the regular help is away", "the household's regular maid or help was on leave", ("regular_help_absent",)),
            Finding("event", "An event, festival or guests", "a festival, guests or a function created the need", ("event",)),
            Finding("schedule", "A routine or recurring schedule", "the service is needed on a regular cycle (monthly, weekly, seasonal)", ("schedule",)),
            Finding("moving", "Moving into or out of a home", "a move created the need", ("moving",)),
        ),
        ("Reviews describe the trigger only in passing; frequency, planning and the decision process are not recorded.",
         "Triggers appear mostly in complaints about the visit that followed."),
        ("Interviews or a survey asking how the last need arose and whether it was planned.",),
    ),
    Question(
        3, "Who or what do customers turn to when they need the same kind of service again, or a different one?", PARTIAL,
        "Reviewers name where they went instead or would go next; they rarely describe a later booking.",
        (
            Finding("uc_again", "Urban Company again, or the same professional", "they say they will book again or want the same professional", ("return_intent", "continuity"), unless=("non_return",)),
            Finding("local", "A local provider", "a local technician, shop or vendor they find themselves", ("local_provider",)),
            Finding("other_app", "Another app", "another platform, named (for example Snabbit, Pronto, Yes Madam, NoBroker)", ("other_app",)),
            Finding("regular_help", "Their regular help", "the household's own maid, cook or regular help", ("regular_help",)),
            Finding("brand", "The brand's service centre", "the appliance brand's authorised service", ("brand_service",)),
            Finding("social", "Family, neighbours, friends or WhatsApp mentioned", "family, neighbours, friends or WhatsApp appear in the account, rarely as the place a provider came from", ("neighbours_family", "whatsapp"),
                    unless=("recommend_to_others",)),
            Finding("diy", "Doing it themselves", "they fixed or cleaned it themselves", ("diy",)),
        ),
        ("What reviewers say they will do is not what they did: no later booking is observable.",
         "Mentions of family, neighbours and WhatsApp are rare and often not about finding a provider."),
        ("Interviews about the next need after a completed booking, and whom they turned to.",),
    ),
    Question(
        4, "How do customers describe why they did or did not book again, in their own words?", ANSWERED,
        "Reviewers state reasons to return or not to return; the reasons are their own words, the grouping is by text signal and label.",
        (
            Finding("r_professional", "Return: the professional", "praise for the person who did the work", ("praise_professional",), within=("return_intent", "repeat_use"), unless=("non_return",)),
            Finding("r_punctual", "Return: on time", "the professional arrived and finished on time", ("punctual",), within=("return_intent", "repeat_use"), unless=("non_return",)),
            Finding("r_convenience", "Return: convenience", "easy to book, at home, one app for many services", ("convenience",), within=("return_intent", "repeat_use"), unless=("non_return",)),
            Finding("r_price", "Return: fair price", "the price felt reasonable or better than alternatives", ("price_fair",), within=("return_intent", "repeat_use"), unless=("non_return",)),
            Finding("r_trust", "Return: trust and safety", "verified, trustworthy professionals at home", ("trust_safety",), within=("return_intent", "repeat_use"), unless=("non_return",)),
            Finding("n_booking", "Not return: cancellations and reliability", "cancellations, no-shows, lateness or rescheduling", labels=("booking",), within=("non_return", "lapse")),
            Finding("n_support", "Not return: support", "no way to reach a person, unresolved complaints, refunds", labels=("support",), within=("non_return", "lapse")),
            Finding("n_price", "Not return: price and charges", "high or rising prices, extra or hidden charges", labels=("pricing",), within=("non_return", "lapse")),
            Finding("n_quality", "Not return: work quality", "work not done well, damage, problems returning", labels=("quality",), within=("non_return", "lapse")),
            Finding("n_conduct", "Not return: conduct and trust", "rude or dishonest behaviour, safety concerns", labels=("conduct",), within=("non_return", "lapse")),
            Finding("n_availability", "Not return: nobody available when needed", "no slot or professional when the need came up", ("availability_gap",), within=("non_return", "lapse")),
        ),
        ("Stated intentions, not observed behaviour.", "A review can give several reasons; reasons are not ranked by importance."),
        ("Booking histories, or interviews, to tie stated reasons to what customers actually did.",),
    ),
    Question(
        5, "What do customers do outside the app (local providers, neighbours, family, WhatsApp groups)?", PARTIAL,
        "Reviewers mention local providers, other apps and contacting professionals directly; family, neighbours and WhatsApp are rarely mentioned.",
        (
            Finding("local", "Use a local provider", "they compare with or switch to local technicians, shops or vendors", ("local_provider",)),
            Finding("other_app", "Use another app", "they use or compare another platform", ("other_app",)),
            Finding("off_app", "Contact a professional directly, off the app", "a professional's own number or booking outside the app", ("off_app",)),
            Finding("regular_help", "Rely on their regular help", "their own maid or regular help covers the need", ("regular_help",)),
            Finding("neighbours_family", "Family, neighbours or friends mentioned", "family, neighbours or friends appear in the account, rarely as the place a provider came from", ("neighbours_family",),
                    unless=("recommend_to_others",)),
            Finding("whatsapp", "Use WhatsApp", "a WhatsApp message or group", ("whatsapp",)),
            Finding("brand", "Call the brand's service centre", "authorised brand service", ("brand_service",)),
        ),
        ("Public reviews are written about the app, so behaviour outside it is under-reported.",
         "A mention of a local provider is often a price comparison, not a statement of what they did."),
        ("Interviews or a survey on how they found providers before and since using Urban Company.",),
    ),
    Question(
        6, "What separates customers who return from customers who do not, in their own accounts?", PARTIAL,
        "Compares reviews that state an intention to return with reviews that state they will not, or that things used to be better. "
        "These are statements in reviews, not verified repeat bookings.",
        (
            Finding("return_group", "Say they will return or recommend", "reviews stating they will book again or recommend", ("return_intent",), unless=("non_return",)),
            Finding("non_return_group", "Say they will not return or have switched", "reviews stating they will not use it again, uninstalled or switched", ("non_return",)),
            Finding("lapse_group", "Say it used to be better", "reviews contrasting an earlier good experience with now", ("lapse",)),
            Finding("continuity_group", "Ask for the same professional", "reviews asking to keep or rebook a known professional", ("continuity",)),
        ),
        ("No review establishes an actual later booking; groups are what reviewers say.",
         "Reviewers who return quietly rarely write a review, so the 'return' group is small and mostly short praise."),
        ("Booking histories (booked again within 90 days or not) linked to feedback, or interviews with both groups.",),
        special="compare",
    ),
    Question(
        7, "How do these patterns differ by service category, city, household type and how the customer first found Urban Company?", PARTIAL,
        "Only source platform, star rating and publication month are recorded fields. Service category, city, household type and acquisition "
        "source are not fields; text mentions are shown only as tentative signals, and comparisons by city, household type and acquisition "
        "source are unavailable.",
        (
            Finding("return_group", "Say they will return or recommend", "", ("return_intent",), unless=("non_return",)),
            Finding("non_return_group", "Say they will not return or have switched", "", ("non_return",)),
            Finding("lapse_group", "Say it used to be better", "", ("lapse",)),
            Finding("continuity_group", "Ask for the same professional", "", ("continuity",)),
            Finding("availability_group", "Nobody available when needed", "", ("availability_gap",)),
            Finding("price_drift_group", "Prices changing for repeat use", "", ("price_drift",)),
        ),
        ("City, household type and acquisition source are not recorded; free-text mentions are rare and unreliable.",
         "Service category is inferred from words in the review (tentative); a review can mention several categories.",
         "Source platforms differ greatly in size (Google Play dominates), so platform differences mostly reflect volume."),
        ("Booking records or a survey with service category, city, household type and acquisition channel.",),
        special="dimensions",
    ),
    Question(
        8, "What unmet needs emerge consistently across the reviews?", ANSWERED,
        "Needs are shown with where they recur in the collected reviews: publication months, sources, and tentative service groupings "
        "inferred from the review's words. Recurrence is not prevalence and does not define customer segments.",
        (
            Finding("continuity", "Keeping a trusted professional", "rebook or keep a professional who did well", ("continuity",)),
            Finding("human_support", "Reaching a person when something goes wrong", "talk to a human instead of a bot; get a complaint resolved", ("human_support",), labels=("support",)),
            Finding("availability", "A slot when the need arises", "a professional available at the time of need", ("availability_gap",)),
            Finding("reliability", "Bookings that happen as booked", "no last-minute cancellation, no-show or unasked rescheduling", labels=("booking",)),
            Finding("predictable_price", "Predictable, stable prices", "the price shown is the price paid, and does not keep rising", ("price_drift", "bill_vs_quote")),
            Finding("lasting_fix", "A fix that lasts, and a warranty that is honoured", "the problem stays solved, and warranties are kept", ("recurrence", "warranty")),
            Finding("flexible_packages", "Packages that fit the household", "single-room options, usable packs, enough time per visit", ("package_flex",), labels=("packages",)),
        ),
        ("Consistency across sources mostly reflects Google Play and the Apple App Store; the other sources are very small.",),
        ("Interviews to check which of these needs matter at the moment of the next booking.",),
    ),
)


# ------------------------------------------------------------------ corpus

@dataclass
class Corpus:
    rows: list[dict[str, Any]]            # processed rows used for answers (human review queue removed)
    text: dict[str, str]                  # evidence ID -> masked text
    norm: dict[str, str]                  # evidence ID -> lower-case, whitespace-collapsed
    scope: dict[str, Any] = field(default_factory=dict)


def _band(rating: Any) -> str:
    try:
        value = float(rating)
    except (TypeError, ValueError):
        return "no rating"
    return "1-2 stars" if value <= 2 else "3 stars" if value < 4 else "4-5 stars"


def labels_of(row: dict[str, Any]) -> set[str]:
    return set(row.get("categories") or ()) | set(row.get("reviewed_categories") or ())


# The order of classification_rules.yaml; breaks ties so that results never depend on set iteration order.
_CATEGORY_ORDER = ("support", "app", "booking", "quality", "pricing", "conduct", "device", "packages", "policy")


def _most_common(counts: Counter, n: int) -> list[tuple[str, int]]:
    """Highest counts first; equal counts in the fixed category order (not Counter's insertion order, which follows a set)."""
    rank = {c: i for i, c in enumerate(_CATEGORY_ORDER)}
    return sorted(counts.items(), key=lambda kv: (-kv[1], rank.get(kv[0], len(rank)), kv[0]))[:n]


def _span(rows: Iterable[dict[str, Any]]) -> list[str]:
    days = sorted(str(r.get("publication_timestamp") or "")[:10] for r in rows if r.get("publication_timestamp"))
    return [days[0], days[-1]] if days else []


def build_corpus(rows: list[dict[str, Any]], records: dict[str, dict[str, Any]], decisions: dict[str, dict[str, Any]] | None = None,
                 checkpoint: dict[str, Any] | None = None, window: tuple[str, str] | None = None,
                 collected: dict[str, int] | None = None) -> Corpus:
    """Rows of the stored run joined to their masked text. The human review queue is set aside, never analysed."""
    usable = [row for row in rows if row.get("disposition") not in ("review_needed", "failed") and row.get("evidence_id") in records]
    text = {row["evidence_id"]: str(records[row["evidence_id"]].get("text_masked") or "") for row in usable}
    norm = {key: " ".join(value.lower().split()) for key, value in text.items()}
    path = {key: str(records.get(key, {}).get("raw_relative_path") or "") for key in (r["evidence_id"] for r in rows)}
    claude_in = [r for r in rows if Path(path.get(r["evidence_id"], "")).parent.name in CLAUDE_FOLDERS]
    claude_used = [r for r in usable if Path(path.get(r["evidence_id"], "")).parent.name in CLAUDE_FOLDERS]
    claude_all = {key: rec for key, rec in records.items() if Path(str(rec.get("raw_relative_path") or "")).parent.name in CLAUDE_FOLDERS}
    in_ids = {r["evidence_id"] for r in claude_in}
    excluded: Counter[str] = Counter()
    for key, rec in claude_all.items():
        if key in in_ids:
            continue
        decision = str((decisions or {}).get(key, {}).get("processing_eligibility") or "unknown")
        day = str(rec.get("publication_timestamp") or "")[:10]
        in_window = bool(window) and bool(day) and window[0] <= day <= window[1]
        reason = (("held for privacy review, published inside the window" if in_window else "held for privacy review, published outside the window")
                  if decision == "requires_manual_review" else "published outside the window" if not in_window else f"not eligible ({decision})")
        excluded[f"{rec.get('source')}: {reason}"] += 1
    set_aside = [r for r in claude_in if r.get("disposition") in ("review_needed", "failed")]
    scope = {
        "input_records": len(rows), "records_used_for_answers": len(usable),
        "human_review_queue_set_aside": sum(r.get("disposition") == "review_needed" for r in rows),
        "failed_set_aside": sum(r.get("disposition") == "failed" for r in rows),
        "by_source": dict(sorted(Counter(str(r.get("source")) for r in rows).items(), key=lambda kv: -kv[1])),
        "used_by_source": dict(sorted(Counter(str(r.get("source")) for r in usable).items(), key=lambda kv: -kv[1])),
        "window": list(window) if window else [],
        "input_published_range": _span(rows), "used_published_range": _span(usable),
        "claude_collected": {
            "collected_per_collection_logs": dict(collected or {}),
            "prepared": len(claude_all), "prepared_by_source": dict(Counter(str(rec.get("source")) for rec in claude_all.values())),
            "in_input": len(claude_in), "in_input_by_source": dict(Counter(str(r.get("source")) for r in claude_in)),
            "input_published_range": _span(claude_in),
            "used_for_answers": len(claude_used), "used_published_range": _span(claude_used),
            "in_input_but_set_aside": {r["evidence_id"]: str(r.get("disposition")) for r in set_aside},
            "not_in_input": dict(sorted(excluded.items())), "not_in_input_total": sum(excluded.values()),
        },
        "exclusions_before_input": {k: (checkpoint or {}).get(k) for k in ("privacy_excluded", "not_in_date_window", "withheld")},
    }
    return Corpus(usable, text, norm, scope)


def _collection_log_counts() -> dict[str, int]:
    """Records Claude's collection logs report as collected, per source (read-only)."""
    found: dict[str, int] = {}
    for path in sorted((ROOT / "data" / "raw" / "collection_logs").glob("*.json")):
        try:
            for name, item in (json.loads(path.read_text(encoding="utf-8")).get("sources") or {}).items():
                if item.get("status") == "collected" and item.get("raw_relative_path", "").startswith("data/raw/customer_feedback/"):
                    found[name] = found.get(name, 0) + int(item.get("records") or 0)
        except (OSError, ValueError, AttributeError):
            continue
    return found


def load_corpus() -> Corpus:
    """The stored rule-based run and its masked text, read from the project files (read-only)."""
    import pipeline.run_rule_classification as runner

    scope = CorpusScope.from_config()
    out = runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME
    if not out.exists():
        return Corpus([], {}, {}, {"input_records": 0, "missing": "No rule-based run exists. Run: python -m pipeline.run_rule_classification"})
    rows = [row for _, row in runner._jsonl(out) if row]
    records: dict[str, dict[str, Any]] = {}
    decisions: dict[str, dict[str, Any]] = {}
    for prepared, manifest in runner.corpus_parts(scope):
        for _, record in runner._jsonl(prepared):
            if record and record.get("evidence_id"):
                records.setdefault(str(record["evidence_id"]), record)
        decisions.update(runner._manifest(manifest))
    checkpoint_path = runner.OUTPUT_DIR / runner.CHECKPOINT_NAME
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8")) if checkpoint_path.exists() else {}
    return build_corpus(rows, records, decisions, checkpoint, scope.date_window, _collection_log_counts())


# ------------------------------------------------------------------ matching and evidence

def _matches(corpus: Corpus, finding: Finding) -> list[dict[str, Any]]:
    found = []
    for row in corpus.rows:
        text = corpus.norm[row["evidence_id"]]
        if finding.within and not any(_COMPILED[s].search(text) for s in finding.within):
            continue
        if finding.unless and any(_COMPILED[s].search(text) for s in finding.unless):
            continue
        if any(_COMPILED[s].search(text) for s in finding.signals) or (finding.labels and labels_of(row) & set(finding.labels)):
            found.append(row)
    return found


def _looks_free_of_names(excerpt: str) -> bool:
    words = re.findall(r"[A-Za-z][A-Za-z']*", excerpt)
    for previous, word in zip([""] + words, words):
        if word[0].isupper() and not word.isupper() and word not in _ALLOWED_CAPS and word.title() not in _ALLOWED_CAPS:
            return False
    return True


def _anchor(row: dict[str, Any], finding: Finding, original: str) -> tuple[int, int] | None:
    """Where in the original text the finding's evidence is: a text signal, or the label's own rule or reviewed evidence."""
    low = original.lower()
    for name in finding.signals:
        match = _COMPILED[name].search(low)
        if match:
            return match.span()
    for item in list(row.get("evidence") or ()) + list(row.get("reviewed_evidence") or ()):
        if item.get("category") in finding.labels and (item.get("outcome") in (None, "supports")):
            phrase = str(item.get("matched_phrase") or item.get("excerpt") or "")
            position = original.find(phrase)
            if phrase and position >= 0:
                return position, position + len(phrase)
    return None


def excerpt_for(row: dict[str, Any], finding: Finding, original: str, width: int = 120) -> str | None:
    from dashboard.redact import mask_names

    flat = " ".join(original.split())
    span = _anchor(row, finding, flat)
    if span is None:
        return None
    start, end = max(0, span[0] - width), min(len(flat), span[1] + width)
    piece = mask_names(flat[start:end].strip())
    return ("... " if start else "") + piece + (" ..." if end < len(flat) else "")


def _evidence(corpus: Corpus, finding: Finding, rows: list[dict[str, Any]], limit: int = EXCERPTS_PER_FINDING) -> list[dict[str, Any]]:
    """Up to `limit` excerpts, chosen deterministically (Evidence ID order), smaller sources first, and both rating bands when present."""
    sizes = Counter(str(r.get("source")) for r in corpus.rows)
    ordered = sorted(rows, key=lambda r: (sizes[str(r.get("source"))], r["evidence_id"]))
    chosen, bands = [], set()
    for pass_number in (0, 1):
        for row in ordered:
            if len(chosen) >= limit or row in [c[0] for c in chosen]:
                continue
            band = _band(row.get("rating"))
            if pass_number == 0 and band in bands:
                continue
            excerpt = excerpt_for(row, finding, corpus.text[row["evidence_id"]])
            if excerpt and _looks_free_of_names(excerpt):
                chosen.append((row, excerpt)); bands.add(band)
    return [{
        "evidence_id": row["evidence_id"], "source": row.get("source"), "rating": row.get("rating"),
        "published": str(row.get("publication_timestamp") or "")[:10], "disposition": row.get("disposition"),
        "labels": sorted(labels_of(row)), "label_source": row.get("label_source"), "finding": finding.title, "excerpt": excerpt,
    } for row, excerpt in chosen]


def _profile(rows: list[dict[str, Any]], total: int) -> dict[str, Any]:
    return {
        "records": len(rows), "share_of_records_used": round(len(rows) / total, 4) if total else 0.0,
        "rating": dict(sorted(Counter(_band(r.get("rating")) for r in rows).items())),
        "sources": dict(Counter(str(r.get("source")) for r in rows).most_common()),
    }


def _service_categories(corpus: Corpus, row: dict[str, Any]) -> list[str]:
    text = corpus.norm[row["evidence_id"]]
    return [name for name, pattern in SERVICE_CUES.items() if re.search(pattern, text)]


def _status(question: Question, total: int) -> str:
    if total < MIN_FOR_ANY:
        return UNAVAILABLE
    if total < MIN_FOR_ANSWER and question.best_status == ANSWERED:
        return PARTIAL
    return question.best_status


def _synthesis(question: Question, findings: list[dict[str, Any]], total: int, low_share: float) -> str:
    ranked = [f for f in sorted(findings, key=lambda f: -f["records"]) if f["records"]]
    if not ranked:
        return "The collected reviews hold no usable evidence for this question."
    top = "; ".join(f"{f['title'].lower()} ({f['records']:,} reviews): {f['meaning']}" for f in ranked[:4] if f["meaning"])
    rare = [f["title"].lower() for f in findings if 0 < f["records"] < MIN_FOR_ANY or f["records"] == 0]
    text = (f"{total:,} of the reviews used speak to this question ({low_share:.0%} of them rated 1-2 stars). "
            f"Most often: {top}.")
    if rare:
        text += f" Rarely or never mentioned: {', '.join(rare)}."
    return text


def _compare(corpus: Corpus, groups: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Q6: what the reviews in each stated group talk about (shares within the group)."""
    topics = {"praise for the professional": "praise_professional", "on time": "punctual", "convenience": "convenience", "fair price": "price_fair",
              "same professional": "continuity", "nobody available": "availability_gap", "prices changing": "price_drift",
              "cancellation or rescheduling": "cancellation", "reaching a person": "human_support"}
    table = []
    for title, rows in groups.items():
        line = {"Group (as stated in the review)": title, "Reviews": len(rows), **{f"{k} (rating)": v for k, v in Counter(_band(r.get("rating")) for r in rows).items()}}
        for topic, signal in topics.items():
            hits = sum(bool(_COMPILED[signal].search(corpus.norm[r["evidence_id"]])) for r in rows)
            line[f"mentions {topic}"] = f"{hits / len(rows):.0%}" if rows else "-"
        labels = Counter(c for r in rows for c in labels_of(r))
        line["most frequent pain points"] = ", ".join(f"{k} {v}" for k, v in _most_common(labels, 4)) or "none"
        table.append(line)
    return table


def _dimensions(corpus: Corpus, groups: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Q7: comparisons by recorded fields, by tentative text-derived service category, and what is unavailable."""
    def by(rows: list[dict[str, Any]], key) -> dict[str, int]:
        return dict(sorted(Counter(k for r in rows for k in key(r)).items()))
    base = corpus.rows
    month = lambda r: [str(r.get("publication_timestamp") or "")[:7] or "unknown"]  # noqa: E731
    result = {
        "recorded_fields": {
            "source platform": {"all reviews used": by(base, lambda r: [str(r.get("source"))]), **{g: by(rows, lambda r: [str(r.get("source"))]) for g, rows in groups.items()}},
            "star rating": {"all reviews used": by(base, lambda r: [_band(r.get("rating"))]), **{g: by(rows, lambda r: [_band(r.get("rating"))]) for g, rows in groups.items()}},
            "publication month": {"all reviews used": by(base, month), **{g: by(rows, month) for g, rows in groups.items()}},
        },
        "tentative_text_derived": {
            "service category (words in the review; tentative)": {
                "all reviews used": by(base, lambda r: _service_categories(corpus, r) or ["no category words"]),
                **{g: by(rows, lambda r: _service_categories(corpus, r) or ["no category words"]) for g, rows in groups.items()},
            },
            "city named in the text (tentative; not compared)": sum(bool(re.search(CITY_CUES, corpus.norm[r["evidence_id"]])) for r in base),
            "household cues in the text (tentative; not compared)": {k: sum(bool(re.search(p, corpus.norm[r["evidence_id"]])) for r in base) for k, p in HOUSEHOLD_CUES.items()},
            "acquisition cues in the text (tentative; not compared)": sum(bool(re.search(ACQUISITION_CUES, corpus.norm[r["evidence_id"]])) for r in base),
        },
        "unavailable": {
            "city": "Not a field. City names appear in few reviews, without a way to check them, so no comparison is made.",
            "household type": "Not a field. Words such as 'kids' or 'mother' are tentative cues only; no comparison is made.",
            "how the customer first found Urban Company": "Not a field, and almost never stated; no comparison is made.",
        },
    }
    return result


def _dimension_synthesis(dimensions: dict[str, Any], groups: dict[str, list[dict[str, Any]]], used: int) -> str:
    """Plain-language summary of Q7, computed from its tables (nothing hard-coded)."""
    fields = dimensions["recorded_fields"]
    sizes = fields["source platform"]["all reviews used"]
    biggest = max(sizes, key=sizes.get) if sizes else "-"
    months_all = len(fields["publication month"]["all reviews used"])
    lines = []
    for title, rows in groups.items():
        if not rows:
            lines.append(f"{title}: no reviews")
            continue
        low = fields["star rating"][title].get("1-2 stars", 0) / len(rows)
        months = len(fields["publication month"][title])
        cats = {k: v for k, v in dimensions["tentative_text_derived"]["service category (words in the review; tentative)"][title].items()
                if k != "no category words"}
        top = max(cats, key=cats.get) if cats else None
        lines.append(f"{title.lower()} ({len(rows):,} reviews): {low:.0%} rated 1-2 stars, present in {months} of {months_all} months"
                     + (f", most often mentioning {top} ({cats[top]:,} reviews; tentative)" if top else ""))
    return (f"Only source platform, star rating and publication month are recorded for the {used:,} reviews used; {biggest} holds "
            f"{sizes.get(biggest, 0) / used:.0%} of them, so platform differences mostly reflect volume. " + "; ".join(lines) + ". "
            "City, household type and acquisition source are not recorded, so those comparisons are unavailable.")


# ------------------------------------------------------------------ answers

def answer(question: Question, corpus: Corpus) -> dict[str, Any]:
    used = len(corpus.rows)
    findings, evidence, union = [], [], {}
    groups: dict[str, list[dict[str, Any]]] = {}
    for finding in question.findings:
        rows = _matches(corpus, finding)
        groups[finding.title] = rows
        for row in rows:
            union[row["evidence_id"]] = row
        findings.append({"key": finding.key, "title": finding.title, "meaning": finding.meaning, **_profile(rows, used),
                         "signals": list(finding.signals), "labels": list(finding.labels), "within": list(finding.within)})
        seen = {item["evidence_id"] for item in evidence}  # one excerpt per review within a question
        evidence += _evidence(corpus, finding, [r for r in rows if r["evidence_id"] not in seen], 2 if question.special == "dimensions" else EXCERPTS_PER_FINDING)
    total = len(union)
    low = sum(_band(r.get("rating")) == "1-2 stars" for r in union.values())
    result: dict[str, Any] = {
        "number": question.number, "question": question.text, "status": _status(question, total), "status_basis": question.basis,
        "reviews_speaking_to_question": total, "reviews_used": used,
        "synthesis": _synthesis(question, findings, total, low / total if total else 0.0),
        "findings": findings, "evidence": evidence, "limitations": list(question.limitations), "data_needed": list(question.data_needed),
        "interpretation_note": ("Counts are reviews whose text matches the finding's signals or labels: exploratory, not prevalence, not causes, "
                                "and not evidence that anyone did or did not book again."),
    }
    if question.special == "compare":
        result["comparison"] = _compare(corpus, groups)
    if question.special == "dimensions":
        result["dimensions"] = _dimensions(corpus, groups)
        result["synthesis"] = _dimension_synthesis(result["dimensions"], groups, used)
    if question.number == 8:
        result["synthesis"] += " " + _recurrence(corpus, question, findings, groups)
    result["_matched_ids"] = sorted(union)
    return result


def _recurrence(corpus: Corpus, question: Question, findings: list[dict[str, Any]], groups: dict[str, list[dict[str, Any]]]) -> str:
    """Q8: where each need appears in the collected reviews (months, sources, tentative service groupings). Recurrence, not prevalence."""
    all_months = sorted({str(r.get("publication_timestamp") or "")[:7] for r in corpus.rows})
    big = {"google_play", "apple_store"}
    every_month, with_small, only_big, smallest_extra = [], [], [], []
    for item, finding in zip(findings, question.findings):
        rows = groups[finding.title]
        months = sorted({str(r.get("publication_timestamp") or "")[:7] for r in rows})
        categories = sorted({c for r in rows for c in _service_categories(corpus, r)})
        extra = sum(str(r.get("source")) not in big for r in rows)
        item["recurrence"] = {"publication months": f"{len(months)} of {len(all_months)}", "sources": len({r.get('source') for r in rows}),
                              "reviews from sources other than Google Play and the App Store": extra,
                              "tentative service groupings": f"{len(categories)} of {len(SERVICE_CUES)}"}
        if rows and len(months) == len(all_months):
            every_month.append(finding.title.lower())
        (with_small if extra else only_big).append(finding.title.lower())
        smallest_extra.append(extra)
    total_needs = len(question.findings)
    text = (f"Recurrence in the collected reviews (not prevalence, and not customer segments): {len(every_month)} of {total_needs} needs are mentioned in "
            f"every publication month in the input ({all_months[0]} to {all_months[-1]}; the window ends {corpus.scope.get('window', ['', ''])[-1]}, "
            f"and the latest review used was published {corpus.scope.get('used_published_range', ['', ''])[-1]}).")
    groupings = [item["recurrence"]["tentative service groupings"] for item in findings]
    if groupings and all(g.startswith(f"{len(SERVICE_CUES)} ") for g in groupings):
        text += (f" Each also appears in reviews whose wording points to each of the {len(SERVICE_CUES)} tentative service groupings "
                 "(cleaning & house help, repair & installation, beauty & wellness; inferred from words, not a recorded field).")
    text += (f" Almost all of the evidence comes from Google Play and the App Store: {len(with_small)} needs also appear in the smaller sources "
             f"(at most {max(smallest_extra) if smallest_extra else 0} reviews each), and {len(only_big)} appear only in Google Play and App Store reviews"
             + (f" ({', '.join(only_big)})." if only_big else "."))
    return text


def answer_all(corpus: Corpus | None = None) -> dict[str, Any]:
    corpus = corpus if corpus is not None else load_corpus()
    if not corpus.rows:
        return {"version": VERSION, "scope": corpus.scope, "answers": [
            {"number": q.number, "question": q.text, "status": UNAVAILABLE, "synthesis": corpus.scope.get("missing", "No usable reviews."),
             "findings": [], "evidence": [], "limitations": list(q.limitations), "data_needed": list(q.data_needed),
             "status_basis": q.basis, "reviews_speaking_to_question": 0, "reviews_used": 0} for q in QUESTIONS]}
    answers = [answer(q, corpus) for q in QUESTIONS]
    claude_used = {r["evidence_id"] for r in corpus.rows if r.get("source") in {"consumercomplaints_in", "apple_store_web"}}
    matched = {i for a in answers for i in a.pop("_matched_ids") if i in claude_used}
    cited = {e["evidence_id"] for a in answers for e in a["evidence"] if e["evidence_id"] in claude_used}
    scope = {**corpus.scope, "claude_collected": {**corpus.scope["claude_collected"], "matched_by_at_least_one_finding": len(matched),
                                                  "cited_as_an_excerpt": len(cited)}}
    return {"version": VERSION, "inputs_fingerprint": inputs_fingerprint(), "scope": scope, "answers": answers,
            "survey_and_interviews": "Not supplied. Survey and interview evidence is kept separate and never pooled with review counts."}


def _input_files() -> list[Path]:
    import pipeline.run_rule_classification as runner

    return [runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME, runner.OUTPUT_DIR / runner.CHECKPOINT_NAME, Path(__file__),
            *(p for pair in runner.corpus_parts(CorpusScope.from_config()) for p in pair)]


def inputs_fingerprint() -> str:
    """SHA-256 over the stored run, the prepared text, the manifests and this module: a saved answer file is current only if it matches."""
    import hashlib

    digest = hashlib.sha256()
    for path in _input_files():
        digest.update(path.name.encode()); digest.update(path.read_bytes().replace(b"\r\n", b"\n") if path.exists() else b"missing")
    return digest.hexdigest()


@lru_cache(maxsize=2)
def _cached(key: tuple[tuple[str, int], ...]) -> dict[str, Any]:
    return answer_all()


def cached_answers() -> dict[str, Any]:
    """The answers, recomputed only when the stored run or the prepared text changes."""
    import pipeline.run_rule_classification as runner

    files = [runner.OUTPUT_DIR / runner.CLASSIFICATIONS_NAME, runner.OUTPUT_DIR / runner.CHECKPOINT_NAME,
             *(p for pair in runner.corpus_parts(CorpusScope.from_config()) for p in pair)]
    return _cached(tuple((str(p), p.stat().st_mtime_ns if p.exists() else 0) for p in files))


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Answer the discovery questions from the collected reviews (local; no API)")
    parser.add_argument("--no-write", action="store_true", help="print only")
    args = parser.parse_args(list(argv) if argv is not None else None)
    result = answer_all()
    scope = result["scope"]
    print(f"Reviews used: {scope.get('records_used_for_answers', 0):,} of {scope.get('input_records', 0):,} processed "
          f"(human review queue set aside: {scope.get('human_review_queue_set_aside', 0)}); external API calls: 0")
    print(f"Claude-collected in the input: {scope.get('claude_collected', {})}")
    for item in result["answers"]:
        print(f"Q{item['number']} [{item['status']}] {item['reviews_speaking_to_question']:,} reviews | {item['question']}")
    if not args.no_write:
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Written: {OUTPUT_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
