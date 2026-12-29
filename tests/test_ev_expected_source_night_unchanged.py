"""Night fixture for the expected-EV source kind (#4999).

Mode: shadow. The expected EV day sensors are display only: evaluating them
(connected, not connected, with a plan or a history) leaves the solved night
plan (charge, discharge, SoC rows and floors) identical.
"""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_ev_expected_source_kind import (
    EV_DAY,
    _coordinator,
    _pattern_days,
    _plan,
)
from .test_investment_plan_unchanged import _night_problem, _wear


def _solve():
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


def test_night_plan_identical_before_and_after_the_sensors_are_evaluated() -> None:
    before = _solve()
    assert float(before.charge_ac_kwh.sum()) > 0.0
    for reason, target in (
        ("charging", "car_limit"),
        ("charging", "override"),
        ("not_connected", "override"),
    ):
        c = _coordinator(
            plan=_plan(1), target_source=target, reason=reason, days=_pattern_days()
        )
        for sensor in EV_DAY.values():
            sensor.value_fn(c)
            sensor.attributes_fn(c)
    after = _solve()
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
