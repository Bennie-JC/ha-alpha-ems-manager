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
