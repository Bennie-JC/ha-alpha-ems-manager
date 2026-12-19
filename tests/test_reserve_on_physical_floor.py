"""The floor ignores the cutoff read-back; reserve on ignores the manual minimum."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.const import OWNER_PROTECTION_FLOOR_PERCENT
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    FLOOR_SOURCE_CONFIGURED_MINIMUM,
    FLOOR_SOURCE_DEFAULT,
    FLOOR_SOURCE_HARD_MINIMUM,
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
        assert floor.percent == manual
        assert floor.source == FLOOR_SOURCE_CONFIGURED_MINIMUM
    else:
        # The read-back is never a floor input: the fixed protection floor.
        assert floor.percent == float(OWNER_PROTECTION_FLOOR_PERCENT)
        assert floor.source == FLOOR_SOURCE_HARD_MINIMUM
    assert floor.confirmed is True


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("manual", [15.0, 20.0, 30.0])
def test_unreadable_device_limit(state, manual):
    floor = physical_floor(manual, _options(state), None)
    if state == "off":
        assert floor.percent == max(manual, float(OWNER_PROTECTION_FLOOR_PERCENT))
    else:
        assert floor.percent == float(OWNER_PROTECTION_FLOOR_PERCENT)
    assert floor.source == FLOOR_SOURCE_DEFAULT
    assert floor.confirmed is False


@pytest.mark.parametrize("manual", [5.0, 12.0, 25.0])
def test_off_unchanged(manual):
    floor = physical_floor(manual, {}, 12.0)
    # The read-back (12) is no input; the manual minimum, never below 10.
    assert floor.percent == max(manual, 10.0)
    assert physical_floor_percent(manual, {}, 12.0) == max(manual, 10.0)


def test_on_states_identical_and_manual_independent():
    results = {
        (state, manual): physical_floor(manual, _options(state), 12.0)
        for state in ("on_not_raised", "on_raised")
        for manual in (5.0, 15.0, 40.0)
    }
    assert len(set(results.values())) == 1
