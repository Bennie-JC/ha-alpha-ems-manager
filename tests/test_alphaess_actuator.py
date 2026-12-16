"""AlphaEssActuator: permission, read-back, reset and the permit_battery read."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import (
    AlphaEssActuator,
    ControlActionNotPermitted,
    actuate_battery,
    async_execute,
    battery_permission,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_SELECT,
    PERMITTED_SERVICES,
    plan_dispatch_arm,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.execution.actuator import run_actuation
from custom_components.alpha_ems_manager.ems.execution.permission import (
    PermissionSafety,
)
from tests.dispatch_labels import STANDARD_MODE_LABELS, STANDARD_OPTIONS

ENTITY = "number.dispatch_power"


def _steps():
    return (SimpleNamespace(entity_id=ENTITY, value=-2000.0),)


def _run(mode, permit, owner, safety=None, read=None, reset=None):
    sent: list = []
    reports: list = []
    actuator = AlphaEssActuator(
        _steps(),
        sent.append,
        read or (lambda: {ENTITY: -2000.0}),
        reset,
    )
    permission = battery_permission(
        mode,
        permit,
        owner,
        safety or PermissionSafety(reserve_floor_kwh=1.0, soc_kwh=5.0),
    )
    result = actuate_battery(actuator, permission, reports.append, clock=lambda s: None)
    return result, sent, reports


def test_active_permitted_automatic_writes_and_verifies():
    result, sent, reports = _run("active", True, "automatic")
    assert result.status == "verified" and result.wrote
    assert len(sent) == 1 and reports == [result]


@pytest.mark.parametrize(
    ("mode", "permit", "owner"),
    [
        ("trial", True, "automatic"),
        ("off", True, "automatic"),
        ("active", False, "automatic"),
        ("active", True, "external"),
        ("active", True, "manual"),
    ],
)
def test_no_write_unless_active_permitted_and_owned(mode, permit, owner):
    result, sent, reports = _run(mode, permit, owner)
    assert result.status == "denied" and not result.wrote
    assert sent == [] and reports == [result]


@pytest.mark.parametrize(
    ("state", "floor", "raised", "soc", "allowed"),
    [
        # No emergency reserve: nothing to hold back.
        ("none", 0.0, False, 0.5, True),
        # Base reserve: allowed above the floor, denied below it.
        ("base_above", 2.0, False, 3.0, True),
        ("base_below", 2.0, False, 1.0, False),
        # Raised reserve: the higher effective floor wins over the base one.
        ("raised", 4.0, True, 3.0, False),
    ],
)
def test_the_three_reserve_states_with_the_raised_floor_winning(
    state, floor, raised, soc, allowed
):
    safety = PermissionSafety(
        reserve_floor_kwh=floor, reserve_raised=raised, soc_kwh=soc
    )
    result, sent, _ = _run("active", True, "automatic", safety)
    if allowed:
        assert result.status == "verified" and len(sent) == 1
    else:
        assert result.status == "denied" and result.reason == "safety_reserve"
        assert sent == []


def test_unverified_write_resets_only_when_reset_supplied():
    calls: list = []
    result, sent, _ = _run(
        "active",
        True,
        "automatic",
        read=lambda: {ENTITY: 0.0},
        reset=lambda: calls.append(1),
    )
    assert result.status == "fallback" and len(sent) == 2 and calls == [1]
    result, _, _ = _run("active", True, "automatic", read=lambda: None)
    assert result.status == "fallback"


class _Entry:
    def __init__(self, data=None, options=None):
        self.data = data or {}
        self.options = options or {}


@pytest.mark.parametrize(
    ("data", "options", "expected"),
    [
        ({}, {"permit_battery": True, "control_execution_enabled": False}, True),
        ({}, {"permit_battery": False, "control_execution_enabled": True}, False),
        ({}, {"control_execution_enabled": True}, True),
        ({}, {"control_execution_enabled": False}, False),
    ],
)
def test_permit_battery_overrides_old_flag(data, options, expected):
    cfg = SourceConfig.from_entry(_Entry(data, options))
    assert cfg.control_execution_enabled is expected


# -- through the real send site (async_execute) --------------------------------


def _record_services(hass):
    hass.states.async_set(
        DISPATCH_MODE_SELECT, STANDARD_OPTIONS[1], {"options": list(STANDARD_OPTIONS)}
    )
    calls: list = []

    async def record(call) -> None:
        calls.append((call.domain, call.service, call.data.get("entity_id"), call.data))

    for domain, service in PERMITTED_SERVICES:
        hass.services.async_register(domain, service, record)
    return calls


def _arm(power_kw):
    return plan_dispatch_arm(
        mode=2,
        mode_labels=STANDARD_MODE_LABELS,
        power_kw=power_kw,
        cutoff_soc_percent=95,
        duration_minutes=20,
    )


async def _actuate_through_send_site(
    hass, steps, intent, mode="active", owner="automatic"
):
    """Run the actuator with ``send`` wired to the real :func:`async_execute`."""
    loop = asyncio.get_running_loop()
    errors: list = []

    def send(batch):
        try:
            asyncio.run_coroutine_threadsafe(
                async_execute(hass, batch, intent=intent), loop
            ).result()
        except ControlActionNotPermitted as err:
            errors.append(err)
            raise

    def read():
        # The read-back echoes what the service calls wrote.
        return {c[2]: c[3]["value"] for c in calls if "value" in c[3]}

    calls = _record_services(hass)
    actuator = AlphaEssActuator(steps, send, read)
    permission = battery_permission(
        mode, True, owner, PermissionSafety(reserve_floor_kwh=1.0, soc_kwh=5.0)
    )
    result = await asyncio.to_thread(
        run_actuation, actuator, None, permission, clock=lambda s: None
    )
    return result, calls, errors


@pytest.mark.parametrize(
    ("power_kw", "intent"),
    [(-2.3, EXECUTION_INTENT_GRID_CHARGE), (2.3, EXECUTION_INTENT_NET_EXPORT)],
    ids=["charge", "admitted_export"],
)
async def test_charge_and_admitted_export_send_the_beta64_service_calls(
    hass: HomeAssistant, power_kw, intent
):
    steps = _arm(power_kw)
    # Reference: the unchanged send site called directly, as beta.64 did.
    reference = _record_services(hass)
    await async_execute(hass, steps, intent=intent)
    expected = list(reference)
    reference.clear()

    result, calls, errors = await _actuate_through_send_site(hass, steps, intent)

    assert errors == []
    assert result.status == "verified"
    assert calls == expected
    assert [c[:3] for c in calls] == [c[:3] for c in expected]
    assert len(expected) == len(steps)


async def test_a_wrong_way_dispatch_is_refused_at_the_send_site(hass: HomeAssistant):
    """A positive power under the charge intent never reaches a service."""
    result, calls, errors = await _actuate_through_send_site(
        hass, _arm(2.3), EXECUTION_INTENT_GRID_CHARGE
    )
    assert len(errors) == 1
    assert calls == []
    assert result.status == "fallback" and not result.wrote


@pytest.mark.parametrize("owner", ["external", "manual"])
@pytest.mark.parametrize("mode", ["active", "trial", "off"])
async def test_foreign_manual_trial_and_off_reach_no_service(
    hass: HomeAssistant, owner, mode
):
    result, calls, errors = await _actuate_through_send_site(
        hass, _arm(-2.3), EXECUTION_INTENT_GRID_CHARGE, mode=mode, owner=owner
    )
    assert result.status == "denied"
    assert calls == [] and errors == []


@pytest.mark.parametrize("mode", ["trial", "off"])
async def test_trial_and_off_reach_no_service_for_an_owned_dispatch(
    hass: HomeAssistant, mode
):
    result, calls, _ = await _actuate_through_send_site(
        hass, _arm(-2.3), EXECUTION_INTENT_GRID_CHARGE, mode=mode
    )
    assert result.status == "denied" and calls == []
