"""Regression: three quarter transitions that the dead-man judged wrongly.

Each case gives the instants of the writes and the judgements (times only,
synthetic) and checks the staleness verdict and ``decide()`` with the real verdict.
Every case has a negative twin where the timer is not renewed, which must still be
stale. The driven tests run the real coordinator for a 1.5 kW and a 10 kW row, so
the quarter authority of a row cannot change the outcome.
"""

from __future__ import annotations

from datetime import timedelta
from functools import partial

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    LIFECYCLE_DEADMAN_EXPIRED,
)

from . import test_beta24_live_charge as live_module
from .test_deadman_rearm_alternation import (
    RUN,
    at,
    drive_live_charge,
    record_write,
    stop_reason_at,
    timer,
)
from .test_deadman_rearm_alternation import (
    confirmed_tariffs as confirmed_tariffs,
)
from .test_deadman_rearm_alternation import (
    coordinator as coordinator,
)
from .test_deadman_rearm_alternation import (
    live_surface as live_surface,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

DEADMAN_STOPS = {EXECUTION_STOP_TIMER_NOT_REFRESHED, LIFECYCLE_DEADMAN_EXPIRED}
ROW_KW = (1.5, 10.0)


def judge(coordinator, observed, now) -> bool:
    """Return the staleness verdict, asserting ``decide()`` agrees with it."""
    stale = coordinator._deadman_is_stale(timer(observed), RUN)
    reason = stop_reason_at(coordinator, observed, now)
    assert (reason == EXECUTION_STOP_TIMER_NOT_REFRESHED) is stale
    if not stale:
        assert reason not in DEADMAN_STOPS
    return stale


# Case A: armed 15:06 (20), refresh 30:18 re-arms with 25, tick 30:31 -----------


def test_case_a_not_stale_at_the_refresh_or_the_tick(coordinator) -> None:
    arm_end = at(15, 6) + timedelta(minutes=20)
    record_write(coordinator, before=None, written_at=at(15, 6), minutes=20)
    assert judge(coordinator, arm_end, at(30, 18)) is False
    # The refresh re-arms with 25: the timer restarts and ends 20 s sooner than a
    # reading plus 25 would suggest from the pre-write baseline.
    record_write(coordinator, before=arm_end, written_at=at(30, 18), minutes=25)
    renewed = at(30, 18) + timedelta(minutes=25)
    assert judge(coordinator, renewed, at(30, 31)) is False


def test_case_a_twin_an_unrenewed_timer_is_stale_at_the_tick(coordinator) -> None:
    arm_end = at(15, 6) + timedelta(minutes=20)
    record_write(coordinator, before=None, written_at=at(15, 6), minutes=20)
    record_write(coordinator, before=arm_end, written_at=at(30, 18), minutes=25)
    assert judge(coordinator, arm_end, at(30, 31)) is True


# Case B: armed 45:06 (20), refresh 60:05 re-arms with 25, or 20 -----------------


@pytest.mark.parametrize("rearm_minutes", [25, 20])
def test_case_b_not_stale_at_the_boundary_refresh(coordinator, rearm_minutes) -> None:
    arm_end = at(45, 6) + timedelta(minutes=20)
    record_write(coordinator, before=None, written_at=at(45, 6), minutes=20)
    assert judge(coordinator, arm_end, at(60, 5)) is False
    record_write(
        coordinator, before=arm_end, written_at=at(60, 5), minutes=rearm_minutes
    )
    renewed = at(60, 5) + timedelta(minutes=rearm_minutes)
    assert judge(coordinator, renewed, at(60, 31)) is False


@pytest.mark.parametrize("rearm_minutes", [25, 20])
def test_case_b_twin_an_unrenewed_timer_is_stale(coordinator, rearm_minutes) -> None:
    arm_end = at(45, 6) + timedelta(minutes=20)
    record_write(coordinator, before=None, written_at=at(45, 6), minutes=20)
    record_write(
        coordinator, before=arm_end, written_at=at(60, 5), minutes=rearm_minutes
    )
    # The end stays at the arm's end, well before the written duration's end.
    assert judge(coordinator, arm_end, at(60, 31)) is True


# Case C: armed 15:06 (20), tick 29:31 lowers power, refresh 30:18 re-arms (25) --


def test_case_c_a_power_tick_does_not_disturb_the_verdict(coordinator) -> None:
    arm_end = at(15, 6) + timedelta(minutes=20)
    record_write(coordinator, before=None, written_at=at(15, 6), minutes=20)
    # The tick writes power only: no duration write, so the bookkeeping is as is.
    assert judge(coordinator, arm_end, at(29, 31)) is False
    assert judge(coordinator, arm_end, at(30, 18)) is False
    record_write(coordinator, before=arm_end, written_at=at(30, 18), minutes=25)
    assert judge(coordinator, at(30, 18) + timedelta(minutes=25), at(45, 6)) is False


def test_case_c_twin_an_unrenewed_timer_after_the_refresh_is_stale(
    coordinator,
) -> None:
    arm_end = at(15, 6) + timedelta(minutes=20)
    record_write(coordinator, before=None, written_at=at(15, 6), minutes=20)
    assert judge(coordinator, arm_end, at(29, 31)) is False
    record_write(coordinator, before=arm_end, written_at=at(30, 18), minutes=25)
    assert judge(coordinator, arm_end, at(45, 6)) is True


# Both row sizes through the real coordinator ------------------------------------


@pytest.mark.parametrize("row_kw", ROW_KW)
async def test_driven_run_is_not_stopped_for_either_row_size(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface,
    monkeypatch,
    row_kw,
) -> None:
    monkeypatch.setattr(
        live_module,
        "lp_charge_outcome",
        partial(live_module.lp_charge_outcome, kwh=row_kw * 0.25),
    )
    _, trace = await drive_live_charge(
        hass, config_data, frank, live_surface, quarters=8
    )
    assert any(row["authorized"] for row in trace), trace
    assert len(live_surface.deadlines) >= 3
    assert all(row["stop_reason"] not in DEADMAN_STOPS for row in trace), trace


@pytest.mark.parametrize("row_kw", ROW_KW)
async def test_driven_twin_a_frozen_timer_still_stops_either_row_size(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface,
    monkeypatch,
    row_kw,
) -> None:
    monkeypatch.setattr(
        live_module,
        "lp_charge_outcome",
        partial(live_module.lp_charge_outcome, kwh=row_kw * 0.25),
    )
    original = live_surface._rearm
    armed = []

    def arm_once(minutes: float) -> None:
        # The arm moves the timer; every later duration write leaves it frozen.
        if not armed:
            armed.append(True)
            original(minutes)

    monkeypatch.setattr(live_surface, "_rearm", arm_once)
    _, trace = await drive_live_charge(
        hass, config_data, frank, live_surface, quarters=8
    )
    assert any(row["authorized"] for row in trace), trace
    assert any(
        row["stop_reason"] == EXECUTION_STOP_TIMER_NOT_REFRESHED for row in trace
    ), trace
