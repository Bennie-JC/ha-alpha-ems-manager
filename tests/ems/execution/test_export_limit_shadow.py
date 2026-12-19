"""Tests for the pure export-limit shadow decision."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.execution import export_limit_shadow as m
from custom_components.alpha_ems_manager.ems.execution.export_limit_shadow import (
    export_limit_decision,
)


@pytest.mark.parametrize(
    ("value", "surplus", "absorb", "limit", "reason"),
    [
        (-0.05, 3.0, False, True, m.REASON_LIMIT),
        (0.05, 3.0, False, False, m.REASON_EXPORT_PROFITABLE),
        (0.0, 3.0, False, False, m.REASON_EXPORT_PROFITABLE),
        (-0.05, 3.0, True, False, m.REASON_BATTERY_ABSORBS),
        (0.05, 3.0, True, False, m.REASON_BATTERY_ABSORBS),
        (-0.05, 0.0, False, False, m.REASON_NO_SURPLUS),
        (None, 3.0, False, False, m.REASON_UNKNOWN_INPUT),
        (-0.05, None, False, False, m.REASON_UNKNOWN_INPUT),
        (-0.05, 3.0, None, False, m.REASON_UNKNOWN_INPUT),
        (None, None, None, False, m.REASON_UNKNOWN_INPUT),
    ],
)
def test_decision(value, surplus, absorb, limit, reason):
    decision = export_limit_decision(value, surplus, absorb)
    assert decision.would_limit is limit
    assert decision.reason == reason


def test_module_has_no_ha_import_and_no_write():
    tree = ast.parse(Path(m.__file__).read_text())
    imported = [
        n.module if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (n.names if isinstance(n, ast.Import) else [n])
    ]
    assert not [i for i in imported if i and i.startswith("homeassistant")]
    calls = [
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    ]
    assert not [c for c in calls if "write" in c or "call" in c or "set" in c]
