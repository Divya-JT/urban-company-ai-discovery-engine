"""The agreed full-corpus scope, and whether a run really covers it. Read-only."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from pipeline.errors import LLMConfigurationError

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.yaml"
PROCESSED_DIR = ROOT / "data" / "processed"


def load_withheld(path: Path) -> frozenset[str]:
    """Evidence IDs that must never be classified. Anything unexpected is an error: an unreadable list protects nobody."""
    if not path.exists():
        raise LLMConfigurationError(
            f"The list of withheld records {path.name} is missing. It is private local data, excluded from the public repository "
            "(README: 'Data not included in this repository'); runs over the corpus cannot start without it.")
    try:
        values = yaml.safe_load(path.read_text(encoding="utf-8"))
        ids, count = values["evidence_ids"], values["count"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise LLMConfigurationError(f"The list of withheld records {path.name} is missing or invalid") from exc
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and re.fullmatch(r"ev_[0-9a-f]{32}", i) for i in ids):
        raise LLMConfigurationError(f"The list of withheld records {path.name} holds something that is not an Evidence ID")
    if type(count) is not int or len(ids) != count or len(set(ids)) != count:
        raise LLMConfigurationError(f"The list of withheld records {path.name} does not hold its stated number of different IDs")
    return frozenset(ids)


@dataclass(frozen=True)
class CorpusScope:
    date_window: tuple[str, str]
    supplement_dirs: tuple[str, ...]
    expected_eligible_records: int
    withheld: frozenset[str] = frozenset()

    @classmethod
    def from_config(cls, path: Path = CONFIG_PATH) -> "CorpusScope":
        try:
            values = (yaml.safe_load(path.read_text(encoding="utf-8")) or {})["corpus_scope"]
            start, end = (str(value) for value in values["date_window"])
            withheld = values["withheld_ids_file"] if path == CONFIG_PATH else values.get("withheld_ids_file")  # required in the real one
            return cls((start, end), tuple(str(d) for d in values.get("supplement_dirs") or ()),
                       int(values["expected_eligible_records"]), load_withheld(path.parent / str(withheld)) if withheld or path == CONFIG_PATH else frozenset())
        except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
            raise LLMConfigurationError("config.yaml corpus_scope is missing or invalid") from exc

    def problem(self, checkpoint: dict[str, Any]) -> str | None:
        """Why this checkpoint is NOT the agreed full corpus, or None when it is."""
        identity = checkpoint.get("run_identity") or {}
        if checkpoint.get("mode") != "live" or identity.get("mode") != "live":
            return "it is not a live run with a recorded identity"
        if checkpoint.get("only_evidence_ids_count") is not None:
            return f"it was restricted to {checkpoint['only_evidence_ids_count']} selected Evidence IDs"
        if list(checkpoint.get("date_window") or []) != list(self.date_window):
            return f"its date window is {checkpoint.get('date_window')}, not {list(self.date_window)}"
        eligible = int(checkpoint.get("eligible_record_count") or 0)
        if eligible != self.expected_eligible_records:
            return f"it covers {eligible:,} records, not {self.expected_eligible_records:,}"
        return None


def active_run_paths() -> tuple[Path, Path]:
    """(checkpoint, predictions) of the retired LLM provider/model's full-corpus folder."""
    from pipeline.llm_client import active_settings, output_folder_name  # needs the LLM SDKs

    settings = active_settings()
    folder = PROCESSED_DIR / output_folder_name(settings.provider, settings.model)
    return folder / "full_corpus_classification_checkpoint.json", folder / "full_corpus_classifications.jsonl"
