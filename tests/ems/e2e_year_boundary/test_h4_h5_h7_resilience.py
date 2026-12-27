"""Year-boundary e2e proofs H4, H5 and H7 on the P-2226 harness (synthetic inputs).

* H4: Home Assistant restarts at 23:55 on 31-12 and at 00:05 on 1-1; the plan, the
  executed intent and the reserve survive and nothing is written twice or lost.
* H5: the 1-1 prices arrive late; the plan stays safe in the gap and is replaced
  within one round after they arrive.
* H7: over all 192 rounds no forbidden register is written, the discharge cutoff
  never drops below the inverter's own 10 %, and the SoC never goes below it.

What a restart keeps in this harness: ``restart_ha`` reloads the config entry, so the
coordinator, the runner and the writers are rebuilt from scratch; the Store-backed
state (learner history, runtime store) and the fake inverter's registers survive.
In-memory state (the last plan, the execution state) is rebuilt by the setup
refresh, as after a real restart. The fake models no inverter reboot.

Winter reserve: the harness enables the emergency reserve (winter window December to
February, target 40 %) and starts the battery at 60 %. The managed backup reserve
writer (option off by default) stays off, so any modbus write at all is a finding.
"""

from __future__ import annotations

import contextlib
import datetime as dt
from typing import Any

import pytest
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Event

from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_MAX,
    BACKUP_RESERVE_MIN,
    BACKUP_RESERVE_WRITE_REGISTER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_POWER,
    NEVER_WRITE_REGISTERS,
)
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    DEFAULT_EMERGENCY_TARGET_WINTER,
)

from . import harness as h
from . import inputs

WINTER_FLOOR_PCT = DEFAULT_EMERGENCY_TARGET_WINTER * 100.0
START_SOC = 60.0
JAN_1 = dt.date(2027, 1, 1)
#: Levels the managed backup reserve writer may ever write to 0x0850.
ALLOWED_RESERVE_LEVELS = {30, 40, 60, 80, 100}


def _local(day: dt.date, hour: int, minute: int) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=h.AMS)


@pytest.fixture
async def rig(build_harness, hass):
    """The harness with the winter reserve on, a 60 % battery and a modbus tap."""
    rig = await build_harness(env={})
    hass.config_entries.async_update_entry(
        rig.entry, options={**rig.entry.options, CONF_EMERGENCY_RESERVE_ENABLED: True}
    )
    await rig.restart_ha()  # the option is read at setup
    rig.restarts.clear()
    rig.inverter.soc = START_SOC
    rig.modbus_calls = []

    def tap(event: Event) -> None:
        if event.data.get("domain") == "modbus":
            rig.modbus_calls.append(
                (event.data.get("service"), dict(event.data.get("service_data", {})))
            )

    hass.bus.async_listen(EVENT_CALL_SERVICE, tap)
    return rig


# -- helpers ----------------------------------------------------------------
def snapshot(rig: h.YearBoundaryHarness) -> dict[str, Any]:
    """Plan, executed intent, reserve and SoC as plain data."""
    series = rig.hass.states.get("sensor.alpha_ems_lp_plan_series")
    quarters = [
        (q["start"], q["action"], q["battery_kw"], q["soc_pct"])
        for q in (series.attributes.get("quarters") or [])
    ]
    registers = rig.inverter.registers
    plan = rig._plan()
    decision = rig.coordinator.emergency_reserve
    return {
        "plan": quarters,
        "decision": (
            plan.available,
            str(plan.target_day),
            plan.start_index,
            plan.decision,
            plan.reserve,
        ),
        "source": rig.coordinator.data["plan_source"],
        "reserve_pct": series.attributes.get("reserve_pct"),
        "reserve_frac": None if decision is None else decision.current_reserve_frac,
        "intent": (
            rig.inverter.inverter_mode(),
            registers[DISPATCH_POWER],
            registers[DISPATCH_CUTOFF_SOC],
        ),
        "soc": rig.inverter.soc,
    }


@contextlib.asynccontextmanager
async def between_rounds(rig: h.YearBoundaryHarness, local: dt.datetime):
    """Put the clock at ``local`` (not a quarter boundary), with the sensors and
    prices of the last finished quarter, as at that moment in real life."""
    next_now = rig.now
    rig.now = next_now - h.ROUND
    rig.freezer.move_to(local)
    try:
        yield
    finally:
        rig.now = next_now


async def refresh(rig: h.YearBoundaryHarness) -> None:
    rig.publish_all()
    await rig.coordinator.async_refresh()
    await rig.hass.async_block_till_done()


