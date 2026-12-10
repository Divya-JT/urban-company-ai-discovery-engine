"""Speed only: skip a group of patterns when one combined pattern shows that none of them can match.

The rules, the engine and its results are unchanged. For each rule, ``p1|p2|...`` is searched once per review: if it
does not match, none of the rule's patterns can. Otherwise the original patterns run as before. Only public ``re``
features are used. Patterns that can't be combined safely (groups, flags, another shape) always run.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from pipeline.rule_classifier import RuleSet

NAME = "combined_pattern_per_rule_v1"
# How the engine wraps every pattern: whole words only. Sharing it is what makes the combined pattern fast.
_START, _END = r"(?<![^\W_])", r"(?![^\W_])"


def fingerprint() -> str:
    """Identifies this file; recorded as provenance, not part of the rules' identity."""
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def combine(patterns: tuple[re.Pattern[str], ...]) -> re.Pattern[str] | None:
    """A pattern that matches a text exactly when at least one of these does, or None when that isn't certain."""
    head, tail = _START + "(?:", ")" + _END
    inner = []
    for p in patterns:
        if not (p.pattern.startswith(head) and p.pattern.endswith(tail)) or p.groups or p.flags != re.UNICODE:
            return None
        inner.append(p.pattern[len(head):-len(tail)])
    if not inner:
        return None
    try:
        # Each part must be complete on its own; otherwise the brackets around it are not one enclosing group.
        for part in inner:
            re.compile(part)
        return re.compile(head + "|".join(inner) + tail)
    except re.error:
        return None


class _Gate:
    """Whether a rule can match the current text; worked out once per text."""

    __slots__ = ("_combined", "_open", "_text")

    def __init__(self, combined: re.Pattern[str]) -> None:
        self._combined, self._text, self._open = combined, None, False

    def open(self, text: str) -> bool:
        if text is not self._text:
            self._text, self._open = text, self._combined.search(text) is not None
        return self._open


class _Gated:
    """A pattern that runs only when its rule can match. Everything else is the original pattern."""

    __slots__ = ("_gate", "_pattern")

    def __init__(self, pattern: re.Pattern[str], gate: _Gate) -> None:
        self._pattern, self._gate = pattern, gate

    def finditer(self, text: str) -> Iterable[re.Match[str]]:
        return self._pattern.finditer(text) if self._gate.open(text) else ()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._pattern, name)


def _gated(patterns: tuple[re.Pattern[str], ...]) -> tuple[Any, ...]:
    combined = combine(patterns)
    if combined is None:
        return patterns
    gate = _Gate(combined)
    return tuple(_Gated(p, gate) for p in patterns)


def accelerate(rules: RuleSet) -> RuleSet:
    """The same rules with faster ``finditer``. Version, fingerprint, conditions and exclusions are the same objects."""
    return replace(
        rules, rules=tuple(replace(rule, patterns=_gated(rule.patterns)) for rule in rules.rules),
        counter_evidence={group: _gated(patterns) for group, patterns in rules.counter_evidence.items()},
    )
