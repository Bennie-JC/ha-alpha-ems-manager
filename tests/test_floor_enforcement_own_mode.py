"""Own-mode floor enforcement: the floor hold holds when the EMS is not steering.

Synthetic values only. A bare coordinator is driven against the FakeAlphaEss
registers, with the send stub applying each step through the fake's services so
the real read-back (``_staged_write_landed``) is what decides the result.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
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
    device_cutoff_percent,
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
    coord.config = SimpleNamespace(control_execution_enabled=True, dry_run=False)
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


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_own_mode_writes_the_hold_at_the_rounded_floor_with_readback(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert coord._floor_enforcement == (const.FLOOR_ENFORCE_WRITTEN, NOW)
    # ceil(active floor) + 1, the one rounding rule, as read back from the fake.
    assert floor == device_cutoff_percent(reserve.write_floor_percent)
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] == float(floor)
    assert registers[DISPATCH_POWER] == 0.0
    assert fake.inverter_mode() == "dispatch"
    assert coord._floor_hold == (floor, NOW)


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_an_unchanged_floor_is_not_sent_again(
    hass: HomeAssistant, reserve, floor
) -> None:
    _fake(hass)
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    sends = coord.sends
    for minute in range(1, 8):
        later = NOW + timedelta(minutes=minute)
        assert (
            await coord._async_enforce_floor_hold(later, _snapshot(hass))
            == const.FLOOR_ENFORCE_HELD
        )
        await coord._async_renew_floor_hold(later, _snapshot(hass))
    # beta.77.1: the unchanged floor is renewed once per minute and sent no other
    # time (the enforcement itself stays HELD).
    assert coord.sends == sends + 7


@pytest.mark.parametrize(
    "mode", [const.CONTROL_MODE_OFF, const.CONTROL_MODE_SHADOW, "trial"]
)
async def test_nothing_is_written_outside_active_control(
    hass: HomeAssistant, mode
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, 30), mode=mode)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_NOT_LIVE
    assert coord.sends == 0 and fake.total_writes == 0


async def test_nothing_is_written_when_the_planner_steers(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, 30))
    coord.ems_live.own_mode_active = False
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_NOT_OWN_MODE
    assert fake.total_writes == 0


async def test_a_running_row_or_record_is_never_overwritten(
    hass: HomeAssistant,
) -> None:
    from .test_floor_hold_gap import _arm_own_charge

    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, 30))
    # The run armed and its charge runs.
    await _arm_own_charge(hass)
    coord.store = SimpleNamespace(execution_record={"intent": "x"})
    writes = fake.total_writes
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_BUSY
    )
    assert fake.total_writes == writes


async def test_a_foreign_dispatch_is_left_alone(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    fake.write(DISPATCH_DURATION, 30.0)
    fake.write(DISPATCH_ENABLE, True)
    coord = _coordinator(hass, _reserve(10, 30))
    coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_FOREIGN
    snapshot = SimpleNamespace(dispatch_active=True, dispatch_duration_minutes=30.0)
    before = fake.total_writes
    assert (
        await coord._async_enforce_floor_hold(NOW, snapshot)
        == const.FLOOR_ENFORCE_NOT_OWNED
    )
    assert fake.total_writes == before


async def test_a_missing_floor_writes_nothing(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(0, None))
    coord.data = {}
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_NO_FLOOR
    )
    assert fake.total_writes == 0


async def test_a_failed_readback_is_reported_and_not_recorded(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    fake.ignore_writes = True
    coord = _coordinator(hass, _reserve(10, 30))
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_FAILED
    assert coord._floor_hold is None


async def test_the_hold_survives_ha_restart_and_expiry(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, 30))
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    # HA restarts: the in-memory hold is gone, the inverter keeps its dispatch.
    fake.expire()
    assert fake.inverter_mode() == "self_consumption"
    restarted = _coordinator(hass, _reserve(10, 30))
    result = await restarted._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert fake.inverter_mode() == "dispatch"
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == 31.0


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_outage_enforces_the_protection_floor_and_the_grid_back_restores(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(floor)
    # A confirmed outage: the battery plan now carries the protection floor only.
    protection = device_cutoff_percent(reserve.configured_min_soc_percent)
    coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(10, None))}
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _snapshot(hass))
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(protection)
    # The grid is back: the level floor returns at once.
    coord.data = {"battery_plan": SimpleNamespace(reserve=reserve)}
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=2), _snapshot(hass))
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(floor)


async def test_a_day_of_level_changes_writes_no_persistent_register(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, 30))
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    levels = [30, 30, 25, 25, 40, 40, 40, 15, None, 30]
    for step, level in enumerate(levels, start=1):
        coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(10, level))}
        for minute in range(0, 60, 5):
            t = NOW + timedelta(hours=step, minutes=minute)
            await coord._async_renew_floor_hold(t, _snapshot(hass))
    written = {entity for entity, _ in fake.write_log}
    assert written <= _DISPATCH_ENTITIES
    assert not any(e.endswith("max_feed_to_grid") for e in written)
    assert fake.inverter_mode() == "dispatch"


def test_the_tick_skips_the_orphan_stop_while_a_hold_stands() -> None:
    """The hold is the authority: the tick does not clean it up to 4 %."""
    import inspect

    source = inspect.getsource(coord_mod.AlphaEmsCoordinator._async_correct_setpoint)
    assert source.index("_async_enforce_floor_hold") < source.index(
        "EXECUTION_STOP_QUARTER_PROGRESS_UNKNOWN"
    )
