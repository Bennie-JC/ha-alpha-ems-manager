"""The display_action attributes (#5021) never change the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery rows
and reserve floors with and without the display-only ``display_action`` and
``display_reason`` attributes on the decision view.
"""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_effective_hold_sensors import (
    T0,
    _frozen_hold_not_executable,
)
from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_and_without_display_attributes(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda _c: (None, 41.0)
    )
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))

    held = _frozen_hold_not_executable(45.0, 45.2)
    unheld = _frozen_hold_not_executable(None, 45.2)
    with_attrs = sensor_module._decision_display(held, held.current_quarter_decision())
    without = sensor_module._decision_display(unheld, unheld.current_quarter_decision())
    assert with_attrs["display_action"] == "hold"
    assert "display_action" not in without
    assert with_attrs["action"] == without["action"] == "self_consume"
    assert with_attrs["reason"] == without["reason"] == HOLD_NOT_EXECUTABLE
    assert T0 == held.current_quarter_decision().start

    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
