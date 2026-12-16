"""With the reserve on, the physical floor ignores the manual minimum SoC."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.const import CONTROL_CUTOFF_MIN_PERCENT
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    FLOOR_SOURCE_CONFIGURED_MINIMUM,
    FLOOR_SOURCE_DEFAULT,
    FLOOR_SOURCE_INVERTER_REGISTER,
    physical_floor,
    physical_floor_percent,
)

# off, on and not raised, on and raised: the physical floor only depends on
# the switch, never on whether the reserve is currently raised.
STATES = ("off", "on_not_raised", "on_raised")


def _options(state: str) -> dict:
    if state == "off":
        return {}
    return {"emergency_reserve_enabled": True}


@pytest.fixture(autouse=True)
def _check_switch():
    assert runtime.emergency_enabled({"emergency_reserve_enabled": True})
    assert not runtime.emergency_enabled({})


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("manual", [15.0, 20.0, 30.0])
def test_readback_below_manual(state, manual):
    floor = physical_floor(manual, _options(state), 12.0)
    if state == "off":
        # The configured minimum is above the read-back cutoff, so it binds
        # (#2520: inverter_register only when the cutoff binds).
        assert floor.percent == manual
        assert floor.source == FLOOR_SOURCE_CONFIGURED_MINIMUM
    else:
        assert floor.percent == 12.0
        assert floor.source == FLOOR_SOURCE_INVERTER_REGISTER
    assert floor.confirmed is True


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("manual", [15.0, 20.0, 30.0])
def test_unreadable_device_limit(state, manual):
    floor = physical_floor(manual, _options(state), None)
    if state == "off":
        assert floor.percent == manual
    else:
        assert floor.percent == float(CONTROL_CUTOFF_MIN_PERCENT)
    assert floor.source == FLOOR_SOURCE_DEFAULT
    assert floor.confirmed is False


@pytest.mark.parametrize("manual", [5.0, 12.0, 25.0])
def test_off_unchanged(manual):
    floor = physical_floor(manual, {}, 12.0)
    assert floor.percent == max(manual, 12.0)
    assert physical_floor_percent(manual, {}, 12.0) == max(manual, 12.0)


def test_on_states_identical_and_manual_independent():
    results = {
        (state, manual): physical_floor(manual, _options(state), 12.0)
        for state in ("on_not_raised", "on_raised")
        for manual in (5.0, 15.0, 40.0)
    }
    assert len(set(results.values())) == 1
