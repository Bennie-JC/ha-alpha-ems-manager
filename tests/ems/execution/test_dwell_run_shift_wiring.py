"""Every caller of the row translation passes ``dwell_run_shift`` (#4577).

A caller that omits the option publishes rows that differ from the executed
rows once the option is on. The scan covers the whole package.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[3] / "custom_components/alpha_ems_manager"
GUARDED = {"plan_to_quarter_rows", "lp_series_rows", "charge_ceiling_report"}
# The raw LP rows: ``plan_to_quarter_rows(..., smooth_battery_states=False)``.
RAW_ALLOWED = {
    ("diagnostics.py", "_dwell_smoothing_block"),
    ("diagnostics.py", "_plan_residual_explain_block"),
}


def _name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_raw(call: ast.Call) -> bool:
    return any(
        kw.arg == "smooth_battery_states"
        and isinstance(kw.value, ast.Constant)
        and kw.value.value is False
        for kw in call.keywords
    )


def violations(source: str, filename: str) -> list[str]:
    """Calls of a guarded function without ``dwell_run_shift``."""
    tree = ast.parse(source)
    found: list[str] = []

    def walk(node: ast.AST, scope: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = (
                child.name
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
                else scope
            )
            if isinstance(child, ast.Call) and _name(child.func) in GUARDED:
                name = _name(child.func)
                has = any(kw.arg == "dwell_run_shift" for kw in child.keywords)
                raw = (
                    name == "plan_to_quarter_rows"
                    and _is_raw(child)
                    and (filename, scope) in RAW_ALLOWED
                )
                if not has and not raw:
                    found.append(f"{filename}:{child.lineno} {name} in {scope}")
            walk(child, inner)

    walk(tree, "<module>")
    return found


def _package_violations() -> list[str]:
    out: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        out += violations(path.read_text(encoding="utf-8"), path.name)
    return out


def test_every_caller_passes_dwell_run_shift():
    assert _package_violations() == []


def test_the_guard_sees_the_display_call_sites():
    """The guard scans coordinator, sensor and the plan view, not only the runner."""
    seen: set[str] = set()
    for name in ("coordinator.py", "sensor.py", "ems_plan_view.py", "ems_runner.py"):
        tree = ast.parse((PACKAGE / name).read_text(encoding="utf-8"))
        if any(
            isinstance(n, ast.Call) and _name(n.func) in GUARDED for n in ast.walk(tree)
        ):
            seen.add(name)
    assert seen == {"coordinator.py", "sensor.py", "ems_plan_view.py", "ems_runner.py"}


def test_an_unwired_copy_turns_the_guard_red():
    for name in ("coordinator.py", "sensor.py", "ems_plan_view.py"):
        source = (PACKAGE / name).read_text(encoding="utf-8")
        assert violations(source, name) == []
        assert "dwell_run_shift=" in source
        unwired = source.replace("dwell_run_shift=", "unrelated_option=")
        assert violations(unwired, name), name


def test_only_the_literal_raw_call_in_a_named_function_is_exempt():
    raw = "def f():\n    plan_to_quarter_rows(p, a, g, smooth_battery_states=False)\n"
    assert violations(raw, "diagnostics.py") == [
        "diagnostics.py:2 plan_to_quarter_rows in f"
    ]
    named = raw.replace("def f", "def _dwell_smoothing_block")
    assert violations(named, "diagnostics.py") == []
    positional = (
        "def _dwell_smoothing_block():\n    plan_to_quarter_rows(p, a, g, False)\n"
    )
    assert violations(positional, "diagnostics.py")
    assert violations("lp_series_rows(v, l, True)", "x.py")
    assert violations("charge_ceiling_report(v, c)", "x.py")
    assert not violations("lp_series_rows(v, l, True, dwell_run_shift=d)", "x.py")
