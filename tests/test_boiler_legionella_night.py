"""The legionella deadline step never changes the executed plan or writes.

Mode: shadow (no runtime change). With the default configuration (boiler
planning off) the same synthetic night problem gives the same battery rows,
reserve and boiler writes whether or not a legionella deadline is due.
Device behaviour needs the one-shot hardware check (P-2431).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.boiler_write import (
    SKIPPED,
    BoilerWriteState,
    async_write_boiler_setpoint,
)
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_ems_bridge_boiler import T0, _coord, _legionella_coord
from tests.test_investment_plan_unchanged import _night_problem, _wear


def _plan_and_writes(coord):
    boiler = r.boiler_from_options(coord, {}, now=T0)  # default configuration
    assert boiler is None
    plan = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    res = asyncio.run(
        async_write_boiler_setpoint(
            hass,
            None,
            {},
            control_mode=CONTROL_MODE_ACTIVE,
            ownership=Decision.WRITE,
            state=BoilerWriteState(),
            now=T0,
            base_c=45.0,
        )
    )
    return plan, res, hass.services.async_call.await_count


def test_night_plan_identical_with_and_without_the_legionella_deadline() -> None:
    plain = _plan_and_writes(_coord({"sensor.tank": "45.0"}))
    due = _plan_and_writes(_legionella_coord(T0 + timedelta(days=-6, hours=12)))
    (before, res_a, writes_a), (after, res_b, writes_b) = plain, due
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    assert (res_a.status, res_a.detail) == (res_b.status, res_b.detail)
    assert res_b.status == SKIPPED
    assert writes_a == writes_b == 0
