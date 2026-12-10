"""Boiler write gate: release constant, options, range and precedence."""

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
    BOILER_CONTROL_EXECUTION_AVAILABLE,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_BOILER_DEVICE,
    CONTROL_MODE_ACTIVE,
)
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision

OPEN = {CONF_BOILER_CONTROL_ENABLED: True, CONF_BOILER_DEVICE: "abc123"}


@pytest.fixture
def gate_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.const.BOILER_CONTROL_EXECUTION_AVAILABLE",
        True,
    )


def decide(value=50.0, options=OPEN, mode=CONTROL_MODE_ACTIVE, own=Decision.WRITE):
    return boiler_write_decision(value, options, control_mode=mode, ownership=own)


def test_release_constant_ships_false() -> None:
    assert BOILER_CONTROL_EXECUTION_AVAILABLE is False


def test_constant_false_always_skips() -> None:
    assert decide().status == SKIPPED
    assert (
        decide(value=None, options={}, mode="x", own=Decision.YIELD).status == SKIPPED
    )


def test_option_off_skips(gate_open: None) -> None:
    for off in (
        {},
        {**OPEN, CONF_BOILER_CONTROL_ENABLED: False},
        {**OPEN, CONF_BOILER_CONTROL_ENABLED: "yes"},
    ):
        assert decide(options=off).status == SKIPPED


def test_mode_not_active_skips(gate_open: None) -> None:
    result = decide(mode="shadow")
    assert (result.status, result.reason) == (SKIPPED, "mode_not_active")


@pytest.mark.parametrize("device", [None, "", "   ", 5])
def test_no_device_is_invalid(gate_open: None, device) -> None:
    result = decide(
        options={CONF_BOILER_CONTROL_ENABLED: True, CONF_BOILER_DEVICE: device}
    )
    assert (result.status, result.reason) == (INVALID, "no_device")
    assert decide(options={CONF_BOILER_CONTROL_ENABLED: True}).status == INVALID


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
def test_range_boundaries(gate_open: None, value, status) -> None:
    assert decide(value=value).status == status


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, True, "50", None])
def test_non_numbers_are_invalid(gate_open: None, value) -> None:
    result = decide(value=value)
    assert (result.status, result.reason) == (INVALID, "bad_value")


def test_external_change_yields(gate_open: None) -> None:
    result = decide(own=Decision.YIELD)
    assert (result.status, result.reason) == (YIELD, "external_change")


def test_open_gate_writes(gate_open: None) -> None:
    assert decide().status == WRITE


def test_precedence(gate_open: None) -> None:
    bad = {CONF_BOILER_CONTROL_ENABLED: True}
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
