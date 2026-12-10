"""Write-or-yield state machine for controlled devices."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.execution import ownership
from custom_components.alpha_ems_manager.ems.execution.ownership import (
    Decision,
    OwnershipState,
    decide,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
FOUR_H = timedelta(hours=4)


def test_external_change_yields():
    d, s = decide(OwnershipState(), 52, 44, NOW, FOUR_H, tolerance=0.5)
    assert d is Decision.YIELD
    assert s.yield_until == NOW + FOUR_H


def test_yield_holds_inside_window():
    _, s = decide(OwnershipState(), 52, 44, NOW, FOUR_H, tolerance=0.5)
    d, s2 = decide(s, 52, 52, NOW + timedelta(hours=3), FOUR_H, tolerance=0.5)
    assert d is Decision.YIELD
    assert s2 == s


def test_yield_expires():
    _, s = decide(OwnershipState(), 52, 44, NOW, FOUR_H, tolerance=0.5)
    d, s2 = decide(s, 52, 44, NOW + FOUR_H, FOUR_H, tolerance=0.5)
    assert d is Decision.WRITE
    assert s2.yield_until is None


def test_equal_read_writes():
    d, s = decide(OwnershipState(), 52, 52, NOW, FOUR_H, tolerance=0.5)
    assert d is Decision.WRITE
    assert s.yield_until is None


def test_nothing_written_writes():
    d, _ = decide(OwnershipState(), None, 44, NOW, FOUR_H, tolerance=0.5)
    assert d is Decision.WRITE


def test_tolerance_respected():
    d, _ = decide(OwnershipState(), 52, 52.2, NOW, FOUR_H, tolerance=0.5)
    assert d is Decision.WRITE
    d, _ = decide(OwnershipState(), 52, 52.6, NOW, FOUR_H, tolerance=0.5)
    assert d is Decision.YIELD


def test_negative_tolerance_rejected():
    with pytest.raises(ValueError, match="tolerance"):
        decide(OwnershipState(), 52, 52, NOW, FOUR_H, tolerance=-1)


def test_ownership_is_pure():
    tree = ast.parse(Path(ownership.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
