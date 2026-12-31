"""Guard: learners and KPIs read reconciled data, not raw rolling fields.

``planned_battery_kwh`` is the first row of whichever plan applied in a quarter
(``window_energy.py``), so summing it over a window re-counts replans. Window
energy goes through ``window_energy``. The legacy ``self_consumption_realized_eur``
is superseded by ``savings_vs_self_consumption``.

The scan is static (AST): a string key, attribute, name, keyword or parameter
spelled like the field. Only the allow-listed files may use it, each with a reason.
A new reader must use the helper or be added here with a written reason.
"""

# ruff: noqa: E501 (long allow-list reasons)
from __future__ import annotations

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "custom_components" / "alpha_ems_manager"

RAW_PLAN = "planned_battery_kwh"
LEGACY_SAVINGS = "self_consumption_realized_eur"

ALLOWED_RAW_PLAN = {
    "coordinator.py": "quarter writer (writes the field) and single-quarter dispatch target",
    "diagnostics.py": "display-only exposure and per-quarter unit table, no window sum",
    "sensor.py": "display-only per-quarter list on the plan sensor, no window sum",
    "ems_runtime/missed.py": "single-quarter read of one plan cell, not a window sum",
    "ems/insight/decision_row.py": "per-quarter cells fed into window_energy.QuarterEnergy",
    "ems/insight/negative_prices.py": "per-quarter cell fed into window_energy.QuarterEnergy",
    "ems/insight/practice_evidence.py": "per-trace cells fed into window_energy.QuarterEnergy",
    "ems/insight/plan_execution.py": "per-quarter trace field, gap per quarter, helper for windows",
    "ems/insight/evidence_sections.py": "per-quarter evidence rows of one trace, no window sum",
    "ems/insight/regret_ladder.py": "per-step input series and per-quarter cell extraction, no re-summed rolling window",
}
ALLOWED_LEGACY_SAVINGS = {
    "net_return.py": "compatibility reader of stored documents that carry the old field",
    "ems/insight/return_levels.py": "legacy fallback key list when the new field is absent",
    "sensor_provider.py": "only detects whether stored days still carry the legacy field",
}


def _uses(source: str, name: str) -> bool:
    """True when the code (not comments or docstrings) spells ``name``."""
    for node in ast.walk(ast.parse(source)):
        if (
            (isinstance(node, ast.Constant) and node.value == name)
            or (isinstance(node, ast.Attribute) and node.attr == name)
            or (isinstance(node, ast.Name) and node.id == name)
            or (isinstance(node, ast.keyword) and node.arg == name)
            or (isinstance(node, ast.arg) and node.arg == name)
        ):
            return True
    return False


def _offenders(name: str, allowed: dict[str, str], root: Path = PKG) -> list[str]:
    found = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel not in allowed and _uses(path.read_text(encoding="utf-8"), name):
            found.append(rel)
    return found


def test_only_allow_listed_files_read_the_raw_planned_battery_field():
    assert _offenders(RAW_PLAN, ALLOWED_RAW_PLAN) == []


def test_only_allow_listed_files_read_the_legacy_savings_field():
    assert _offenders(LEGACY_SAVINGS, ALLOWED_LEGACY_SAVINGS) == []


def test_allow_list_entries_exist_have_reasons_and_still_use_the_field():
    for name, allowed in (
        (RAW_PLAN, ALLOWED_RAW_PLAN),
        (LEGACY_SAVINGS, ALLOWED_LEGACY_SAVINGS),
    ):
        for rel, reason in allowed.items():
            assert len(reason) > 10, rel
            path = PKG / rel
            assert path.is_file(), rel
            assert _uses(path.read_text(encoding="utf-8"), name), (
                f"{rel} no longer reads {name}: drop it from the allow-list"
            )


def test_a_synthetic_learner_summing_the_raw_plan_over_a_window_is_flagged(tmp_path):
    (tmp_path / "learner_x.py").write_text(
        "def window_total(quarters):\n"
        "    return sum(q['planned_battery_kwh'] for q in quarters)\n"
    )
    (tmp_path / "learner_y.py").write_text(
        "def window_total(traces):\n"
        "    return sum(t.planned_battery_kwh for t in traces)\n"
    )
    assert _offenders(RAW_PLAN, ALLOWED_RAW_PLAN, tmp_path) == [
        "learner_x.py",
        "learner_y.py",
    ]


def test_a_synthetic_read_of_the_legacy_savings_field_is_flagged(tmp_path):
    (tmp_path / "kpi_x.py").write_text(
        "def kpi(day):\n    return day.get('self_consumption_realized_eur')\n"
    )
    (tmp_path / "kpi_y.py").write_text(
        "def kpi(day):\n    return day.self_consumption_realized_eur\n"
    )
    assert _offenders(LEGACY_SAVINGS, ALLOWED_LEGACY_SAVINGS, tmp_path) == [
        "kpi_x.py",
        "kpi_y.py",
    ]


def test_comments_and_docstrings_alone_are_not_flagged(tmp_path):
    (tmp_path / "doc_only.py").write_text(
        '"""Mentions planned_battery_kwh."""\n# self_consumption_realized_eur\n'
    )
    assert _offenders(RAW_PLAN, {}, tmp_path) == []
    assert _offenders(LEGACY_SAVINGS, {}, tmp_path) == []
