"""The dead-man staleness test against the 20/25 minute duration alternation.

Every duration write re-arms the vendor timer, and the written duration alternates
between 20 and 25 minutes. The timer end after a healthy write can therefore be
earlier than the reading taken before it. The staleness test must judge the timer
against the end the last write should have produced, not the pre-write reading.
All data here is synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.const import (
    DEADMAN_EXPECTED_END_TOLERANCE,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    STOP_SCOPE_ROW,
)
from custom_components.alpha_ems_manager.execution import decide
from tests.tariff_fixtures import confirmed_tariffs as confirmed_tariffs

from .test_beta23_lifecycle_reporting import WINDOW_START, charge_publication
from .test_beta24_live_charge import (
    drive_live_charge,
    evidence_at,
)
from .test_beta24_live_charge import (
    live_surface as live_surface,
)
from .test_stage_b_controller import progress_of

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

RUN = "run-1"
BASE = datetime(2026, 8, 25, 10, 0, tzinfo=UTC)


def at(minute: int, second: int = 0) -> datetime:
    """Return a synthetic instant ``minute`` minutes after the base hour."""
    return BASE + timedelta(minutes=minute, seconds=second)


def timer(end: datetime | None) -> SimpleNamespace:
    """Return a snapshot whose dead-man timer ends at ``end``."""
    return SimpleNamespace(dispatch_timer_finishes_at=end)


def record_write(coordinator, *, before, written_at: datetime, minutes: float) -> None:
    """Set the bookkeeping exactly as a duration write does."""
    coordinator._sustained_run_id = RUN
    coordinator._sustained_deadline = before
    coordinator._sustained_expected_end = written_at + timedelta(minutes=minutes)


@pytest.fixture
def coordinator(setup_integration: MockConfigEntry):
    """Return the real coordinator of a set-up integration."""
    return setup_integration.runtime_data


def stop_reason_at(coordinator, observed, now: datetime):
    """Return ``decide()``'s stop reason with the real staleness verdict."""
    when = WINDOW_START + timedelta(minutes=30)
    return decide(
        mode_executes=True,
        mode_off=False,
        targets=[charge_publication(WINDOW_START)],
        now=when,
        evidence=evidence_at(when),
        progress=progress_of(1.0),
        deadman_stale=coordinator._deadman_is_stale(timer(observed), RUN),
    ).stop_reason


# AC-2 ----------------------------------------------------------------------


def test_a_four_quarter_run_with_alternating_durations_is_never_stopped(
    coordinator,
) -> None:
    """Quarter refreshes at :00:05 alternate 20/25; a 25 write lands at :40:31."""
    # Timer end after each write is write time + duration, as the vendor does.
    writes = [
        (at(0, 5), 20),
        (at(15, 5), 25),
        (at(30, 5), 20),
        (at(40, 31), 25),  # mid-quarter sustain
        (at(45, 6), 20),
        (at(60, 5), 25),
    ]
    end = None
    boundaries = {at(15, 5), at(30, 5), at(45, 6), at(60, 5)}
    checked = 0
    for written_at, minutes in writes:
        if written_at in boundaries:
            # The refresh judges the timer left by the previous write(s) first.
            assert (
                stop_reason_at(coordinator, end, written_at)
                != EXECUTION_STOP_TIMER_NOT_REFRESHED
            ), written_at
            checked += 1
        record_write(coordinator, before=end, written_at=written_at, minutes=minutes)
        end = written_at + timedelta(minutes=minutes)
    assert checked == 4


async def test_a_driven_live_charge_is_never_stopped_for_the_timer(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
) -> None:
    """The real coordinator, bookkeeping and ``decide()`` over eight quarters."""
    coordinator, trace = await drive_live_charge(
        hass, config_data, frank, live_surface, quarters=8
    )
    assert all(
        row["stop_reason"] != EXECUTION_STOP_TIMER_NOT_REFRESHED for row in trace
    )
    assert coordinator._sustained_expected_end is not None
    assert (
        live_surface.steps_of("input_number.alpha_ems_dispatch_duration")
        or live_surface.deadlines
    )


# AC-3 / AC-1 ---------------------------------------------------------------


def test_the_exact_case_is_not_stale(coordinator) -> None:
    """Baseline 05:31, write at 45:06 with 20 min, timer 05:06 afterwards."""
    record_write(coordinator, before=at(65, 31), written_at=at(45, 6), minutes=20)
    assert coordinator._deadman_is_stale(timer(at(65, 6)), RUN) is False
    assert stop_reason_at(coordinator, at(65, 6), at(60, 5)) is None


# AC-4 ----------------------------------------------------------------------


def test_a_frozen_timer_after_a_25_minute_write_is_stale(coordinator) -> None:
    record_write(coordinator, before=at(40), written_at=at(45), minutes=25)
    assert coordinator._deadman_is_stale(timer(at(40)), RUN) is True
    assert (
        stop_reason_at(coordinator, at(40), at(60))
        == EXECUTION_STOP_TIMER_NOT_REFRESHED
    )


