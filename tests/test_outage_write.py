"""Tests for the generic outage service actuators."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import outage_write
from custom_components.alpha_ems_manager.ems.outage import actuators
from custom_components.alpha_ems_manager.outage_write import HassServiceActuator


def _approved(target, action, value=None):
    return actuators.ApprovedAction(
        target, action, value, "test", token=actuators._GATE_TOKEN
    )


def _hass(side_effect=None):
    hass = MagicMock()
    hass.services.async_call = AsyncMock(side_effect=side_effect)
    return hass


@pytest.mark.parametrize(
    ("target", "action", "value", "expected"),
    [
        ("switch.test_pv", "turn_off", None, ("switch", "turn_off", {})),
        ("switch.test_pv", "turn_on", None, ("switch", "turn_on", {})),
        (
            "climate.a",
            "set_temperature",
            19.0,
            ("climate", "set_temperature", {"temperature": 19.0}),
        ),
        (
            "climate.a",
            "set_hvac_mode",
            "off",
            ("climate", "set_hvac_mode", {"hvac_mode": "off"}),
        ),
        ("number.x", "set_value", 5, ("number", "set_value", {"value": 5})),
        (
            "select.x",
            "select_option",
            "eco",
            ("select", "select_option", {"option": "eco"}),
        ),
    ],
)
async def test_apply_and_restore_call_the_service(target, action, value, expected):
    hass = _hass()
    act = HassServiceActuator(hass)
    for method in (act.apply, act.restore):
        hass.services.async_call.reset_mock()
        result = await method(_approved(target, action, value))
        assert result == actuators.ActionResult(ok=True, dry_run=False)
        domain, service, extra = expected
        hass.services.async_call.assert_awaited_once_with(
            domain, service, {"entity_id": target, **extra}, blocking=True
        )


async def test_service_exception_is_failed_with_code_and_logged(caplog):
    hass = _hass(RuntimeError("boom"))
    with caplog.at_level(logging.WARNING):
        result = await HassServiceActuator(hass).apply(
            _approved("switch.test_pv", "turn_off")
        )
    assert result.ok is False and result.error == "RuntimeError"
    assert "failed" in caplog.text
    hass.services.async_call.assert_awaited_once()  # never retried


async def test_timeout_is_failed_with_code(monkeypatch):
    async def slow(*a, **k):
        await asyncio.sleep(1)

    monkeypatch.setattr(outage_write, "WRITE_TIMEOUT_S", 0.01)
    hass = MagicMock()
    hass.services.async_call = slow
    result = await HassServiceActuator(hass).apply(
        _approved("switch.test_pv", "turn_off")
    )
    assert result.ok is False and result.error == outage_write.ERR_TIMEOUT


async def test_only_approved_actions_are_accepted():
    hass = _hass()
    fake = MagicMock(target_id="switch.test_pv", action="turn_off", value=None)
    with pytest.raises(PermissionError):
        await HassServiceActuator(hass).apply(fake)
    with pytest.raises(PermissionError):
        actuators.ApprovedAction("switch.test_pv", "turn_off", None, "x")
    hass.services.async_call.assert_not_awaited()


@pytest.mark.parametrize(
    ("target", "action", "value"),
    [
        ("climate.a", "turn_off", None),  # domain mismatch
        ("switch.test_pv", "reboot", None),  # unknown action
        ("number.x", "set_value", None),  # missing value
    ],
)
async def test_unsupported_actions_fail_without_a_call(target, action, value):
    hass = _hass()
    result = await HassServiceActuator(hass).apply(_approved(target, action, value))
    assert result.ok is False and result.error
    hass.services.async_call.assert_not_awaited()


async def test_states_source_outage_writes_no_discharge_limit(hass, monkeypatch):
    """An outage found via the states scope sends no write at all."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    soc = "sensor.test_battery_soc"
    hass.states.async_set(soc, "50", {"device_class": "battery"})
    for n in (1, 2, 3):
        hass.states.async_set(
            f"sensor.test_grid_voltage_l{n}", "0", {"device_class": "voltage"}
        )
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options={})
    coordinator.hass = hass
    coordinator.config = SimpleNamespace(
        battery_soc_entity=soc, control_execution_enabled=True
    )
    coordinator.control_mode = CONTROL_MODE_ACTIVE
    coordinator._outage_publisher = None
    coordinator._outage_autodetect = SimpleNamespace(phases=lambda ts: {})
    coordinator._floor_hold = None
    coordinator._run_owns_battery = lambda now, snapshot: False
    sent = []

    async def record(*args, **kwargs):
        sent.append((args, kwargs))
        return True

    for name in ("_async_stop_dispatch", "_async_release_floor_hold"):
        monkeypatch.setattr(coordinator, name, record)
    now = datetime.now(UTC)
    coordinator._outage_active = False
    outage = coordinator._detect_outage(now)
    assert outage is not None and outage["source"] == "phase_voltage"
    assert coordinator._outage_discovery["scope"] == "states"
    coordinator._outage_active = True
    result = await coordinator._floor_enforcement_attempt(now, None)
    assert result == "outage_active"
    assert sent == []
