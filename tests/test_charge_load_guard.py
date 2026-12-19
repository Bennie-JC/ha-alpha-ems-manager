"""Forecast-error guard: the charge is reduced, then paused, never stopped.

Synthetic values only. The pure part pins ``decide_charge``; the coordinator part
pins that a tripped guard pauses the row through the zero-power hold.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CHARGE_LOAD_ABOVE_FORECAST_KW,
    CONTROL_MIN_POWER_KW,
    DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_PAUSED,
    DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED,
    EXECUTION_INTENT_NET_EXPORT,
    HOLD_REASON_LOAD_ABOVE_FORECAST,
    TICK_LOAD_ABOVE_FORECAST_PAUSED,
    TICK_LOAD_ABOVE_FORECAST_REDUCED,
)
from custom_components.alpha_ems_manager.dispatch import (
    ChargeLimits,
    QuarterProgress,
    decide_charge,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import (
    DISPATCH_ENABLE,
    LiveSurface,
    owned_live_charge,
)
from .test_beta27_quarter_execution import install, quarter_at
from .test_beta40_satisfied_with_envelope import (
    power_writes,
    site,
)

GUARD_REASONS = (
    DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED,
    DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_PAUSED,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def _progress(
    planned: float | None, planned_charge: float | None = None
) -> QuarterProgress:
    return QuarterProgress(
        seconds_remaining=600.0,
        battery_remaining_kwh=1.0,
        grid_remaining_kwh=1.0,
        planned_grid_kw=planned,
        planned_charge_kw=planned_charge,
    )


def _charge(
    planned: float | None,
    *,
    house_kw: float,
    pv_kw: float = 0.0,
    planned_charge: float | None = None,
):
    return decide_charge(
        progress=_progress(planned, planned_charge),
        house_load_kw=house_kw,
        pv_kw=pv_kw,
        limits=ChargeLimits(inverter_kw=1.0),
        last_applied_kw=None,
    )


def _charge10(planned: float | None, *, house_kw: float, planned_charge=None):
    progress = QuarterProgress(
        seconds_remaining=600.0,
        battery_remaining_kwh=10.0,
        grid_remaining_kwh=10.0,
        planned_grid_kw=planned,
        planned_charge_kw=planned_charge,
    )
    return decide_charge(
        progress=progress,
        house_load_kw=house_kw,
        pv_kw=0.0,
        limits=ChargeLimits(inverter_kw=10.0),
        last_applied_kw=None,
    )


def test_load_slightly_above_plan_reduces_the_charge_instead_of_releasing() -> None:
    # AC-1: projected = 0.95 + 10 = 10.95; limit = 10.0 + 0.5 -> excess 0.45.
    decision = _charge10(10.0, house_kw=0.95)
    assert decision.limited_by == DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED
    assert 0.0 < -decision.applied_kw <= 10.0 - 0.45 + 1e-9
    assert -decision.applied_kw == pytest.approx(9.55, abs=0.1)


def test_load_above_plan_beyond_the_charge_pauses() -> None:
    # AC-3 (pure part): the allowed power is below the control minimum.
    decision = _charge(0.0, house_kw=1.2)
    assert decision.applied_kw == 0.0
    assert decision.limited_by == DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_PAUSED
    assert decision.update_needed is True


def test_reduced_power_just_below_the_minimum_pauses() -> None:
    # limit 1.5, projected 1.4 + 1.0 -> reduced 0.1 < CONTROL_MIN_POWER_KW (0.2).
    assert CONTROL_MIN_POWER_KW > 0.1
    assert _charge(1.0, house_kw=1.2).limited_by == (
        DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED
    )
    decision = _charge(1.0, house_kw=1.4)
    assert decision.limited_by == DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_PAUSED
    assert decision.applied_kw == 0.0


def test_load_within_threshold_is_unchanged() -> None:
    # projected = 0.4 + 1.0 = 1.4 <= planned 1.0 + 0.5.
    decision = _charge(1.0, house_kw=0.4)
    unguarded = _charge(None, house_kw=0.4)
    assert decision.limited_by not in GUARD_REASONS
    assert decision.applied_kw == unguarded.applied_kw != 0.0


def test_threshold_is_exclusive_at_the_boundary() -> None:
    # AC-2: projected = house + applied(1.0) = 1.5 = planned 1.0 + 0.5 -> untouched.
    assert CHARGE_LOAD_ABOVE_FORECAST_KW == 0.5
    at = _charge(1.0, house_kw=0.5)
    assert at.limited_by not in GUARD_REASONS
    assert at.applied_kw == _charge(None, house_kw=0.5).applied_kw
    assert _charge(1.0, house_kw=0.6).limited_by in GUARD_REASONS


def test_reduction_never_exceeds_the_unguarded_power() -> None:
    for house in (0.51, 0.6, 0.7, 0.8, 1.0, 2.0):
        guarded = _charge(1.0, house_kw=house)
        unguarded = _charge(None, house_kw=house)
        assert 0.0 <= -guarded.applied_kw <= -unguarded.applied_kw + 1e-9


# A consistent plan: planned grid 1.0 kW = forecast house 0.6 kW + planned charge
# 0.4 kW, with the commanded (inverter-limited) rate at 1.0 kW.
def test_catch_up_rate_above_plan_with_on_plan_load_does_not_trip() -> None:
    decision = _charge(1.0, house_kw=0.6, planned_charge=0.4)
    assert decision.limited_by not in GUARD_REASONS
    assert decision.applied_kw == -1.0


def test_load_deviation_is_judged_at_the_threshold_on_a_consistent_plan() -> None:
    # 0.5 kW above the forecast house load is at the threshold: untouched.
    at = _charge(1.0, house_kw=1.1, planned_charge=0.4)
    assert at.limited_by not in GUARD_REASONS
    assert at.applied_kw == -1.0
    over = _charge(1.0, house_kw=1.2, planned_charge=0.4)
    assert over.limited_by == DISPATCH_LIMIT_LOAD_ABOVE_FORECAST_REDUCED
    assert 0.0 < -over.applied_kw < 1.0


def test_negative_plan_is_floored_at_zero() -> None:
    # projected = 0.4 - 1.0 + 1.0 = 0.4 <= max(0, -3.0) + 0.5; unfloored it would trip.
    assert _charge(-3.0, house_kw=0.4, pv_kw=1.0).limited_by not in GUARD_REASONS


def test_no_planned_reference_is_inert() -> None:
    decision = _charge(None, house_kw=5.0)
    assert decision.limited_by not in GUARD_REASONS
    assert decision.applied_kw != 0.0


async def test_progress_carries_the_plan_for_charge_only(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = quarter_at(10, 45, battery=0.28, authorised=0.04)
    install(coordinator, quarter)
    now = local(NORMAL, 10, 46)
    progress = coordinator._quarter_progress(now)
    assert progress.planned_grid_kw == pytest.approx(0.16)
    assert progress.planned_charge_kw == pytest.approx(0.28 / 0.25)

    from dataclasses import replace

    coordinator._quarter = replace(quarter, intent=EXECUTION_INTENT_NET_EXPORT)
    export_progress = coordinator._quarter_progress(now)
    assert export_progress.planned_grid_kw is None
    assert export_progress.planned_charge_kw is None


async def test_a_tripped_guard_pauses_with_one_zero_write_and_keeps_the_row(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=0.28, authorised=0.04))
    site(hass, pv_kw=0.0, house_kw=5.0, battery_charge_kw=0.0)
    stop = AsyncMock()
    coordinator._async_stop_dispatch = stop
    hold = AsyncMock(wraps=coordinator._async_hold_at_zero)
    coordinator._async_hold_at_zero = hold
    carried = coordinator._carried
    live_surface.calls.clear()

    await coordinator._async_physical_tick(local(NORMAL, 10, 46))

    stop.assert_not_awaited()
    assert hold.await_count == 1
    assert hold.await_args.args[2] == HOLD_REASON_LOAD_ABOVE_FORECAST
    assert power_writes(live_surface) == [0.0]
    assert coordinator._last_tick_reason == TICK_LOAD_ABOVE_FORECAST_PAUSED
    assert coordinator._hold_reason == HOLD_REASON_LOAD_ABOVE_FORECAST
    # AC-4: nothing the stop path clears is cleared.
    assert coordinator._carried is carried is not None
    assert coordinator._quarter is not None
    assert coordinator.store.execution_record is not None
    assert coordinator._run_owns_battery(local(NORMAL, 10, 46), None) is True
    assert hass.states.get(DISPATCH_ENABLE).state == "on"


async def test_a_paused_row_resumes_in_the_same_quarter_when_the_load_drops(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=1.0, authorised=0.8))
    site(hass, pv_kw=0.0, house_kw=5.0, battery_charge_kw=0.0)
    live_surface.at(local(NORMAL, 10, 46))
    await coordinator._async_physical_tick(local(NORMAL, 10, 46))
    assert coordinator._last_tick_reason == TICK_LOAD_ABOVE_FORECAST_PAUSED
    live_surface.calls.clear()

    site(hass, pv_kw=0.0, house_kw=0.0, battery_charge_kw=0.0)
    live_surface.at(local(NORMAL, 10, 47))
    await coordinator._async_physical_tick(local(NORMAL, 10, 47))

    writes = power_writes(live_surface)
    assert len(writes) == 1
    assert writes[0] != 0.0


async def test_a_reduced_charge_keeps_the_row_and_notes_the_reduced_reason(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=1.0, authorised=0.8))
    site(hass, pv_kw=0.0, house_kw=0.0, battery_charge_kw=0.0)
    live_surface.at(local(NORMAL, 10, 46))
    await coordinator._async_physical_tick(local(NORMAL, 10, 46))
    free = power_writes(live_surface)
    assert len(free) == 1
    assert coordinator._last_tick_reason != TICK_LOAD_ABOVE_FORECAST_REDUCED
    stop = AsyncMock()
    coordinator._async_stop_dispatch = stop
    live_surface.calls.clear()

    # Planned grid 3.2 kW + margin 0.5; a 1.5 kW house load cuts the charge.
    site(hass, pv_kw=0.0, house_kw=1.5, battery_charge_kw=0.0)
    live_surface.at(local(NORMAL, 10, 47))
    await coordinator._async_physical_tick(local(NORMAL, 10, 47))

    stop.assert_not_awaited()
    cut = power_writes(live_surface)
    assert len(cut) == 1
    assert 0.0 < abs(cut[0]) < abs(free[0])
    assert coordinator._last_tick_reason == TICK_LOAD_ABOVE_FORECAST_REDUCED


async def test_a_load_flipping_around_the_boundary_never_stops_the_row(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=1.0, authorised=0.8))
    stop = AsyncMock()
    coordinator._async_stop_dispatch = stop
    live_surface.calls.clear()

    loads = (0.0, 5.0, 0.0, 5.0, 0.0, 5.0)
    for index, house in enumerate(loads):
        site(hass, pv_kw=0.0, house_kw=house, battery_charge_kw=0.0)
        await coordinator._async_physical_tick(local(NORMAL, 10, 46, index * 10))

    stop.assert_not_awaited()
    assert coordinator._carried is not None
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    # One write per flip at most: no storm.
    assert len(power_writes(live_surface)) <= len(loads)


async def test_dispatch_stays_active_across_the_quarter_boundary_at_the_guard(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=1.0, authorised=0.8))
    stop = AsyncMock()
    coordinator._async_stop_dispatch = stop

    # Load at the boundary of the plan in both quarters (3.2 kW planned + margin).
    site(hass, pv_kw=0.0, house_kw=1.0, battery_charge_kw=0.0)
    await coordinator._async_physical_tick(local(NORMAL, 10, 59))
    install(coordinator, quarter_at(11, 0, battery=1.0, authorised=0.8))
    await coordinator._async_physical_tick(local(NORMAL, 11, 1))

    stop.assert_not_awaited()
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    assert coordinator.store.execution_record is not None


async def test_load_at_plan_does_not_stop_the_row(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=0.28, authorised=0.04))
    site(hass, pv_kw=0.0, house_kw=0.0, battery_charge_kw=0.0)
    stop = AsyncMock()
    coordinator._async_stop_dispatch = stop

    await coordinator._async_physical_tick(local(NORMAL, 10, 46))

    stop.assert_not_awaited()
