"""The battery owner advances on the existing 60 s tick and quarter boundary."""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.alpha_ems_manager.battery_owner import BatteryOwner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _coord(clock: list[float]) -> AlphaEmsCoordinator:
    coord = object.__new__(AlphaEmsCoordinator)
    coord.battery_owner = BatteryOwner()
    coord.hass = MagicMock()
    coord.hass.loop.time = lambda: clock[0]
    coord.async_update_listeners = MagicMock()
    coord._start_readback_retry = False
    # The release coroutine is scheduled on a takeover; close it unrun here.
    coord.hass.async_create_task = lambda coro: coro.close()
    return coord


def _tick(coord, clock, t, sources):
    clock[0] = t
    with patch.object(
        AlphaEmsCoordinator, "_battery_owner_sources", return_value=frozenset(sources)
    ):
        coord._step_battery_owner(reading=True)


async def test_init_creates_an_automatic_owner(setup_integration) -> None:
    coord = setup_integration.runtime_data
    assert isinstance(coord.battery_owner, BatteryOwner)
    assert coord.battery_owner.state == "automatic"


def test_a_coordinator_built_with_new_has_no_owner_and_does_not_crash() -> None:
    coord = object.__new__(AlphaEmsCoordinator)
    coord._step_battery_owner(reading=True)


def test_a_source_sighting_makes_the_owner_external() -> None:
    clock = [0.0]
    coord = _coord(clock)
    _tick(coord, clock, 0, {"src_a"})
    assert coord.battery_owner.state == "external"


def test_two_clear_readings_over_sixty_seconds_return_the_owner() -> None:
    clock = [0.0]
    coord = _coord(clock)
    _tick(coord, clock, 0, {"src_a"})
    _tick(coord, clock, 30, set())
    _tick(coord, clock, 60, set())
    assert coord.battery_owner.state == "external"
    _tick(coord, clock, 90, set())
    assert coord.battery_owner.state == "returning"


def test_two_clear_readings_thirty_seconds_apart_do_not_return_the_owner() -> None:
    clock = [0.0]
    coord = _coord(clock)
    _tick(coord, clock, 0, {"src_a"})
    _tick(coord, clock, 30, set())
    _tick(coord, clock, 60, set())
    assert coord.battery_owner.state == "external"


def test_manual_expires_on_the_quarter_boundary() -> None:
    clock = [0.0]
    coord = _coord(clock)
    coord.battery_owner.start_manual(0.0, 900)
    coord._sample = MagicMock()
    coord.hass.async_create_task = MagicMock()
    coord.async_request_refresh = MagicMock()
    clock[0] = 899
    coord._handle_quarter_boundary(NOW)
    assert coord.battery_owner.state == "manual"
    clock[0] = 900
    coord._handle_quarter_boundary(NOW)
    assert coord.battery_owner.state != "manual"


def test_listeners_are_updated_only_on_a_state_change() -> None:
    clock = [0.0]
    coord = _coord(clock)
    _tick(coord, clock, 0, set())
    coord.async_update_listeners.assert_not_called()
    _tick(coord, clock, 10, {"src_a"})
    coord.async_update_listeners.assert_called_once()
    _tick(coord, clock, 20, {"src_a"})
    coord.async_update_listeners.assert_called_once()


def test_a_failing_owner_step_does_not_stop_sampling(caplog) -> None:
    clock = [0.0]
    coord = _coord(clock)
    coord._async_physical_tick = MagicMock(return_value="coro")
    coord.hass.async_create_task = MagicMock()
    with (
        patch.object(BatteryOwner, "observe", side_effect=RuntimeError("boom")),
        patch.object(AlphaEmsCoordinator, "_sample") as sample,
        patch.object(AlphaEmsCoordinator, "_snapshot_open_integration"),
        patch.object(AlphaEmsCoordinator, "_sample_balance"),
        caplog.at_level(logging.ERROR),
    ):
        coord._handle_safety_sample(NOW)
    sample.assert_called_once()
    coord._async_physical_tick.assert_called_once()
    coord.hass.async_create_task.assert_called()
    assert "Battery owner step failed" in caplog.text


