"""The release readiness document names only diagnostics keys that exist."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "alpha_ems_manager"
DOC = ROOT / "docs" / "ems-ng" / "RELEASE_READINESS.md"
README = ROOT / "docs" / "ems-ng" / "README.md"
SOURCES = (
    "diagnostics.py",
    "ems/insight/report.py",
    "ems/insight/ledger.py",
    "ems/planner/timing.py",
)
BLOCK_RE = re.compile(r"^```diagnostics-keys\n(.*?)^```", re.S | re.M)


def _literals() -> set[str]:
    found: set[str] = set()
    for rel in SOURCES:
        tree = ast.parse((PACKAGE / rel).read_text(encoding="utf-8"))
        found |= {
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        }
    return found


def _keys(text: str) -> list[str]:
    match = BLOCK_RE.search(text)
    assert match, "the document has no diagnostics-keys block"
    keys = [line.strip() for line in match.group(1).splitlines() if line.strip()]
    assert keys, "the diagnostics-keys block is empty"
    return keys


def _missing(text: str) -> list[str]:
    literals = _literals()
    return [key for key in _keys(text) if key not in literals]


def test_every_documented_key_exists_in_the_code():
    assert _missing(DOC.read_text(encoding="utf-8")) == []


def test_a_renamed_key_is_detected():
    text = DOC.read_text(encoding="utf-8")
    mutated = text.replace("\nweekly_ledger\n", "\nweekly_ledger_renamed\n", 1)
    assert mutated != text
    assert _missing(mutated) == ["weekly_ledger_renamed"]


def test_the_document_states_the_rules_and_eleven_gates():
    text = DOC.read_text(encoding="utf-8")
    assert len(re.findall(r"^### (?:[1-9]|1[01])\. ", text, re.M)) == 11
    assert text.count("- Result: pass / fail") == 11
    assert "default stays the legacy DP" in text
    assert "director's" in text
    assert "No live timings, ledger figures or installation" in text
    assert "2000 ms" in text and "proposal" in text
    assert "10 s" in text


@pytest.mark.parametrize("name", ["RELEASE_READINESS.md"])
def test_the_readme_links_the_document(name: str):
    assert name in README.read_text(encoding="utf-8")


VALIDATION_DOC = ROOT / "docs" / "ems-ng" / "RELEASE_VALIDATION_BETA63.md"
REPLAY_CMD = "python -m twin.replay_private_run"
PLAUSIBILITY_CMD = "python scripts/check_expectation_plausibility.py"
CITED_PATHS = (
    "experiments/twin/twin/replay_private_run.py",
    "scripts/check_expectation_plausibility.py",
)


def test_the_validation_document_names_both_commands_and_existing_paths():
    text = VALIDATION_DOC.read_text(encoding="utf-8")
    assert REPLAY_CMD in text
    assert PLAUSIBILITY_CMD in text
    for rel in CITED_PATHS:
        assert rel in text
        assert (ROOT / rel).is_file(), rel
    assert text.count("- Result: pass / fail") == 2
    assert text.count("- Date:") == 2
