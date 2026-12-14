"""Tests of the synthetic fake devices and the unregistered-service guard."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from tests.fakes import FakeAirco, FakeBoiler, FakeEvCharger, FakePvLimit


async def call(hass: HomeAssistant, domain: str, service: str, **data) -> None:
    await hass.services.async_call(domain, service, data, blocking=True)


async def test_ev_charger_changes_state_and_records(hass: HomeAssistant):
    ev = FakeEvCharger(hass)
    await call(hass, "number", "set_value", entity_id=ev.current, value=16)
    await call(hass, "switch", "turn_on", entity_id=ev.switch)
    await call(hass, "select", "select_option", entity_id=ev.mode, option="fast")
    assert float(hass.states.get(ev.current).state) == 16.0
    assert hass.states.get(ev.switch).state == "on"
    assert hass.states.get(ev.mode).state == "fast"
    await call(hass, "easee", "set_charger_dynamic_limit", current=10)
    assert float(hass.states.get(ev.current).state) == 10.0
    assert len(ev.calls) == 4
    assert ev.calls_for("number", "set_value") == [
        {"entity_id": ev.current, "value": 16}
    ]


async def test_boiler_changes_state_and_records(hass: HomeAssistant):
    boiler = FakeBoiler(hass)
    await call(
        hass,
        "water_heater",
        "set_temperature",
        entity_id=boiler.entity_id,
        temperature=62,
    )
    await call(
        hass,
        "water_heater",
        "set_operation_mode",
        entity_id=boiler.entity_id,
        operation_mode="performance",
    )
    state = hass.states.get(boiler.entity_id)
    assert state.attributes["temperature"] == 62
    assert state.state == "performance"
    assert len(boiler.calls) == 2


async def test_several_aircos_are_independent(hass: HomeAssistant):
    a = FakeAirco(hass, "climate.fake_a")
    b = FakeAirco(hass, "climate.fake_b")
    await call(
        hass, "climate", "set_hvac_mode", entity_id="climate.fake_a", hvac_mode="cool"
    )
    await call(
        hass, "climate", "set_temperature", entity_id="climate.fake_b", temperature=24
    )
    assert hass.states.get("climate.fake_a").state == "cool"
    assert hass.states.get("climate.fake_b").state == "off"
    assert hass.states.get("climate.fake_b").attributes["temperature"] == 24
    assert len(a.calls) == 1 and len(b.calls) == 1


async def test_pv_limit_shares_number_service_with_ev(hass: HomeAssistant):
    ev = FakeEvCharger(hass)
    pv = FakePvLimit(hass)
    await call(hass, "number", "set_value", entity_id=pv.entity_id, value=2500)
    assert float(hass.states.get(pv.entity_id).state) == 2500.0
    assert float(hass.states.get(ev.current).state) == 6.0
    assert len(pv.calls) == 1 and not ev.calls


async def test_write_failure_injection(hass: HomeAssistant):
    pv = FakePvLimit(hass)
    pv.fail_writes = True
    with pytest.raises(HomeAssistantError):
        await call(hass, "number", "set_value", entity_id=pv.entity_id, value=100)
    assert float(hass.states.get(pv.entity_id).state) == 5000.0
    assert len(pv.calls) == 1


async def test_delay_injection(hass: HomeAssistant, monkeypatch):
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr("tests.fakes.base.asyncio.sleep", fake_sleep)
    boiler = FakeBoiler(hass)
    boiler.delay = 5
    await call(
        hass,
        "water_heater",
        "set_operation_mode",
        entity_id=boiler.entity_id,
        operation_mode="off",
    )
    assert slept == [5]
    assert hass.states.get(boiler.entity_id).state == "off"


async def test_ignore_write_injection(hass: HomeAssistant):
    airco = FakeAirco(hass)
    airco.ignore_writes = True
    await call(
        hass, "climate", "set_hvac_mode", entity_id=airco.entity_id, hvac_mode="heat"
    )
    assert hass.states.get(airco.entity_id).state == "off"
    assert len(airco.calls) == 1


async def test_manual_change_injection(hass: HomeAssistant):
    ev = FakeEvCharger(hass)
    ev.manual_change(ev.switch, "on")
    ev.manual_change(ev.current, 20.0)
    assert hass.states.get(ev.switch).state == "on"
    assert hass.states.get(ev.current).attributes["max"] == 32
    assert ev.calls == []


async def test_guard_fails_unregistered_domain(hass, strict_service_domains):
    FakePvLimit(hass)
    await call(hass, "number", "set_value", entity_id="number.fake_pv_limit", value=1)
    with pytest.raises(AssertionError, match="unregistered"):
        await call(hass, "nonexistent", "do_it")
    assert strict_service_domains == ["nonexistent.do_it"]
    strict_service_domains.clear()
