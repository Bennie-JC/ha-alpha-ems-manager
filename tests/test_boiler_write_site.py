"""The opt-in boiler write path: gate, change detection, TTL and the AST site."""

from __future__ import annotations

import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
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
OPTIONS = {"boiler_control_enabled": True, "boiler_device": "water_heater.synthetic"}
BASE = 45.0


def _hass() -> MagicMock:
    """A hass whose boiler entity follows every service call (as a real one does)."""
    hass = MagicMock()
    attrs = {"temperature": 50, "min_temp": 30, "max_temp": 75}
    hass.states.get.return_value = SimpleNamespace(state="eco", attributes=attrs)

    async def call(domain, service, data, blocking=False):
        attrs["temperature"] = data["temperature"]

    hass.services.async_call = AsyncMock(side_effect=call)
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
        {"entity_id": "water_heater.synthetic", "temperature": 55.0},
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
    hass.services.async_call = AsyncMock(side_effect=RuntimeError("boom"))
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


# --- runner call site -------------------------------------------------------

from custom_components.alpha_ems_manager import ems_runner  # noqa: E402
from custom_components.alpha_ems_manager.ems.execution.ownership import (  # noqa: E402
    OwnershipState,
)


def _cycle(
    *, options=OPTIONS, mode=CONTROL_MODE_ACTIVE, kw=2.0, runner=None, store=None
):
    runner = runner or ems_runner.ShadowRunner()
    hass = _hass()
    coord = SimpleNamespace(
        hass=hass,
        control_mode=mode,
        entry=SimpleNamespace(data={}, options=options),
        boiler_write_store=store,
    )
    inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=45.0, t_max_c=60.0))
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [kw, kw]})
    )
    asyncio.run(runner._write_boiler(coord, NOW, inputs, outcome))
    return runner, hass


def test_runner_gate_closed_calls_no_service():
    _, hass = _cycle()
    hass.services.async_call.assert_not_called()


def test_runner_writes_once_then_unchanged(released):
    runner, hass = _cycle()
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.await_args.args[2]["temperature"] == 60.0
    assert runner.boiler_write.last_result.status == WRITTEN
    _, hass2 = _cycle(runner=runner)
    hass2.services.async_call.assert_not_called()
    assert runner.boiler_write.last_result.status == UNCHANGED


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "shadow"},
        {"options": {"boiler_control_enabled": True}},
    ],
)
def test_runner_blocked_inputs_write_nothing(released, kwargs):
    _, hass = _cycle(**kwargs)
    hass.services.async_call.assert_not_called()


def test_runner_open_yield_window_writes_nothing(released):
    runner = ems_runner.ShadowRunner()
    runner.boiler_ownership = OwnershipState(yield_until=NOW + timedelta(hours=1))
    _, hass = _cycle(runner=runner)
    hass.services.async_call.assert_not_called()
    assert runner.boiler_write.last_result.status == YIELD


def test_runner_exception_does_not_break_cycle(released):
    runner = ems_runner.ShadowRunner()
    coord = SimpleNamespace(hass=None, control_mode=None, entry=None)
    inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=45.0, t_max_c=60.0))
    asyncio.run(runner._write_boiler(coord, NOW, inputs, None))


def test_changed_write_saves_once_and_unchanged_saves_nothing(released):
    store = SimpleNamespace(async_save=AsyncMock())
    runner, _ = _cycle(store=store)
    store.async_save.assert_awaited_once_with(runner.boiler_write.snapshot())
    assert store.async_save.await_args.args[0]["last_written_c"] == 60.0
    _cycle(runner=runner, store=store)
    store.async_save.assert_awaited_once()


def test_gate_closed_saves_nothing():
    store = SimpleNamespace(async_save=AsyncMock())
    _cycle(store=store)
    store.async_save.assert_not_called()


def test_failing_save_does_not_break_the_cycle(released):
    store = SimpleNamespace(async_save=AsyncMock(side_effect=OSError("disk")))
    runner, _ = _cycle(store=store)
    assert runner.boiler_write.last_written_c == 60.0


def test_snapshot_restore_round_trip():
    state = BoilerWriteState(last_written_c=55.0, last_written_at=NOW)
    restored = BoilerWriteState()
    assert restored.restore(state.snapshot(), NOW + timedelta(hours=3))
    assert (restored.last_written_c, restored.last_written_at) == (55.0, NOW)
    assert BoilerWriteState().snapshot() == {}


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        "x",
        {"last_written_c": "hot", "last_written_at": NOW.isoformat()},
        {"last_written_c": float("nan"), "last_written_at": NOW.isoformat()},
        {"last_written_c": 50.0, "last_written_at": "garbage"},
        {"last_written_c": 50.0, "last_written_at": (NOW + timedelta(1)).isoformat()},
    ],
)
def test_restore_tolerates_corrupt_payload(data):
    state = BoilerWriteState()
    assert not state.restore(data, NOW)
    assert state.last_written_c is None and state.last_written_at is None


# --- capability contract and read-back --------------------------------------


def test_missing_entity_is_capability_not_available(released):
    hass = _hass()
    hass.states.get.return_value = None
    result = _write(hass, 55.0, BoilerWriteState())
    assert (result.status, result.detail) == (SKIPPED, "capability_not_available")
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    ("state", "attrs"),
    [
        ("unavailable", {"temperature": 50}),
        ("eco", {"min_temp": 30}),
        ("eco", {"temperature": 50, "supported_features": 2}),
    ],
)
def test_no_settable_temperature_is_capability_not_available(released, state, attrs):
    hass = _hass()
    hass.states.get.return_value = SimpleNamespace(state=state, attributes=attrs)
    result = _write(hass, 55.0, BoilerWriteState())
    assert (result.status, result.detail) == (SKIPPED, "capability_not_available")
    hass.services.async_call.assert_not_called()


def test_value_is_clamped_to_the_device_limits(released):
    result = _write(_hass(), 80.0, BoilerWriteState(), base_c=BASE)
    assert result.status == INVALID  # outside the gate range: never sent
    hass = _hass()
    hass.states.get.return_value.attributes["max_temp"] = 55
    result = _write(hass, 60.0, BoilerWriteState())
    assert (result.status, result.payload["temperature"]) == (WRITTEN, 55.0)


def test_read_back_mismatch_is_failed_and_not_recorded(released):
    hass, state = _hass(), BoilerWriteState()
    hass.services.async_call = AsyncMock()  # the device ignores the write
    result = _write(hass, 55.0, state)
    assert (result.status, result.detail) == (FAILED, "verify_failed")
    assert state.last_written_c is None
