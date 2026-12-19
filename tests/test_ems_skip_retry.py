"""A skipped plan round (inputs not ready) schedules one capped retry refresh."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems_bridge import BridgeResult

from .test_ems_season_replan import NOW, Rig, _Timers

SKIPPED = BridgeResult(inputs=None, reason="no_forecast")


@pytest.fixture
def rig(monkeypatch):
    timers = _Timers()
    monkeypatch.setattr(ems_runner, "async_call_later", timers)
    r = Rig("off")
    r.timers = timers
    r.real_build = ems_runner.build_problem_inputs
    r.skip = True
    monkeypatch.setattr(
        ems_runner,
        "build_problem_inputs",
        lambda snap: SKIPPED if r.skip else r.real_build(snap),
    )
    return r


def _round(rig, n=0):
    rig.run(None, at=NOW + timedelta(seconds=n))


def test_first_skip_schedules_one_retry(rig):
    _round(rig)
    assert [d for d, _ in rig.timers.pending] == [ems_runner.SKIP_RETRY_SECONDS]


def test_second_skip_while_pending_schedules_nothing_more(rig):
    _round(rig)
    _round(rig, 1)
    assert len(rig.timers.pending) == 1
    assert rig.coord.ems_shadow._skip_streak == 2


def test_streak_boundary_and_log(rig, caplog):
    runner = rig.coord.ems_shadow
    scheduled = []
    for n in range(1, ems_runner.SKIP_ERROR_ROUNDS + 2):
        before = len(rig.timers.pending)
        _round(rig, n)
        assert runner._skip_streak == n
        scheduled.append(len(rig.timers.pending) - before)
        if rig.timers.pending:  # the retry fires before the next round
            _, action = rig.timers.pending[0]
            rig.coord.async_refresh = _noop
            asyncio.run(action(None))
            rig.timers.pending.clear()
    assert scheduled == [1, 1, 0, 0]
    assert "skipped: no_forecast" in caplog.text
    assert "3 rounds in a row" in caplog.text


async def _noop():
    return None


def test_success_resets_streak_and_leaves_no_retry(rig):
    runner = rig.coord.ems_shadow
    _round(rig)
    rig.timers.pending[0][1]  # pending retry exists
    runner.cancel_retry()
    assert runner._skip_streak == 1
    rig.skip = False
    _round(rig, 5)
    assert runner._skip_streak == 0
    assert rig.timers.pending == [] and runner._retry_unsub is None


def test_cancel_retry_drops_skip_retry(rig):
    _round(rig)
    rig.coord.ems_shadow.cancel_retry()
    assert rig.timers.pending == [] and rig.timers.cancelled == 1
    assert rig.coord.ems_shadow._retry_unsub is None


def test_pending_debounce_retry_blocks_skip_retry_until_it_fires(rig):
    runner = rig.coord.ems_shadow
    runner._schedule_retry(rig.coord, 40)
    handle = runner._retry_unsub
    _round(rig)
    assert runner._retry_unsub is handle
    assert [d for d, _ in rig.timers.pending] == [40]
    refreshed = []

    async def refresh():
        refreshed.append(1)

    rig.coord.async_refresh = refresh
    asyncio.run(rig.timers.pending.pop()[1](None))
    assert refreshed == [1] and runner._retry_unsub is None
    _round(rig, 50)
    assert [d for d, _ in rig.timers.pending] == [ems_runner.SKIP_RETRY_SECONDS]


def test_last_round_at_ignores_skipped_rounds_and_records_real_ones(rig):
    runner = rig.coord.ems_shadow
    assert runner.last_round_at is None
    _round(rig)
    assert runner.last_round_at is None and runner.retry_pending is True
    runner.cancel_retry()
    assert runner.retry_pending is False
    rig.skip = False
    _round(rig, 5)
    assert runner.last_round_at == NOW + timedelta(seconds=5)


def _skip_records(caplog):
    return [r for r in caplog.records if "plan round skipped" in r.getMessage()]


def test_first_no_forecast_skip_before_any_round_logs_info(rig, caplog):
    caplog.set_level("DEBUG")
    runner = rig.coord.ems_shadow
    assert runner._last_round_at is None
    runner._note_skip("no_forecast")
    assert [r.levelname for r in _skip_records(caplog)] == ["INFO"]


def test_first_no_forecast_skip_after_a_round_logs_warning(rig, caplog):
    caplog.set_level("DEBUG")
    runner = rig.coord.ems_shadow
    runner._last_round_at = NOW
    runner._note_skip("no_forecast")
    assert [r.levelname for r in _skip_records(caplog)] == ["WARNING"]


def test_first_other_skip_before_any_round_logs_warning(rig, caplog):
    caplog.set_level("DEBUG")
    runner = rig.coord.ems_shadow
    runner._note_skip("no_soc")
    assert [r.levelname for r in _skip_records(caplog)] == ["WARNING"]


def test_third_skip_is_error_when_first_was_info(rig, caplog):
    caplog.set_level("DEBUG")
    runner = rig.coord.ems_shadow
    for _ in range(ems_runner.SKIP_ERROR_ROUNDS):
        runner._note_skip("no_forecast")
    levels = [r.levelname for r in _skip_records(caplog)]
    assert levels[0] == "INFO"
    assert levels[-1] == "ERROR"
    assert "WARNING" not in levels
