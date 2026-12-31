"""Replay of 30-12: a false dead-man stop at a quarter end, and stop evidence.

Mode: P0 fix (with #5193). Synthetic values. A running export campaign is
re-armed every minute with the alternating 150/180 s dead-man; across a quarter
boundary it is never stopped. A stale-looking timer in the last 90 s of an
on-target quarter is not a dead-man failure, while the real timeout still
stops. Every abort stop stores its trigger, and the fields survive a restart.
"""

from __future__ import annotations

from dataclasses import replace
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

from .test_beta24_live_charge import live_surface as live_surface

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


def judged(coordinator, snapshot, now) -> bool:
    """The verdict the control report acts on: measurement and quarter-end guard."""
    return coordinator._deadman_is_stale(
        snapshot, RUN
    ) and not coordinator._quarter_end_on_target(now)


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
            assert judged(coordinator, timer(end), at) is False, at
        end = write(coordinator, at, PAIR[minute % 2], end)


# AC-3 / AC-4 ---------------------------------------------------------------


def test_last_90_seconds_on_target_is_not_a_deadman_failure(coordinator) -> None:
    open_quarter(coordinator, remaining_kwh=0.0)
    write(coordinator, Q_START + timedelta(minutes=2), 3.0, Q_START)
    frozen = timer(Q_START)  # an obviously stale reading
    inside = Q_END - timedelta(seconds=27)  # 16:59:33
    assert judged(coordinator, frozen, inside) is False


def test_real_timeout_still_stops_outside_the_guard(coordinator) -> None:
    write(coordinator, Q_START + timedelta(minutes=2), 3.0, Q_START)
    frozen = timer(Q_START)
    mid = Q_START + timedelta(minutes=8)
    open_quarter(coordinator, remaining_kwh=0.0)
    assert judged(coordinator, frozen, mid) is True
    # Inside the last 90 s but far off target: still a failure.
    open_quarter(coordinator, remaining_kwh=0.9)
    inside = Q_END - timedelta(seconds=30)
    assert judged(coordinator, frozen, inside) is True
    # No quarter at all: unchanged behaviour.
    coordinator._quarter = None
    assert judged(coordinator, frozen, inside) is True
    # The measurement itself is unchanged by the guard.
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


# AC-2 / AC-3 / AC-4 through the real control report --------------------------


async def _stale_charge_step(
    hass, config_data, frank, live_surface, monkeypatch, *, minute, second, remaining
):
    """Own a live charge, make the real staleness test read stale, step once."""
    from .test_beta24_live_charge import owned_live_charge, step_once

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    run_id = coordinator._owned_run_id()
    assert run_id is not None
    # Real bookkeeping: the last write promised an end an hour away, the timer
    # entity reads the real, earlier end -> the real ``_deadman_is_stale`` is True.
    coordinator._sustained_run_id = run_id
    coordinator._sustained_deadline = live_surface.timer_finishes_at
    coordinator._sustained_expected_end = live_surface.timer_finishes_at + timedelta(
        hours=1
    )
    real = type(coordinator)._quarter_progress

    def progress(self, now):
        found = real(self, now)
        if found is None:
            return None
        return replace(
            found, battery_remaining_kwh=remaining, grid_remaining_kwh=remaining
        )

    monkeypatch.setattr(type(coordinator), "_quarter_progress", progress)
    return await step_once(
        hass, coordinator, live_surface, hour=10, minute=minute, second=second
    )


def _stop_reason(report) -> str | None:
    boundary = (report.get("execution") or {}).get("write_boundary") or {}
    return (
        boundary.get("stop_reason")
        if boundary.get("source") == "stage_b_reset"
        else None
    )


