"""Mode: shadow. Saving and restoring the open EV run never touches the plan (#5036).

Session bookkeeping only: the open-run payload round trip leaves the solved
night plan, the SoC rows and the reserve floors exactly as they were.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.ev.sessions import (
    open_run_from_payload,
    open_run_to_payload,
    sessions_to_payload,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_before_and_after_the_open_run_round_trip() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    first = datetime(2026, 6, 3, 3, 0, tzinfo=UTC)
    samples = [(first + timedelta(minutes=15 * i), 2.6) for i in range(5)]
    payload = sessions_to_payload(
        [], open_run=open_run_to_payload(samples, [(first, 10.4)], first)
    )
    restored = open_run_from_payload(payload, 400, 3000)
    assert restored[0] == samples  # the round trip really ran
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0  # the fixture really charges
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
