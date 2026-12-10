"""Shadow curtailment never reaches an inverter: static check of the modules."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "alpha_ems_manager"
FILES = [
    ROOT / "ems" / "insight" / "missed.py",
    ROOT / "ems" / "insight" / "report.py",
    ROOT / "ems_insight_inputs.py",
    ROOT / "ems_runtime" / "missed.py",
]
FORBIDDEN_MODULES = {"dispatch", "alphaess_adapter", "control"}
FORBIDDEN_NAMES = {"_async_dispatch", "_async_send_locked", "async_call"}


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_import_or_call_path_to_the_inverter(path: Path) -> None:
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = {a.name.split(".")[-1] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods = set((node.module or "").split(".")) | {a.name for a in node.names}
        else:
            mods = set()
        assert not mods & FORBIDDEN_MODULES, (path.name, mods)
        if isinstance(node, ast.Name):
            assert node.id not in FORBIDDEN_NAMES
        if isinstance(node, ast.Attribute):
            assert node.attr not in FORBIDDEN_NAMES
