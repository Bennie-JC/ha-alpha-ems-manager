"""Forecast-error guard: a charge row is released when load exceeds the plan.

Synthetic values only. The pure part pins ``decide_charge``; the coordinator part
pins that a tripped guard stops the row once through the existing stop path.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CHARGE_LOAD_ABOVE_FORECAST_KW,
    DISPATCH_LIMIT_LOAD_ABOVE_FORECAST,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_STOP_LOAD_ABOVE_FORECAST,
    STOP_SCOPE_ROW,
)
from custom_components.alpha_ems_manager.dispatch import (
    ChargeLimits,
    QuarterProgress,
    decide_charge,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at
from .test_beta40_satisfied_with_envelope import (
    power_writes,
    site,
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


def test_load_above_plan_releases_the_charge() -> None:
    decision = _charge(0.0, house_kw=1.2)
    assert decision.applied_kw == 0.0
    assert decision.limited_by == DISPATCH_LIMIT_LOAD_ABOVE_FORECAST


def test_load_within_threshold_is_unchanged() -> None:
    # projected = 0.4 + 1.0 = 1.4 <= planned 1.0 + 0.5.
    decision = _charge(1.0, house_kw=0.4)
    unguarded = _charge(None, house_kw=0.4)
    assert decision.limited_by != DISPATCH_LIMIT_LOAD_ABOVE_FORECAST
    assert decision.applied_kw == unguarded.applied_kw != 0.0


def test_threshold_is_exclusive_at_the_boundary() -> None:
    # projected = house + applied(1.0) = 1.5 = planned 1.0 + 0.5 -> not above.
    assert CHARGE_LOAD_ABOVE_FORECAST_KW == 0.5
    decision = _charge(1.0, house_kw=0.5)
    assert decision.limited_by != DISPATCH_LIMIT_LOAD_ABOVE_FORECAST
    assert _charge(1.0, house_kw=0.6).limited_by == (DISPATCH_LIMIT_LOAD_ABOVE_FORECAST)


# A consistent plan: planned grid 1.0 kW = forecast house 0.6 kW + planned charge
# 0.4 kW, with the commanded (inverter-limited) rate at 1.0 kW.
def test_catch_up_rate_above_plan_with_on_plan_load_does_not_trip() -> None:
    decision = _charge(1.0, house_kw=0.6, planned_charge=0.4)
    assert decision.limited_by != DISPATCH_LIMIT_LOAD_ABOVE_FORECAST
    assert decision.applied_kw == -1.0


def test_load_deviation_is_judged_at_the_threshold_on_a_consistent_plan() -> None:
    # 0.5 kW above the forecast house load is at the threshold: no trip.
    at = _charge(1.0, house_kw=1.1, planned_charge=0.4)
    assert at.limited_by != DISPATCH_LIMIT_LOAD_ABOVE_FORECAST
    over = _charge(1.0, house_kw=1.2, planned_charge=0.4)
    assert over.limited_by == DISPATCH_LIMIT_LOAD_ABOVE_FORECAST
    assert over.applied_kw == 0.0


def test_negative_plan_is_floored_at_zero() -> None:
    # projected = 0.4 - 1.0 + 1.0 = 0.4 <= max(0, -3.0) + 0.5; unfloored it would trip.
    assert _charge(-3.0, house_kw=0.4, pv_kw=1.0).limited_by != (
        DISPATCH_LIMIT_LOAD_ABOVE_FORECAST
    )


def test_no_planned_reference_is_inert() -> None:
    decision = _charge(None, house_kw=5.0)
    assert decision.limited_by != DISPATCH_LIMIT_LOAD_ABOVE_FORECAST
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


async def test_a_tripped_guard_stops_the_row_once_and_writes_nothing_else(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, battery=0.28, authorised=0.04))
    site(hass, pv_kw=0.0, house_kw=1.2, battery_charge_kw=0.0)
    stop = AsyncMock()
    coordinator._async_stop_dispatch = stop
    live_surface.calls.clear()

    await coordinator._async_physical_tick(local(NORMAL, 10, 46))

    assert stop.await_count == 1
    assert stop.await_args.args[2] == EXECUTION_STOP_LOAD_ABOVE_FORECAST
    assert stop.await_args.kwargs == {"scope": STOP_SCOPE_ROW}
    assert power_writes(live_surface) == []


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
