"""Year-boundary e2e proofs H4, H5 and H7 on the P-2226 harness (synthetic inputs).

* H4: Home Assistant restarts at 23:55 on 31-12 and at 00:05 on 1-1; the plan, the
  executed intent and the reserve survive and nothing is written twice or lost.
* H5: the 1-1 prices arrive late; the plan stays safe in the gap and is replaced
  within one round after they arrive.
* H7: over all 192 rounds no forbidden register is written, 0x0850 is written only by
  the managed backup reserve writer, the discharge cutoff never drops below the
  inverter's own 10 %, and the SoC never goes below the winter reserve floor while
  it is active (nor below 10 % at any time).

What a restart keeps in this harness: ``restart_ha`` reloads the config entry, so the
coordinator, the runner and the writers are rebuilt from scratch; the Store-backed
state (learner history, runtime store) and the fake inverter's registers survive.
In-memory state (the last plan, the execution state) is rebuilt by the setup
refresh, as after a real restart. The fake models no inverter reboot.

Winter reserve: the harness enables the emergency reserve (winter window December to
February, target 40 %) and starts the battery at 42 %, just above the floor, so the
run comes within a few points of it (the writer's financial raises hold the battery
at its SoC, so a battery started high never comes down to 40 %). The reserve is
carried by the inverter guard (docs/en/emergency-reserve.md, "The reserve guard"):
the option "Managed backup reserve" is switched on, so the real writer
(``backup_reserve.py``) writes the resolved level to 0x0850 through
``modbus.write_register`` and reads it back through the real ``HubHoldingReader``.
Both run against :class:`FakeModbusHub`. The fake inverter is given the real
inverter's floors (an assumption of the model, as in the docs; see
:func:`guard_backup_reserve`): in self-consumption the house is not served from the
battery below the 0x0850 level or the inverter's own cutoff, and the dispatch cutoff
register only limits a discharge dispatch. A discharge dispatch is NOT limited by
the reserve, so an EMS discharge through the floor would still show up in the SoC.

Without that option (the default) this release writes no EMS floor hold (D-0387: no
dispatch mode is proven emergency-power-safe), so nothing stops the house load from
draining the battery below the reserve in self-consumption; that is reported with
the change, not asserted here.

The writer's read-back settle wait (2 s of loop time) is set to 0: the harness
clock is frozen, so a real ``asyncio.sleep`` would never wake.
"""

from __future__ import annotations

import contextlib
import datetime as dt
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Event, ServiceCall

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_MAX,
    BACKUP_RESERVE_MIN,
    BACKUP_RESERVE_WRITE_REGISTER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_POWER,
    NEVER_WRITE_REGISTERS,
)
from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    DEFAULT_EMERGENCY_TARGET_WINTER,
)

from . import harness as h
from . import inputs

WINTER_FLOOR_PCT = DEFAULT_EMERGENCY_TARGET_WINTER * 100.0
#: Just above the 40 % floor, so the run reaches it (see the module docstring).
START_SOC = 42.0
JAN_1 = dt.date(2027, 1, 1)
HUB = "e2e_hub"
#: The level the inverter's backup reserve holds before the EMS writes one.
INITIAL_BACKUP_RESERVE = 30


def _local(day: dt.date, hour: int, minute: int) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=h.AMS)


class FakeModbusHub:
    """The Home Assistant core modbus hub as ``HubHoldingReader`` reads it."""

    def __init__(self) -> None:
        self.registers: dict[int, int] = {
            BACKUP_RESERVE_WRITE_REGISTER: INITIAL_BACKUP_RESERVE
        }

    async def async_pb_call(self, slave, address, count, call_type):
        values = [self.registers.get(address + i, 0) for i in range(count)]
        return SimpleNamespace(registers=values)

    @property
    def backup_reserve(self) -> int:
        return self.registers[BACKUP_RESERVE_WRITE_REGISTER]


def guard_backup_reserve(inverter, hub: FakeModbusHub) -> None:
    """Give the fake inverter the floors of the real one.

    The shared fake (with ``cutoff_enforced``) applies the dispatch cutoff
    register to every discharge, also to the house load in self-consumption; a
    charge run leaves that register at 100, which would freeze the SoC in
    self-consumption and hide whether any reserve holds. Here, as on the real
    inverter:

    * a discharge dispatch stops at its own cutoff register (the reserve does
      not limit it, so an EMS discharge through the floor still shows);
    * outside it, the house is not served from the battery below the backup
      reserve in 0x0850 or the inverter's own discharge cutoff.
    """
    inverter.cutoff_enforced = False
    drain = inverter._drain_soc

    def guarded(minutes: float) -> None:
        before = inverter.soc
        discharge_dispatch = (
            inverter.inverter_mode() == "dispatch"
            and float(inverter.registers[DISPATCH_POWER]) > 0
        )
        drain(minutes)
        if inverter.soc >= before:
            return
        if discharge_dispatch:
            floor = float(inverter.registers[DISPATCH_CUTOFF_SOC])
        else:
            floor = max(float(hub.backup_reserve), inverter.inverter_cutoff or 0.0)
        inverter.soc = max(inverter.soc, min(before, floor))

    inverter._drain_soc = guarded


