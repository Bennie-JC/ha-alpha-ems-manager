"""#3218: an advisory arm that the #3026 guard would refuse is skipped, not sent.

The advisory branch plans the legacy Force Charging arm for shadow reporting. The
send site refuses any list that turns on that family, and used to log the refusal
as an ERROR. The coordinator now keeps the plan in the diagnostics as
``skipped_plan``, hands nothing to execution and records the reason.
"""

from __future__ import annotations

import logging

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlActionNotPermitted,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    CHARGE_FAMILY,
    SERVICE_SET_VALUE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    CommandStep,
    arms_legacy_charge_family,
    plan_reset,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_ACTIVE,
    EXECUTION_INTENT_GRID_CHARGE,
    SKIP_LEGACY_CHARGE_ARM_NOT_EXECUTABLE,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_stage_b_command_path import CAMPAIGN, boundary, sweep
from .test_stage_b_runtime import prepared

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


async def test_an_advisory_arm_is_skipped_with_a_reason_and_no_error(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    frank,
    writes: list,
    monkeypatch,
    caplog,
) -> None:
    coordinator = await prepared(hass, setup_integration, frank, CONTROL_MODE_ACTIVE)
    # Make the charge intent non-executable so the refresh takes the advisory branch.
    monkeypatch.setattr(
        coordinator, "_executable_dispatch_intents", lambda: frozenset()
    )
    sent: list = []
    real = coordinator_module.async_execute

    async def spy(hass_, steps, **kwargs):
        sent.append(tuple(steps))
        return await real(hass_, steps, **kwargs)

    monkeypatch.setattr(coordinator_module, "async_execute", spy)

    with caplog.at_level(logging.DEBUG):
        blocks = await sweep(coordinator, CAMPAIGN)

    skipped = [b for b in blocks if boundary(b).get("skipped_plan")]
    assert skipped, "the advisory arm was never planned"
    for block in skipped:
        record = boundary(block)
        planned = [s["entity_id"] for s in record["skipped_plan"]]
        assert CHARGE_FAMILY.activate in planned
        assert record["steps"] == []
        assert record["stage_one"] == [] and record["stage_two"] == []
    # AC-1: nothing was handed to the send site, nothing was written.
    assert not any(arms_legacy_charge_family(steps) for steps in sent)
    assert writes == []
    # AC-2: no ERROR level record.
    assert [
        r
        for r in caplog.records
        if r.levelno >= logging.ERROR and "control command" in r.getMessage()
    ] == []
    # AC-3: the reason is in the control event trail.
    reasons = [
        e["refusal"]
        for e in coordinator._control_events
        if e.get("branch") == "advisory"
    ]
    assert reasons
    assert set(reasons) == {SKIP_LEGACY_CHARGE_ARM_NOT_EXECUTABLE}


def test_the_shape_test_keys_on_the_turn_on_of_the_legacy_family_only() -> None:
    arm = (
        CommandStep(*SERVICE_SET_VALUE, CHARGE_FAMILY.power, 3.0),
        CommandStep(*SERVICE_TURN_ON, CHARGE_FAMILY.activate),
    )
    assert arms_legacy_charge_family(arm)
    # AC-5: the stop of an older legacy run switches the family off and zeroes it.
    stop = (
        CommandStep(*SERVICE_SET_VALUE, CHARGE_FAMILY.power, 0.0),
        CommandStep(*SERVICE_TURN_OFF, CHARGE_FAMILY.activate),
    )
    assert not arms_legacy_charge_family(stop)
    assert not arms_legacy_charge_family(())


async def test_the_send_site_guard_still_refuses_a_charge_family_turn_on(
    hass: HomeAssistant, writes: list
) -> None:
    # AC-4: the guard is untouched and fail-closed.
    steps = (
        CommandStep(*SERVICE_SET_VALUE, CHARGE_FAMILY.power, 3.0),
        CommandStep(*SERVICE_TURN_ON, CHARGE_FAMILY.activate),
    )
    with pytest.raises(ControlActionNotPermitted):
        await async_execute(hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE)
    assert writes == []


def test_a_legacy_stop_sequence_is_not_skipped() -> None:
    # AC-5: whatever the reset plans, it never counts as a legacy arm.
    assert not arms_legacy_charge_family(plan_reset("charge"))
