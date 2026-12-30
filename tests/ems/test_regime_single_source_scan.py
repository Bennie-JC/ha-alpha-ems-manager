"""AST scan: the tariff regime has one source (``ems.tariffs.gate.regime_of``).

Flags a read of ``.netting_ends``, a use or import of ``netting_active_at``, an
import of ``NETTING_END`` and a year-number regime comparison (``<x>.year``
against an int >= 2026, or a ``date(2027, ...)`` operand) in the planner-side
packages. A module may do so only when listed in ``ALLOWED_REGIME_READERS``
with a justification; a listed module that no longer matches fails too.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "custom_components" / "alpha_ems_manager"
SCAN_DIRS = ("ems/insight", "ems/tariffs", "ems/optimizer")
SCAN_FILES = ("ems_runner.py", "ems_bridge.py")

ALLOWED_REGIME_READERS: dict[str, str] = {
    "ems/tariffs/rules.py": "defines the rule set, netting_ends and netting_active_at",
    "ems/tariffs/gate.py": "public regime_of and its private twin _regime",
    "ems/tariffs/__init__.py": "re-exports netting_active_at as public API",
    "ems/tariffs/from_options.py": "builds priced options from the rules switch date",
    "ems/tariffs/assessment.py": "assesses the rule set per period",
    "ems/tariffs/rule_status.py": "reports the status of the netting rule",
    "ems/insight/day_history.py": "_calendar_regime, week spans (pinned to gate)",
    "ems/insight/battery_flow_allocation.py": "_regime per quarter (pinned to gate)",
    "ems/insight/achievable_power.py": "netting-dependent achievable power",
    "ems_runner.py": "_netting_context LP netting flags (agreement is pinned)",
}


def _files() -> list[Path]:
    out: list[Path] = []
    for d in SCAN_DIRS:
        out += sorted((ROOT / d).rglob("*.py"))
    out += [ROOT / f for f in SCAN_FILES]
    return out


def _is_year_attr(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "year"


def _is_year_const(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
        and node.value >= 2026
    )


def _is_date_ctor(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Call) and node.args):
        return False
    f = node.func
    name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
    first = node.args[0]
    return (
        name in {"date", "datetime"}
        and isinstance(first, ast.Constant)
        and first.value == 2027
    )


def findings(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Attribute) and node.attr == "netting_ends":
            found.append(f"{line}: .netting_ends read")
        elif (isinstance(node, ast.Name) and node.id == "netting_active_at") or (
            isinstance(node, ast.Attribute) and node.attr == "netting_active_at"
        ):
            found.append(f"{line}: netting_active_at use")
        elif isinstance(node, (ast.ImportFrom, ast.Import)):
            for a in node.names:
                if a.name.split(".")[-1] == "netting_active_at":
                    found.append(f"{line}: netting_active_at import")
                if a.name.split(".")[-1] == "NETTING_END":
                    found.append(f"{line}: NETTING_END import")
        elif isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            if any(_is_date_ctor(s) for s in sides):
                found.append(f"{line}: comparison with a 2027 date constructor")
            elif any(_is_year_attr(s) for s in sides) and any(
                _is_year_const(s) for s in sides
            ):
                found.append(f"{line}: .year compared with a year number")
    return found


def _scan() -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for path in _files():
        hits = findings(ast.parse(path.read_text(encoding="utf-8")))
        if hits:
            result[path.relative_to(ROOT).as_posix()] = hits
    return result


def test_no_unlisted_regime_reader() -> None:
    stray = {m: h for m, h in _scan().items() if m not in ALLOWED_REGIME_READERS}
    assert not stray, (
        "Regime must come from ems.tariffs.gate.regime_of; add a justified "
        f"ALLOWED_REGIME_READERS entry only if unavoidable: {stray}"
    )


def test_every_allowed_reader_has_a_justification() -> None:
    for module, why in ALLOWED_REGIME_READERS.items():
        assert why.strip(), module


def test_no_stale_allowed_reader() -> None:
    scanned = _scan()
    stale = [m for m in ALLOWED_REGIME_READERS if m not in scanned]
    assert not stale, f"allow-list entries that no longer match: {stale}"


def test_scan_flags_each_pattern() -> None:
    samples = [
        "x = rules.netting_ends",
        "from a import netting_active_at",
        "netting_active_at(d, r)",
        "from a import NETTING_END",
        "if d.year == 2027: pass",
        "if 2026 < d.year: pass",
        "if d >= date(2027, 1, 1): pass",
        "if d < datetime.date(2027, 1, 1): pass",
    ]
    for src in samples:
        assert findings(ast.parse(src)), src
    clean = ["if d.year == 1: pass", "x = regime_of(d)", "if d >= other: pass"]
    for src in clean:
        assert not findings(ast.parse(src)), src
