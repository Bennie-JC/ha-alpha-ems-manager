"""Own-mode floor enforcement: the floor hold holds when the EMS is not steering.

Synthetic values only. A bare coordinator is driven against the FakeAlphaEss
registers, with the send stub applying each step through the fake's services so
the real read-back (``_staged_write_landed``) is what decides the result.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
)
from custom_components.alpha_ems_manager.battery import BatteryReserve

from .fakes import FakeAlphaEss

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
_DISPATCH_ENTITIES = {
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
}


def _reserve(configured: float, floor: float | None) -> BatteryReserve:
    return BatteryReserve(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=configured,
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=floor,
    )


# The three emergency-reserve states. ``off`` carries a floor above the resting
# cutoff here because P-970 makes the manual minimum the floor when it is off.
_STATES = [
    pytest.param(_reserve(10, None), 11, id="off"),
    pytest.param(_reserve(10, None), 11, id="on-not-raised"),
    pytest.param(_reserve(10, 30), 31, id="on-raised"),
]


def _coordinator(hass: HomeAssistant, reserve, *, mode=const.CONTROL_MODE_ACTIVE):
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = hass
    coord._schedule_options = None
    coord.control_mode = mode
    coord.config = SimpleNamespace(
        control_execution_enabled=True,
        dry_run=False,
        quarter_start_same_tick=False,
    )
    coord.ems_live = SimpleNamespace(own_mode_active=True)
    coord.store = SimpleNamespace(
        execution_record=None,
        floor_hold=None,
        schedule_save=lambda: None,
        last_inverter_cutoff_percent=None,
        note_inverter_cutoff=lambda value: False,
    )
    coord._control_events = []
    coord._carried = None
    coord.async_update_listeners = MagicMock()
    coord._quarter = None
    coord._pending_cleanup = None
    coord._floor_hold = None
    coord._floor_enforcement = None
    # An unreadable SoC keeps the protection; the release margins have their own
    # tests (test_floor_hold_release_above_floor.py).
    coord._read_soc_percent = lambda: None
    coord.data = {"battery_plan": SimpleNamespace(reserve=reserve)}
    coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_OWNED
    coord.sends = 0

    async def send(steps, *, now, verify):
        coord.sends += 1
        for step in steps:
            data = {"entity_id": step.entity_id}
            if step.option is not None:
                data["option"] = step.option
            elif step.value is not None:
                data["value"] = step.value
            await hass.services.async_call(
                step.domain, step.service, data, blocking=True
            )
        return verify is None or coord._staged_write_landed(verify, steps)

    coord._async_send_locked = send
    return coord


def _snapshot(hass):
    """Read the real snapshot; the fake publishes no dispatch-start sensor, so the
    activity is taken from the fake's own clock."""
    fake = _FAKES[id(hass)]
    real = coord_mod.read_snapshot(hass, options=None)
    return dataclasses.replace(
        real,
        dispatch_active=fake.inverter_mode() == "dispatch",
        dispatch_duration_minutes=float(fake.registers[DISPATCH_DURATION]),
    )


_FAKES: dict[int, FakeAlphaEss] = {}


def _fake(hass) -> FakeAlphaEss:
    fake = FakeAlphaEss(hass)
    _FAKES[id(hass)] = fake
    return fake
