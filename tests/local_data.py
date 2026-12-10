"""Tests that need private local data skip cleanly when it is absent.

The public repository contains no customer data: data/, withheld_evidence_ids.yaml and
classification_reviewed_assignments.csv are git-ignored (see README, "Data not included in this
repository"). Tests that read them are marked with requires_local_data(...) and are skipped, with the
missing path named in the reason, on a clean clone. Every other test runs everywhere.
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

PREPARED = "data/processed/prepared_evidence.jsonl"
PRIVACY_MANIFEST = "data/processed/privacy_exclusion_manifest.json"
GOLDEN_LABELS = "data/evaluation/golden_set_human_labels.csv"
HISTORICAL_GOLDEN_RUN = "data/evaluation/validation_runs/run_live_8740ea989d267813"
WITHHELD_IDS = "withheld_evidence_ids.yaml"
REVIEWED_ASSIGNMENTS = "classification_reviewed_assignments.csv"


def missing(*relative_paths: str) -> list[str]:
    return [path for path in relative_paths if not (ROOT / path).exists()]


def requires_local_data(*relative_paths: str) -> pytest.MarkDecorator:
    absent = missing(*relative_paths)
    return pytest.mark.skipif(
        bool(absent),
        reason=f"needs private local data not included in the public repository: {', '.join(absent)}",
    )
