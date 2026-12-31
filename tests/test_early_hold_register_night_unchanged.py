"""Mode: shadow. The early-stop hold register never touches the plan (#5126).

Recording ``planned_end``/``early_end_missed_eur`` and the per-day
``minutes_below_reserve`` leaves the solved night plan, the issued plan rows,
the reserve floors and the inverter writes exactly as they were.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_hold_settlement_capture import (
    DAY,
    T0,
    T1,
    _real_store,
    _rig,
    _round,
)
from tests.test_investment_plan_unchanged import _night_problem, _wear


def _run_rounds(runner, coord, inputs, outcome) -> None:
    coord.current_soc_percent = 30.0
    coord.data = {
        "battery_plan": SimpleNamespace(
            reserve=SimpleNamespace(
                effective_min_soc_percent=15.0, write_floor_percent=40.0
            )
        )
    }
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0 + timedelta(minutes=5))
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)


def _rows(outcome):
    return [
        (r.start, r.action, r.battery_kwh, r.grid_authorised_kwh, r.not_executable)
        for r in plan_to_quarter_rows(outcome.plan, T0)
    ]


@pytest.mark.parametrize("recording", [False, True])
async def test_night_plan_and_rows_identical_with_the_register_on_and_off(
    hass: HomeAssistant, monkeypatch, recording
) -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    store = await _real_store(hass)
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    if not recording:
        monkeypatch.setattr(
            ems_runner.ShadowRunner, "_track_floor_minutes", lambda *a: None
        )
        monkeypatch.setattr(
            ems_runner.ShadowRunner, "_hold_capture_planned_end", lambda *a: None
        )
    # Same battery rows as the discharge round leaves them (step 0 is rewritten by
    # _round itself); compare the tail rows and the reserve the round must not touch.
    steps_before = list(outcome.plan.steps[1:])
    rows_before = _rows(outcome)[1:]
    _run_rounds(runner, coord, inputs, outcome)
    assert list(outcome.plan.steps[1:]) == steps_before
    rows = _rows(outcome)
    assert rows[1:] == rows_before
    coord.hass.services.async_call.assert_not_called()
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0  # the fixture really charges
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    row = store.get_row(DAY)
    assert (row.get("minutes_below_reserve") is not None) is recording
    assert ("planned_end" in row["holds"][0]) and (
        (row["holds"][0]["planned_end"] is not None) is recording
    )