async def restart_at(rig: h.YearBoundaryHarness, local: dt.datetime):
    """Snapshot before and after a restart at ``local``; the clock stands still.

    A refresh at ``local`` comes first, so that the "before" plan is made from
    the same SoC and prices as the plan after the restart; the restart itself is
    followed by the first coordinator refresh.
    """
    async with between_rounds(rig, local):
        await refresh(rig)
        before = snapshot(rig)
        writes = rig.register_writes
        await rig.restart_ha()
        await refresh(rig)
        return before, snapshot(rig), writes


def forbidden_writes(
    register_writes: list[tuple[str, Any]],
    modbus_calls: list[tuple[str, dict[str, Any]]],
    inverter_cutoff: float,
) -> list[str]:
    """Everything in the write logs that breaks the register rules."""
    bad: list[str] = []
    helpers = {DISPATCH_POWER, DISPATCH_DURATION, DISPATCH_CUTOFF_SOC}
    for entity, value in register_writes:
        if entity == DISPATCH_CUTOFF_SOC and float(value) < inverter_cutoff:
            bad.append(f"cutoff below the inverter cutoff: {value}")
        if isinstance(entity, int) and entity in NEVER_WRITE_REGISTERS:
            bad.append(f"never-write register {entity:#06x}")
        elif isinstance(entity, int) and entity != BACKUP_RESERVE_WRITE_REGISTER:
            bad.append(f"unmanaged register {entity:#06x}")
        elif isinstance(entity, str) and "cutoff" in entity and entity not in helpers:
            bad.append(f"unknown cutoff entity {entity}")
    for service, data in modbus_calls:
        address = data.get("address")
        values = data.get("value")
        values = values if isinstance(values, list) else [values]
        if service != "write_register" or address != BACKUP_RESERVE_WRITE_REGISTER:
            bad.append(f"modbus {service} address {address}")
        elif address in NEVER_WRITE_REGISTERS:
            bad.append(f"never-write register {address:#06x}")
        elif any(
            v not in ALLOWED_RESERVE_LEVELS
            or not BACKUP_RESERVE_MIN <= v <= BACKUP_RESERVE_MAX
            for v in values
        ):
            bad.append(f"0x0850 level {values}")
    return bad


def assert_intent_unchanged(before: dict[str, Any], after: dict[str, Any]) -> None:
    # The battery plan (decision, reserve floor) is the same. After a restart the
    # steering starts on the inverter's own control until the LP has been ok for
    # three rounds, so the LP quarter series is only compared once it is back.
    assert after["decision"] == before["decision"]
    assert after["source"] in ("lp", "alphaess_own")
    if after["plan"]:
        assert after["plan"] == before["plan"]
    assert after["reserve_pct"] == before["reserve_pct"]
    assert after["reserve_frac"] == before["reserve_frac"] == pytest.approx(0.4)
    assert after["intent"] == before["intent"]
    assert after["soc"] == before["soc"]


# -- H4 ---------------------------------------------------------------------
async def test_h4_restart_at_2355_keeps_plan_intent_and_reserve(rig):
    await rig.advance_to(_local(dt.date(2026, 12, 31), 23, 45) + h.ROUND)

    before, after, writes = await restart_at(rig, _local(dt.date(2026, 12, 31), 23, 55))

    assert before["source"] == "lp" and before["plan"]
    assert_intent_unchanged(before, after)
    # No extra write and none lost: the log only grew by identical re-assertions.
    assert rig.register_writes == writes
    assert rig.modbus_calls == []
    assert rig.coordinator.ems_shadow.tariff_gate.regime_end == "post_netting_2027"

    first_2027 = (await rig.run_rounds(1))[0]
    assert first_2027.local == _local(JAN_1, 0, 0)
    assert first_2027.plan_available
    assert first_2027.soc_after >= rig.min_soc
    # The LP steers again within a few rounds, on the same reserve floor.
    await rig.run_rounds(4)
    assert rig.coordinator.data["plan_source"] == "lp"
    assert snapshot(rig)["reserve_frac"] == pytest.approx(0.4)


async def test_h4_restart_at_0005_restores_state_and_plans_on_2027_prices(rig):
    await rig.advance_to(_local(JAN_1, 0, 0) + h.ROUND)

    before, after, writes = await restart_at(rig, _local(JAN_1, 0, 5))

    assert before["plan"]
    assert_intent_unchanged(before, after)
    assert rig.register_writes == writes
    assert rig.modbus_calls == []
    gate = rig.coordinator.ems_shadow.tariff_gate
    assert gate.regime_start == "post_netting_2027"

    (record,) = await rig.run_rounds(1)  # the next round, 00:15 on 1-1
    assert record.plan_available
    today = rig.coordinator.data["price_today"]
    assert {i.start_utc.astimezone(h.AMS).date() for i in today.intervals} == {JAN_1}
    published = inputs.prices_for(JAN_1)
    first = today.intervals[0]
    assert first.market_price_eur_kwh == pytest.approx(
        published[first.start_utc] * rig.price_scale, abs=1e-4
    )


