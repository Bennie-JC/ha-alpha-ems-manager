"""Hotfix beta.77.1: fail-safe fallback when 3.0/2.5 minutes are not applied.

The vendor duration helper has min 0, max 480 and step 5, and how its automation
converts a fractional value to register 0x0887 is unverified. After a short
dead-man write the coordinator reads back what the inverter applied (the dispatch
time sensor in seconds and the timer end). When that contradicts 180/150 s it
switches to the helper-native 5 and 10 minute pair, keeps the hold active and
retries the short values at most once per hour. Nothing here writes a register
other than the existing helpers; ``dispatch_time_write_refusal`` has no caller.

* (a) ``test_short_values_that_are_applied_never_fall_back``
* (b) ``test_a_short_value_that_is_not_applied_falls_back_and_keeps_the_hold``
* (c) ``test_the_fallback_values_are_recognised_as_own``
* (d) ``test_the_short_values_are_retried_at_most_once_per_hour``
* (e) ``test_the_diagnostics_show_the_fallback_flag_and_values``
* restart: ``test_a_restored_hold_that_lapsed_is_rearmed_in_the_same_tick``
"""

from __future__ import annotations

import dataclasses
import logging
from datetime import timedelta
from itertools import pairwise

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    DEADMAN_FALLBACK_MINUTES,
    DISPATCH_DEADMAN_MINUTES,
    DISPATCH_DURATION,
    is_own_deadman_minutes,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    FLOOR_HOLD_RENEW_MINUTES,
)

from .test_beta23_lifecycle_reporting import report_at, stage_b_coordinator
from .test_dispatch_deadman_short import _find_key
from .test_floor_enforcement_own_mode import (
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _snapshot,
)

_SHORT = set(DISPATCH_DEADMAN_MINUTES)
_FALLBACK = set(DEADMAN_FALLBACK_MINUTES)


def _readback(hass, written_at, *, applied_s):
    """A snapshot as the next tick sees it: the applied duration, in seconds."""
    return dataclasses.replace(
        _snapshot(hass),
        dispatch_time_s=float(applied_s),
        dispatch_timer_finishes_at=written_at + timedelta(seconds=applied_s),
    )


def _durations(fake) -> list[float]:
    return [v for entity, v in fake.write_log if entity == DISPATCH_DURATION]


async def _rig(hass):
    fake = _fake(hass)
    coord = _coordinator(hass, _STATES[0].values[0])
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert _durations(fake)[-1] in _SHORT
    return fake, coord


async def test_short_values_that_are_applied_never_fall_back(
    hass: HomeAssistant,
) -> None:
    fake, coord = await _rig(hass)
    written_at = NOW
    for minute in range(1, 8):
        tick = NOW + timedelta(minutes=minute)
        applied = _durations(fake)[-1] * 60
        await coord._async_renew_floor_hold(
            tick, _readback(hass, written_at, applied_s=applied)
        )
        written_at = tick
        assert getattr(coord, "_deadman_fallback_since", None) is None
        assert _durations(fake)[-1] in _SHORT
        fake.advance(1)
    assert set(_durations(fake)) <= _SHORT


@pytest.mark.parametrize("applied_s", [300, 0, 600])
async def test_a_short_value_that_is_not_applied_falls_back_and_keeps_the_hold(
    hass: HomeAssistant, applied_s, caplog, freezer
) -> None:
    fake, coord = await _rig(hass)
    freezer.move_to(NOW + timedelta(minutes=1))
    caplog.set_level(logging.WARNING)
    fake.advance(1)
    tick = NOW + timedelta(minutes=FLOOR_HOLD_RENEW_MINUTES)
    snapshot = _readback(hass, NOW, applied_s=applied_s)
    # The timer check of a running dispatch must not read this as a dead timer.
    coord._sustained_run_id = "run"
    coord._sustained_deadline = NOW
    coord._sustained_expected_end = NOW + timedelta(minutes=3)
    assert coord._deadman_is_stale(snapshot, "run") is False

    await coord._async_renew_floor_hold(tick, snapshot)

    assert getattr(coord, "_deadman_fallback_since", None) is not None
    assert _durations(fake)[-1] in _FALLBACK, "the same tick writes the fallback"
    assert fake.inverter_mode() == "dispatch", "the hold never lapses"
    assert coord._floor_hold is not None
    assert EXECUTION_STOP_TIMER_NOT_REFRESHED not in repr(coord.__dict__)
    warnings = [r for r in caplog.records if "dead-man" in r.getMessage()]
    assert len(warnings) == 1
    # Later ticks keep alternating 5 and 10 minutes without a second warning.
    seen = []
    for minute in range(2, 8):
        fake.advance(1)
        await coord._async_renew_floor_hold(
            NOW + timedelta(minutes=minute),
            _readback(hass, NOW, applied_s=applied_s),
        )
        seen.append(_durations(fake)[-1])
    assert set(seen) <= _FALLBACK and len(set(seen)) == 2
    assert len([r for r in caplog.records if "dead-man" in r.getMessage()]) == 1


