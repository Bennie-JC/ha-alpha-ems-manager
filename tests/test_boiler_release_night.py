"""The gate-close release (#4907) never changes the battery plan.

Mode: off by default (option boiler_release_on_gate_close). The same synthetic
night problem gives the same battery rows and reserve before and after a gate
close with the option off (nothing written) and on (one boiler release).
"""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_boiler_write_site import LATER, NOW, _hass, _ro_cycle
from .test_investment_plan_unchanged import _night_problem, _wear

OPEN = {"permit_boiler": True, "boiler_device": "water_heater.synthetic"}


def _close(release_on: bool) -> list[float]:
    runner, hass = ems_runner.ShadowRunner(), _hass()
    opts = {**OPEN, "boiler_release_on_gate_close": release_on}
    _ro_cycle(runner, hass, NOW, options=opts)
    hass.services.async_call.reset_mock()
    _ro_cycle(runner, hass, LATER, options={**opts, "permit_boiler": False})
    return [c.args[2]["temperature"] for c in hass.services.async_call.mock_calls]


def _same_plan(release_on: bool) -> list[float]:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    writes = _close(release_on)
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    return writes


def test_option_off_gate_close_writes_nothing_and_plan_unchanged() -> None:
    assert _same_plan(False) == []


def test_option_on_gate_close_releases_once_and_plan_unchanged() -> None:
    assert _same_plan(True) == [45.0]


def _cycle_writes(options: dict) -> list[float]:
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _ro_cycle(runner, hass, NOW, options={**OPEN, **options})
    return [c.args[2]["temperature"] for c in hass.services.async_call.mock_calls]


def test_night_comfort_none_boiler_output_and_battery_rows_unchanged() -> None:
    """#5460: comfort_c None (no or derived comfort option) = pre-change output.

    The fixed expectation is the two-level result (boost -> t_max 60.0); the
    night problem's battery rows and reserve are unchanged around the cycles.
    """
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    assert _cycle_writes({}) == [60.0]
    assert _cycle_writes({"boiler_comfort_c": 52.5}) == [60.0]  # derived midpoint
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
