"""The voltage-triggered outage step through the real stop and write path (#2941).

Synthetic entity ids and values. The only fake is the recording inverter that
``test_floor_enforcement_own_mode`` already provides; the stop, the cleanup and
the hold renewal are the coordinator's own code.
"""

from __future__ import annotations

import asyncio
import dataclasses
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_DURATION,
)
from custom_components.alpha_ems_manager.ems.outage.const import (
    CONF_OUTAGE_CONFIRM_SECONDS,
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES,
)
from custom_components.alpha_ems_manager.ems.outage.grid_outage_view import (
    grid_outage_view,
)

from .test_floor_enforcement_own_mode import (
    _FAKES,
    _coordinator,
    _fake,
    _reserve,
)

PHASES = ["sensor.l1", "sensor.l2", "sensor.l3"]
READBACK = 7


_REAL_READ = coord_mod.read_snapshot


def _snapshot_now(hass):
    fake = _FAKES[id(hass)]
    return dataclasses.replace(
        _REAL_READ(hass, options=None),
        dispatch_active=fake.inverter_mode() == "dispatch",
        dispatch_duration_minutes=float(fake.registers[DISPATCH_DURATION]),
    )


def _volts(hass: HomeAssistant, value: str) -> None:
    for entity in PHASES:
        hass.states.async_set(entity, value)


def _prepare(hass: HomeAssistant, calls: dict, monkeypatch):
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord.entry = type(
        "E",
        (),
        {
            "data": {},
            "options": {
                CONF_OUTAGE_DETECT_PHASE_VOLTAGES: PHASES,
                CONF_OUTAGE_CONFIRM_SECONDS: 30,
            },
        },
    )()
    coord._outage_publisher = None
    coord._outage_voltage_unsub = None
    coord._outage_voltage_entities = ()
    coord._outage_registry_dirty = False
    coord._outage_registry_unsub = None
    coord._outage_voltage_last_run = None
    coord._outage_discovery_at = None
    coord._execution_lock = asyncio.Lock()
    coord.refreshes = 0
    coord.async_request_refresh = lambda: calls.__setitem__("refresh", True)

    def cutoff_probe(*_a, **_k):
        calls["cutoff_refresh"] = calls.get("cutoff_refresh", 0) + 1

    coord._refresh_known_inverter_cutoff = cutoff_probe
    # The fake publishes no dispatch-start sensor: the light step reads the same
    # snapshot the other tests build (activity from the fake's own clock).
    monkeypatch.setattr(
        coord_mod, "read_snapshot", lambda h, options=None: _snapshot_now(hass)
    )
    return fake, coord


# -- short dip and grid recovery, voltage events only ------------------------


def _wire_publish(coord, calls: dict) -> None:
    """A dict ``data`` the binary sensor reads, and recorded notifications."""
    coord.data = {**coord.data, "outage": None}

    async def refresh():
        calls["refreshes"] = calls.get("refreshes", 0) + 1

    coord.async_request_refresh = refresh
    coord.async_update_listeners = lambda: calls.__setitem__(
        "notified", calls.get("notified", 0) + 1
    )


async def _step(hass, coord, freezer, at, volts: str) -> str:
    """Move the clock, publish the voltages, run the light step once."""
    freezer.move_to(at)
    for entity in PHASES:
        hass.states.async_set(entity, volts, force_update=True)
    coord._outage_voltage_last_run = None
    await coord._async_outage_voltage_update(dt_util.now())
    await hass.async_block_till_done()
    return coord.outage_status["state"]


def _sensor_on(coord) -> bool | None:
    return grid_outage_view(coord.data["outage"]).is_on


# -- listener diagnostics (#2961) -------------------------------------------


async def test_listener_state_counts_handled_events_not_rate_limited_ones(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: dict = {}
    _fake_inv, coord = _prepare(hass, calls, monkeypatch)
    _wire_publish(coord, calls)
    _volts(hass, "230")
    coord._resubscribe_outage_voltage()
    state = coord.outage_listener_state()
    assert state == {
        "subscribed": True,
        "watched_inputs": len(PHASES),
        "last_trigger_at": None,
        "last_step_result": None,
        "steps_handled": 0,
    }
    event = type("Ev", (), {"data": {"old_state": None, "new_state": None}})()
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        coord._handle_outage_voltage(event)
        await hass.async_block_till_done()
        first = coord.outage_listener_state()
        assert first["steps_handled"] == 1
        assert first["last_step_result"] == "ok"
        assert dt_util.parse_datetime(first["last_trigger_at"]) is not None
        # A second event inside the window that crosses no threshold is dropped.
        same = type(
            "Ev",
            (),
            {
                "data": {
                    "old_state": type("S", (), {"state": "230"})(),
                    "new_state": type("S", (), {"state": "231"})(),
                }
            },
        )()
        coord._handle_outage_voltage(same)
        await hass.async_block_till_done()
    assert coord.outage_listener_state() == first
    coord._stop_outage_voltage_watch()
    stopped = coord.outage_listener_state()
    assert stopped["subscribed"] is False
    assert stopped["watched_inputs"] == 0