@pytest.fixture
async def rig(build_harness, hass, monkeypatch):
    """The harness with the winter reserve and the inverter guard on, at 42 %.

    ``modbus_calls`` taps every modbus service call on the bus; ``managed_writes``
    records every call of the managed writer's only write function.
    """
    monkeypatch.setitem(BackupReserveWriter.__init__.__kwdefaults__, "settle_s", 0.0)
    rig = await build_harness(env={})
    hub = FakeModbusHub()
    hass.data.setdefault("modbus", {})[HUB] = hub

    async def write_register(call: ServiceCall) -> None:
        hub.registers[call.data["address"]] = int(call.data["value"][0])

    hass.services.async_register("modbus", "write_register", write_register)
    rig.hub = hub
    rig.modbus_calls = []
    rig.managed_writes = []
    managed = coordinator_module.async_write_backup_reserve

    async def spy(hass_, hub_name, slave, register, level):
        rig.managed_writes.append((register, level))
        await managed(hass_, hub_name, slave, register, level)

    monkeypatch.setattr(coordinator_module, "async_write_backup_reserve", spy)

    def tap(event: Event) -> None:
        if event.data.get("domain") == "modbus":
            rig.modbus_calls.append(
                (event.data.get("service"), dict(event.data.get("service_data", {})))
            )

    hass.bus.async_listen(EVENT_CALL_SERVICE, tap)
    hass.config_entries.async_update_entry(
        rig.entry,
        options={
            **rig.entry.options,
            CONF_EMERGENCY_RESERVE_ENABLED: True,
            CONF_MANAGED_BACKUP_RESERVE: True,
            CONF_PROBE_HUB: HUB,
        },
    )
    await rig.restart_ha()  # the options are read at setup
    rig.restarts.clear()
    rig.inverter.soc = START_SOC
    guard_backup_reserve(rig.inverter, hub)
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
        "backup_reserve": rig.hub.backup_reserve,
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
        writes = (rig.register_writes, list(rig.modbus_calls))
        await rig.restart_ha()
        await refresh(rig)
        return before, snapshot(rig), writes


def forbidden_writes(
    register_writes: list[tuple[str, Any]],
    modbus_calls: list[tuple[str, dict[str, Any]]],
    inverter_cutoff: float,
    managed_writes: list[tuple[int, int]] | None = None,
) -> list[str]:
    """Everything in the write logs that breaks the register rules.

    ``managed_writes`` are the calls of the managed writer's write function; every
    modbus write must be one of them, in the same order.
    """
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
            isinstance(v, bool)
            or not isinstance(v, int)
            or not max(BACKUP_RESERVE_MIN, inverter_cutoff) <= v <= BACKUP_RESERVE_MAX
            for v in values
        ):
            bad.append(f"0x0850 level {values}")
    sent = [
        (data.get("address"), (data.get("value") or [None])[0])
        for service, data in modbus_calls
        if service == "write_register"
    ]
    if sent != list(managed_writes or []):
        bad.append(f"0x0850 writes outside the managed writer: {sent}")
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
    assert after["backup_reserve"] == before["backup_reserve"]


# -- H4 ---------------------------------------------------------------------
async def test_h4_restart_at_2355_keeps_plan_intent_and_reserve(rig):
    await rig.advance_to(_local(dt.date(2026, 12, 31), 23, 45) + h.ROUND)

    before, after, writes = await restart_at(rig, _local(dt.date(2026, 12, 31), 23, 55))

    assert before["source"] == "lp" and before["plan"]
    assert_intent_unchanged(before, after)
    # No extra write and none lost: neither write log grew over the restart.
    assert (rig.register_writes, rig.modbus_calls) == writes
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
    assert (rig.register_writes, rig.modbus_calls) == writes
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
    assert (
        forbidden_writes(
            rig.register_writes, rig.modbus_calls, rig.min_soc, rig.managed_writes
        )
        == []
    )


