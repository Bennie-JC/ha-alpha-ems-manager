"""The payback-window reasons never feed the battery plan (night fixture).

Mode: shadow. Diagnostics only: the same night problem gives the same battery
charge, discharge, hold rows and reserve with and without sealed days that carry
``incomplete_reasons`` and the ``payback_window`` block.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager.diagnostics import _payback_window_block
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.net_return import SealedDay
from tests.test_investment_plan_unchanged import _night_problem


def test_battery_plan_equal_with_and_without_incomplete_reasons() -> None:
    before = build_and_solve(_night_problem(0.05))
    day = SealedDay(
        "2027-01-02", 1.0, 0.0, -0.1, 0.0, 0.9, 96, 40.0, False, None,
        incomplete_reasons={"measurement_gap": 40.0},
    )  # fmt: skip
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(sealed_days=lambda: (day,))
        ),
        config=SimpleNamespace(battery_investment_date=None),
    )
    block = _payback_window_block(coord)
    assert block["days"][0]["reasons"] == {"measurement_gap": 40.0}
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