@pytest.mark.parametrize("minutes", [2.5, 3.0, 5.0, 10.0, 20.0, 25.0])
async def test_the_fallback_values_are_recognised_as_own(
    hass: HomeAssistant, minutes
) -> None:
    assert is_own_deadman_minutes(minutes) is True
    _, coord = await _rig(hass)
    snapshot = dataclasses.replace(
        _snapshot(hass), dispatch_duration_minutes=float(minutes)
    )
    assert coord._holds_floor_hold_readback(snapshot) is True


async def test_the_short_values_are_retried_at_most_once_per_hour(
    hass: HomeAssistant,
) -> None:
    """The short value never applies: 125 minutes of per-minute renewal."""
    fake, coord = await _rig(hass)
    written_at = NOW
    short_write_times = [NOW]
    for minute in range(1, 126):
        tick = NOW + timedelta(minutes=minute)
        before = len(_durations(fake))
        # Whatever was last written, the inverter applied five minutes.
        await coord._async_renew_floor_hold(
            tick, _readback(hass, written_at, applied_s=300)
        )
        written = _durations(fake)[before:]
        assert written, f"renewed at minute {minute}"
        if written[-1] in _SHORT:
            short_write_times.append(tick)
        written_at = tick
        assert fake.inverter_mode() == "dispatch", f"lapsed at minute {minute}"
        fake.advance(1)
    gaps = [b - a for a, b in pairwise(short_write_times)]
    assert all(gap >= timedelta(hours=1) for gap in gaps), short_write_times
    assert len(short_write_times) <= 3


async def test_the_diagnostics_show_the_fallback_flag_and_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry, freezer
) -> None:
    freezer.move_to(NOW)
    coordinator = await stage_b_coordinator(hass, setup_integration)
    report = report_at(coordinator, NOW, [])
    assert _find_key(report, "deadman_fallback_active") is False
    assert _find_key(report, "deadman_alternation_minutes") == list(
        DISPATCH_DEADMAN_MINUTES
    )
    coordinator._deadman_fallback_since = NOW
    report = report_at(coordinator, NOW, [])
    assert _find_key(report, "deadman_fallback_active") is True
    assert _find_key(report, "deadman_alternation_minutes") == list(
        DEADMAN_FALLBACK_MINUTES
    )


async def test_a_restored_hold_that_lapsed_is_rearmed_in_the_same_tick(
    hass: HomeAssistant,
) -> None:
    """After a restart a hold the inverter already let lapse is still our hold.

    The restore keeps it, and the renewal finds the dispatch inactive and writes
    the whole hold again at once, so the reserve is not left unprotected.
    """
    fake, coord = await _rig(hass)
    floor = coord._floor_hold[0]
    persisted = {"floor_percent": floor, "written_at": NOW.isoformat()}
    coord._floor_hold = None
    coord.store.floor_hold = persisted
    fake.expire()
    assert fake.inverter_mode() != "dispatch"
    later = NOW + timedelta(minutes=10)
    coord._restore_floor_hold(later)
    assert coord._floor_hold is not None
    await coord._async_renew_floor_hold(later, _snapshot(hass))
    assert fake.inverter_mode() == "dispatch"
    assert _durations(fake)[-1] in _SHORT | _FALLBACK
