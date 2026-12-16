"""The first controlled real action: mode 1 (charge from PV only), end to end.

A real coordinator is driven through the Live harness of
``test_beta24_live_charge`` against a control surface that answers its writes.
The LP is not available here, so the admitted plan's intent is turned into
``pv_only_charge``, and the mode-1 flag is opened or kept closed per test. Every
assertion is about what really reached the service layer.

The floor values are synthetic and deliberately unequal: policy floor 17, a write
floor per emergency-reserve state (off, on-not-raised, on-raised) and an inverter
cutoff below or above the write floor (lessons 9f4c9193, 7f243f0f).
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import (
    GateResult,
    read_dispatch_mode_labels,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
    MODE1_REFUSE_AT_FLOOR,
    MODE1_REFUSE_CUTOFF_UNREADABLE,
    NUMBER_DISCHARGE_CUTOFF_SOC,
    SENSOR_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_PV_ONLY_CHARGE,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (
    LiveSurface,
    charge_now_price,
    live_coordinator,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


PV = EXECUTION_INTENT_PV_ONLY_CHARGE
POLICY_FLOOR = 17.0
#: Emergency reserve off (protection floor only), on but not raised (the reserve
#: equals the protection floor), and on and raised (the reserve wins).
RESERVES = {
    "reserve-off": BatteryReserve(12.0, POLICY_FLOOR, "configured", None),
    "reserve-on-not-raised": BatteryReserve(12.0, POLICY_FLOOR, "configured", 12.0),
    "reserve-on-raised": BatteryReserve(12.0, POLICY_FLOOR, "configured", 33.0),
}
#: Inverter cutoffs below and between the write floors.
CUTOFFS = {"cutoff-low": 8.2, "cutoff-mid": 20.4}


class World:
    """The synthetic SoC, inverter cutoff and reserve the guard reads."""

    def __init__(self, reserve: BatteryReserve, cutoff: float | None, soc: float):
        self.reserve = reserve
        self.cutoff = cutoff
        self.soc = soc

    @property
    def floor(self) -> float:
        assert self.cutoff is not None
        return max(
            float(self.reserve.rounded_write_floor_percent),
            float(math.ceil(self.cutoff)),
        )


def _install(monkeypatch, world: World, *, flag_open: bool) -> None:
    """Admit PV-only plans, set the flag, and route the floor inputs to ``world``."""
    real_carry = coord_mod.carry_plan_verbose

    def carry(*args, **kwargs):
        plan, refusal = real_carry(*args, **kwargs)
        if plan is not None and plan.intent == EXECUTION_INTENT_GRID_CHARGE:
            plan = replace(plan, intent=PV)
        return plan, refusal

    monkeypatch.setattr(coord_mod, "carry_plan_verbose", carry)
    gate = (
        GateResult(True, "open") if flag_open else GateResult(False, "not_recognised")
    )
    cls = coord_mod.AlphaEmsCoordinator
    monkeypatch.setattr(cls, "_mode1_gate", lambda self, snapshot: gate)
    monkeypatch.setattr(cls, "_read_soc_percent", lambda self: world.soc)
    monkeypatch.setattr(
        coord_mod, "read_discharge_cutoff_percent", lambda hass: world.cutoff
    )

    def battery_plan(self):
        plan = (self.data or {}).get("battery_plan")
        return None if plan is None else replace(plan, reserve=world.reserve)

    monkeypatch.setattr(cls, "battery_plan", property(battery_plan))


async def _start(hass, config_data, frank):
    from .forecast_helpers import NORMAL, history_before, seed
    from .frank_capture import synthetic_day
    from .test_economic_published import allow_trading

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    return coordinator


async def _refresh(hass, coordinator, surface: LiveSurface, quarter: int) -> None:
    from .forecast_helpers import NORMAL, local, refresh_at

    moment = local(NORMAL, 10 + quarter // 4, (quarter % 4) * 15)
    surface.at(moment)
    kind = type(coordinator)
    guarded = kind._build_control_report_safely
    kind._build_control_report_safely = kind._build_control_report
    try:
        await refresh_at(coordinator, moment)
        await hass.async_block_till_done()
    finally:
        kind._build_control_report_safely = guarded


async def _drive(hass, coordinator, surface, quarters: range) -> None:
    for quarter in quarters:
        await _refresh(hass, coordinator, surface, quarter)


def _mode_options(surface: LiveSurface) -> list[str]:
    return [c.data["option"] for c in surface.steps_of(DISPATCH_MODE_SELECT)]


def _mode1_label(hass) -> str:
    return read_dispatch_mode_labels(hass)[1]


def _start_refusals(coordinator) -> list[str]:
    return [
        e["refusal"]
        for e in coordinator._control_events
        if e.get("branch") == "start" and e.get("refusal")
    ]


def _assert_no_cutoff_entity_write(surface: LiveSurface) -> None:
    written = {c.data["entity_id"] for c in surface.calls}
    assert NUMBER_DISCHARGE_CUTOFF_SOC not in written
    assert SENSOR_DISCHARGE_CUTOFF_SOC not in written


def _assert_stopped_and_cleaned(hass, surface: LiveSurface, cutoff: float) -> None:
    """The existing stop/cleanup path ran: enable off, resting values, marker off."""
    assert hass.states.get(DISPATCH_ENABLE).state == "off"
    assert hass.states.get(BOOLEAN_EXECUTION_OWNER).state == "off"
    cleanup = [float(c.data["value"]) for c in surface.steps_of(DISPATCH_CUTOFF_SOC)]
    assert cleanup, "the cleanup rewrites the volatile dispatch cutoff"
    # Never below the inverter cutoff, and never the cutoff setting entity.
    assert all(value >= cutoff for value in cleanup), cleanup
    _assert_no_cutoff_entity_write(surface)


# -- AC-1: the gate is the only switch ---------------------------------------


async def test_a_closed_flag_makes_no_service_call_for_a_pv_only_row(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    world = World(RESERVES["reserve-off"], 8.2, soc=60.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=False)
        coordinator = await _start(hass, config_data, frank)
        await _drive(hass, coordinator, live_surface, range(5))
        # The row is really there: a PV-only quarter is executing.
        assert coordinator._quarter is not None
        assert coordinator._quarter.intent == PV
        assert live_surface.calls == []
    finally:
        mp.undo()


# -- AC-2: the real action ----------------------------------------------------


async def test_an_open_flag_arms_and_renews_mode_one_with_a_negative_power(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    world = World(RESERVES["reserve-on-raised"], 20.4, soc=60.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _start(hass, config_data, frank)
        await _drive(hass, coordinator, live_surface, range(6))
        options = _mode_options(live_surface)
        # Armed and renewed: more than one mode write, every one the select's own
        # resolved mode-1 label.
        assert len(options) >= 2, options
        assert set(options) == {_mode1_label(hass)}
        powers = [float(c.data["value"]) for c in live_surface.steps_of(DISPATCH_POWER)]
        assert powers and all(p <= 0.0 for p in powers) and min(powers) < 0.0
        pv = live_surface.steps_of(DISPATCH_PV_SWITCH)
        assert pv and all(c.service == "turn_on" for c in pv)
        assert hass.states.get(DISPATCH_ENABLE).state == "on"
        # Ownership is proven from the mode-1 read-back, or nothing is renewed.
        assert coordinator.store.execution_record is not None
        _assert_no_cutoff_entity_write(live_surface)
    finally:
        mp.undo()


# -- AC-3 / AC-6: the floor guard on the start --------------------------------


@pytest.mark.parametrize("cutoff", list(CUTOFFS.values()), ids=list(CUTOFFS))
@pytest.mark.parametrize("reserve", list(RESERVES.values()), ids=list(RESERVES))
@pytest.mark.parametrize("where", ["at", "below", "above"])
async def test_the_start_is_refused_at_or_below_the_floor(
    hass: HomeAssistant,
    config_data: dict,
    source_entities,
    frank,
    live_surface,
    reserve,
    cutoff,
    where,
) -> None:
    world = World(reserve, cutoff, soc=0.0)
    world.soc = {"at": world.floor, "below": world.floor - 1.0}.get(
        where, world.floor + 0.5
    )
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _start(hass, config_data, frank)
        await _drive(hass, coordinator, live_surface, range(4))
        assert coordinator._quarter is not None and coordinator._quarter.intent == PV
        if where == "above":
            # Just above max(write floor, cutoff): mode 1 is sent, whatever the
            # policy floor (17) says.
            assert set(_mode_options(live_surface)) == {_mode1_label(hass)}
        else:
            assert _mode1_label(hass) not in _mode_options(live_surface)
            assert MODE1_REFUSE_AT_FLOOR in _start_refusals(coordinator)
            assert coordinator.store.execution_record is None
        _assert_no_cutoff_entity_write(live_surface)
    finally:
        mp.undo()


async def test_an_unreadable_cutoff_refuses_the_mode_one_start(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    world = World(RESERVES["reserve-off"], None, soc=80.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _start(hass, config_data, frank)
        await _drive(hass, coordinator, live_surface, range(4))
        assert coordinator._quarter is not None and coordinator._quarter.intent == PV
        assert _mode1_label(hass) not in _mode_options(live_surface)
        assert coordinator.store.execution_record is None
        _assert_no_cutoff_entity_write(live_surface)
    finally:
        mp.undo()


# -- AC-3 / AC-4 / AC-6: the floor guard on every renewal ---------------------


async def _armed(hass, config_data, frank, surface) -> object:
    coordinator = await _start(hass, config_data, frank)
    await _drive(hass, coordinator, surface, range(3))
    assert set(_mode_options(surface)) == {_mode1_label(hass)}
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    surface.calls.clear()
    return coordinator


@pytest.mark.parametrize("cutoff", list(CUTOFFS.values()), ids=list(CUTOFFS))
@pytest.mark.parametrize("reserve", list(RESERVES.values()), ids=list(RESERVES))
async def test_a_renewal_at_the_floor_stops_and_cleans_up(
    hass: HomeAssistant,
    config_data: dict,
    source_entities,
    frank,
    live_surface,
    reserve,
    cutoff,
) -> None:
    world = World(reserve, cutoff, soc=90.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _armed(hass, config_data, frank, live_surface)
        world.soc = world.floor
        await _refresh(hass, coordinator, live_surface, 3)
        assert _mode1_label(hass) not in _mode_options(live_surface)
        _assert_stopped_and_cleaned(hass, live_surface, cutoff)
    finally:
        mp.undo()


async def test_a_tick_at_the_floor_stops_instead_of_correcting(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    from .forecast_helpers import NORMAL, local

    world = World(RESERVES["reserve-on-raised"], 20.4, soc=90.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _armed(hass, config_data, frank, live_surface)
        world.soc = world.floor - 0.5
        moment = local(NORMAL, 10, 37)
        live_surface.at(moment)
        await coordinator._async_physical_tick(moment)
        await hass.async_block_till_done()
        powers = [float(c.data["value"]) for c in live_surface.steps_of(DISPATCH_POWER)]
        assert all(p == 0.0 for p in powers), powers
        _assert_stopped_and_cleaned(hass, live_surface, 20.4)
    finally:
        mp.undo()


async def test_an_unreadable_cutoff_on_renewal_stops_the_run(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    world = World(RESERVES["reserve-on-not-raised"], 8.2, soc=90.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _armed(hass, config_data, frank, live_surface)
        world.cutoff = None
        await _refresh(hass, coordinator, live_surface, 3)
        assert _mode1_label(hass) not in _mode_options(live_surface)
        assert hass.states.get(DISPATCH_ENABLE).state == "off"
        assert coordinator.store.execution_record is None
        _assert_no_cutoff_entity_write(live_surface)
        assert coordinator.mode1_floor_refusal(90.0) == MODE1_REFUSE_CUTOFF_UNREADABLE
    finally:
        mp.undo()


async def test_after_a_dead_man_expiry_the_floor_refuses_the_re_arm(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    world = World(RESERVES["reserve-on-raised"], 8.2, soc=90.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _armed(hass, config_data, frank, live_surface)
        # The device dead-man expires: the vendor resets the dispatch itself.
        live_surface.dispatch_seconds = 0.0
        hass.states.async_set(DISPATCH_ENABLE, "off")
        hass.states.async_set(coord_mod.SENSOR_DISPATCH_START, "0.0")
        world.soc = world.floor
        await _drive(hass, coordinator, live_surface, range(3, 6))
        assert _mode1_label(hass) not in _mode_options(live_surface)
        assert hass.states.get(DISPATCH_ENABLE).state != "on"
        _assert_no_cutoff_entity_write(live_surface)
    finally:
        mp.undo()


async def test_after_a_restart_the_floor_refuses_mode_one(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    world = World(RESERVES["reserve-off"], 20.4, soc=90.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _armed(hass, config_data, frank, live_surface)
        entry = coordinator.config_entry
        world.soc = world.floor
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        restarted = entry.runtime_data
        assert restarted is not coordinator
        await _drive(hass, restarted, live_surface, range(3, 6))
        assert _mode1_label(hass) not in _mode_options(live_surface)
        _assert_no_cutoff_entity_write(live_surface)
    finally:
        mp.undo()


# -- AC-5: a read-back mismatch stops and cleans up ---------------------------


@pytest.mark.parametrize("field", ["mode", "pv", "sign"])
async def test_a_mode_one_read_back_mismatch_stops_and_cleans_up(
    hass: HomeAssistant,
    config_data: dict,
    source_entities,
    frank,
    live_surface,
    field,
) -> None:
    world = World(RESERVES["reserve-on-not-raised"], 8.2, soc=60.0)
    real_apply = LiveSurface._apply

    def faulty(self, call, value):
        # The device never takes this one field as sent (a persistent fault).
        entity_id = call.data["entity_id"]
        if field == "mode" and entity_id == DISPATCH_MODE_SELECT:
            value = "State of Charge Control (2)"
        if field == "pv" and entity_id == DISPATCH_PV_SWITCH:
            value = "off"
        if field == "sign" and entity_id == DISPATCH_POWER:
            value = str(abs(float(value)))
        return real_apply(self, call, value)

    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        mp.setattr(LiveSurface, "_apply", faulty)
        coordinator = await _start(hass, config_data, frank)
        await _drive(hass, coordinator, live_surface, range(3))
        # The arm was sent twice (one retry), then stopped and cleaned up.
        assert _mode_options(live_surface).count(_mode1_label(hass)) == 2
        enables = [c.service for c in live_surface.steps_of(DISPATCH_ENABLE)]
        assert enables[-1] == "turn_off", enables
        assert coordinator.store.execution_record is None
        _assert_stopped_and_cleaned(hass, live_surface, 8.2)
    finally:
        mp.undo()


@pytest.mark.parametrize("reserve", list(RESERVES.values()), ids=list(RESERVES))
async def test_a_refused_start_gets_the_floor_hold_instead(
    hass: HomeAssistant,
    config_data: dict,
    source_entities,
    frank,
    live_surface,
    reserve,
) -> None:
    from .forecast_helpers import NORMAL, local

    world = World(reserve, 20.4, soc=0.0)
    # At the floor the coordinator holds (its plan floor, here the read-back
    # cutoff rounded up, is below a raised write floor): the hold is written only
    # near that floor (#2417).
    world.soc = min(world.floor, math.ceil(20.4))
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _start(hass, config_data, frank)
        await _drive(hass, coordinator, live_surface, range(4))
        assert MODE1_REFUSE_AT_FLOOR in _start_refusals(coordinator)
        assert _mode_options(live_surface) == []
        moment = local(NORMAL, 10, 47)
        live_surface.at(moment)
        await coordinator._async_physical_tick(moment)
        await hass.async_block_till_done()
        # The existing floor hold (mode 2 at zero power), never mode 1.
        assert _mode_options(live_surface) == [read_dispatch_mode_labels(hass)[2]]
        assert coordinator._floor_hold is not None
        held = [
            float(c.data["value"]) for c in live_surface.steps_of(DISPATCH_CUTOFF_SOC)
        ]
        assert held and all(value >= math.ceil(world.cutoff) for value in held)
        assert hass.states.get(DISPATCH_ENABLE).state == "on"
        _assert_no_cutoff_entity_write(live_surface)
    finally:
        mp.undo()
