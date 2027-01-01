"""Boiler write path against FakeBoiler: permitted, blocked and TTL cases."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.boiler_write import (
    BOILER_WRITE_TTL_S,
    FAILED,
    SKIPPED,
    WRITTEN,
    BoilerWriteState,
    async_write_boiler_setpoint,
)
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision
from tests.fakes import FakeBoiler

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
BASE = 45.0


async def _write(hass, boiler, value, state, *, mode="active", now=NOW, enabled=True):
    options = {"permit_boiler": enabled, "boiler_device": boiler.entity_id}
    return await async_write_boiler_setpoint(
        hass,
        value,
        options,
        control_mode=mode,
        ownership=Decision.WRITE,
        state=state,
        now=now,
        base_c=BASE,
    )


def _setpoint(hass, boiler):
    return hass.states.get(boiler.entity_id).attributes["temperature"]


async def test_active_and_permitted_changes_the_fake(hass: HomeAssistant):
    boiler = FakeBoiler(hass)
    result = await _write(hass, boiler, 58.0, BoilerWriteState())
    assert result.status == WRITTEN
    assert _setpoint(hass, boiler) == 58.0
    assert [c[1] for c in boiler.calls] == ["set_temperature"]


@pytest.mark.parametrize("mode", ["trial", "off"])
async def test_no_write_in_trial_or_off(hass: HomeAssistant, mode):
    boiler = FakeBoiler(hass)
    await _write(hass, boiler, 58.0, BoilerWriteState(), mode=mode)
    assert boiler.calls == []
    assert _setpoint(hass, boiler) == 50


async def test_no_write_without_permit(hass: HomeAssistant):
    boiler = FakeBoiler(hass)
    await _write(hass, boiler, 58.0, BoilerWriteState(), enabled=False)
    assert boiler.calls == []


async def test_missing_capability_blocks_without_a_write(hass: HomeAssistant):
    boiler = FakeBoiler(hass)
    boiler.manual_change(boiler.entity_id, "eco", supported_features=2)
    result = await _write(hass, boiler, 58.0, BoilerWriteState())
    assert (result.status, result.detail) == (SKIPPED, "capability_not_available")
    assert boiler.calls == []


async def test_ttl_expiry_restores_the_base_setpoint(hass: HomeAssistant):
    boiler = FakeBoiler(hass)
    state = BoilerWriteState()
    await _write(hass, boiler, 58.0, state)
    await _write(hass, boiler, None, state, now=NOW + timedelta(minutes=10))
    assert _setpoint(hass, boiler) == 58.0
    late = NOW + timedelta(seconds=BOILER_WRITE_TTL_S)
    result = await _write(hass, boiler, None, state, now=late)
    assert result.status == WRITTEN
    assert _setpoint(hass, boiler) == BASE


async def test_ignored_write_and_failing_write_never_raise(hass: HomeAssistant):
    boiler = FakeBoiler(hass)
    boiler.ignore_writes = True
    state = BoilerWriteState()
    result = await _write(hass, boiler, 58.0, state)
    assert (result.status, result.detail) == (FAILED, "verify_failed")
    boiler.ignore_writes, boiler.fail_writes = False, True
    assert (await _write(hass, boiler, 58.0, state)).status == FAILED
    assert state.last_written_c is None


async def test_force_restores_base_before_the_ttl(hass: HomeAssistant):
    boiler = FakeBoiler(hass)
    state = BoilerWriteState()
    await _write(hass, boiler, 58.0, state)
    boiler.calls.clear()
    kw = {"control_mode": "active", "ownership": Decision.WRITE, "state": state}
    kw.update(now=NOW + timedelta(seconds=5), base_c=BASE)
    options = {"permit_boiler": True, "boiler_device": boiler.entity_id}
    # Without force the TTL due check is unchanged: nothing is sent.
    result = await async_write_boiler_setpoint(hass, None, options, **kw)
    assert (result.status, boiler.calls) == ("unchanged", [])
    result = await async_write_boiler_setpoint(hass, None, options, force=True, **kw)
    assert result.status == WRITTEN
    assert _setpoint(hass, boiler) == BASE


# -- wiring: async_unload_entry (disable, reload, stop) ----------------------


async def _unload(hass, entry, boiler, monkeypatch, *, disable, permit=True, last=58.0):
    from unittest.mock import patch

    from homeassistant.config_entries import ConfigEntryDisabler

    from custom_components.alpha_ems_manager import ems_runner

    coordinator = entry.runtime_data
    options = {"permit_boiler": permit, "boiler_device": boiler.entity_id}
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)
    coordinator.control_mode = "active"
    runner = coordinator.ems_shadow
    runner._boiler_base_c = BASE
    if last is not None:
        runner.boiler_write.last_written_c = last
        runner.boiler_write.last_written_at = datetime.now(UTC)
    boiler.calls.clear()
    if disable:
        await hass.config_entries.async_set_disabled_by(
            entry.entry_id, ConfigEntryDisabler.USER
        )
    else:
        with patch.object(coordinator, "async_shutdown", AsyncMock()):
            from custom_components.alpha_ems_manager import async_unload_entry

            assert await async_unload_entry(hass, entry)
    return coordinator


async def test_disable_writes_the_base_setpoint_once(
    hass: HomeAssistant, setup_integration, monkeypatch
):
    boiler = FakeBoiler(hass)
    await _unload(hass, setup_integration, boiler, monkeypatch, disable=True)
    assert [c[1] for c in boiler.calls] == ["set_temperature"]
    assert _setpoint(hass, boiler) == BASE


async def test_reload_and_stop_write_nothing(
    hass: HomeAssistant, setup_integration, monkeypatch
):
    boiler = FakeBoiler(hass)
    await _unload(hass, setup_integration, boiler, monkeypatch, disable=False)
    assert boiler.calls == []


@pytest.mark.parametrize(("permit", "last"), [(False, 58.0), (True, None)])
async def test_disable_without_permission_or_write_sends_nothing(
    hass: HomeAssistant, setup_integration, monkeypatch, permit, last
):
    boiler = FakeBoiler(hass)
    await _unload(
        hass,
        setup_integration,
        boiler,
        monkeypatch,
        disable=True,
        permit=permit,
        last=last,
    )
    assert boiler.calls == []


async def test_disable_with_unavailable_boiler_still_unloads(
    hass: HomeAssistant, setup_integration, monkeypatch
):
    boiler = FakeBoiler(hass)
    boiler.manual_change(boiler.entity_id, "unavailable")
    coordinator = await _unload(
        hass, setup_integration, boiler, monkeypatch, disable=True
    )
    assert boiler.calls == []
    assert setup_integration.state.name == "NOT_LOADED"
    assert coordinator is not None


async def test_disable_with_a_timed_out_write_still_unloads(
    hass: HomeAssistant, setup_integration, monkeypatch
):
    from custom_components.alpha_ems_manager import boiler_write

    boiler = FakeBoiler(hass)
    monkeypatch.setattr(boiler_write, "WRITE_TIMEOUT_S", 0.01)

    async def slow(call):
        await asyncio.sleep(5)

    hass.services.async_register("water_heater", "set_temperature", slow)
    await _unload(hass, setup_integration, boiler, monkeypatch, disable=True)
    assert setup_integration.state.name == "NOT_LOADED"


# --- yield-window history (#4905) -------------------------------------------


def test_yield_windows_round_trip_and_legacy_payload() -> None:
    state = BoilerWriteState()
    state.note_yield_open(NOW)
    state.note_yield_close(NOW + timedelta(hours=4))
    state.note_yield_open(NOW + timedelta(days=1))
    later = NOW + timedelta(days=2)
    fresh = BoilerWriteState()
    fresh.restore(state.snapshot(), later)  # no write stored: windows still load
    assert fresh.yield_windows == state.yield_windows
    assert fresh.yield_windows_7d(later) == 2
    assert fresh.yield_windows[1]["close"] is None
    legacy = BoilerWriteState()
    assert legacy.restore(
        {"last_written_c": 50.0, "last_written_at": NOW.isoformat()}, later
    )
    assert legacy.yield_windows == [] and legacy.yield_windows_7d(later) == 0
    junk = BoilerWriteState()
    junk.restore({"yield_windows": [{"open": "x"}, 5, {"close": None}]}, later)
    assert junk.yield_windows == []
    assert BoilerWriteState().snapshot() == {}


def test_yield_windows_are_capped_and_pruned_to_seven_days() -> None:
    state = BoilerWriteState()
    for i in range(60):
        state.note_yield_open(NOW + timedelta(minutes=i))
    assert len(state.yield_windows) == 50
    assert state.yield_windows[0]["open"] == (NOW + timedelta(minutes=10)).isoformat()
    state.note_yield_open(NOW + timedelta(days=8))
    assert len(state.yield_windows) == 1
    assert state.yield_windows_7d(NOW + timedelta(days=8)) == 1
    assert state.yield_windows_7d(NOW + timedelta(days=16)) == 0


async def test_comfort_level_intent_reaches_the_fake(hass: HomeAssistant):
    """#5460: the comfort level from boiler_intent is written like any setpoint."""
    from custom_components.alpha_ems_manager.ems.execution.boiler import boiler_intent

    boiler = FakeBoiler(hass)
    intent = boiler_intent(0.2, None, now=NOW, low_c=BASE, high_c=60.0, comfort_c=52.0)
    assert intent.setpoint_c == 52.0
    result = await _write(hass, boiler, intent.setpoint_c, BoilerWriteState())
    assert result.status == WRITTEN
    assert _setpoint(hass, boiler) == 52.0
