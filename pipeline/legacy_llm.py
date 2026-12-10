"""Lock of the retired LLM commands. Classification is local and rule-based.

The LLM modules are kept locally (not in the public repository) so that their history
stays readable and tested. Their live commands are refused unless config.yaml sets
``classification.allow_legacy_llm_runs: true``.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from pipeline.errors import LLMConfigurationError

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.yaml"


def legacy_llm_enabled(path: Path = CONFIG_PATH) -> bool:
    try:
        section = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("classification") or {}
        return section.get("allow_legacy_llm_runs") is True
    except (OSError, UnicodeError, yaml.YAMLError, AttributeError):
        return False


def require_legacy_llm_enabled() -> None:
    if not legacy_llm_enabled():
        raise LLMConfigurationError(
            "LLM runs are retired; classification is local. Use: python -m pipeline.run_rule_classification"
        )
