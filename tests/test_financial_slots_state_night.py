"""Reading the financial slot state in the snapshot changes nothing (#5305)."""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_backup_reserve_writer import Driver, FakeHub, _fin
from .test_investment_plan_unchanged import _night_problem

# (reserve, target, soc, flags): a night with a charge ahead, then protected.
_STEPS = (
    (20.0, None, 60.0, {}),
    (20.0, 55.0, 55.5, {"charge_ahead": True, "protects_charge": False}),
    (20.0, 60.0, 55.5, {"charge_ahead": True, "protects_charge": False}),
    (20.0, 65.0, 50.0, {"charge_ahead": True, "protects_charge": True}),
    (20.0, 70.0, 45.0, {"charge_ahead": False, "protects_charge": False}),
    (20.0, None, 40.0, {"charge_ahead": False, "protects_charge": False}),
)


async def _replay(read_snapshot: bool):
    hub = FakeHub()
    driver = Driver(BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0))
    states = []
    for reserve, target, soc, flags in _STEPS:
        await _fin(driver, reserve, target, soc=soc, **flags)
        if read_snapshot:
            snap = driver.writer.snapshot()
            assert "financial_plan_slots" in snap
            assert snap["last_slot_released_no_night_charge"] is False
        states.append(
            (
                driver.writer.financial_hold_available,
                driver.writer.financial_writes_remaining,
            )
        )
    return list(hub.writes), states


async def test_reading_the_slot_state_leaves_writes_and_plan_unchanged() -> None:
    plan_before = build_and_solve(_night_problem(0.05))
    unread = await _replay(False)
    read = await _replay(True)
    assert unread[0], "the fixture must write something"
    assert unread == read
    plan_after = build_and_solve(_night_problem(0.05))
    assert float(plan_before.charge_ac_kwh.sum()) > 0.0
    for name in ("charge_ac_kwh", "discharge_ac_kwh", "soc_kwh"):
        assert np.array_equal(getattr(plan_before, name), getattr(plan_after, name))
    assert plan_before.emergency_floor_kwh == plan_after.emergency_floor_kwh
    assert plan_before.physical_floor_kwh == plan_after.physical_floor_kwh
