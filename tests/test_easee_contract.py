"""Read-only Easee service contract check (reported in the diagnostics)."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import easee_write
from custom_components.alpha_ems_manager.const import CONF_EV_CHARGER_DEVICE
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.easee_write import easee_contract_report
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

KEYS = ["device_id", "current", "time_to_live"]


def _hass(keys=KEYS, found=True, device=None, entries=None):
    hass = MagicMock()
    hass.services.has_service.return_value = found
    hass.services.async_services.return_value = {
        "easee": {"set_charger_dynamic_limit": {"fields": {k: {} for k in keys}}}
    }
    hass.services.async_call = AsyncMock()
    hass.config_entries.async_get_entry.side_effect = lambda i: (entries or {}).get(i)
    return hass


@pytest.fixture
def registry(monkeypatch):
    devices: dict = {}
    reg = MagicMock()
    reg.async_get.side_effect = devices.get
    monkeypatch.setattr(easee_write.dr, "async_get", lambda _h: reg)
    return devices


def _device(domain="easee", entries=()):
    return SimpleNamespace(identifiers={(domain, "x")}, config_entries=set(entries))


OPTS = {CONF_EV_CHARGER_DEVICE: "dev1"}


def test_contract_ok(registry):
    registry["dev1"] = _device()
    r = easee_contract_report(_hass(), OPTS)
    assert r["checked"] is True
    assert r["service_found"] is True
    assert r["payload_keys_ok"] is True
    assert r["missing_keys"] == []
    assert r["device_found"] is True
    assert r["device_is_easee"] is True


def test_contract_service_missing(registry):
    r = easee_contract_report(_hass(found=False), OPTS)
    assert r["service_found"] is False
    assert r["checked"] is True


def test_contract_missing_payload_key(registry):
    r = easee_contract_report(_hass(keys=KEYS[:-1]), OPTS)
    assert r["payload_keys_ok"] is False
    assert r["missing_keys"] == ["time_to_live"]


def test_contract_unreadable_schema_is_unknown(registry):
    hass = _hass()
    hass.services.async_services.return_value = {
        "easee": {"set_charger_dynamic_limit": object()}
    }
    r = easee_contract_report(hass, OPTS)
    assert r["payload_keys_ok"] is None
    assert r["missing_keys"] == []


def test_contract_device_not_found(registry):
    r = easee_contract_report(_hass(), OPTS)
    assert r["device_found"] is False
    assert r["device_is_easee"] is None


def test_contract_device_not_easee(registry):
    registry["dev1"] = _device("other")
    r = easee_contract_report(_hass(), OPTS)
    assert r["device_found"] is True
    assert r["device_is_easee"] is False


def test_contract_device_easee_by_config_entry(registry):
    registry["dev1"] = _device("other", ["e1"])
    hass = _hass(entries={"e1": SimpleNamespace(domain="easee")})
    assert easee_contract_report(hass, OPTS)["device_is_easee"] is True


def test_contract_no_device_configured(registry):
    r = easee_contract_report(_hass(), {})
    assert r["device_found"] is False
    assert r["checked"] is True


def test_contract_check_never_calls_a_service(registry):
    registry["dev1"] = _device()
    hass = _hass()
    easee_contract_report(hass, OPTS)
    hass.services.async_call.assert_not_awaited()
    hass.services.async_call.assert_not_called()
    src = Path(easee_write.__file__).read_text()
    fn = next(
        n
        for n in ast.parse(src).body
        if isinstance(n, ast.FunctionDef) and n.name == "easee_contract_report"
    )
    assert "async_call" not in ast.unparse(fn)


def test_contract_check_never_raises(registry):
    hass = _hass()
    hass.services.has_service.side_effect = KeyError("boom")
    assert easee_contract_report(hass, OPTS) == {"checked": False, "error": "KeyError"}


async def test_diagnostics_ev_write_contract_without_last_result(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.ems_shadow = ShadowRunner()
    ev = (await async_get_config_entry_diagnostics(hass, setup_integration)).get(
        "ev_write"
    )
    assert ev is not None
    assert "status" not in ev
    assert ev["contract"]["checked"] is True
    assert ev["contract"]["service_found"] is False


def test_contract_missing_current_key_is_reported_without_raising(registry):
    r = easee_contract_report(
        _hass(keys=["device_id", "current_p1", "time_to_live"]), OPTS
    )
    assert r["payload_keys_ok"] is False
    assert r["missing_keys"] == ["current"]


def test_contract_report_does_not_change_whether_a_write_is_sent(registry):
    """The report is diagnostic only: good and bad schemas send the same write."""
    import asyncio
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.easee_write import (
        EvWriteState,
        async_write_ev_limit,
    )
    from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent

    now = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
    options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        CONF_EV_CHARGER_DEVICE: "dev1",
    }
    sent = []
    for keys in (KEYS, ["device_id"]):
        hass = _hass(keys=keys)
        report = easee_contract_report(hass, options)
        assert report["payload_keys_ok"] is (keys == KEYS)

        async def read():
            return 10.0

        asyncio.run(
            async_write_ev_limit(
                hass,
                EvIntent(True, 6900.0, 10.0, now),
                options,
                control_mode="active",
                state=EvWriteState(),
                read_limit=read,
                now=now,
            )
        )
        sent.append(hass.services.async_call.await_count)
    assert sent[0] == sent[1]