async def test_control_report_last_90_s_on_target_does_not_stop(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    report = await _stale_charge_step(
        hass, config_data, frank, live_surface, monkeypatch,
        minute=59, second=33, remaining=0.03,
    )  # fmt: skip
    assert _stop_reason(report) != EXECUTION_STOP_TIMER_NOT_REFRESHED


async def test_control_report_real_timeout_outside_the_guard_still_stops(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    mid = await _stale_charge_step(
        hass, config_data, frank, live_surface, monkeypatch,
        minute=45, second=0, remaining=0.4,
    )  # fmt: skip
    assert _stop_reason(mid) == EXECUTION_STOP_TIMER_NOT_REFRESHED


async def test_control_report_last_90_s_off_target_still_stops(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    report = await _stale_charge_step(
        hass, config_data, frank, live_surface, monkeypatch,
        minute=59, second=33, remaining=0.4,
    )  # fmt: skip
    assert _stop_reason(report) == EXECUTION_STOP_TIMER_NOT_REFRESHED


# Item 1: a refresh inside the vendor's re-arm latency -------------------------


async def _report_then_lagging_timer(
    hass, config_data, frank, live_surface, *, clear_refresh_stamp=False
):
    """Own a live charge, let a refresh re-arm it, then freeze the timer reading.

    The freeze is the vendor latency: the automation restarts the timer only
    after it sees the duration helper change, so a refresh within seconds of a
    write still reads the previous timer end.
    """
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_DURATION,
        DISPATCH_TIMER,
        SENSOR_DISPATCH_TIME,
    )

    from .forecast_helpers import NORMAL, local
    from .test_beta24_live_charge import owned_live_charge, step_once

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    if clear_refresh_stamp:
        coordinator._last_deadman_refresh_at = None
    # The 11:00 renewal wrote the 150 s step, as on 30-12 before 16:58:32.
    helper = hass.states.get(DISPATCH_DURATION)
    hass.states.async_set(DISPATCH_DURATION, "2.5", dict(helper.attributes))
    hass.states.async_set(SENSOR_DISPATCH_TIME, "150.0")
    end = local(NORMAL, 11, 0) + timedelta(seconds=150)
    hass.states.async_set(DISPATCH_TIMER, "active", {"finishes_at": end.isoformat()})
    before = hass.states.get(DISPATCH_TIMER)
    report = await step_once(hass, coordinator, live_surface, hour=11, minute=1)
    written = [float(c.data["value"]) for c in live_surface.steps_of(DISPATCH_DURATION)]
    assert written and written[-1] == 3.0, written
    assert _stop_reason(report) is None, report.get("execution")
    assert coordinator._sustained_written_at is not None
    # The previous end is still what the timer entity shows.
    hass.states.async_set(DISPATCH_TIMER, before.state, dict(before.attributes))
    return coordinator, step_once


async def test_refresh_one_second_after_a_rearm_does_not_stop(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """30-12: write at 16:58:32, ``deadman_not_refreshed`` at 16:58:33."""
    coordinator, step_once = await _report_then_lagging_timer(
        hass, config_data, frank, live_surface
    )
    report = await step_once(
        hass, coordinator, live_surface, hour=11, minute=1, second=1
    )
    assert _stop_reason(report) != EXECUTION_STOP_TIMER_NOT_REFRESHED


async def test_timer_still_frozen_after_the_settle_time_stops(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """A timer the write never moved is still a dead-man failure once judged."""
    coordinator, step_once = await _report_then_lagging_timer(
        hass, config_data, frank, live_surface
    )
    report = await step_once(
        hass, coordinator, live_surface, hour=11, minute=1, second=50
    )
    assert _stop_reason(report) == EXECUTION_STOP_TIMER_NOT_REFRESHED


async def test_real_refresh_stamp_survives_into_stop_and_gap_copies(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """#5308: a real refresh sets the stamp and the later gap carries it."""
    from .forecast_helpers import NORMAL, local

    coordinator, step_once = await _report_then_lagging_timer(
        hass, config_data, frank, live_surface, clear_refresh_stamp=True
    )
    refreshed_at = local(NORMAL, 11, 1)
    # The real re-arm (duration write at 11:01) set the stamp to that refresh.
    assert coordinator._last_deadman_refresh_at == refreshed_at
    assert not coordinator._dispatch_gap_records

    report = await step_once(
        hass, coordinator, live_surface, hour=11, minute=1, second=50
    )
    assert _stop_reason(report) == EXECUTION_STOP_TIMER_NOT_REFRESHED
    expected = refreshed_at.isoformat()
    gap = coordinator._dispatch_gap_records[0]
    assert gap["stop_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED
    assert gap["last_deadman_refresh_at"] == expected
    for entry in (coordinator._last_stop, coordinator._recent_stops[-1]):
        assert entry["last_deadman_refresh_at"] == expected

    stored = sanitise_diagnostics_counters(coordinator._diagnostics_counters_block())
    assert stored is not None
    assert stored["stops"][-1]["last_deadman_refresh_at"] == expected
    assert stored["gaps"][0]["last_deadman_refresh_at"] == expected


# AC-7: the 15:45Z sequence through the real control report --------------------


async def test_replay_15_45_fresh_run_reads_back_the_other_step_twice(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """A fresh run writes 3.0 min and reads back 2.5 min on both attempts.

    The 15:45Z ``safety`` stop followed exactly this read-back. With the #5193
    pair acceptance the other step of the pair is a landed write, also when the
    run has no previous step, so nothing may stop: no ``safety``, no
    ``readback_mismatch``, no error state, and the campaign carries on into the
    next quarter. The live charge harness stands in for the export campaign
    (the step is the same dead-man write on both).
    """
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_DURATION,
    )

    from .test_beta24_live_charge import owned_live_charge, step_once

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    run_id = coordinator._owned_run_id()
    # The 15:45 renewal left the 2.5 min step; the run has no previous step yet.
    helper = hass.states.get(DISPATCH_DURATION)
    hass.states.async_set(DISPATCH_DURATION, "2.5", dict(helper.attributes))
    coordinator._deadman_run_steps = None
    apply = live_surface._apply

    def lagging_readback(call, value: str) -> None:
        apply(call, value)
        if call.data["entity_id"] == DISPATCH_DURATION and float(value) == 3.0:
            # The timer re-armed, but every read-back shows the other step.
            state = hass.states.get(DISPATCH_DURATION)
            hass.states.async_set(DISPATCH_DURATION, "2.5", dict(state.attributes))

    live_surface._apply = lagging_readback
    stops_before = len(coordinator._recent_stops)
    reports = [
        await step_once(hass, coordinator, live_surface, hour=11, minute=m)
        for m in (1, 2, 15)
    ]
    written = [float(c.data["value"]) for c in live_surface.steps_of(DISPATCH_DURATION)]
    assert 3.0 in written, written
    assert hass.states.get(DISPATCH_DURATION).state == "2.5"
    for report in reports:
        assert report.get("state") != "error", report.get("execution")
        assert _stop_reason(report) is None, report.get("execution")
    accepted = list(getattr(coordinator, "_readback_alternation_accepted", []))
    assert any(
        r["expected_duration"] == 3.0 and r["got_duration"] == 2.5 for r in accepted
    ), accepted
    assert not coordinator._readback_failed_last_send
    assert list(coordinator._recent_stops)[stops_before:] == []
    assert coordinator._owned_run_id() == run_id
