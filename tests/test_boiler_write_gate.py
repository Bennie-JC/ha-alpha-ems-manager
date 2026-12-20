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
