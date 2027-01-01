"""Day-type terminal shadow (#5573): the night plan does not change.

Mode: shadow (option terminal_daytype_shadow, default off). A synthetic night is
planned with the outlook built with the option key absent, False and True: the
battery charge/discharge/hold rows and the reserve are identical.
"""

from __future__ import annotations

import dataclasses

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import (
    build_and_solve,
    terminal_from_outlook,
)

from .test_investment_plan_unchanged import _night_problem, _wear
from .test_terminal_daytype_shadow import _outlook


def _plan(outlook):
    night = _night_problem(_wear({}).eur_per_dc_kwh)
    terminal = terminal_from_outlook(
        outlook.import_prices,
        outlook.export_prices,
        outlook.expected_load_kwh,
        outlook.expected_surplus_kwh,
        night.battery,
    )
    return build_and_solve(dataclasses.replace(night, terminal=terminal))


def test_night_rows_and_reserve_identical_with_key_absent_false_true() -> None:
    absent = _plan(_outlook())
    off = _plan(_outlook(daytype_shadow=False))
    on_outlook = _outlook(daytype_shadow=True)
    assert on_outlook.shadow_import_prices is not None
    on = _plan(on_outlook)
    assert float(absent.charge_ac_kwh.sum()) > 0.0
    for other in (off, on):
        assert np.array_equal(absent.charge_ac_kwh, other.charge_ac_kwh)
        assert np.array_equal(absent.discharge_ac_kwh, other.discharge_ac_kwh)
        assert np.array_equal(absent.soc_kwh, other.soc_kwh)
        assert absent.emergency_floor_kwh == other.emergency_floor_kwh
        assert absent.physical_floor_kwh == other.physical_floor_kwh