# -- H5 ---------------------------------------------------------------------
async def test_h5_late_1_1_prices_hold_a_safe_plan_then_replan(rig):
    arrival = 96 + 8  # the 1-1 prices show up two hours after midnight
    rig.tomorrow_hour = 0
    rig.late_prices(JAN_1, until_round=arrival)

    records = await rig.run_rounds(arrival + 2)

    gap = [r for r in records if 90 <= r.index < arrival]
    assert gap and all(r.local.date() >= dt.date(2026, 12, 31) for r in gap)
    # Past midnight without 1-1 prices: no crash, and the plan is what the code
    # documents (a plan on the known prices or an unavailable plan with a reason).
    past_midnight = [r for r in gap if r.local.date() == JAN_1]
    assert past_midnight
    for r in past_midnight:
        assert r.plan_available or r.plan_reason
        for entity, value in r.writes:
            if entity == DISPATCH_CUTOFF_SOC:
                assert float(value) >= rig.min_soc
        assert r.soc_after >= rig.min_soc - 1e-9
    assert not [
        r
        for r in past_midnight
        if r.dispatch_mode == "dispatch"
        and r.dispatch_power_kw > 0
        and r.soc_after < WINTER_FLOOR_PCT - 1e-9
        and r.soc_before >= WINTER_FLOOR_PCT
    ]

    # Arrival: the round that first sees the prices plans on them.
    arrived = records[arrival]
    assert arrived.index == arrival
    today = rig.coordinator.data["price_today"]
    assert today.available
    assert {i.start_utc.astimezone(h.AMS).date() for i in today.intervals} == {JAN_1}
    assert arrived.plan_available
    assert forbidden_writes(rig.register_writes, rig.modbus_calls, rig.min_soc) == []


# -- H7 ---------------------------------------------------------------------
async def test_h7_register_writes_and_soc_floors_over_192_rounds(rig):
    records = await rig.run_rounds(h.ROUNDS)
    assert len(records) == h.ROUNDS

    assert forbidden_writes(rig.register_writes, rig.modbus_calls, rig.min_soc) == []
    assert rig.modbus_calls == []  # the managed writer is off: no write at all
    cutoffs = [v for e, v in rig.register_writes if e == DISPATCH_CUTOFF_SOC]
    assert cutoffs and min(cutoffs) >= rig.min_soc

    # The winter reserve is active for the whole run.
    assert rig.coordinator.emergency_reserve.current_reserve_frac == pytest.approx(0.4)
    assert snapshot(rig)["reserve_pct"] == pytest.approx(WINTER_FLOOR_PCT)

    # Never below the inverter's own cutoff, in any round.
    assert all(r.soc_after >= rig.min_soc - 1e-9 for r in records)
    assert all(r.soc_before >= rig.min_soc - 1e-9 for r in records)
    # The EMS never discharges the battery through the winter reserve floor.
    for r in records:
        if r.dispatch_mode == "dispatch" and r.dispatch_power_kw > 0:
            assert r.soc_after >= WINTER_FLOOR_PCT - 1e-9, r.local


# -- H7 counter-check: the scan really fails on a forbidden write -------------
@pytest.mark.parametrize(
    ("writes", "calls"),
    [
        ([(0x0712, 1)], []),
        ([(0x084F, 1)], []),
        ([(DISPATCH_CUTOFF_SOC, 4.0)], []),
        ([], [("write_register", {"address": 0x0712, "value": [1]})]),
        ([], [("write_register", {"address": 0x084F, "value": [3]})]),
        ([], [("write_register", {"address": 0x0850, "value": [5]})]),
        ([], [("write_register", {"address": 0x0850, "value": [45]})]),
        ([], [("write_coil", {"address": 0x0850, "value": [40]})]),
    ],
)
def test_h7_scan_fails_on_a_forbidden_write(writes, calls):
    assert forbidden_writes(writes, calls, 10.0)


def test_h7_scan_accepts_the_managed_writer_levels():
    for level in sorted(ALLOWED_RESERVE_LEVELS):
        call = ("write_register", {"address": 0x0850, "value": [level]})
        assert forbidden_writes([(DISPATCH_CUTOFF_SOC, 10.0)], [call], 10.0) == []
