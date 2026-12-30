"""Replay of 30-12: a false dead-man stop at a quarter end, and stop evidence.

Mode: P0 fix (with #5193). Synthetic values. A running export campaign is
re-armed every minute with the alternating 150/180 s dead-man; across a quarter
boundary it is never stopped. A stale-looking timer in the last 90 s of an
on-target quarter is not a dead-man failure, while the real timeout still
stops. Every abort stop stores its trigger, and the fields survive a restart.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_TIME_MIN_SECONDS,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_STOP_SAFETY,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    STOP_SCOPE_ABORT,
)
from custom_components.alpha_ems_manager.storage import (
    sanitise_diagnostics_counters,
)
from tests.tariff_fixtures import confirmed_tariffs as confirmed_tariffs

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

RUN = "run-1"
Q_START = datetime(2026, 12, 30, 16, 45, tzinfo=UTC)
Q_END = Q_START + timedelta(minutes=15)
PAIR = (2.5, 3.0)


@pytest.fixture
def coordinator(setup_integration: MockConfigEntry):
    return setup_integration.runtime_data


def timer(end):
    return SimpleNamespace(dispatch_timer_finishes_at=end)


def open_quarter(coordinator, *, remaining_kwh: float, objective_kwh: float = 1.0):
    """Install a synthetic open export quarter with the given progress."""
    coordinator._quarter = SimpleNamespace(
        intent=EXECUTION_INTENT_NET_EXPORT,
        quarter_start=Q_START,
        quarter_end=Q_END,
        plan_id="plan-1",
        seconds_remaining=lambda moment: max(0.0, (Q_END - moment).total_seconds()),
        objective_kwh=lambda: objective_kwh,
    )
    coordinator._quarter_progress = lambda moment: SimpleNamespace(
        battery_remaining_kwh=remaining_kwh, grid_remaining_kwh=remaining_kwh
    )


def write(coordinator, at: datetime, minutes: float, before):
    coordinator._sustained_run_id = RUN
    coordinator._sustained_deadline = before
    coordinator._sustained_expected_end = at + timedelta(minutes=minutes)
    coordinator._last_deadman_refresh_at = at
    return at + timedelta(minutes=minutes)


# AC-2 ----------------------------------------------------------------------


def test_per_minute_refresh_with_alternating_pair_never_goes_stale(
    coordinator,
) -> None:
    open_quarter(coordinator, remaining_kwh=0.0)
    end = None
    start = Q_START + timedelta(minutes=10)
    for minute in range(10):  # 16:55 .. 17:04, across the 17:00 boundary
        at = start + timedelta(minutes=minute, seconds=33)
        if end is not None:
            assert coordinator._deadman_is_stale(timer(end), RUN, at) is False, at
        end = write(coordinator, at, PAIR[minute % 2], end)


# AC-3 / AC-4 ---------------------------------------------------------------


def test_last_90_seconds_on_target_is_not_a_deadman_failure(coordinator) -> None:
    open_quarter(coordinator, remaining_kwh=0.0)
    write(coordinator, Q_START + timedelta(minutes=2), 3.0, Q_START)
    frozen = timer(Q_START)  # an obviously stale reading
    inside = Q_END - timedelta(seconds=27)  # 16:59:33, the 30-12 stop
    assert coordinator._deadman_is_stale(frozen, RUN, inside) is False


def test_real_timeout_still_stops_outside_the_guard(coordinator) -> None:
    write(coordinator, Q_START + timedelta(minutes=2), 3.0, Q_START)
    frozen = timer(Q_START)
    mid = Q_START + timedelta(minutes=8)
    open_quarter(coordinator, remaining_kwh=0.0)
    assert coordinator._deadman_is_stale(frozen, RUN, mid) is True
    # Inside the last 90 s but far off target: still a failure.
    open_quarter(coordinator, remaining_kwh=0.9)
    inside = Q_END - timedelta(seconds=30)
    assert coordinator._deadman_is_stale(frozen, RUN, inside) is True
    # No quarter at all: unchanged behaviour.
    coordinator._quarter = None
    assert coordinator._deadman_is_stale(frozen, RUN, inside) is True
    # Without ``now`` (older callers) nothing changes either.
    open_quarter(coordinator, remaining_kwh=0.0)
    assert coordinator._deadman_is_stale(frozen, RUN) is True


# AC-5 / AC-6 ---------------------------------------------------------------


def test_deadman_abort_stop_stores_its_trigger_everywhere(coordinator) -> None:
    open_quarter(coordinator, remaining_kwh=0.18)
    now = Q_END - timedelta(seconds=87)
    coordinator._last_deadman_refresh_at = now - timedelta(seconds=61)
    coordinator._deadman_last_check = {"readback_duration_min": 2.5}
    coordinator._last_start_write = Q_START
    coordinator._note_stop(
        now,
        EXECUTION_STOP_TIMER_NOT_REFRESHED,
        STOP_SCOPE_ABORT,
        "test",
    )
    for entry in (coordinator._last_stop, coordinator._recent_stops[-1]):
        assert entry["inhibit_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
        assert (
            entry["last_deadman_refresh_at"]
            == (now - timedelta(seconds=61)).isoformat()
        )
        assert entry["last_readback_duration_min"] == 2.5
        assert entry["remaining_objective_kwh"] == 0.18
    gap = coordinator._dispatch_gap_records[0]
    assert gap["stop_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
    assert gap["inhibit_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
    assert gap["last_readback_duration_min"] == 2.5
    assert gap["remaining_objective_kwh"] == 0.18

    # Stored and restored.
    block = coordinator._diagnostics_counters_block()
    stored = sanitise_diagnostics_counters(block)
    assert stored is not None
    for source in (stored["stops"][-1], stored["gaps"][0]):
        assert source["inhibit_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
        assert source["last_readback_duration_min"] == 2.5
        assert source["remaining_objective_kwh"] == 0.18
    restored = coordinator._stop_from_storage(stored["stops"][-1])
    assert restored["last_deadman_refresh_at"] == entry["last_deadman_refresh_at"]
    assert restored["inhibit_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
    # An old stored entry without the new keys restores with ``None``.
    old = coordinator._stop_from_storage({"at": "x", "reason": "safety"})
    assert old["inhibit_reason"] is None
    assert old["last_deadman_refresh_at"] is None


def test_safety_stop_names_the_verdict_inhibit(coordinator) -> None:
    open_quarter(coordinator, remaining_kwh=0.1)
    coordinator._last_verdict_inhibit = "grid_stale"
    now = Q_END - timedelta(seconds=37)
    coordinator._note_stop(now, EXECUTION_STOP_SAFETY, STOP_SCOPE_ABORT, "test")
    assert coordinator._last_stop["inhibit_reason"] == "grid_stale"
    # No evidence at all still gives a non-empty abort reason.
    coordinator._last_verdict_inhibit = None
    coordinator._deadman_last_check = None
    coordinator._last_deadman_refresh_at = None
    coordinator._note_stop(now, EXECUTION_STOP_SAFETY, STOP_SCOPE_ABORT, "test")
    assert coordinator._last_stop["inhibit_reason"] == EXECUTION_STOP_SAFETY
    assert coordinator._last_stop["last_deadman_refresh_at"] is None
    assert coordinator._last_stop["last_readback_duration_min"] is None


# AC-7 ----------------------------------------------------------------------


def test_replay_15_45_alternation_readback_is_not_a_failure(coordinator) -> None:
    """The 15:58:23 error followed by a 15:59:23 ``safety`` stop.

    The error was the alternation read-back (the other step of the 150/180 s
    pair, or one step late). After #5193 either order of the pair is accepted,
    so the next refresh has no failed send to turn into a stop; both values are
    inside the safety duration range, so the duration inhibit cannot fire.
    """
    assert coordinator._is_run_alternation_step(3.0, 2.5) is True
    assert coordinator._is_run_alternation_step(2.5, 3.0) is True
    assert coordinator._is_run_alternation_step(2.5, 2.5) is True
    assert coordinator._is_run_alternation_step(3.0, 20.0) is False
    from custom_components.alpha_ems_manager.alphaess_device import (
        DEADMAN_FALLBACK_MINUTES,
    )

    for minutes in PAIR:
        assert (
            DISPATCH_TIME_MIN_SECONDS / 60 <= minutes <= max(DEADMAN_FALLBACK_MINUTES)
        )
