"""The solver smoke script solves the synthetic LP and fails when infeasible."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("highspy")

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "highspy_smoke.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_default_case_is_ok_and_prints_json() -> None:
    proc = _run()
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["ok"] is True
    assert report["steps"] == 192
    assert report["solve_ms"] >= 0
    assert report["platform"]
    assert report["highspy_version"]


def test_infeasible_option_exits_non_zero() -> None:
    proc = _run("--infeasible")
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["ok"] is False


def test_script_does_not_import_homeassistant() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")
    assert not [m for m in modules if m.split(".")[0] == "homeassistant"]