# AC-5 and tolerance edges --------------------------------------------------


@pytest.mark.parametrize(
    ("short_by_seconds", "stale"),
    [(0, False), (59, False), (60, False), (61, True), (300, True)],
)
def test_the_tolerance_edges(coordinator, short_by_seconds: int, stale: bool) -> None:
    assert timedelta(seconds=60) == DEADMAN_EXPECTED_END_TOLERANCE
    record_write(coordinator, before=at(50), written_at=at(45), minutes=25)
    observed = at(70) - timedelta(seconds=short_by_seconds)
    assert coordinator._deadman_is_stale(timer(observed), RUN) is stale


# AC-6 ----------------------------------------------------------------------


def test_after_a_restart_nothing_is_stale(coordinator) -> None:
    """Nothing is persisted: no run id, no expected end, so ``False``."""
    assert coordinator._sustained_run_id is None
    assert coordinator._sustained_expected_end is None
    assert coordinator._deadman_is_stale(timer(at(1)), RUN) is False
    # A leftover expected end of another run is never compared either.
    coordinator._sustained_deadline = at(0)
    coordinator._sustained_expected_end = at(30)
    assert coordinator._deadman_is_stale(timer(at(1)), RUN) is False
    # Same run but the expected end missing is also no evidence.
    coordinator._sustained_run_id = RUN
    coordinator._sustained_expected_end = None
    assert coordinator._deadman_is_stale(timer(at(1)), RUN) is False
    assert "restart" in (coordinator._deadman_is_stale.__doc__ or "")


# AC-7 ----------------------------------------------------------------------


def test_a_missing_reading_is_never_stale(coordinator) -> None:
    record_write(coordinator, before=at(40), written_at=at(45), minutes=25)
    assert coordinator._deadman_is_stale(timer(None), RUN) is False
    assert coordinator._deadman_is_stale(None, RUN) is False
    assert coordinator._deadman_is_stale(timer(at(40)), None) is False


# AC-10 ---------------------------------------------------------------------


def test_a_failed_25_to_20_write_is_the_pinned_blind_spot(coordinator) -> None:
    """The write failed, the timer keeps its old end: not flagged, by design."""
    previous = at(65, 31)
    record_write(coordinator, before=previous, written_at=at(45, 6), minutes=20)
    # Expected end 05:06 is below previous + tolerance, and the timer is unmoved.
    assert coordinator._deadman_is_stale(timer(previous), RUN) is False


# AC-11 ---------------------------------------------------------------------


def test_the_attribute_starts_empty_and_resets_on_abandon(coordinator) -> None:
    assert coordinator._sustained_expected_end is None
    record_write(coordinator, before=at(40), written_at=at(45), minutes=25)
    coordinator._abandon_execution(at(46), "test")
    assert coordinator._sustained_expected_end is None
    assert coordinator._sustained_deadline is None


async def test_the_attribute_resets_on_a_dispatch_scoped_stop(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
) -> None:
    """A verified row-scoped stop of a running dispatch clears the expectation."""
    coordinator, _ = await drive_live_charge(
        hass, config_data, frank, live_surface, quarters=3
    )
    assert coordinator._sustained_expected_end is not None
    stopped = await coordinator._async_stop_dispatch(
        live_surface._now, read_snapshot(hass), "test", scope=STOP_SCOPE_ROW
    )
    assert stopped is True
    assert coordinator._sustained_expected_end is None
    assert coordinator._sustained_deadline is None
    assert coordinator._sustained_run_id is None


# Duration transitions ------------------------------------------------------


def test_a_healthy_20_to_25_write_is_not_stale(coordinator) -> None:
    """The timer moves from 20 to 25 minutes ahead: later than before, never stale."""
    record_write(coordinator, before=at(20), written_at=at(15, 5), minutes=25)
    assert coordinator._deadman_is_stale(timer(at(40, 5)), RUN) is False


def test_a_healthy_25_to_20_write_ends_earlier_and_is_not_stale(coordinator) -> None:
    """The new end is earlier than the reading before the write, by design."""
    previous = at(40, 5)
    record_write(coordinator, before=previous, written_at=at(30, 5), minutes=20)
    observed = at(50, 5)
    assert observed > previous
    assert coordinator._deadman_is_stale(timer(observed), RUN) is False


def test_a_frozen_timer_after_a_20_minute_write_is_stale(coordinator) -> None:
    """A write that moved nothing is flagged on a rise of the expected end."""
    record_write(coordinator, before=at(10), written_at=at(15, 5), minutes=20)
    assert coordinator._deadman_is_stale(timer(at(10)), RUN) is True
    assert (
        stop_reason_at(coordinator, at(10), at(30))
        == EXECUTION_STOP_TIMER_NOT_REFRESHED
    )
