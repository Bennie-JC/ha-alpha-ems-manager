"""Recording boiler yield windows (#4905) never changes the executed plan.

Mode: shadow. The same synthetic night problem, default config, gives the same
battery rows, reserve and boiler writes with and without yield windows recorded.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_boiler_write_site import LATER, _attrs, _hass, _own_write_then, _ro_cycle
from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_and_without_yield_windows() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0
    _ro_cycle(runner, hass, LATER)
    assert runner.boiler_write.yield_windows_7d(LATER) == 1
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_boiler_writes_identical_with_and_without_yield_history() -> None:
    """A recorded history never changes what the boiler receives."""

    def writes(seed_history: bool) -> list[float]:
        runner, hass = ems_runner.ShadowRunner(), _hass()
        if seed_history:
            for d in (6, 3):
                runner.boiler_write.note_yield_open(LATER - timedelta(days=d))
        _own_write_then(hass, runner)
        _ro_cycle(runner, hass, LATER + timedelta(seconds=900))
        return [c.args[2]["temperature"] for c in hass.services.async_call.mock_calls]

    assert writes(False) == writes(True) == []
