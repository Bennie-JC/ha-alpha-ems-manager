"""Structure test: only gate.py builds an ApprovedAction; nobody else actuates."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.outage import gate

OUTAGE_DIR = Path(gate.__file__).parent
CONSTRUCTOR_ALLOWED = {"gate.py"}
# Methods that execute an action; only executors (actuators.py) define them
# and nothing under ems/outage/ may call them yet.
ACTUATOR_METHODS = {"apply", "restore"}


def _called_names(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                names.add(func.id)
            elif isinstance(func, ast.Attribute):
                names.add(func.attr)
    return names


def _aliases(tree: ast.AST) -> set[str]:
    """Names ApprovedAction is bound to via import-as."""
    found = {"ApprovedAction"}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.alias)
            and node.name == "ApprovedAction"
            and node.asname
        ):
            found.add(node.asname)
    return found


def _constructors(directory: Path) -> list[str]:
    out = []
    for path in sorted(directory.glob("*.py")):
        tree = ast.parse(path.read_text())
        if path.name not in CONSTRUCTOR_ALLOWED and _called_names(tree) & _aliases(
            tree
        ):
            out.append(path.name)
    return out


def _actuator_callers(directory: Path) -> list[str]:
    return [
        path.name
        for path in sorted(directory.glob("*.py"))
        if _called_names(ast.parse(path.read_text())) & ACTUATOR_METHODS
    ]


def test_only_gate_constructs_an_approved_action():
    assert _constructors(OUTAGE_DIR) == []


def test_gate_does_construct_one():
    tree = ast.parse((OUTAGE_DIR / "gate.py").read_text())
    assert "ApprovedAction" in _called_names(tree)


def test_scan_covers_actuators_module():
    assert (OUTAGE_DIR / "actuators.py").exists()
    assert "actuators.py" not in _constructors(OUTAGE_DIR)


def test_no_module_calls_an_actuator():
    assert _actuator_callers(OUTAGE_DIR) == []


OFFENDING = {
    "plain": "from .actuators import ApprovedAction\nx = ApprovedAction(1, 2, 3, 4)\n",
    "aliased": "from .actuators import ApprovedAction as A\nx = A(1, 2, 3, 4)\n",
    "attribute": "from . import actuators\nx = actuators.ApprovedAction(1, 2, 3, 4)\n",
}


@pytest.mark.parametrize("kind", sorted(OFFENDING))
@pytest.mark.parametrize("name", ["network_actuator.py", "actuators.py"])
def test_scan_flags_any_other_module_constructing(tmp_path, kind, name):
    (tmp_path / name).write_text(OFFENDING[kind])
    (tmp_path / "gate.py").write_text(OFFENDING["plain"])
    assert _constructors(tmp_path) == [name]


def test_scan_flags_an_actuator_call(tmp_path):
    (tmp_path / "sneaky.py").write_text("def f(ex, a):\n    return ex.apply(a)\n")
    (tmp_path / "clean.py").write_text("x = 1\n")
    assert _actuator_callers(tmp_path) == ["sneaky.py"]
