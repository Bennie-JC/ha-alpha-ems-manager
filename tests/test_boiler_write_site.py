"""The opt-in boiler write path: gate, change detection, TTL and the AST site."""

from __future__ import annotations

import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import boiler_write
from custom_components.alpha_ems_manager.boiler_write import (
    BOILER_WRITE_TTL_S,
    FAILED,
    INVALID,
    SKIPPED,
    TIMEOUT,
    UNCHANGED,
    WRITTEN,
    YIELD,
    BoilerWriteState,
    async_write_boiler_setpoint,
)
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision

SOURCE = Path("custom_components/alpha_ems_manager/boiler_write.py")
NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
OPTIONS = {"boiler_control_enabled": True, "boiler_device": "synthetic-device"}
BASE = 45.0


def _hass() -> MagicMock:
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    return hass


@pytest.fixture
def released(monkeypatch):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.const.BOILER_CONTROL_EXECUTION_AVAILABLE",
        True,
    )


def _write(hass, value, state, now=NOW, own=Decision.WRITE, **kw):
    kw.setdefault("base_c", BASE)
    return asyncio.run(
        async_write_boiler_setpoint(
            hass,
            value,
            OPTIONS,
            control_mode=CONTROL_MODE_ACTIVE,
            ownership=own,
            state=state,
            now=now,
            **kw,
        )
    )


def test_gate_closed_makes_no_call():
    hass = _hass()
    result = _write(hass, 55.0, BoilerWriteState())
    assert result.status == SKIPPED
    hass.services.async_call.assert_not_called()


def test_open_gate_calls_exactly_once(released):
    hass = _hass()
    result = _write(hass, 55.0, BoilerWriteState())
    assert result.status == WRITTEN
    hass.services.async_call.assert_awaited_once_with(
        "water_heater",
        "set_temperature",
        {"device_id": "synthetic-device", "temperature": 55.0},
        blocking=True,
    )


def test_value_is_rounded_to_half_degrees(released):
    result = _write(_hass(), 54.8, BoilerWriteState())
    assert result.payload["temperature"] == 55.0


def test_writes_on_change_only(released):
    hass, state = _hass(), BoilerWriteState()
    assert _write(hass, 55.0, state).status == WRITTEN
    assert _write(hass, 55.0, state).status == UNCHANGED
    assert hass.services.async_call.await_count == 1


def test_ttl_falls_back_to_the_base_value(released):
    hass, state = _hass(), BoilerWriteState()
    _write(hass, 55.0, state)
    early = _write(hass, None, state, now=NOW + timedelta(seconds=3599))
    assert (early.status, early.detail) == (UNCHANGED, "no_intent")
    assert hass.services.async_call.await_count == 1
    late = _write(hass, None, state, now=NOW + timedelta(seconds=BOILER_WRITE_TTL_S))
    assert late.status == WRITTEN
    assert late.payload["temperature"] == BASE
    assert hass.services.async_call.await_count == 2
    again = _write(hass, None, state, now=NOW + timedelta(hours=3))
    assert again.status == UNCHANGED
    assert hass.services.async_call.await_count == 2


def test_no_fallback_when_base_equals_last_write(released):
    hass, state = _hass(), BoilerWriteState()
    _write(hass, BASE, state)
    result = _write(hass, None, state, now=NOW + timedelta(hours=5))
    assert result.status == UNCHANGED
    assert hass.services.async_call.await_count == 1


def test_no_fallback_when_nothing_was_written(released):
    hass = _hass()
    result = _write(hass, None, BoilerWriteState(), now=NOW + timedelta(hours=5))
    assert result.status == UNCHANGED
    hass.services.async_call.assert_not_called()


def test_yield_never_writes(released):
    hass, state = _hass(), BoilerWriteState()
    _write(hass, 55.0, state)
    for value, now in ((50.0, NOW), (None, NOW + timedelta(hours=5))):
        result = _write(hass, value, state, now=now, own=Decision.YIELD)
        assert result.status == YIELD
    assert hass.services.async_call.await_count == 1


def test_violation_blocks_the_write(released):
    hass = _hass()
    result = _write(hass, 55.0, BoilerWriteState(), violations=("too_hot",))
    assert (result.status, result.detail) == (INVALID, "not_executable")
    hass.services.async_call.assert_not_called()


def test_timeout_and_failure_are_contained(released, monkeypatch):
    state = BoilerWriteState()
    _write(_hass(), 50.0, state)
    hass = _hass()
    hass.services.async_call.side_effect = RuntimeError("boom")
    assert _write(hass, 55.0, state).status == FAILED
    assert state.last_written_c == 50.0

    async def slow(*args, **kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(boiler_write, "WRITE_TIMEOUT_S", 0.01)
    hass.services.async_call = slow
    assert _write(hass, 55.0, state).status == TIMEOUT
    assert state.last_written_c == 50.0


def test_exactly_one_service_call_site_with_literals():
    calls = [
        n
        for n in ast.walk(ast.parse(SOURCE.read_text("utf-8")))
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "async_call"
    ]
    assert len(calls) == 1
    names = [
        a.value if isinstance(a, ast.Constant) else None for a in calls[0].args[:2]
    ]
    assert names == ["water_heater", "set_temperature"]
