"""Finance layer isolation: no plan, optimizer, runner or HA service access."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parent.parent / "custom_components" / "alpha_ems_manager"

#: Finance-layer modules; later proposals add their modules here.
FINANCE_MODULES = (
    "ems_finance_day_store.py",
    "ems/insight/day_history.py",
    "ems/insight/finance_cells.py",
    "ems/insight/reference_scenarios.py",
    "ems/insight/six_figures.py",
    "ems_runtime/finance_backfill.py",
    "ems_runtime/finance_regime.py",
)
FORBIDDEN = ("ems.optimizer", "ems_runner", "ems_executor", "ems_bridge", "ems.plan")


def _imports(tree: ast.AST, rel: str) -> list[str]:
    depth = rel.count("/") + 1  # package level of the module's directory
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = (node.module or "").split(".") if node.module else []
            if node.level:
                parts = rel.split("/")[:-1]
                keep = parts[: len(parts) - (node.level - 1)]
                full = [*keep, *base]
                out.append(".".join(full))
                out += [".".join([*full, a.name]) for a in node.names]
            else:
                full = ".".join(base).removeprefix(
                    "custom_components.alpha_ems_manager."
                )
                out.append(full)
                out += [f"{full}.{a.name}" for a in node.names]
    del depth
    return out


def _violations(source: str, rel: str) -> list[str]:
    tree = ast.parse(source)
    bad = [
        name
        for name in _imports(tree, rel)
        if any(name == f or name.startswith(f + ".") for f in FORBIDDEN)
    ]
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "services":
            bad.append("services")
    return bad


@pytest.mark.parametrize("rel", FINANCE_MODULES)
def test_finance_module_is_isolated(rel: str) -> None:
    path = PKG / rel
    if not path.exists():
        pytest.skip(f"{rel} not present yet")
    assert _violations(path.read_text(), rel) == []


def test_guard_detects_violations() -> None:
    src = "from .ems.optimizer import model\\nimport x\\nhass.services.async_call(1)\\n"
    src = src.replace("\\n", "\n")
    assert _violations(src, "ems_finance_day_store.py") != []
    assert _violations("from ...ems_runner import X\n", "ems/insight/day_history.py")
    assert _violations("import json\n", "ems_finance_day_store.py") == []


def test_guard_rejects_bridge_import_in_finance_regime() -> None:
    assert _violations("from ..ems_bridge import X\n", "ems_runtime/finance_regime.py")
