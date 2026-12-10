"""Purity guard for every ``ems/forecast/weather*.py`` module."""

from __future__ import annotations

import ast
from pathlib import Path

FORECAST_DIR = (
    Path(__file__).resolve().parents[3]
    / "custom_components"
    / "alpha_ems_manager"
    / "ems"
    / "forecast"
)
FORBIDDEN_IMPORTS = {"homeassistant", "custom_components", "asyncio", "requests"}
FORBIDDEN_CALLS = {"now", "utcnow", "open"}


def _violations(path: Path) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] if node.level == 0 else []
        else:
            names = []
        for name in names:
            if name.split(".")[0] in FORBIDDEN_IMPORTS:
                found.append(f"{path.name}: import {name}")
        if isinstance(node, ast.Call):
            func = node.func
            called = (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, "id", "")
            )
            if called in FORBIDDEN_CALLS:
                found.append(f"{path.name}: call {called}()")
    return found


def test_weather_modules_are_pure():
    files = sorted(FORECAST_DIR.glob("weather*.py"))
    assert files, "no weather modules found"
    assert [v for path in files for v in _violations(path)] == []
