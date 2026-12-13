"""Tests for ems/ev/capabilities.py."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.ev.capabilities import (
    ChargerCapabilities,
    choose_control,
    derive_capabilities,
)


def test_no_entities():
    caps = derive_capabilities()
    assert caps == ChargerCapabilities()
    assert choose_control(caps) == "none"


def test_switch_only():
    caps = derive_capabilities(switch="switch.x")
    assert caps.can_start_stop and not caps.can_set_current
    assert choose_control(caps) == "switch_only"


def test_current_number_wins():
    caps = derive_capabilities(
        switch="switch.x",
        number="number.a",
        number_unit="A",
        phases=3,
        min_a=6,
        max_a=16,
    )
    assert caps.can_set_current and not caps.can_set_power
    assert (caps.phases, caps.min_a, caps.max_a) == (3, 6, 16)
    assert choose_control(caps) == "current"


def test_power_number_and_select():
    caps = derive_capabilities(number="number.p", number_unit="W")
    assert caps.can_set_power and not caps.can_start_stop
    assert choose_control(caps) == "power"
    assert derive_capabilities(select="select.m").can_start_stop


def test_number_unknown_unit_and_bad_phases():
    caps = derive_capabilities(number="number.p", number_unit="%", phases=7)
    assert not caps.can_set_current and not caps.can_set_power and caps.phases == 1
    assert choose_control(caps) == "none"


def test_frozen():
    import dataclasses

    import pytest

    with pytest.raises(dataclasses.FrozenInstanceError):
        ChargerCapabilities().phases = 3  # type: ignore[misc]
