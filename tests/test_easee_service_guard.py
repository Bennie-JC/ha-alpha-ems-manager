"""No module of the integration may name an Easee circuit or max-current service."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path("custom_components/alpha_ems_manager")
DENY = {
    "set_circuit_dynamic_limit",
    "set_circuit_max_limit",
    "set_circuit_offline_limit",
    "set_circuit_max_current",
    "set_circuit_offline_max_current",
    "set_charger_max_limit",
    "set_max_charger_current",
    "set_charger_max_current",
}
PATTERN = re.compile(r"^set_.*(circuit|max_limit|max_current)")


def _forbidden(source: str) -> list[str]:
    """String literals that name a forbidden service (comments are not parsed)."""
    return sorted(
        {
            n.value
            for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and (n.value in DENY or PATTERN.match(n.value))
        }
    )


def test_package_names_no_circuit_or_max_current_service():
    files = sorted(ROOT.rglob("*.py"))
    assert len(files) > 50, "the scan must really cover the package"
    assert any(p.name == "write_targets.py" for p in files)
    assert any(p.name == "easee_write.py" for p in files)
    hits = {
        str(p): found
        for p in files
        if (found := _forbidden(p.read_text(encoding="utf-8")))
    }
    assert hits == {}


@pytest.mark.parametrize("name", [*sorted(DENY), "set_circuit_anything"])
def test_a_copy_with_a_forbidden_literal_fails_the_scan(name):
    source = (ROOT / "easee_write.py").read_text("utf-8") + f"\nX = '{name}'\n"
    assert _forbidden(source) == [name]


@pytest.mark.parametrize(
    "literal", ["ev_max_current_a", "bad_max_current", "set_charger_dynamic_limit"]
)
def test_legitimate_literals_pass(literal):
    assert _forbidden(f"X = '{literal}'\n") == []


def test_comments_are_not_scanned():
    assert _forbidden("# set_circuit_max_limit\nX = 1\n") == []


def test_action_command_literal_only_in_the_two_reviewed_modules():
    """``action_command`` is allowed, but only where it is pinned."""
    hits = {
        p.name
        for p in ROOT.rglob("*.py")
        if "action_command"
        in {
            n.value
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        }
    }
    assert hits == {"easee_write.py", "write_targets.py"}
