"""The battery standby day figures never reach the plan (night fixture)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "alpha_ems_manager"
_PLAN_PATH = [
    *sorted((ROOT / "ems" / "optimizer").rglob("*.py")),
    ROOT / "ems_runner.py",
    *sorted(ROOT.glob("*plan_builder*.py")),
    *sorted((ROOT / "ems").rglob("*plan_builder*.py")),
]


def test_plan_path_never_reads_battery_standby_fields() -> None:
    assert len(_PLAN_PATH) > 3
    for path in _PLAN_PATH:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"battery_standby_(kwh|eur|negative|unknown)", text), path


def test_night_standby_fields_do_not_change_the_row_of_a_problem() -> None:
    """Same night quarters: the standby fields are computed from history only."""
    from custom_components.alpha_ems_manager.coordinator import (
        _day_battery_standby_fields,
    )

    night = {
        f"0{h}:{m:02d}": {
            "raw_battery_command": False,
            "raw_battery_charge_kwh": 0.0,
            "raw_battery_discharge_kwh": 0.05,
            "price": 0.2,
        }
        for h in range(0, 6)
        for m in (0, 15, 30, 45)
    }
    sections = {"quarter_history": {"quarters": night}}
    before = repr(sections)
    fields = _day_battery_standby_fields(sections)
    assert repr(sections) == before  # the input is not touched
    assert fields["battery_standby_kwh"] == 0.0
    assert fields["battery_standby_negative_net_kwh"] < 0


def _night_problem(standby_rows):
    """Problem of a synthetic night (02:07) built through the real runner."""
    from datetime import datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner
    from tests.test_ems_shadow_runner import (
        CONFIG_FIELDS,
        TZ,
        _view,
    )

    night = datetime(2027, 1, 5, 2, 7, tzinfo=TZ)
    store = SimpleNamespace(rows=lambda: standby_rows, get_row=lambda d: None)
    coord = SimpleNamespace(
        config=SimpleNamespace(**CONFIG_FIELDS), finance_day_store=store
    )
    snapshot = ems_runner.snapshot_from_refresh(coord, night, _view())
    result = ems_runner.build_problem_inputs(snapshot)
    assert result.reason == "ok"
    return result.inputs.problem


def test_night_plan_is_identical_with_and_without_standby_row_fields() -> None:
    """Same Problem: same charge, discharge, hold rows, SoC and reserve."""
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    rows = [
        {
            "date": "2027-01-04",
            "battery_standby_kwh": 0.0,
            "battery_standby_eur": 0.0,
            "battery_standby_negative_net_kwh": -2.3,
            "battery_standby_unknown_quarters": 48,
            "battery_standby_unknown_kwh": 2.37,
            "battery_standby_unknown_reason": "no_flow_data",
        }
    ]
    without = _night_problem([])
    with_fields = _night_problem(rows)
    assert with_fields == without  # reserve (min SoC) and every input
    plan_a = solve_plan(without)
    plan_b = solve_plan(with_fields)
    assert plan_a.steps == plan_b.steps  # charge, discharge, binding (hold), SoC
    assert plan_a.end_soc_kwh == plan_b.end_soc_kwh
