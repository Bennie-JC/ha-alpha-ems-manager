"""The release gate includes the three learned-data test modules."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from . import test_beta65_release_gate as gate

ROOT = Path(__file__).parents[1]
LEARNED_DATA_MODULES = (
    "tests/test_learned_data_guard.py",
    "tests/test_learned_data_upgrade.py",
    "tests/test_learned_data_in_use.py",
)


def _collected(paths: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", *paths],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_gate_list_includes_the_learned_data_modules() -> None:
    for path in (*LEARNED_DATA_MODULES, "tests/test_learned_data_release_gate.py"):
        assert path in gate.GATE_TESTS


@pytest.mark.parametrize("path", LEARNED_DATA_MODULES)
def test_each_learned_data_module_exists(path: str) -> None:
    assert (ROOT / path).is_file(), f"{path} is missing: learned-data gate is red"


def test_every_learned_data_module_is_collected() -> None:
    result = _collected(LEARNED_DATA_MODULES)
    assert result.returncode == 0, result.stdout + result.stderr
    for path in LEARNED_DATA_MODULES:
        assert f"{path}::" in result.stdout, path


def test_a_missing_module_is_detected() -> None:
    result = _collected(("tests/test_learned_data_renamed_away.py",))
    assert result.returncode != 0
