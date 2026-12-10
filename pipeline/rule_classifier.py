"""Deterministic, local pain-point classification. No model, no network, no API key.

The rules live in ``classification_rules.yaml``. A match needs context: negated
mentions ("was not late"), mentions of other providers and hypothetical statements are
recorded but do not count, contradictions are sent to review, and generic complaints
("bad service") never assign a category on their own. A review that no rule supports
stays unmatched; it is never forced into a category.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "classification_rules.yaml"
METHOD = "local_rule_based"
CLASSIFIED, AMBIGUOUS, UNMATCHED = "classified", "ambiguous", "unmatched"
STATUSES = (CLASSIFIED, AMBIGUOUS, UNMATCHED)
# What happened to one match.
SUPPORTS, NEGATED, OTHER_PROVIDER, HYPOTHETICAL, WEAK = "supports", "negated", "other_provider", "hypothetical", "weak_evidence"

_SENTENCE_END = "\n"
_CLAUSE_WORDS = frozenset({"but", "however", "although", "though", "yet", "except", "lekin", "par", "magar"})
_TOKEN = re.compile(r"[^\s,]+|,|\n")


class RuleConfigError(ValueError):
    """classification_rules.yaml is missing or invalid."""


@dataclass(frozen=True)
class Rule:
    rule_id: str
    category: str
    strength: str  # strong | weak
    priority: int
    description: str
    negatable: bool
    patterns: tuple[re.Pattern[str], ...]
    requires: tuple[re.Pattern[str], ...]  # at least one, in the same sentence
    exclude: tuple[re.Pattern[str], ...]   # none, overlapping the match
    contradicted_by: tuple[str, ...]       # counter-evidence groups


@dataclass(frozen=True)
class RuleSet:
    version: str
    sha256: str
    categories: dict[str, dict[str, Any]]
    rules: tuple[Rule, ...]
    counter_evidence: dict[str, tuple[re.Pattern[str], ...]]
    counter_ignored: tuple[re.Pattern[str], ...]
    spelling: dict[str, str]
    negation_cues: frozenset[str]
    negation_window: int
    not_negation: tuple[re.Pattern[str], ...]
    hypothetical: tuple[re.Pattern[str], ...]
    other_provider: tuple[re.Pattern[str], ...]

    def category_name(self, category: str) -> str:
        return str(self.categories[category]["name"])


# ------------------------------------------------------------------ configuration

def _compile(values: Any, macros: dict[str, str], where: str) -> tuple[re.Pattern[str], ...]:
    if values is None:
        return ()
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        raise RuleConfigError(f"{where} must be a list of patterns")
    found = []
    for value in values:
        def expand(match: re.Match[str]) -> str:
            if match.group(1) not in macros:
                raise RuleConfigError(f"{where} uses the unknown term <{match.group(1)}>")
            return f"(?:{macros[match.group(1)]})"

        text = re.sub(r"<([A-Z]+)>", expand, value)
        # A space allows up to N other words: "~3 " style gaps keep rules readable.
        text = re.sub(r" ~(\d) ", lambda m: r"(?:[\s,]+[^\s,]+){0,%s}?[\s,]+" % m.group(1), text)
        if re.search(r"~\d", text):
            raise RuleConfigError(f"{where} has a gap without a space on both sides: {value}")
        text = text.replace(" ", r"(?:[^\S\n]+(?:,\s*)?)")
        try:
            pattern = re.compile(r"(?<![^\W_])(?:" + text + r")(?![^\W_])")
        except re.error as exc:
            raise RuleConfigError(f"{where} has an invalid pattern: {exc}") from exc
        if pattern.match(""):
            raise RuleConfigError(f"{where} has a pattern that matches nothing in particular")
        found.append(pattern)
    return tuple(found)


def _fingerprint(content: bytes) -> str:
    """Identifies the rules AND this engine: a change to either makes stored results out of date."""
    engine = Path(__file__).read_bytes()
    return hashlib.sha256(b"\0".join(part.replace(b"\r\n", b"\n") for part in (content, engine))).hexdigest()


def parse_rules(content: bytes) -> RuleSet:
    try:
        raw = yaml.safe_load(content.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise RuleConfigError("classification_rules.yaml is not valid YAML") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("version"), str):
        raise RuleConfigError("classification_rules.yaml needs a text version")
    categories = raw.get("categories")
    if not isinstance(categories, dict) or not categories or any(not (c or {}).get("name") for c in categories.values()):
        raise RuleConfigError("categories need a name each")
    macros: dict[str, str] = {}
    for name, value in (raw.get("terms") or {}).items():
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise RuleConfigError(f"terms.{name} must be a list of text values (quote 'no')")
        macros[name] = re.sub(r"<([A-Z]+)>", lambda m: f"(?:{macros[m.group(1)]})", "|".join(value))
    counter = {str(g): _compile(v, macros, f"counter_evidence.{g}") for g, v in (raw.get("counter_evidence") or {}).items()}
    rules, seen = [], set()
    for item in raw.get("rules") or []:
        rule_id = str(item.get("id") or "")
        if not rule_id or rule_id in seen:
            raise RuleConfigError(f"Rule ID is missing or repeated: {rule_id!r}")
        seen.add(rule_id)
        if item.get("category") not in categories:
            raise RuleConfigError(f"{rule_id} has an unknown category")
        if item.get("strength") not in {"strong", "weak"}:
            raise RuleConfigError(f"{rule_id}.strength must be strong or weak")
        patterns = _compile(item.get("patterns"), macros, f"{rule_id}.patterns")
        if not patterns:
            raise RuleConfigError(f"{rule_id} has no patterns")
        contradicted_by = tuple(item.get("contradicted_by") or ())
        if set(contradicted_by) - set(counter):
            raise RuleConfigError(f"{rule_id}.contradicted_by names an unknown counter-evidence group")
        rules.append(Rule(
            rule_id, item["category"], item["strength"], int(item.get("priority", 50)), str(item.get("description") or ""),
            bool(item.get("negatable", True)), patterns,
            _compile(item.get("requires"), macros, f"{rule_id}.requires"), _compile(item.get("exclude"), macros, f"{rule_id}.exclude"),
            contradicted_by,
        ))
    if {rule.category for rule in rules} != set(categories):
        raise RuleConfigError("Every category needs at least one rule")
    negation, context = raw.get("negation") or {}, raw.get("context") or {}
    if not all(isinstance(cue, str) for cue in negation.get("cues") or ()):
        raise RuleConfigError("negation.cues must be text values (quote 'no')")
    return RuleSet(
        version=raw["version"], sha256=_fingerprint(content), categories=categories,
        rules=tuple(sorted(rules, key=lambda r: (-r.priority, r.rule_id))),
        counter_evidence=counter, counter_ignored=_compile(context.get("counter_ignored"), macros, "context.counter_ignored"),
        spelling={str(k): str(v) for k, v in (raw.get("spelling") or {}).items()},
        negation_cues=frozenset(negation.get("cues") or ()), negation_window=int(negation.get("window", 3)),
        not_negation=_compile(negation.get("not_negation"), macros, "negation.not_negation"),
        hypothetical=_compile(context.get("hypothetical"), macros, "context.hypothetical"),
        other_provider=_compile(context.get("other_provider"), macros, "context.other_provider"),
    )


@lru_cache(maxsize=4)
def _cached(content: bytes) -> RuleSet:
    return parse_rules(content)


def load_rules(path: Path = RULES_PATH) -> RuleSet:
    try:
        return _cached(path.read_bytes())
    except OSError as exc:
        raise RuleConfigError(f"Cannot read {path.name}") from exc


# ------------------------------------------------------------------ text

class Normalized:
    """Normalized text that can be mapped back to the exact original wording."""

    def __init__(self, text: str, spelling: dict[str, str]) -> None:
        self.original = text
        chars: list[tuple[str, int]] = []
        length = len(text)
        for i, char in enumerate(text):
            if char in "'‘’ʼ`´​‌‍️":
                continue  # don't -> dont
            if char in "!?;\n\r।" or (char == "." and not (i + 1 < length and text[i + 1].isdigit())):
                chars.append((_SENTENCE_END, i))
            elif char in ",:":
                chars.append((",", i))
            elif char == "&":
                chars += [(" ", i), ("a", i), ("n", i), ("d", i), (" ", i)]
            elif char.isalnum() or unicodedata.category(char).startswith("M"):
                chars += [(c, i) for c in char.lower()]
            else:
                chars.append((" ", i))
        # Runs of three or more equal letters: "worsttt" -> "worst", "goood" -> "good".
        squeezed: list[tuple[str, int]] = []
        start = 0
        while start < len(chars):
            end = start
            while end < len(chars) and chars[end][0] == chars[start][0]:
                end += 1
            char = chars[start][0]
            keep = end - start
            if char.isalpha() and keep >= 3:
                keep = 2 if char in "oe" else 1
            elif not char.isalnum():
                keep = 1
            squeezed += chars[start:start + keep]
            start = end
        # Spelling variants, word by word.
        out: list[str] = []
        self._starts: list[int] = []
        self._ends: list[int] = []
        plain = "".join(c for c, _ in squeezed)
        position = 0
        for token in re.finditer(r"[^\s,]+", plain):
            self._copy(squeezed[position:token.start()], out)
            replacement = spelling.get(token.group())
            part = squeezed[token.start():token.end()]
            if replacement is None:
                self._copy(part, out)
            else:
                for char in replacement:
                    out.append(char)
                    self._starts.append(part[0][1])
                    self._ends.append(part[-1][1])
            position = token.end()
        self._copy(squeezed[position:], out)
        self.text = "".join(out)
        self._sentences = [0] + [i + 1 for i, c in enumerate(self.text) if c == _SENTENCE_END]

    def _copy(self, part: list[tuple[str, int]], out: list[str]) -> None:
        for char, index in part:
            out.append(char)
            self._starts.append(index)
            self._ends.append(index)

    def exact(self, start: int, end: int) -> str:
        """The original wording of a normalized span."""
        return self.original[self._starts[start]:self._ends[end - 1] + 1]

    def sentence(self, position: int) -> tuple[int, int]:
        start = self._sentences[bisect_right(self._sentences, position) - 1]
        end = self.text.find(_SENTENCE_END, position)
        return start, len(self.text) if end < 0 else end

    def words_before(self, position: int, limit: int) -> list[str]:
        """Words before a position, back to the start of the clause."""
        start, _ = self.sentence(position)
        words: list[str] = []
        for token in reversed(_TOKEN.findall(self.text[start:position])):
            if token == "," or token in _CLAUSE_WORDS or len(words) >= limit:
                break
            words.append(token)
        return words[::-1]


# ------------------------------------------------------------------ classification

def _negated(doc: Normalized, start: int, end: int, rules: RuleSet, window: int | None = None) -> bool:
    """A negation cue shortly before the match, or inside it ("the app does not crash")."""
    window = window or rules.negation_window
    if doc.words_before(start, 1)[-1:] in (["or"], ["nor"]):
        window += 3  # "not a scam or fraud": the negation covers both
    words = doc.words_before(start, window) + re.findall(r"[^\s,]+", doc.text[start:end])
    if not any(word in rules.negation_cues for word in words):
        return False
    return not any(p.search(" ".join(words)) for p in rules.not_negation)


def _in_context(doc: Normalized, start: int, patterns: tuple[re.Pattern[str], ...]) -> bool:
    before = " ".join(doc.words_before(start, 8))
    return any(p.search(before) for p in patterns)


def _matches(doc: Normalized, rules: RuleSet) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for rule in rules.rules:
        taken: list[tuple[int, int]] = []
        for pattern in rule.patterns:
            for match in pattern.finditer(doc.text):
                start, end = match.span()
                if any(start < e and s < end for s, e in taken):
                    continue
                left, right = doc.sentence(start)
                if end > right:
                    continue
                sentence = doc.text[left:right]
                if rule.requires and not any(p.search(sentence) for p in rule.requires):
                    continue
                if any(m.start() + left < end and start < m.end() + left for p in rule.exclude for m in p.finditer(sentence)):
                    continue
                taken.append((start, end))
                if _in_context(doc, start, rules.other_provider):
                    outcome = OTHER_PROVIDER
                elif rule.negatable and _negated(doc, start, end, rules):
                    outcome = NEGATED
                elif rule.negatable and _in_context(doc, start, rules.hypothetical):
                    outcome = HYPOTHETICAL
                else:
                    outcome = SUPPORTS if rule.strength == "strong" else WEAK
                found.append({"rule_id": rule.rule_id, "category": rule.category, "strength": rule.strength, "outcome": outcome,
                              "matched_phrase": doc.exact(start, end), "_span": (start, end)})
    return found


def _counter_evidence(doc: Normalized, rules: RuleSet) -> dict[str, list[str]]:
    """Affirmed statements that an aspect went well ("arrived on time"), by group."""
    found: dict[str, list[str]] = {}
    for group, patterns in rules.counter_evidence.items():
        for pattern in patterns:
            for match in pattern.finditer(doc.text):
                if not (_negated(doc, *match.span(), rules, window=6) or _in_context(doc, match.start(), rules.hypothetical)
                        or _in_context(doc, match.start(), rules.counter_ignored) or _in_context(doc, match.start(), rules.other_provider)):
                    found.setdefault(group, []).append(doc.exact(*match.span()))
    return found


def classify_text(text: str, rules: RuleSet) -> dict[str, Any]:
    """Classify one masked review. Pure function: same text and rules, same answer."""
    if not isinstance(text, str):
        raise TypeError("review text is not text")
    base = {"classification_status": UNMATCHED, "categories": [], "candidate_categories": [], "evidence": [],
            "reasons": [], "requires_review": False}
    doc = Normalized(text, rules.spelling)
    if not any(c.isalnum() for c in doc.text):
        return {**base, "reasons": ["empty_text"]}
    matches = _matches(doc, rules)
    counter = _counter_evidence(doc, rules)
    by_id = {rule.rule_id: rule for rule in rules.rules}
    negated_rules = {m["rule_id"] for m in matches if m["outcome"] == NEGATED}
    categories, candidates, reasons, contradicting = [], [], [], set()
    for category in rules.categories:
        mine = [m for m in matches if m["category"] == category]
        outcomes = {m["outcome"] for m in mine}
        supporting = {m["rule_id"] for m in mine if m["outcome"] == SUPPORTS}
        contested = {r for r in supporting if r in negated_rules or any(g in counter for g in by_id[r].contradicted_by)}
        if supporting - contested:
            categories.append(category)
        elif supporting:
            candidates.append(category)
            reasons.append(f"contradictory_evidence:{category}")
            contradicting |= {(g, category) for r in contested for g in by_id[r].contradicted_by if g in counter}
        elif WEAK in outcomes:
            candidates.append(category)
            reasons.append(f"generic_complaint_only:{category}")
        elif HYPOTHETICAL in outcomes:
            candidates.append(category)
            reasons.append(f"hypothetical_statement:{category}")
        else:
            reasons += sorted({f"{m['outcome']}:{category}" for m in mine})
    # Priority: a specific complaint explains a generic one in the same review.
    if categories:
        dropped = {r.split(":")[1] for r in reasons if r.startswith("generic_complaint_only:")}
        candidates = [c for c in candidates if c not in dropped]
        reasons = [r for r in reasons if not r.startswith("generic_complaint_only:")]
    status = CLASSIFIED if categories else AMBIGUOUS if candidates else UNMATCHED
    if status == UNMATCHED and not reasons:
        letters = [c for c in text if c.isalpha()]
        latin = sum(c.isascii() for c in letters)
        reasons = ["script_not_covered_by_rules"] if letters and latin < len(letters) / 2 else ["no_rule_matched"]
    evidence = [{k: v for k, v in m.items() if k != "_span"} for m in sorted(matches, key=lambda m: (m["_span"], m["rule_id"]))]
    evidence += [{"rule_id": f"COUNTER:{group}", "category": category, "strength": "strong", "outcome": "contradicts", "matched_phrase": phrase}
                 for group, category in sorted(contradicting) for phrase in counter[group]]
    return {**base, "classification_status": status, "categories": categories, "candidate_categories": candidates,
            "evidence": evidence, "reasons": reasons, "requires_review": bool(candidates)}
