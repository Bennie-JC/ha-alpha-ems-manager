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
from custom_components.alpha_ems_manager.ems.emergency_reserve.enforcement_status import (  # noqa: E501
    BACKOFF_CAP,
    BLOCK_COMMAND_FAILED,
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


async def test_fix_flow_still_raises_for_the_enforcement_issue(
    hass: HomeAssistant,
) -> None:
    with pytest.raises(ValueError, match="unknown repair issue"):
        await repairs.async_create_fix_flow(hass, ISSUE, None)


def test_the_coordinator_declares_the_status() -> None:
    assert (
        coord_mod.AlphaEmsCoordinator.reserve_enforcement == ReserveEnforcementStatus()
    )


def _setup_entry(hass: HomeAssistant):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from tests.fixtures.beta59 import entry as beta59

    return MockConfigEntry(
        domain=const.DOMAIN,
        version=2,
        minor_version=12,
        data={**beta59.DATA_WITH_FRANK, "house_load_entity": ""},
        options=beta59.OPTIONS,
    )


async def _run_setup(hass: HomeAssistant) -> None:
    from homeassistant.exceptions import ConfigEntryError

    from custom_components.alpha_ems_manager import async_setup_entry

    entry = _setup_entry(hass)
    entry.add_to_hass(hass)
    # Setup stops later on the empty house load source; the sweep runs first.
    with pytest.raises(ConfigEntryError):
        await async_setup_entry(hass, entry)


async def test_setup_deletes_stored_reserve_enforcement_issue(
    hass: HomeAssistant,
) -> None:
    ir.async_create_issue(
        hass,
        const.DOMAIN,
        ISSUE,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE,
        translation_placeholders={"reason": "an unknown fault"},
    )
    assert _issue(hass) is not None
    await _run_setup(hass)
    assert _issue(hass) is None


async def test_setup_without_reserve_enforcement_issue_creates_none(
    hass: HomeAssistant,
) -> None:
    assert _issue(hass) is None
    await _run_setup(hass)
    assert _issue(hass) is None
    assert not [i for i in ir.async_get(hass).issues.values() if i.issue_id == ISSUE]