def test_no_new_listener_is_registered() -> None:
    src = inspect.getsource(AlphaEmsCoordinator.async_start)
    # The safety sample, plus the read-only backup reserve read-back refresh.
    assert src.count("async_track_time_interval(") == 2
    assert "self._handle_backup_reserve_readback," in src
    # The quarter boundary, plus the daily local tariff status check (#2692),
    # which fires once at local midnight, reads the bundled registry only and
    # touches no device.
    assert src.count("async_track_time_change(") == 2
    assert "owner" not in src


# --- the release the tick schedules (restored from the pre-978c080 coverage) ---


def _release_fake(state: str, *, plan: object | None = None, carried: object = None):
    """A bare coordinator whose dispatch stop (the only write site) is counted."""
    coord = object.__new__(AlphaEmsCoordinator)
    coord.battery_owner = BatteryOwner(state=state)
    coord.hass = MagicMock()
    coord.async_update_listeners = MagicMock()
    coord._execution_lock = asyncio.Lock()
    coord._plan = plan
    coord._carried = carried
    coord._owned_run_id = lambda: None
    coord._schedule_options = {}
    stops = AsyncMock()
    coord._async_stop_dispatch = stops
    return coord, stops


async def test_a_release_with_a_claim_stops_the_dispatch_once() -> None:
    coord, stops = _release_fake("manual", plan=object())
    with patch(f"{AlphaEmsCoordinator.__module__}.read_snapshot"):
        await coord._async_release_for_owner(NOW)
    assert stops.await_count == 1
    assert stops.await_args.args[2] == "manual_takeover"


async def test_the_release_is_idempotent() -> None:
    """The stop clears the claim, so the second release writes nothing."""
    coord, stops = _release_fake("manual", plan=object())

    async def stop(*_args, **_kwargs) -> None:
        coord._plan = None

    stops.side_effect = stop
    with patch(f"{AlphaEmsCoordinator.__module__}.read_snapshot"):
        await coord._async_release_for_owner(NOW)
        await coord._async_release_for_owner(NOW)
    assert stops.await_count == 1


async def test_with_nothing_claimed_nothing_is_written() -> None:
    coord, stops = _release_fake("manual")
    with patch(f"{AlphaEmsCoordinator.__module__}.read_snapshot"):
        await coord._async_release_for_owner(NOW)
    assert stops.await_count == 0


async def test_a_stale_trigger_with_the_owner_back_to_automatic_is_a_no_op() -> None:
    coord, stops = _release_fake("automatic", plan=object())
    with patch(f"{AlphaEmsCoordinator.__module__}.read_snapshot"):
        await coord._async_release_for_owner(NOW)
    assert stops.await_count == 0
    assert coord._plan is not None


async def test_a_tick_to_manual_releases_exactly_once() -> None:
    coord, stops = _release_fake("automatic", plan=object())
    coord.hass.async_create_task = asyncio.ensure_future

    async def stop(*_args, **_kwargs) -> None:
        coord._plan = None

    stops.side_effect = stop
    with (
        patch(f"{AlphaEmsCoordinator.__module__}.read_snapshot"),
        patch.object(
            BatteryOwner,
            "observe",
            lambda self, now, sources: self.start_manual(now, 3600),
        ),
        patch.object(
            AlphaEmsCoordinator, "_battery_owner_sources", return_value=frozenset()
        ),
    ):
        coord.hass.loop.time = lambda: 0.0
        coord._step_battery_owner(reading=True)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        # A second reading in the same state is not a change and schedules nothing.
        coord._step_battery_owner(reading=True)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    assert coord.battery_owner.state == "manual"
    assert stops.await_count == 1
