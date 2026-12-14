"""Boiler write path against FakeBoiler: permitted, blocked and TTL cases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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


@pytest.fixture(autouse=True)
def released(monkeypatch):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.const.BOILER_CONTROL_EXECUTION_AVAILABLE",
        True,
    )


async def _write(hass, boiler, value, state, *, mode="active", now=NOW, enabled=True):
    options = {"boiler_control_enabled": enabled, "boiler_device": boiler.entity_id}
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
