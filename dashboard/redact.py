"""Display-time masking of likely personal names (mostly service professionals).

The prepared text is already masked for phone numbers, e-mails and similar, but names that
reviewers mention ("technician <name>") can remain. This hides the common forms on screen.
It is a heuristic: unusual forms and lower-case names can still appear, and some ordinary
capitalised words are hidden too. Stored data is never changed.
"""
from __future__ import annotations

import re
from typing import Any

import pandas as pd

MASK = "[NAME]"
_ROLE = (r"(?:technicians?|professionals?|partners?|helpers?|maids?|plumbers?|electricians?|carpenters?|cleaners?|painters?|beauticians?|barbers?|therapists?|"
         r"workers?|mechanics?|engineers?|supervisors?|executives?|agents?|managers?|experts?|persons?|guys?|auditors?|lady|ladies|staff|servicem[ae]n|team leader|"
         r"insta ?maids?)")
_NAME = r"[A-Z][a-z]{2,}"
# Capitalised words that are not names.
_STOP = ("Urban|Company|Clap|The|This|That|These|Those|Insta|Help|Helper|InstaHelp|Native|Pro|App|Very|Service|Services|Customer|Care|Support|Google|Play|Store|They|Not|"
         "And|But|For|With|Never|Please|When|After|Even|Also|Their|There|Who|Was|Came|Did|Has|Had|Will|Work|Worst|Bad|Good|Great|Best|Snabbit|Pronto|Amazon|Flipkart|"
         "She|Her|His|You|Your|Our|All|Only|Just|Now|How|What|Why|Where|Which|Book|Booking|Booked|Super|Saver|Gold|Standard|Team|Center|Centre|Home|Yes|Madam|"
         "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|January|February|March|April|May|June|July|August|September|October|November|December")
_WORDS = rf"(?!(?:{_STOP})\b){_NAME}(?:[ \t]+(?!(?:{_STOP})\b){_NAME}){{0,2}}"
_PATTERNS = (
    re.compile(rf"(\b(?:[Mm]r|[Mm]rs|[Mm]s|[Mm]iss|[Mm]ohd|[Mm]d|[Ss]hri|[Ss]mt)\.?[ \t]+)({_WORDS})"),
    re.compile(rf"(\b(?i:named|name is|name was|name's|name -|name:|namely|by the name of|called as)[ \t]+)({_WORDS})"),
    re.compile(rf"(\b(?i:{_ROLE})[ \t]+(?:(?i:named|name is|called|is|was|mr\.?|ms\.?)[ \t]+)?)({_WORDS})"),
    re.compile(rf"(\b(?:by|from|to|with|and|thanks|thank you)[ \t]+)((?!(?:{_STOP})\b){_NAME}[ \t]+(?!(?:{_STOP})\b){_NAME}(?:[ \t]+(?!(?:{_STOP})\b){_NAME})?)"),
)


def mask_names(text: Any) -> str:
    value = "" if text is None else str(text)
    for pattern in _PATTERNS:
        value = pattern.sub(lambda m: m.group(1) + MASK, value)
    return value


def mask_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """A copy with names hidden in every text column (IDs are unaffected)."""
    shown = frame.copy()
    for column in shown.columns:
        if not pd.api.types.is_numeric_dtype(shown[column]) and not pd.api.types.is_bool_dtype(shown[column]):
            shown[column] = shown[column].map(lambda v: mask_names(v) if isinstance(v, str) else v)
    return shown
