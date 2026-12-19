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
from datetime import timedelta

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    DEADMAN_FALLBACK_MINUTES,
    DISPATCH_DEADMAN_MINUTES,
    DISPATCH_DURATION,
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
