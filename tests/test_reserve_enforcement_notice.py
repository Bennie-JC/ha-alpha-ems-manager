"""Reserve floor enforcement failure handling: retry, block reason, repair notice.

Synthetic values only. A bare coordinator is driven against the FakeAlphaEss
registers; the send stub either applies the steps or fails them, and the real
read-back (``_staged_write_landed``) decides the outcome.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager import const, repairs
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.enforcement_status import (  # noqa: E501
    BACKOFF_CAP,
    BLOCK_COMMAND_FAILED,
    BLOCK_ENTITY_UNAVAILABLE,
    BLOCK_READBACK_MISMATCH,
    ENFORCEMENT_FAILED,
    ENFORCEMENT_OK,
    ENFORCEMENT_RETRYING,
    MAX_ATTEMPTS,
    ReserveEnforcementStatus,
    attempt_due,
    backoff_for,
    next_status,
)

from .test_floor_enforcement_own_mode import (
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)

ISSUE = const.RESERVE_ENFORCEMENT_ISSUE_ID


def _issue(hass: HomeAssistant):
    return ir.async_get(hass).async_get_issue(const.DOMAIN, ISSUE)


def _failing(coord, hass, *, apply: bool = False, tweak=None):
    """Replace the send stub: fail it, or apply the steps and then tweak the fake."""
    inner = coord._async_send_locked

    async def send(steps, *, now, verify):
        coord.sends += 1
        if not apply:
            coord._send_failure = BLOCK_COMMAND_FAILED
            return False
        coord._send_failure = None
        ok = await inner(steps, now=now, verify=None)
        if tweak is not None:
            tweak()
        return ok and (verify is None or coord._staged_write_landed(verify))

    coord._async_send_locked = send
    return inner


async def _tick(coord, hass, minutes):
    return await coord._async_enforce_floor_hold(
        NOW + timedelta(minutes=minutes), _snapshot(hass)
    )


def test_status_has_exactly_the_agreed_fields() -> None:
    assert [f.name for f in dataclasses.fields(ReserveEnforcementStatus)] == [
        "state",
        "block_reason",
        "attempts",
    ]
    assert ReserveEnforcementStatus() == ReserveEnforcementStatus(
        ENFORCEMENT_OK, None, 0
    )


def test_next_status_is_bounded_and_cleared_by_success() -> None:
    status = ReserveEnforcementStatus()
    for n in range(1, MAX_ATTEMPTS):
        status = next_status(status, False, BLOCK_READBACK_MISMATCH)
        assert (status.state, status.attempts) == (ENFORCEMENT_RETRYING, n)
    status = next_status(status, False, BLOCK_READBACK_MISMATCH)
    assert status.state == ENFORCEMENT_FAILED
    assert status.block_reason == BLOCK_READBACK_MISMATCH
    assert next_status(status, True, None) == ReserveEnforcementStatus()


def test_backoff_grows_and_is_capped() -> None:
    waits = [
        backoff_for(ReserveEnforcementStatus(ENFORCEMENT_RETRYING, "x", n))
        for n in range(1, 12)
    ]
    assert waits == sorted(waits)
    assert waits[-1] == BACKOFF_CAP
    status = ReserveEnforcementStatus(ENFORCEMENT_RETRYING, "x", 1)
    assert not attempt_due(status, NOW, NOW + timedelta(seconds=1))
    assert attempt_due(status, NOW, NOW + backoff_for(status))
    assert attempt_due(ReserveEnforcementStatus(), NOW, NOW)


async def test_failing_command_retries_bounded_then_fails_with_repair(
    hass: HomeAssistant,
) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    _failing(coord, hass)
    assert coord.reserve_enforcement == ReserveEnforcementStatus()
    minute = 0
    for n in range(1, MAX_ATTEMPTS + 1):
        assert await _tick(coord, hass, minute) == const.FLOOR_ENFORCE_FAILED
        assert coord.reserve_enforcement.attempts == n
        minute += 30  # past any backoff
    status = coord.reserve_enforcement
    assert status.state == ENFORCEMENT_FAILED
    assert status.block_reason == BLOCK_COMMAND_FAILED
    issue = _issue(hass)
    assert issue is not None
    assert issue.is_fixable is False
    assert issue.translation_key == ISSUE
    assert issue.severity == ir.IssueSeverity.WARNING
    # The placeholder is a plain word, never the raw code.
    assert BLOCK_COMMAND_FAILED not in issue.translation_placeholders["reason"]


async def test_no_repair_while_still_retrying(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    _failing(coord, hass)
    await _tick(coord, hass, 0)
    assert coord.reserve_enforcement.state == ENFORCEMENT_RETRYING
    assert _issue(hass) is None


async def test_backoff_stops_writes_between_attempts(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    _failing(coord, hass)
    await _tick(coord, hass, 0)
    sends = coord.sends
    for seconds in range(1, 50, 5):
        result = await coord._async_enforce_floor_hold(
            NOW + timedelta(seconds=seconds), _snapshot(hass)
        )
        assert result == const.FLOOR_ENFORCE_BACKOFF
    assert coord.sends == sends
    # Even when failed, the pace stays one attempt per capped backoff.
    for n in range(40):
        await coord._async_enforce_floor_hold(
            NOW + timedelta(minutes=n), _snapshot(hass)
        )
    assert coord.sends < 10


async def test_success_after_failure_clears_status_and_repair(
    hass: HomeAssistant,
) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    real = _failing(coord, hass)
    for n in range(MAX_ATTEMPTS):
        await _tick(coord, hass, n * 30)
    assert _issue(hass) is not None
    coord._async_send_locked = real
    assert await _tick(coord, hass, 200) == const.FLOOR_ENFORCE_WRITTEN
    assert coord.reserve_enforcement == ReserveEnforcementStatus()
    assert _issue(hass) is None


async def test_readback_mismatch_gives_the_reason(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))

    def wrong() -> None:
        hass.states.async_set(
            DISPATCH_CUTOFF_SOC, "77", hass.states.get(DISPATCH_CUTOFF_SOC).attributes
        )

    _failing(coord, hass, apply=True, tweak=wrong)
    assert await _tick(coord, hass, 0) == const.FLOOR_ENFORCE_FAILED
    assert coord.reserve_enforcement.block_reason == BLOCK_READBACK_MISMATCH


async def test_unavailable_helper_gives_the_reason(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))

    def gone() -> None:
        hass.states.async_set(DISPATCH_ENABLE, "unavailable")

    _failing(coord, hass, apply=True, tweak=gone)
    assert await _tick(coord, hass, 0) == const.FLOOR_ENFORCE_FAILED
    assert coord.reserve_enforcement.block_reason == BLOCK_ENTITY_UNAVAILABLE


@pytest.mark.parametrize("mode", [const.CONTROL_MODE_OFF, const.CONTROL_MODE_TRIAL])
async def test_off_and_trial_do_nothing_and_raise_nothing(
    hass: HomeAssistant, mode
) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None), mode=mode)
    assert await _tick(coord, hass, 0) == const.FLOOR_ENFORCE_NOT_LIVE
    assert coord.sends == 0
    assert coord.reserve_enforcement == ReserveEnforcementStatus()
    assert _issue(hass) is None


async def test_leaving_live_mode_clears_a_stale_failure(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    _failing(coord, hass)
    for n in range(MAX_ATTEMPTS):
        await _tick(coord, hass, n * 30)
    assert _issue(hass) is not None
    coord.control_mode = const.CONTROL_MODE_OFF
    await _tick(coord, hass, 200)
    assert coord.reserve_enforcement == ReserveEnforcementStatus()
    assert _issue(hass) is None


@pytest.mark.parametrize(
    "scenario",
    ["restart", "fallback", "missing_plan"],
)
async def test_failure_scenarios_end_in_a_notice_and_recover(
    hass: HomeAssistant, scenario: str
) -> None:
    """Restart (hold gone), fallback and lp_missing all enter through own mode."""
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    if scenario == "restart":
        coord._floor_hold = None  # the in-memory hold is lost on restart
    if scenario == "missing_plan":
        coord.ems_live.own_mode_active = True
    real = _failing(coord, hass)
    for n in range(MAX_ATTEMPTS):
        await _tick(coord, hass, n * 30)
    assert coord.reserve_enforcement.state == ENFORCEMENT_FAILED
    assert _issue(hass) is not None
    coord._async_send_locked = real
    assert await _tick(coord, hass, 300) == const.FLOOR_ENFORCE_WRITTEN
    assert _issue(hass) is None


async def test_not_attempted_leaves_the_status_alone(hass: HomeAssistant) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    _failing(coord, hass)
    await _tick(coord, hass, 0)
    before = coord.reserve_enforcement
    coord.ems_live.own_mode_active = False
    await _tick(coord, hass, 30)
    assert coord.reserve_enforcement == before


async def test_fix_flow_still_raises_for_the_enforcement_issue(
    hass: HomeAssistant,
) -> None:
    with pytest.raises(ValueError, match="unknown repair issue"):
        await repairs.async_create_fix_flow(hass, ISSUE, None)


def test_the_coordinator_declares_the_status() -> None:
    assert (
        coord_mod.AlphaEmsCoordinator.reserve_enforcement == ReserveEnforcementStatus()
    )
