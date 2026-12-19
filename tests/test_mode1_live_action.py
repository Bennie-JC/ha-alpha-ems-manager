"""Mode 1 (charge from PV only) is never run (D-0387), end to end.

A real coordinator is driven through the Live harness of
``test_beta24_live_charge`` against a control surface that answers its writes.
The LP is not available here, so the admitted plan's intent is turned into
``pv_only_charge``, and the mode-1 flag is opened or kept closed per test. Every
assertion is about what really reached the service layer. Since D-0387 no run is
written in mode 1, also not with the flag open (it was armed and renewed before).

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
    DISPATCH_PV_SWITCH,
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


# -- D-0387: an open flag still arms and renews nothing in mode 1 -------------


async def test_an_open_flag_never_arms_or_renews_mode_one(
    hass: HomeAssistant, config_data: dict, source_entities, frank, live_surface
) -> None:
    world = World(RESERVES["reserve-on-raised"], 20.4, soc=60.0)
    mp = pytest.MonkeyPatch()
    try:
        _install(mp, world, flag_open=True)
        coordinator = await _start(hass, config_data, frank)
        await _drive(hass, coordinator, live_surface, range(6))
        assert coordinator._quarter is not None
        assert coordinator._quarter.intent == PV
        assert coordinator._mode1_open is True
        assert PV not in coordinator._executable_dispatch_intents()
        # No mode-1 write, no run record, no dispatch armed by the run path.
        assert _mode1_label(hass) not in _mode_options(live_surface)
        assert live_surface.steps_of(DISPATCH_PV_SWITCH) == []
        assert coordinator.store.execution_record is None
        _assert_no_cutoff_entity_write(live_surface)
    finally:
        mp.undo()
