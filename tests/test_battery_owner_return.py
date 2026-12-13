"""The battery owner replans on the live SoC before it returns to automatic."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.alpha_ems_manager.battery_owner import BatteryOwner
from custom_components.alpha_ems_manager.const import (
    CONF_STEERING,
    OWNER_RETURN_MAX_ATTEMPTS,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

#: The retired option value, spelled out for this test.
STEERING_LEGACY_DP = "legacy_dp"
START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
LATER = START + timedelta(seconds=5)


def _fake(steering: str = STEERING_LEGACY_DP, *, plan: object | None = None):
    """A bare coordinator in ``returning`` whose ``async_refresh`` is observable."""
    coord = object.__new__(AlphaEmsCoordinator)
    coord.battery_owner = BatteryOwner(state="returning")
    coord.entry = MagicMock()
    coord.entry.options = {CONF_STEERING: steering}
    coord.hass = MagicMock()
    coord.ems_live = MagicMock(own_mode_active=False)
    coord.async_update_listeners = MagicMock()
    coord.last_update_success = True
    coord.last_refresh_at = None
    coord._last_refresh_used_lp = False
    coord._lp_ran_this_refresh = False
    coord._owner_return_running = False
    coord._owner_return_attempts = 0
    coord._owner_return_started_at = START
    coord.states_at_refresh = []

    async def refresh() -> None:
        coord.states_at_refresh.append(coord.battery_owner.state)
        coord.last_refresh_at = LATER

    coord.async_refresh = AsyncMock(side_effect=refresh)
    coord._plan_stub = plan
    return coord


def _with_plan(plan):
    return patch.object(
        AlphaEmsCoordinator,
        "battery_plan",
        new_callable=PropertyMock,
        return_value=plan,
    )


async def test_returning_forces_a_refresh_before_automatic() -> None:
    coord = _fake()
    with _with_plan(object()):
        await coord._async_complete_owner_return()
    coord.async_refresh.assert_awaited_once()
    assert coord.states_at_refresh == ["returning"]
    assert coord.battery_owner.state == "automatic"
    coord.async_update_listeners.assert_called_once()


async def test_legacy_dp_needs_a_battery_plan() -> None:
    coord = _fake(STEERING_LEGACY_DP)
    with _with_plan(None):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "returning"
    assert coord._owner_return_attempts == 1
    coord.async_update_listeners.assert_not_called()
    with _with_plan(object()):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "automatic"
    assert coord._owner_return_attempts == 0


async def test_a_refresh_older_than_the_return_is_not_a_plan() -> None:
    coord = _fake()

    async def stale() -> None:
        coord.last_refresh_at = START - timedelta(seconds=1)

    coord.async_refresh = AsyncMock(side_effect=stale)
    with _with_plan(object()):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "returning"


async def test_ems_lp_needs_lp_or_a_dp_fallback() -> None:
    coord = _fake(STEERING_EMS_LP)
    with _with_plan(None):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "returning"
    coord._last_refresh_used_lp = True
    with _with_plan(None):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "automatic"

    fallback = _fake(STEERING_EMS_LP)
    fallback._last_refresh_used_lp = False
    with _with_plan(object()):
        await fallback._async_complete_owner_return()
    assert fallback.battery_owner.state == "automatic"


async def test_alphaess_own_completes_after_a_clean_refresh() -> None:
    coord = _fake(STEERING_ALPHAESS_OWN)
    coord.last_refresh_at = None

    async def clean() -> None:
        pass  # no plan, and not even a fresher ``last_refresh_at`` is needed

    coord.async_refresh = AsyncMock(side_effect=clean)
    with _with_plan(None):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "automatic"

    failed = _fake(STEERING_ALPHAESS_OWN)
    failed.last_update_success = False
    with _with_plan(None):
        await failed._async_complete_owner_return()
    assert failed.battery_owner.state == "returning"


async def test_an_exception_escaping_the_refresh_is_contained() -> None:
    coord = _fake()
    coord.async_refresh = AsyncMock(side_effect=RuntimeError("boom"))
    with _with_plan(object()):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "returning"
    assert coord._owner_return_attempts == 1
    assert coord._owner_return_running is False


async def test_the_warning_is_logged_once_at_the_attempt_limit(caplog) -> None:
    coord = _fake()
    caplog.set_level(logging.DEBUG)
    with _with_plan(None):
        for _ in range(OWNER_RETURN_MAX_ATTEMPTS + 3):
            await coord._async_complete_owner_return()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert coord._owner_return_attempts == OWNER_RETURN_MAX_ATTEMPTS + 3
    assert coord.battery_owner.state == "returning"


async def test_a_cancelled_completion_releases_the_guard() -> None:
    coord = _fake()
    gate = asyncio.Event()

    async def hang() -> None:
        await gate.wait()

    coord.async_refresh = AsyncMock(side_effect=hang)
    tasks: list[asyncio.Task] = []

    def create_task(coro):
        tasks.append(asyncio.get_running_loop().create_task(coro))
        return tasks[-1]

    coord.hass.async_create_task = create_task
    coord._owner_return_started_at = None
    coord._step_owner_return("returning")
    assert coord._owner_return_running is True
    task = tasks[-1]
    await asyncio.sleep(0)  # the task is now inside the refresh
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert coord._owner_return_running is False
    coord._step_owner_return("returning")  # a later tick schedules a new one
    assert coord._owner_return_running is True
    assert coord.async_refresh.await_count == 1
    gate.set()
    await asyncio.sleep(0)


async def test_a_task_cancelled_before_its_first_step_releases_the_guard() -> None:
    coord = _fake()
    tasks: list[asyncio.Task] = []

    def create_task(coro):
        tasks.append(asyncio.get_running_loop().create_task(coro))
        return tasks[-1]

    coord.hass.async_create_task = create_task
    coord._owner_return_started_at = None
    coord._step_owner_return("returning")
    task = tasks[-1]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert coord._owner_return_running is False


async def test_only_one_completion_runs_at_a_time() -> None:
    coord = _fake()
    coord._owner_return_started_at = None
    scheduled = []

    def create_task(coro):
        scheduled.append(coro)
        return MagicMock()

    coord.hass.async_create_task = create_task
    coord._step_owner_return("returning")
    coord._step_owner_return("returning")
    assert len(scheduled) == 1
    coord._owner_return_started_at = START
    with _with_plan(object()):
        await scheduled[0]
    assert coord.async_refresh.await_count == 1
    assert coord._owner_return_started_at is None  # reset on completion


def test_the_attempt_counter_resets_when_the_owner_leaves_returning() -> None:
    coord = _fake()
    coord.hass.async_create_task = lambda coro: coro.close() or MagicMock()
    coord._owner_return_started_at = None
    coord._step_owner_return("returning")
    started = coord._owner_return_started_at
    assert started is not None
    coord._owner_return_attempts = 3
    coord._owner_return_running = False
    # a new external sighting while returning moves the owner to external
    coord.battery_owner.observe(0.0, frozenset({"src_a"}))
    assert coord.battery_owner.state == "external"
    coord._step_owner_return(coord.battery_owner.state)
    assert coord._owner_return_attempts == 0
    assert coord._owner_return_started_at is None


def test_the_step_schedules_the_completion_only_from_returning() -> None:
    coord = _fake()
    coord.hass.loop.time = lambda: 0.0
    coord.hass.async_create_task = MagicMock(side_effect=lambda c: c.close())
    coord._owner_return_started_at = None
    coord.battery_owner = BatteryOwner(state="automatic")
    coord._step_battery_owner(reading=False)
    coord.hass.async_create_task.assert_not_called()
    coord.battery_owner = BatteryOwner(state="returning")
    coord._step_battery_owner(reading=False)
    coord.hass.async_create_task.assert_called_once()


async def test_a_failing_refresh_keeps_returning(setup_integration) -> None:
    coord = setup_integration.runtime_data
    coord.battery_owner.state = "returning"
    coord._owner_return_started_at = START
    with patch.object(
        AlphaEmsCoordinator, "_async_update_data", side_effect=UpdateFailed("down")
    ):
        await coord._async_complete_owner_return()
    assert coord.last_update_success is False
    assert coord.battery_owner.state == "returning"
    assert coord._owner_return_attempts == 1


async def test_the_lp_signal_survives_the_refresh(setup_integration) -> None:
    coord = setup_integration.runtime_data

    async def lp_ran(now, view, published_before=()):
        coord._lp_ran_this_refresh = True
        return coord.execution_targets

    with patch.object(coord, "_async_live_targets", side_effect=lp_ran):
        await coord.async_refresh()
    assert coord.last_update_success is True
    assert coord._last_refresh_used_lp is True
    assert coord._lp_ran_this_refresh is False

    async def no_lp(now, view, published_before=()):
        return coord.execution_targets

    with patch.object(coord, "_async_live_targets", side_effect=no_lp):
        await coord.async_refresh()  # a refresh without the LP clears the copy
    assert coord._last_refresh_used_lp is False


from tests.tariff_fixtures import confirmed_tariffs  # noqa: E402,F401

from .beta36_trace import PLAN_B, drive_quarter, opens_at, step_clock  # noqa: E402
from .test_beta36_lifecycle import (  # noqa: E402
    LiveSurface,
    start_the_charge_campaign,
)

#: The retired option value, spelled out for these tests.
STEERING_LEGACY_DP = "legacy_dp"


@pytest.fixture(autouse=True)
def _no_forecast_error_guard(monkeypatch):
    """These tests are about the plan after a takeover, not the load guard."""
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.dispatch.CHARGE_LOAD_ABOVE_FORECAST_KW",
        float("inf"),
    )


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_the_old_plan_is_not_reused(
    hass, config_data, source_entities, frank, live_surface: LiveSurface, monkeypatch
) -> None:
    """A plan armed before a takeover is replaced by a freshly admitted one."""
    coord = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    await drive_quarter(hass, coord, live_surface, 0, ticks=4)
    await drive_quarter(hass, coord, live_surface, 1, ticks=4)
    old_plan = coord._plan
    old_instance = coord._campaign_instance_id
    old_key = old_plan.admission_key
    assert len(old_plan.rows) >= 4

    # The takeover: the owner leaves automatic and the execution is abandoned.
    coord._abandon_execution(opens_at(2) + timedelta(minutes=1), "safety")
    coord.battery_owner.state = "returning"
    # The refresh below runs on a frozen test clock, so the start is far earlier.
    coord._owner_return_started_at = datetime(2000, 1, 1, tzinfo=UTC)

    # The one refresh runs on the frozen test clock, through the real planner.
    from .forecast_helpers import NORMAL, frozen, local

    moment = local(NORMAL, **step_clock(PLAN_B[1]))
    live_surface.at(moment)
    with frozen(moment):
        await coord._async_complete_owner_return()
    await hass.async_block_till_done()
    assert coord.last_update_success is True

    assert coord.battery_owner.state == "automatic"
    assert coord._plan is not None
    assert coord._plan is not old_plan
    assert coord._plan.admission_key != old_key
    assert coord._campaign_instance_id not in (None, old_instance)


async def test_lp_outage_hands_over_to_the_native_mode_without_a_plan() -> None:
    coord = _fake(STEERING_EMS_LP)
    coord.ems_live.own_mode_active = True  # the LP cannot steer this cycle
    with _with_plan(None):
        await coord._async_complete_owner_return()
    assert coord.battery_owner.state == "automatic"
