"""Suite-wide guard: tests must never create, delete or modify protected evidence.

data/ holds raw sources, prepared evidence, checkpoints, predictions,
diagnostics and evaluation runs; logs/ holds run logs. Every
test must use tmp_path instead. This fixture snapshots (size, mtime) of every
file before the session and fails the run if anything changed afterwards.
"""

from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROTECTED_DIRS = (ROOT / "data", ROOT / "logs")
# The retired LLM paths are tested only where their code (local only, not in the public repository)
# and their SDKs (requirements-legacy-llm.txt) are both present.
LLM_SDKS = (ROOT / "pipeline" / "llm_client.py").exists() and all(find_spec(name) for name in ("groq", "anthropic", "httpx", "dotenv"))
collect_ignore = [] if LLM_SDKS else [
    path.name for path in Path(__file__).parent.glob("test_*.py")
    if path.name != "test_rule_based.py" and any(word in path.read_text(encoding="utf-8") for word in (
        "llm_client", "run_full_corpus_classification", "run_golden_set_evaluation", "run_openai_batch", "provider_runtime",
        "anthropic_fakes", "reconcile_unknown_spend", "reconcile_scope"))
]


@pytest.fixture(autouse=True)
def _selected_provider(request, monkeypatch):
    """Select the provider a test module exercises, independent of config.yaml.

    A module sets ACTIVE_PROVIDER = "groq"; the others test the Anthropic path.
    """
    if not LLM_SDKS:
        return
    import pipeline.legacy_llm as legacy_llm
    import pipeline.llm_client as llm_client

    # The retired paths stay tested; tests/test_rule_based.py tests the lock itself.
    monkeypatch.setattr(legacy_llm, "legacy_llm_enabled", lambda path=None: True)
    provider = getattr(request.module, "ACTIVE_PROVIDER", "anthropic")
    monkeypatch.setattr(llm_client, "active_provider", lambda path=None: provider)
    # No test may ever pick up a real key from .env.
    monkeypatch.setattr(llm_client, "load_dotenv", lambda *args, **kwargs: False)


def _snapshot() -> dict[str, tuple[int, int]]:
    state: dict[str, tuple[int, int]] = {}
    for directory in PROTECTED_DIRS:
        if not directory.exists():
            continue
        for path in directory.rglob("*"):
            if path.is_file():
                stat = path.stat()
                state[str(path.relative_to(ROOT))] = (stat.st_size, stat.st_mtime_ns)
    return state


@pytest.fixture(scope="session", autouse=True)
def protected_artifacts_unchanged():
    before = _snapshot()
    yield
    after = _snapshot()
    created = sorted(set(after) - set(before))
    deleted = sorted(set(before) - set(after))
    modified = sorted(path for path in set(before) & set(after) if before[path] != after[path])
    problems = {"created": created, "deleted": deleted, "modified": modified}
    assert not any(problems.values()), f"Tests changed protected artifacts under data/ or logs/: {problems}"
