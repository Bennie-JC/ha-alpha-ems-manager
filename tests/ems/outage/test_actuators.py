"""Tests for the actuator protocol, ApprovedAction and the dry-run executor."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.outage import actuators
from custom_components.alpha_ems_manager.ems.outage.actuators import (
    ActionResult,
    Actuator,
    ApprovedAction,
    DryRunExecutor,
)

OUTAGE_DIR = Path(actuators.__file__).parent
ALLOWED = {"actuators.py", "gate.py"}


def _approved(**kw) -> ApprovedAction:
    base = {
        "target_id": "switch.boiler",
        "action": "turn_off",
        "value": None,
        "reason": "outage: shed",
    }
    base.update(kw)
    return ApprovedAction(token=actuators._GATE_TOKEN, **base)


def test_constructing_without_token_raises():
    with pytest.raises(PermissionError):
        ApprovedAction("switch.boiler", "turn_off", None, "why")


def test_constructing_with_wrong_token_raises():
    with pytest.raises(PermissionError):
        ApprovedAction("a", "b", 1, "c", token=object())


def test_approved_action_is_frozen():
    action = _approved()
    with pytest.raises(dataclasses.FrozenInstanceError):
        action.value = 5  # type: ignore[misc]


def test_only_gate_references_the_token():
    offenders = []
    for path in sorted(OUTAGE_DIR.glob("*.py")):
        if path.name in ALLOWED:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Name):
                names.append(node.id)
            elif isinstance(node, ast.Attribute):
                names.append(node.attr)
            elif isinstance(node, ast.alias):
                names.append(node.name)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.append(node.value)
            if any("_GATE_TOKEN" in n for n in names):
                offenders.append(path.name)
    assert offenders == []


def test_ast_check_detects_a_reference():
    tree = ast.parse("from .actuators import _GATE_TOKEN")
    assert any(
        isinstance(n, ast.alias) and n.name == "_GATE_TOKEN" for n in ast.walk(tree)
    )


def test_dry_run_records_every_action_with_reason():
    ex = DryRunExecutor()
    a1 = _approved(reason="r1")
    a2 = _approved(target_id="number.ev", action="set_value", value=6, reason="r2")
    r1, r2 = ex.apply(a1), ex.apply(a2)
    assert ex.applied == [a1, a2]
    assert [a.reason for a in ex.applied] == ["r1", "r2"]
    assert r1 == r2 == ActionResult(ok=True, dry_run=True, error=None)


def test_dry_run_restore_is_recorded_separately():
    ex = DryRunExecutor()
    action = _approved()
    result = ex.restore(action)
    assert ex.restored == [action]
    assert ex.applied == []
    assert result.dry_run is True and result.ok is True


def test_dry_run_satisfies_protocol_and_imports_no_ha():
    assert isinstance(DryRunExecutor(), Actuator)
    src = Path(actuators.__file__).read_text()
    assert "homeassistant" not in src
