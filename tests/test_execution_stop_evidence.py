"""Every stop of a running row leaves evidence: ``last_stop`` and a tick record.

Synthetic values only. Covers the recorded stop (reason, scope, tick context), the
ring entry of the stop tick, the load guard with its real-shaped numbers, and the
re-arm followed by the first physical tick.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.const import (
    CADENCE_PHYSICAL_TICK,
    DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED,
    EXECUTION_STOP_QUARTER_TARGET_REACHED,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    EXECUTION_STOP_WINDOW_ENDED,
    OWNERSHIP_OWNED,
    STOP_SCOPE_ABORT,
    STOP_SCOPE_ROW,
    TICK_HELD_QUARTER_SATISFIED,
    TICK_LOAD_ABOVE_FORECAST_PAUSED,
    TICK_LOAD_ABOVE_FORECAST_REDUCED,
)
from custom_components.alpha_ems_manager.diagnostics import _execution_block
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import (
    DISPATCH_ENABLE,
    LiveSurface,
    owned_live_charge,
)
from .test_beta27_quarter_execution import install, quarter_at
from .test_beta40_satisfied_with_envelope import power_writes, satisfy, site

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

STOP_KEYS = {
    "at",
    "reason",
    "scope",
    "authority",
    "cadence",
    "quarter_start",
    "applied_kw",
    "house_load_kw",
    "pv_kw",
    "limited_by",
    "battery_remaining_kwh",
    "grid_remaining_kwh",
    "quarter_objective_kwh",
}


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def _ring_for(coordinator, at_iso: str) -> list[dict]:
    return [
        entry
        for entry in coordinator._physical_decisions
        if entry.get("controller_refresh_at") == at_iso
    ]


def _plan_grid(coordinator, planned_grid_kw: float, max_charge_kw: float):
    """Give every row ``planned_grid_kw`` and the inverter ``max_charge_kw``."""
    battery_plan = coordinator.battery_plan
    limits = replace(battery_plan.state.limits, max_charge_kw=max_charge_kw)
    coordinator.data = {
        **coordinator.data,
        "battery_plan": replace(
            battery_plan, state=replace(battery_plan.state, limits=limits)
        ),
    }
    plan = coordinator._plan
    coordinator._plan = replace(
        plan,
        rows=tuple(replace(r, desired_grid_kw=planned_grid_kw) for r in plan.rows),
    )


async def _guard_setup(hass, config_data, frank, live_surface):
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    # 2.5 kWh battery per quarter (10 kW), 10.625 kW planned grid, no PV.
    install(coordinator, quarter_at(10, 45, battery=2.5, authorised=2.65625))
    _plan_grid(coordinator, 10.625, 10.0)
    coordinator._async_stop_dispatch = AsyncMock()
    return coordinator


async def test_load_guard_with_real_shaped_numbers_reduces_and_records(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """Load 1.074 -> 1.191 kW reduces the charge to about 9.93 kW, never stops.

    The tick after a (re-)arm has no applied setpoint yet, so the reduced figure
    is written; the deadband case is pinned by the next test.
    """
    coordinator = await _guard_setup(hass, config_data, frank, live_surface)
    site(hass, pv_kw=0.0, house_kw=1.074, battery_charge_kw=0.0)
    live_surface.at(local(NORMAL, 10, 46))
    await coordinator._async_physical_tick(local(NORMAL, 10, 46))
    live_surface.calls.clear()
    coordinator._applied_setpoint_kw = None

    site(hass, pv_kw=0.0, house_kw=1.191, battery_charge_kw=0.0)
    tick = local(NORMAL, 10, 47)
    live_surface.at(tick)
    await coordinator._async_physical_tick(tick)

    coordinator._async_stop_dispatch.assert_not_awaited()
    writes = power_writes(live_surface)
    assert len(writes) == 1
    assert abs(abs(writes[0]) - 9.93) < 0.05, writes
    assert coordinator._lifecycle == "executing"
    assert coordinator.store.execution_record is not None
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    records = _ring_for(coordinator, tick.isoformat())
    assert [
        r["dispatch_limited_by"] for r in records if "dispatch_limited_by" in r
    ] == [DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED]
    assert coordinator._last_tick_reason == TICK_LOAD_ABOVE_FORECAST_REDUCED
    assert coordinator.last_stop is None


async def test_load_guard_inside_the_deadband_holds_the_row_and_records_the_tick(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """A 0.066 kW reduction is below the 0.2 kW deadband: held, still recorded."""
    coordinator = await _guard_setup(hass, config_data, frank, live_surface)
    site(hass, pv_kw=0.0, house_kw=1.074, battery_charge_kw=0.0)
    live_surface.at(local(NORMAL, 10, 46))
    await coordinator._async_physical_tick(local(NORMAL, 10, 46))
    live_surface.calls.clear()

    site(hass, pv_kw=0.0, house_kw=1.191, battery_charge_kw=0.0)
    tick = local(NORMAL, 10, 47)
    live_surface.at(tick)
    await coordinator._async_physical_tick(tick)

    coordinator._async_stop_dispatch.assert_not_awaited()
    assert power_writes(live_surface) == []
    assert coordinator._lifecycle == "executing"
    assert coordinator.store.execution_record is not None
    assert _ring_for(coordinator, tick.isoformat())


async def test_load_guard_pause_leaves_a_tick_record_and_no_stop(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=0.28, authorised=0.04))
    site(hass, pv_kw=0.0, house_kw=5.0, battery_charge_kw=0.0)
    tick = local(NORMAL, 10, 46)

    await coordinator._async_physical_tick(tick)

    records = _ring_for(coordinator, tick.isoformat())
    assert [r["update_reason"] for r in records] == [TICK_LOAD_ABOVE_FORECAST_PAUSED]
    assert coordinator.last_stop is None
    assert coordinator._carried is not None


async def test_satisfied_row_stop_records_reason_and_tick(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=0.28, authorised=0.04))
    satisfy(coordinator, total=0.5)
    site(hass, pv_kw=0.0, house_kw=0.0, battery_charge_kw=0.0)
    tick = local(NORMAL, 10, 46)

    await coordinator._async_physical_tick(tick)

    stop = coordinator.last_stop
    assert stop is not None and set(stop) == STOP_KEYS
    assert stop["reason"] in (
        EXECUTION_STOP_QUARTER_TARGET_REACHED,
        EXECUTION_STOP_WINDOW_ENDED,
    )
    assert stop["cadence"] == CADENCE_PHYSICAL_TICK
    assert stop["at"] == tick.isoformat()
    assert stop["quarter_start"] == local(NORMAL, 10, 45).isoformat()
    stopped = [e for e in _ring_for(coordinator, tick.isoformat()) if e["stop_reason"]]
    assert len(stopped) == 1 and stopped[0]["stop_reason"] == stop["reason"]
    assert stopped[0]["run_id"] is not None
    assert coordinator.recent_stops[-1] == stop
    # Other ring entries keep a null stop reason.
    assert any(e["stop_reason"] is None for e in coordinator._physical_decisions)


async def test_orphan_tick_stop_records_an_abort(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._plan = None
    coordinator._carried = None
    coordinator._quarter = None
    tick = local(NORMAL, 10, 46)

    await coordinator._async_physical_tick(tick)

    stop = coordinator.last_stop
    assert stop is not None
    assert stop["scope"] == STOP_SCOPE_ABORT
    assert stop["cadence"] == CADENCE_PHYSICAL_TICK
    assert stop["reason"]
    assert any(
        e["stop_reason"] == stop["reason"]
        for e in _ring_for(coordinator, tick.isoformat())
    )


async def test_quarter_expiry_records_a_stop(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=1.0, authorised=0.8))
    site(hass, pv_kw=0.0, house_kw=0.0, battery_charge_kw=0.0)
    await coordinator._async_physical_tick(local(NORMAL, 10, 50))
    tick = local(NORMAL, 11, 0, 5)

    await coordinator._async_physical_tick(tick)

    stop = coordinator.last_stop
    assert stop is not None and stop["reason"]
    assert stop["at"] == tick.isoformat()
    assert any(
        e["stop_reason"] == stop["reason"]
        for e in _ring_for(coordinator, tick.isoformat())
    )


async def test_deadman_stop_records_reason_and_clamps(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._note_quarter_clamp("load_above_forecast")
    clamps = sorted(coordinator._quarter_clamps)
    assert "load_above_forecast" in clamps
    now = live_surface._now
    applied = coordinator._applied_setpoint_kw

    assert await coordinator._async_stop_dispatch(
        now,
        read_snapshot(hass),
        EXECUTION_STOP_TIMER_NOT_REFRESHED,
        scope=STOP_SCOPE_ROW,
    )

    stop = coordinator.last_stop
    assert stop["reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
    assert stop["scope"] == STOP_SCOPE_ROW
    assert stop["applied_kw"] == applied
    assert stop["limited_by"] == clamps
    assert any(
        e["stop_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
        for e in _ring_for(coordinator, now.isoformat())
    )


async def test_repeated_stops_are_bounded_and_unverified_ones_not_recorded(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = live_surface._now
    snapshot = read_snapshot(hass)
    coordinator._ownership_now = lambda *_: OWNERSHIP_OWNED
    for index in range(12):
        coordinator._async_send_locked = AsyncMock(return_value=True)
        await coordinator._async_stop_dispatch(
            now, snapshot, f"reason_{index}", scope=STOP_SCOPE_ROW
        )
    assert len(coordinator.recent_stops) == 10
    assert coordinator.recent_stops[0]["reason"] == "reason_2"
    assert coordinator.last_stop["reason"] == "reason_11"

    before = coordinator.recent_stops
    coordinator._async_send_locked = AsyncMock(return_value=False)
    assert not await coordinator._async_stop_dispatch(
        now, snapshot, "unverified", scope=STOP_SCOPE_ROW
    )
    assert coordinator.recent_stops == before
    assert coordinator.last_stop["reason"] == "reason_11"


async def test_foreign_dispatch_records_nothing(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._ownership_now = lambda *_: "foreign"
    coordinator._async_send_locked = AsyncMock(return_value=True)
    ring = len(coordinator._physical_decisions)

    await coordinator._async_stop_dispatch(
        live_surface._now, read_snapshot(hass), "x", scope=STOP_SCOPE_ROW
    )

    coordinator._async_send_locked.assert_not_awaited()
    assert coordinator.last_stop is None
    assert coordinator.recent_stops == []
    assert len(coordinator._physical_decisions) == ring


async def test_diagnostics_block_exposes_stops_without_republish(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    data = coordinator.data
    listeners = AsyncMock()
    coordinator.async_update_listeners = listeners
    block = _execution_block(coordinator)
    assert block["last_stop"] is None and block["recent_stops"] == []

    await coordinator._async_stop_dispatch(
        live_surface._now, read_snapshot(hass), "x", scope=STOP_SCOPE_ROW
    )
    block = _execution_block(coordinator)

    assert set(block["last_stop"]) == STOP_KEYS
    assert block["recent_stops"] == [block["last_stop"]]
    listeners.assert_not_called()
    assert coordinator.data is data


async def test_rearm_then_first_tick_keeps_the_new_row_running(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """Row A completes, row B (1.2 kW) is armed at the refresh, the tick follows."""
    from .forecast_helpers import refresh_at

    coordinator = await owned_live_charge(
        hass, config_data, frank, live_surface, quarters=5
    )
    rows = list(coordinator._plan.rows)
    index = next(
        i for i, r in enumerate(rows) if r.start == coordinator._quarter.quarter_start
    )
    # Row B: a 1.2 kW charge (0.3 kWh per quarter) on top of the 2 kW house plan.
    rows[index + 1] = replace(
        rows[index + 1], battery_kwh=0.3, grid_authorised_kwh=0.8, desired_grid_kw=3.2
    )
    coordinator._plan = replace(coordinator._plan, rows=tuple(rows))
    site(hass, pv_kw=0.0, house_kw=2.0, battery_charge_kw=0.0)
    satisfy(coordinator, total=0.6)
    live_surface.calls.clear()

    await coordinator._async_physical_tick(local(NORMAL, 11, 5))
    # A row with a successor rests at zero: held, not stopped.
    assert power_writes(live_surface) == [0.0]
    assert coordinator.last_stop is None
    assert coordinator._last_tick_reason == TICK_HELD_QUARTER_SATISFIED
    live_surface.at(local(NORMAL, 11, 15))
    await refresh_at(coordinator, local(NORMAL, 11, 15))
    await hass.async_block_till_done()
    assert coordinator._quarter.battery_target_kwh == 0.3
    assert coordinator._applied_setpoint_kw == pytest.approx(-1.2)
    live_surface.calls.clear()
    site(hass, pv_kw=0.0, house_kw=2.0, battery_charge_kw=1.2)
    await coordinator._async_physical_tick(local(NORMAL, 11, 15, 12))
    assert coordinator.last_stop is None
    assert coordinator._applied_setpoint_kw == pytest.approx(-1.2)
    # No stop, no floor hold and no new setpoint on the first tick: its only write
    # is the per-minute dead-man renewal of the running run.
    assert [call.data["entity_id"] for call in live_surface.calls] == [
        "input_number.alphaess_helper_dispatch_duration"
    ]
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    assert coordinator.store.execution_record is not None
    assert coordinator._floor_hold is None


def test_stops_round_trip_through_the_counters_block() -> None:
    """Stops are written by the real ``_note_stop`` and survive a restart (#2731)."""
    from .test_diagnostics import _counters_coordinator, _FakeStore

    store = _FakeStore()
    first = _counters_coordinator(store)
    first._quarter = None
    first._lifecycle_cadence = CADENCE_PHYSICAL_TICK
    first._applied_setpoint_kw = 1.5
    first._quarter_clamps = {"b_clamp", "a_clamp"}
    first._live_kw = lambda: (0.4, 0.1)
    first._quarter_ring_fields = lambda *a, **k: {}
    first._physical_decisions = deque(maxlen=10)
    for minute in range(12):
        first._note_stop(local(NORMAL, 10, minute), f"r{minute}", "row", "own")
    live = first.recent_stops
    assert len(live) == 10
    assert set(live[0]) == STOP_KEYS
    assert live[0]["limited_by"] == ["a_clamp", "b_clamp"]
    assert live[0]["battery_remaining_kwh"] is None
    block = first._diagnostics_counters_block()
    assert len(block["stops"]) <= 16
    assert block["stops"][0]["limited_by"] == "a_clamp,b_clamp"
    store.diagnostics_counters = block

    second = _counters_coordinator(store)
    second._restore_diagnostics_counters()

    assert second.recent_stops == live
    assert second.last_stop == live[-1]
    assert second._recent_stops.maxlen == 10


def test_empty_limited_by_and_missing_stops_restore() -> None:
    from .test_diagnostics import _counters_coordinator, _FakeStore

    store = _FakeStore()
    store.diagnostics_counters = {
        "day": None,
        "stops": [{"at": "x", "reason": "r", "limited_by": ""}],
    }
    coordinator = _counters_coordinator(store)
    coordinator._restore_diagnostics_counters()
    assert coordinator.last_stop["limited_by"] == []
    assert set(coordinator.last_stop) >= {
        "battery_remaining_kwh",
        "grid_remaining_kwh",
        "quarter_objective_kwh",
    }

    for bad in (None, "x", 4, {"a": 1}, [1, None]):
        store.diagnostics_counters = {"day": None, "stops": bad}
        again = _counters_coordinator(store)
        again._restore_diagnostics_counters()
        assert again.recent_stops == [] and again.last_stop is None


def test_persisted_stops_are_bounded() -> None:
    from .test_diagnostics import _counters_coordinator, _FakeStore

    store = _FakeStore()
    store.diagnostics_counters = {
        "day": None,
        "stops": [{"at": str(i), "limited_by": ""} for i in range(40)],
    }
    coordinator = _counters_coordinator(store)
    coordinator._restore_diagnostics_counters()
    assert len(coordinator._recent_stops) == 10


async def test_stand_alone_charge_quarter_survives_its_first_physical_tick(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """A charge quarter without a campaign is still running 24 s after its start."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    # No campaign: the quarter stands on its own, with plenty of energy to go.
    coordinator._campaign = None
    install(coordinator, quarter_at(10, 45, battery=1.0, authorised=0.8))
    site(hass, pv_kw=0.0, house_kw=0.0, battery_charge_kw=0.0)
    live_surface.calls.clear()

    await coordinator._async_physical_tick(local(NORMAL, 10, 45, 24))

    assert coordinator.last_stop is None, coordinator.last_stop
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    assert coordinator.store.execution_record is not None
