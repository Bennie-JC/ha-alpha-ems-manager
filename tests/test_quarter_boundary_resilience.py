"""Quarter boundary: a failing bookkeeping step never blocks the plan refresh."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

NOW = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)  # hourly: run_health fires


def _coord() -> MagicMock:
    coord = MagicMock()
    coord._outage_quarters = ()
    coord._role_entities = {}
    return coord


def _run(coord: MagicMock, failing: str) -> None:
    boom = RuntimeError("boom")
    targets = {
        "record_outdoor": patch.object(mod, "record_outdoor", side_effect=boom),
        "record_indoor": patch.object(mod, "record_indoor", side_effect=boom),
        "run_health": patch.object(mod, "run_health", side_effect=boom),
    }
    if failing in ("sample", "battery_owner"):
        attr = "_sample" if failing == "sample" else "_step_battery_owner"
        getattr(coord, attr).side_effect = boom
    with (
        patch.object(mod, "entry_options", return_value={}),
        patch.object(mod, "observed_outdoor_c", return_value=4.5),
        patch.object(mod, "observed_indoor_c", return_value=21.0),
        patch.object(mod, "record_outdoor"),
        patch.object(mod, "record_indoor"),
        patch.object(mod, "run_health"),
    ):
        if failing in targets:
            with targets[failing]:
                mod.AlphaEmsCoordinator._handle_quarter_boundary(coord, NOW)
        else:
            mod.AlphaEmsCoordinator._handle_quarter_boundary(coord, NOW)


@pytest.mark.parametrize(
    "step",
    ["sample", "battery_owner", "record_outdoor", "record_indoor", "run_health"],
)
def test_failing_step_still_requests_refresh_and_warns(
    step: str, caplog: pytest.LogCaptureFixture
) -> None:
    coord = _coord()
    with caplog.at_level(logging.DEBUG, logger=mod.__name__):
        _run(coord, step)
    coord.hass.async_create_task.assert_called_once()
    coord.async_request_refresh.assert_called_once()
    coord._arm_quarter_watchdog.assert_called_once()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert f"quarter boundary step {step} failed" in warnings[0].getMessage()


def test_no_failure_runs_every_step_without_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = _coord()
    with caplog.at_level(logging.DEBUG, logger=mod.__name__):
        _run(coord, "none")
    coord._sample.assert_called_once()
    coord._step_battery_owner.assert_called_once_with(reading=False)
    coord.async_request_refresh.assert_called_once()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_tick_is_logged_at_debug_with_the_boundary_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG, logger=mod.__name__):
        _run(_coord(), "none")
    ticks = [r for r in caplog.records if "Quarter tick received" in r.getMessage()]
    assert len(ticks) == 1
    assert ticks[0].levelno == logging.DEBUG
    assert str(NOW) in ticks[0].getMessage()


def test_unexpected_error_outside_a_step_still_requests_refresh() -> None:
    coord = _coord()
    with (
        patch.object(mod, "entry_options", side_effect=RuntimeError("x")),
        pytest.raises(RuntimeError),
    ):
        mod.AlphaEmsCoordinator._handle_quarter_boundary(coord, NOW)
    coord.async_request_refresh.assert_called_once()


# --- watchdog -------------------------------------------------------------


def _watch_coord(last_round_at: datetime | None, retry: bool) -> MagicMock:
    coord = MagicMock()
    shadow = ShadowRunner()
    shadow._last_round_at = last_round_at
    shadow._retry_unsub = (lambda: None) if retry else None
    coord.ems_shadow = shadow
    coord.async_refresh = AsyncMock()
    return coord


async def _fire(coord: MagicMock, now: datetime) -> None:
    with patch.object(mod.dt_util, "utcnow", return_value=now):
        await mod.AlphaEmsCoordinator._quarter_watchdog_fire(coord, now)


async def test_watchdog_forces_a_refresh_when_no_round_ran_this_quarter() -> None:
    now = NOW + timedelta(seconds=35)
    for last in (None, NOW - timedelta(minutes=1)):
        coord = _watch_coord(last, retry=False)
        await _fire(coord, now)
        coord.async_refresh.assert_awaited_once()
        assert coord._quarter_watchdog_unsub is None


async def test_watchdog_does_nothing_when_a_round_ran_this_quarter() -> None:
    coord = _watch_coord(NOW + timedelta(seconds=6), retry=False)
    await _fire(coord, NOW + timedelta(seconds=35))
    coord.async_refresh.assert_not_awaited()


async def test_watchdog_does_nothing_when_a_retry_is_pending() -> None:
    coord = _watch_coord(None, retry=True)
    await _fire(coord, NOW + timedelta(seconds=35))
    coord.async_refresh.assert_not_awaited()


async def test_watchdog_swallows_a_failing_refresh() -> None:
    coord = _watch_coord(None, retry=False)
    coord.async_refresh.side_effect = RuntimeError("x")
    await _fire(coord, NOW + timedelta(seconds=35))


def test_arm_cancels_the_previous_handle_and_sets_a_new_one() -> None:
    coord = MagicMock()
    old = MagicMock()
    coord._quarter_watchdog_unsub = old
    coord._cancel_quarter_watchdog_handle = lambda: (
        mod.AlphaEmsCoordinator._cancel_quarter_watchdog_handle(coord)
    )
    with patch.object(mod, "async_call_later", return_value="new") as later:
        mod.AlphaEmsCoordinator._arm_quarter_watchdog(coord)
    old.assert_called_once()
    assert later.call_args.args[1] == mod.QUARTER_WATCHDOG_SECONDS == 30
    assert coord._quarter_watchdog_unsub == "new"
