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


def _references_token(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        names = []
        if isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, ast.Attribute):
            names.append(node.attr)
        elif isinstance(node, ast.alias):
            names.append(node.name)
            if node.asname:
                names.append(node.asname)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.append(node.value)
        if any("_GATE_TOKEN" in n for n in names):
            return True
    return False


def _offenders(directory: Path) -> list[str]:
    return [
        path.name
        for path in sorted(directory.glob("*.py"))
        if path.name not in ALLOWED and _references_token(path.read_text())
    ]


def test_only_gate_references_the_token():
    assert _offenders(OUTAGE_DIR) == []


OFFENDING_SOURCES = {
    "name": "x = _GATE_TOKEN\n",
    "attribute": "import actuators\nx = actuators._GATE_TOKEN\n",
    "import_from": "from .actuators import _GATE_TOKEN\n",
    "import_as": "from .actuators import _GATE_TOKEN as t\n",
    "string": "x = '_GATE_TOKEN'\n",
}


@pytest.mark.parametrize("kind", sorted(OFFENDING_SOURCES))
def test_scan_flags_every_way_to_reference_the_token(tmp_path, kind):
    (tmp_path / "sneaky.py").write_text(OFFENDING_SOURCES[kind])
    (tmp_path / "clean.py").write_text("x = 1\n")
    assert _offenders(tmp_path) == ["sneaky.py"]


def test_scan_allows_gate_and_actuators(tmp_path):
    for name in ALLOWED:
        (tmp_path / name).write_text(OFFENDING_SOURCES["import_from"])
    assert _offenders(tmp_path) == []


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
