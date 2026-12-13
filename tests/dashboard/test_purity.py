"""The dashboard package must stay importable without Home Assistant."""

from __future__ import annotations

import ast
from pathlib import Path

DASHBOARD_DIR = (
    Path(__file__).resolve().parents[2]
    / "custom_components"
    / "alpha_ems_manager"
    / "dashboard"
)


def _imported_modules(tree: ast.AST) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            found.append(node.module or "")
    return found


def test_dashboard_files_exist():
    assert {p.name for p in DASHBOARD_DIR.glob("*.py")} >= {
        "__init__.py",
        "generator.py",
        "profile_stub.py",
    }


def test_no_homeassistant_import():
    for path in DASHBOARD_DIR.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bad = [
            m
            for m in _imported_modules(tree)
            if m == "homeassistant" or m.startswith("homeassistant.")
        ]
        assert bad == [], path.name


def test_scan_catches_a_homeassistant_import():
    tree = ast.parse("from homeassistant.core import HomeAssistant")
    assert _imported_modules(tree) == ["homeassistant.core"]