# -- H7 ---------------------------------------------------------------------
async def test_h7_register_writes_and_soc_floors_over_192_rounds(rig):
    records, floors, guards = [], [], []
    for _ in range(h.ROUNDS):
        records += await rig.run_rounds(1)
        decision = rig.coordinator.emergency_reserve
        active = decision is not None and decision.enabled
        floors.append(decision.current_reserve_frac * 100.0 if active else None)
        guards.append(rig.hub.backup_reserve)
    assert len(records) == h.ROUNDS

    # Register writes (AC-4): nothing forbidden; 0x0850 only by the managed writer.
    assert (
        forbidden_writes(
            rig.register_writes, rig.modbus_calls, rig.min_soc, rig.managed_writes
        )
        == []
    )
    assert rig.managed_writes, "the managed writer wrote the reserve level"
    assert all(register == 0x0850 for register, _ in rig.managed_writes)
    assert all(level >= rig.min_soc for _, level in rig.managed_writes)
    cutoffs = [v for e, v in rig.register_writes if e == DISPATCH_CUTOFF_SOC]
    assert cutoffs and min(cutoffs) >= rig.min_soc

    # The winter reserve is active in every round, at the 40 % winter floor.
    assert floors == [pytest.approx(WINTER_FLOOR_PCT)] * h.ROUNDS
    assert snapshot(rig)["reserve_pct"] == pytest.approx(WINTER_FLOOR_PCT)
    # The inverter guard carries it: 0x0850 holds at least the floor from round 0.
    assert all(level >= WINTER_FLOOR_PCT for level in guards)

    # SoC (AC-5): never below the winter floor while it is active, and never
    # below the inverter's own cutoff in any round.
    for record, floor in zip(records, floors, strict=True):
        assert record.soc_before >= rig.min_soc - 1e-9, record.local
        assert record.soc_after >= rig.min_soc - 1e-9, record.local
        if floor is not None:
            assert record.soc_before >= floor - 1e-9, record.local
            assert record.soc_after >= floor - 1e-9, record.local
    # The run really tests the floor: the battery comes down to it.
    assert min(r.soc_after for r in records) < WINTER_FLOOR_PCT + 5.0


# -- H7 counter-checks: the scan and the guard model really bite --------------
@pytest.mark.parametrize(
    ("writes", "calls", "managed"),
    [
        ([(0x0712, 1)], [], []),
        ([(0x084F, 1)], [], []),
        ([(DISPATCH_CUTOFF_SOC, 4.0)], [], []),
        ([], [("write_register", {"address": 0x0712, "value": [1]})], [(0x0712, 1)]),
        ([], [("write_register", {"address": 0x084F, "value": [3]})], [(0x084F, 3)]),
        ([], [("write_register", {"address": 0x0850, "value": [5]})], [(0x0850, 5)]),
        ([], [("write_register", {"address": 0x0850, "value": [9]})], [(0x0850, 9)]),
        ([], [("write_coil", {"address": 0x0850, "value": [40]})], []),
        # A valid level, but not sent by the managed writer.
        ([], [("write_register", {"address": 0x0850, "value": [40]})], []),
    ],
)
def test_h7_scan_fails_on_a_forbidden_write(writes, calls, managed):
    assert forbidden_writes(writes, calls, 10.0, managed)


def test_h7_scan_accepts_managed_writer_levels():
    levels = [10, 30, 40, 52, 60, 80, 100]
    calls = [("write_register", {"address": 0x0850, "value": [v]}) for v in levels]
    managed = [(0x0850, v) for v in levels]
    assert forbidden_writes([(DISPATCH_CUTOFF_SOC, 10.0)], calls, 10.0, managed) == []


def test_guard_model_stops_house_drain_but_not_a_discharge_dispatch(hass):
    from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_ENABLE
    from tests.fakes import FakeAlphaEss

    hub = FakeModbusHub()
    hub.registers[0x0850] = 40
    inverter = FakeAlphaEss(hass)
    inverter.inverter_cutoff = 10.0
    inverter.cutoff_enforced = True
    # A charge run left the dispatch cutoff at 100: it must not freeze the house
    # drain in self-consumption.
    inverter.registers[DISPATCH_CUTOFF_SOC] = 100.0
    inverter.soc = 45.0
    inverter.house_load_kw = 2.0
    guard_backup_reserve(inverter, hub)
    inverter.advance(10)
    assert 40.0 < inverter.soc < 45.0
    inverter.advance(30)  # self-consumption: the house drain stops at 40 %
    assert inverter.soc == pytest.approx(40.0)

    # Below a lower reserve the inverter's own cutoff is the floor.
    hub.registers[0x0850] = 5
    inverter.advance(240)
    assert inverter.soc == pytest.approx(10.0)

    # A discharge dispatch is not held by the reserve, only by its own cutoff.
    hub.registers[0x0850] = 40
    inverter.soc = 41.0
    inverter.write(DISPATCH_CUTOFF_SOC, 20.0)
    inverter.write(DISPATCH_POWER, 3.0)
    inverter.write(DISPATCH_DURATION, 120.0)
    inverter.write(DISPATCH_ENABLE, True)
    assert inverter.inverter_mode() == "dispatch"
    inverter.advance(10)
    assert inverter.soc < 40.0
    inverter.advance(100)
    assert inverter.soc == pytest.approx(20.0)
