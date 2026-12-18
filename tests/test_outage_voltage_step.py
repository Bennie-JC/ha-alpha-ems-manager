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
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
)
from custom_components.alpha_ems_manager.ems.outage.const import (
    CONF_OUTAGE_CONFIRM_SECONDS,
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES,
)

from .test_floor_enforcement_own_mode import (
    _FAKES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)

PHASES = ["sensor.syn_l1", "sensor.syn_l2", "sensor.syn_l3"]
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


async def test_voltage_drop_stops_hold_and_nothing_limits_discharge(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: dict = {}
    fake, coord = _prepare(hass, calls, monkeypatch)
    _volts(hass, "230")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert coord._floor_hold is not None
    assert fake.inverter_mode() == "dispatch"
    log_before = len(fake.write_log)
    sends_before = coord.sends

    _volts(hass, "0")
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        await coord._async_outage_voltage_update(dt_util.now())
        assert coord._outage_active is True
        # The stop went out, with no quarter tick and no refresh.
        assert fake.inverter_mode() == "self_consumption"
        assert coord._floor_hold is None
        assert "refresh" not in calls
        stop_sends = coord.sends - sends_before
        assert stop_sends == 2  # stop + cleanup, nothing else
        # A later renewal attempt and a repeated voltage step write nothing more.
        after_stop = len(fake.write_log)
        await coord._async_renew_floor_hold(NOW, _snapshot(hass))
        await coord._async_outage_voltage_update(dt_util.now())
    assert len(fake.write_log) == after_stop
    assert coord.sends - sends_before == stop_sends
    written = fake.write_log[log_before:]
    # No discharge-limiting write: every cutoff write is the read-back value.
    cutoffs = [v for entity, v in written if entity == DISPATCH_CUTOFF_SOC]
    assert cutoffs == [float(READBACK)]


async def test_hold_not_renewed_while_outage_active_and_cutoff_untouched(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: dict = {}
    fake, coord = _prepare(hass, calls, monkeypatch)
    _volts(hass, "230")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    hold = coord._floor_hold
    log_before = len(fake.write_log)
    # An outage is flagged but the stop cannot run (execution disabled): the
    # light step must still not renew, and must not touch the cutoff.
    coord.config.control_execution_enabled = False
    _volts(hass, "0")
    await coord._async_outage_voltage_update(dt_util.now())
    await coord._async_renew_floor_hold(NOW, _snapshot(hass))
    assert coord._outage_active is True
    assert coord._floor_hold == hold
    assert len(fake.write_log) == log_before
    assert calls.get("cutoff_refresh", 0) == 0
