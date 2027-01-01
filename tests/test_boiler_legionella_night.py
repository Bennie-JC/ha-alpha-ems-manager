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


def _plan_and_writes(coord, **write_kwargs):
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
            **write_kwargs,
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


def test_night_plan_unchanged_with_default_and_learned_legionella_thresholds() -> None:
    """Mode: off by default (defaults equal today's behaviour).

    A tracker attached to the coordinator, with default and with learned
    thresholds, leaves the executed night plan rows, reserve and writes equal
    to a coordinator without any tracker history.
    """
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )
    from custom_components.alpha_ems_manager.ems_runtime.legionella import (
        apply_learned_thresholds,
    )

    plain = _plan_and_writes(_coord({"sensor.tank": "45.0"}))
    assert float(plain[0].charge_ac_kwh.sum()) > 0.0
    learned_coord = _legionella_coord(None)
    tracker = LegionellaTracker()
    for day in (1, 8, 15):
        t0 = datetime(2026, 12, day, 3, tzinfo=UTC)
        for minute in range(0, 50, 5):
            tracker.observe(t0 + timedelta(minutes=minute), 62.0, 2000.0, None)
        for minute in (55, 70):
            tracker.observe(t0 + timedelta(minutes=minute), 45.0, 0.0, None)
    apply_learned_thresholds(tracker)
    assert tracker.min_peak_c is not None and tracker.min_peak_c < 61.0
    learned_coord.legionella_tracker = tracker
    for coord in (_legionella_coord(None), learned_coord):
        after = _plan_and_writes(coord)
        assert np.array_equal(plain[0].charge_ac_kwh, after[0].charge_ac_kwh)
        assert np.array_equal(plain[0].discharge_ac_kwh, after[0].discharge_ac_kwh)
        assert np.array_equal(plain[0].soc_kwh, after[0].soc_kwh)
        assert plain[0].emergency_floor_kwh == after[0].emergency_floor_kwh
        assert plain[0].physical_floor_kwh == after[0].physical_floor_kwh
        assert (plain[1].status, plain[2]) == (after[1].status, after[2])


def test_night_plan_unchanged_with_legionella_run_argument_absent_or_false() -> None:
    """Mode: off by default (#5458). No run open: the new argument changes nothing."""
    absent = _plan_and_writes(_coord({"sensor.tank": "45.0"}))
    explicit = _plan_and_writes(_coord({"sensor.tank": "45.0"}), legionella_run=False)
    (a, res_a, writes_a), (b, res_b, writes_b) = absent, explicit
    assert float(a.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(a.charge_ac_kwh, b.charge_ac_kwh)
    assert np.array_equal(a.discharge_ac_kwh, b.discharge_ac_kwh)
    assert np.array_equal(a.soc_kwh, b.soc_kwh)
    assert a.emergency_floor_kwh == b.emergency_floor_kwh
    assert a.physical_floor_kwh == b.physical_floor_kwh
    assert (res_a.status, res_a.detail) == (res_b.status, res_b.detail)
    assert writes_a == writes_b == 0
