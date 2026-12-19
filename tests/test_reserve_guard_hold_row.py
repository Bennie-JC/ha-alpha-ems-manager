"""Under a guard inverter the EMS writes and renews no hold row (#3071).

Synthetic values only; the fake-inverter harness of the explicit-hold tests.
A hold row carries no value yet, so every row counts as a reserve-type hold.
"""

from __future__ import annotations

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
)

from .test_floor_enforcement_own_mode import _fake
from .test_floor_hold_explicit_row import _arm_own_hold, _row, _tick

# Registers the hold path must never write (D-0380): the persistent cutoff and
# the reserve registers go through other writers only.
_FORBIDDEN = (NUMBER_DISCHARGE_CUTOFF_SOC,)


def _guard(coord, value: bool) -> None:
    coord._inverter_guards_reserve = lambda: value


async def _own_hold_then_hold_row(hass):
    """A hold of ours stands (written in own mode); then the row becomes a hold."""
    fake = _fake(hass)
    coord = _row(hass)
    _arm_own_hold(coord)
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    assert fake.inverter_mode() == "dispatch"
    coord.ems_live.own_mode_active = False
    coord.ems_live.current_row_action = "hold"
    return fake, coord
