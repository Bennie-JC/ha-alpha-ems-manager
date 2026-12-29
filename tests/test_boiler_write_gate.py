"""Boiler write gate: options, range and precedence."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager import boiler_write
from custom_components.alpha_ems_manager.boiler_write import (
    INVALID,
    SKIPPED,
    WRITE,
    YIELD,
    boiler_write_decision,
)
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_DEVICE,
    CONF_PERMIT_BOILER,
    CONTROL_MODE_ACTIVE,
)
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision

OPEN = {CONF_PERMIT_BOILER: True, CONF_BOILER_DEVICE: "abc123"}


def decide(value=50.0, options=OPEN, mode=CONTROL_MODE_ACTIVE, own=Decision.WRITE):
    return boiler_write_decision(value, options, control_mode=mode, ownership=own)


def test_option_off_skips() -> None:
    for off in (
        {},
        {**OPEN, CONF_PERMIT_BOILER: False},
        {**OPEN, CONF_PERMIT_BOILER: "yes"},
    ):
        assert decide(options=off).status == SKIPPED


def test_legacy_flag_alone_is_not_a_permission() -> None:
    legacy = {"boiler_control_enabled": True, CONF_BOILER_DEVICE: "abc123"}
    assert decide(options=legacy).reason == "gate_closed"
    both = {**OPEN, CONF_PERMIT_BOILER: False, "boiler_control_enabled": True}
    assert decide(options=both).reason == "gate_closed"
    only_permit = {**OPEN, "boiler_control_enabled": False}
    assert decide(options=only_permit).status == WRITE


def test_steering_status_follows_permit_not_legacy_flag() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.steering_status import build_facts

    def facts(options):
        return build_facts(
            SimpleNamespace(entry=SimpleNamespace(data={}, options=options))
        )

    assert (
        facts(
            {"permit_boiler": True, "boiler_control_enabled": False}
        ).boiler_control_enabled
        is True
    )
    assert (
        facts(
            {"permit_boiler": False, "boiler_control_enabled": True}
        ).boiler_control_enabled
        is False
    )
    assert facts({}).boiler_control_enabled is False


async def test_permit_flip_applies_without_restart(hass) -> None:
    from types import SimpleNamespace

    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.alpha_ems_manager.ems_bridge import entry_options
    from custom_components.alpha_ems_manager.steering_status import build_facts

    entry = MockConfigEntry(
        domain="alpha_ems_manager",
        options={
            "permit_boiler": False,
            "boiler_control_enabled": True,
            CONF_BOILER_DEVICE: "abc123",
        },
    )
    entry.add_to_hass(hass)
    coordinator = SimpleNamespace(entry=entry)  # built once, never rebuilt

    def probe():
        return (
            decide(options=entry_options(coordinator)).status,
            build_facts(coordinator).boiler_control_enabled,
        )

    assert probe() == (SKIPPED, False)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "permit_boiler": True}
    )
    assert probe() == (WRITE, True)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "permit_boiler": False}
    )
    assert probe() == (SKIPPED, False)


def test_mode_not_active_skips() -> None:
    result = decide(mode="shadow")
    assert (result.status, result.reason) == (SKIPPED, "mode_not_active")


@pytest.mark.parametrize("device", [None, "", "   ", 5])
def test_no_device_is_invalid(device) -> None:
    result = decide(options={CONF_PERMIT_BOILER: True, CONF_BOILER_DEVICE: device})
    assert (result.status, result.reason) == (INVALID, "no_device")
    assert decide(options={CONF_PERMIT_BOILER: True}).status == INVALID


@pytest.mark.parametrize(
    ("value", "status"),
    [
        (35.0, WRITE),
        (60.0, WRITE),
        (34.9, INVALID),
        (60.1, INVALID),
        (65, INVALID),
        (45, WRITE),
    ],
)
def test_range_boundaries(value, status) -> None:
    assert decide(value=value).status == status


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, True, "50", None])
def test_non_numbers_are_invalid(value) -> None:
    result = decide(value=value)
    assert (result.status, result.reason) == (INVALID, "bad_value")


def test_external_change_yields() -> None:
    result = decide(own=Decision.YIELD)
    assert (result.status, result.reason) == (YIELD, "external_change")


def test_open_gate_writes() -> None:
    assert decide().status == WRITE


def test_precedence() -> None:
    bad = {CONF_PERMIT_BOILER: True}
    # SKIPPED > INVALID
    assert decide(value=None, options={}, own=Decision.YIELD).status == SKIPPED
    assert decide(value=None, mode="shadow").status == SKIPPED
    # INVALID > YIELD
    assert decide(options=bad, own=Decision.YIELD).status == INVALID
    assert decide(value=99.0, own=Decision.YIELD).status == INVALID
    # YIELD > WRITE
    assert decide(own=Decision.YIELD).status == YIELD
    assert decide(own=Decision.WRITE).status == WRITE


def test_module_has_no_service_call() -> None:
    assert not hasattr(boiler_write, "hass")


def test_no_write_with_gate_closed_or_yield_window_on_due_day() -> None:
    """On a legionella due day the gate and a yield window still block writes.

    The value is the t_max boost the LP plans before the deadline; a closed
    gate or an open yield window never lets it through, so the device's own
    cycle is left alone. Device behaviour needs the one-shot hardware check
    (P-2431).
    """
    import asyncio
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.alpha_ems_manager.boiler_write import (
        BoilerWriteState,
        async_write_boiler_setpoint,
    )

    def write(options, own, mode=CONTROL_MODE_ACTIVE):
        hass = MagicMock()
        hass.services.async_call = AsyncMock()
        state = BoilerWriteState()
        res = asyncio.run(
            async_write_boiler_setpoint(
                hass,
                60.0,
                options,
                control_mode=mode,
                ownership=own,
                state=state,
                now=datetime(2027, 1, 6, 12, tzinfo=UTC),
                base_c=45.0,
            )
        )
        hass.services.async_call.assert_not_called()
        assert state.last_written_c is None
        return res

    closed = {CONF_BOILER_DEVICE: "abc123"}
    assert write(closed, Decision.WRITE).detail == "gate_closed"
    assert write({**OPEN, CONF_PERMIT_BOILER: False}, Decision.WRITE).status == SKIPPED
    assert write(OPEN, Decision.YIELD).status == YIELD
    assert write(closed, Decision.YIELD).status == SKIPPED
    assert write(OPEN, Decision.WRITE, mode="shadow").status == SKIPPED


# --- external automation changes the setpoint (#4905) -----------------------


def test_external_setpoint_change_opens_yield_and_ems_writes_nothing() -> None:
    """An external automation moves the setpoint: a yield window opens, no EMS write.

    Assumption (hardware-specific, not verifiable here): the owner's number
    entity changes the ``water_heater`` ``temperature`` attribute that the
    runner reads back. The fake device models exactly that.
    """
    from datetime import timedelta

    from custom_components.alpha_ems_manager import ems_runner

    from .test_boiler_write_site import (
        LATER,
        _attrs,
        _hass,
        _own_write_then,
        _ro_cycle,
    )

    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0  # the external writer
    _ro_cycle(runner, hass, LATER)
    until = runner.boiler_ownership.yield_until
    assert until is not None
    assert runner.boiler_write.yield_windows_7d(LATER) == 1
    # Further cycles inside the window, also after the intent changed: no write.
    for minutes in (5, 60, 200):
        _ro_cycle(runner, hass, LATER + timedelta(minutes=minutes))
    assert LATER + timedelta(minutes=200) < until
    hass.services.async_call.assert_not_called()
    assert _attrs(hass)["temperature"] == 52.0
    assert runner.boiler_write.yield_windows_7d(LATER) == 1  # still one window


def test_ems_resumes_after_yield_window_expires() -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager import ems_runner

    from .test_boiler_write_site import (
        LATER,
        _attrs,
        _hass,
        _own_write_then,
        _ro_cycle,
    )

    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0
    _ro_cycle(runner, hass, LATER)
    until = runner.boiler_ownership.yield_until
    _ro_cycle(runner, hass, until + timedelta(seconds=1))
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.await_args.args[2]["temperature"] == 60.0
    assert runner.boiler_ownership.yield_until is None
    (window,) = runner.boiler_write.yield_windows
    assert window["close"] == until.isoformat()
