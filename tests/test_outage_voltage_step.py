"""The voltage-triggered outage step through the real stop and write path (#2941).

Synthetic entity ids and values. The only fake is the recording inverter that
``test_floor_enforcement_own_mode`` already provides; the stop, the cleanup and
the hold renewal are the coordinator's own code.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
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
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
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


async def test_short_dip_releases_hold_and_returns_to_normal_unconfirmed(
    hass: HomeAssistant, monkeypatch, freezer
) -> None:
    calls: dict = {}
    fake, coord = _prepare(hass, calls, monkeypatch)
    _wire_publish(coord, calls)
    freezer.move_to(NOW)
    _volts(hass, "230")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert coord._floor_hold is not None
    log_before = len(fake.write_log)
    sends_before = coord.sends
    seen: list[str] = []
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        seen.append(await _step(hass, coord, freezer, NOW, "230"))
        # The dip, shorter than the 30 s confirm window.
        seen.append(await _step(hass, coord, freezer, NOW + timedelta(seconds=5), "0"))
        # Released at once, from the voltage event alone.
        assert coord._floor_hold is None
        assert fake.inverter_mode() == "self_consumption"
        assert coord.sends - sends_before == 2
        assert _sensor_on(coord) is False  # suspected is not an outage yet
        # Enforcement during the dip writes nothing.
        result = await coord._async_enforce_floor_hold(
            NOW + timedelta(seconds=10), _snapshot(hass)
        )
        assert result == const.FLOOR_ENFORCE_OUTAGE
        assert "refreshes" not in calls
        seen.append(
            await _step(hass, coord, freezer, NOW + timedelta(seconds=20), "230")
        )
    assert seen == ["normal", "suspected", "normal"]
    assert "confirmed" not in seen
    assert coord._outage_active is False and coord._outage_confirmed is False
    assert _sensor_on(coord) is False
    assert coord.data["outage"]["state"] == "normal"
    # Normal steering resumes through the one restoration replan.
    assert calls["refreshes"] == 1
    assert coord.sends - sends_before == 2
    cutoffs = [
        v for entity, v in fake.write_log[log_before:] if entity == DISPATCH_CUTOFF_SOC
    ]
    assert cutoffs == [float(READBACK)]


async def test_grid_recovery_from_voltage_events_alone(
    hass: HomeAssistant, monkeypatch, freezer
) -> None:
    calls: dict = {}
    fake, coord = _prepare(hass, calls, monkeypatch)
    _wire_publish(coord, calls)
    freezer.move_to(NOW)
    _volts(hass, "230")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert coord._floor_hold is not None
    sends_before = coord.sends
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        assert await _step(hass, coord, freezer, NOW, "0") == "suspected"
        stop_sends = coord.sends - sends_before
        assert stop_sends == 2
        assert (
            await _step(hass, coord, freezer, NOW + timedelta(seconds=40), "0")
            == "confirmed"
        )
        assert _sensor_on(coord) is True
        after_stop = len(fake.write_log)
        # The grid returns: RECOVERING, the sensor goes off, the gate stays open.
        back = NOW + timedelta(seconds=60)
        assert await _step(hass, coord, freezer, back, "230") == "recovering"
        assert _sensor_on(coord) is False
        assert coord._outage_active is True
        # No hold and no limiting write during the outage or the recovery.
        for offset in (120, 300):
            now = back + timedelta(seconds=offset)
            assert await _step(hass, coord, freezer, now, "230") == "recovering"
            await coord._async_renew_floor_hold(now, _snapshot(hass))
            result = await coord._async_enforce_floor_hold(now, _snapshot(hass))
            assert result == const.FLOOR_ENFORCE_OUTAGE
        assert len(fake.write_log) == after_stop
        assert coord._floor_hold is None
        assert "refreshes" not in calls
        # After the stable-grid window: NORMAL, and exactly one replan, which is
        # where normal steering (the plan and the floor hold) resumes.
        end = back + timedelta(seconds=601)
        assert await _step(hass, coord, freezer, end, "230") == "normal"
    assert _sensor_on(coord) is False
    assert coord._outage_active is False
    assert calls["refreshes"] == 1
    assert len(fake.write_log) == after_stop
    assert coord.sends - sends_before == stop_sends
    # Each state change was pushed to the entities without a refresh.
    assert calls["notified"] >= 4


async def test_drop_after_an_unknown_baseline_stops_the_hold_at_once(
    hass: HomeAssistant, monkeypatch, freezer
) -> None:
    """AC-1: the source is UNKNOWN longer than confirm_s, then the voltage drops."""
    calls: dict = {}
    fake, coord = _prepare(hass, calls, monkeypatch)
    _wire_publish(coord, calls)
    freezer.move_to(NOW)
    _volts(hass, "230")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert coord._floor_hold is not None
    # Blind for far longer than the 30 s confirm window.
    for offset in (0, 20, 45, 90):
        await _step(hass, coord, freezer, NOW + timedelta(seconds=offset), "unknown")
    assert coord.outage_status["grid"]["status"] == "unknown"
    assert coord._outage_active is False
    drop = NOW + timedelta(seconds=95)
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        # The real listener path: a state-change event, no tick, no refresh.
        freezer.move_to(drop)
        coord._outage_voltage_last_run = None
        _volts(hass, "0")
        await hass.async_block_till_done()
    assert coord._outage_active is True
    assert coord._floor_hold is None
    assert fake.inverter_mode() == "self_consumption"
    assert "refreshes" not in calls and "refresh" not in calls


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


async def test_listener_state_records_stop_and_error_results(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: dict = {}
    _fake_inv, coord = _prepare(hass, calls, monkeypatch)
    _volts(hass, "230")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    _volts(hass, "0")
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        await coord._async_outage_voltage_update(dt_util.now())
    assert coord.outage_listener_state()["last_step_result"] == "stopped_hold"
    with patch.object(coord, "_publish_outage", side_effect=RuntimeError("x")):
        await coord._async_outage_voltage_update(dt_util.now())
    state = coord.outage_listener_state()
    assert state["last_step_result"] == "error"
    assert state["steps_handled"] == 2
