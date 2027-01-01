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
OPTIONS = {"permit_boiler": True, "boiler_device": "water_heater.synthetic"}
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


def _write(
    hass, value, state, now=NOW, own=Decision.WRITE, mode=CONTROL_MODE_ACTIVE, **kw
):
    kw.setdefault("base_c", BASE)
    return asyncio.run(
        async_write_boiler_setpoint(
            hass,
            value,
            OPTIONS,
            control_mode=mode,
            ownership=own,
            state=state,
            now=now,
            **kw,
        )
    )


def test_shadow_mode_makes_no_call():
    hass = _hass()
    result = _write(hass, 55.0, BoilerWriteState(), mode="shadow")
    assert result.status == SKIPPED
    hass.services.async_call.assert_not_called()


def test_open_gate_calls_exactly_once():
    hass = _hass()
    result = _write(hass, 55.0, BoilerWriteState())
    assert result.status == WRITTEN
    hass.services.async_call.assert_awaited_once_with(
        "water_heater",
        "set_temperature",
        {"entity_id": "water_heater.synthetic", "temperature": 55.0},
        blocking=True,
    )


def test_value_is_rounded_to_half_degrees():
    result = _write(_hass(), 54.8, BoilerWriteState())
    assert result.payload["temperature"] == 55.0


def test_writes_on_change_only():
    hass, state = _hass(), BoilerWriteState()
    assert _write(hass, 55.0, state).status == WRITTEN
    assert _write(hass, 55.0, state).status == UNCHANGED
    assert hass.services.async_call.await_count == 1


def test_ttl_falls_back_to_the_base_value():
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


def test_no_fallback_when_base_equals_last_write():
    hass, state = _hass(), BoilerWriteState()
    _write(hass, BASE, state)
    result = _write(hass, None, state, now=NOW + timedelta(hours=5))
    assert result.status == UNCHANGED
    assert hass.services.async_call.await_count == 1


def test_no_fallback_when_nothing_was_written():
    hass = _hass()
    result = _write(hass, None, BoilerWriteState(), now=NOW + timedelta(hours=5))
    assert result.status == UNCHANGED
    hass.services.async_call.assert_not_called()


def test_yield_never_writes():
    hass, state = _hass(), BoilerWriteState()
    _write(hass, 55.0, state)
    for value, now in ((50.0, NOW), (None, NOW + timedelta(hours=5))):
        result = _write(hass, value, state, now=now, own=Decision.YIELD)
        assert result.status == YIELD
    assert hass.services.async_call.await_count == 1


def test_violation_blocks_the_write():
    hass = _hass()
    result = _write(hass, 55.0, BoilerWriteState(), violations=("too_hot",))
    assert (result.status, result.detail) == (INVALID, "not_executable")
    hass.services.async_call.assert_not_called()


def test_timeout_and_failure_are_contained(monkeypatch):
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


def test_runner_shadow_mode_calls_no_service():
    _, hass = _cycle(mode="shadow")
    hass.services.async_call.assert_not_called()


def test_runner_writes_once_then_unchanged():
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
        {"options": {"permit_boiler": True}},
    ],
)
def test_runner_blocked_inputs_write_nothing(kwargs):
    _, hass = _cycle(**kwargs)
    hass.services.async_call.assert_not_called()


def test_runner_open_yield_window_writes_nothing():
    runner = ems_runner.ShadowRunner()
    runner.boiler_ownership = OwnershipState(yield_until=NOW + timedelta(hours=1))
    _, hass = _cycle(runner=runner)
    hass.services.async_call.assert_not_called()
    assert runner.boiler_write.last_result.status == YIELD


def test_runner_exception_does_not_break_cycle():
    runner = ems_runner.ShadowRunner()
    coord = SimpleNamespace(hass=None, control_mode=None, entry=None)
    inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=45.0, t_max_c=60.0))
    asyncio.run(runner._write_boiler(coord, NOW, inputs, None))


def test_changed_write_saves_once_and_unchanged_saves_nothing():
    store = SimpleNamespace(async_save=AsyncMock())
    runner, _ = _cycle(store=store)
    store.async_save.assert_awaited_once_with(runner.boiler_write.snapshot())
    assert store.async_save.await_args.args[0]["last_written_c"] == 60.0
    _cycle(runner=runner, store=store)
    store.async_save.assert_awaited_once()


def test_shadow_mode_saves_nothing():
    store = SimpleNamespace(async_save=AsyncMock())
    _cycle(store=store, mode="shadow")
    store.async_save.assert_not_called()


def test_failing_save_does_not_break_the_cycle():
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


def test_missing_entity_is_capability_not_available():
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
def test_no_settable_temperature_is_capability_not_available(state, attrs):
    hass = _hass()
    hass.states.get.return_value = SimpleNamespace(state=state, attributes=attrs)
    result = _write(hass, 55.0, BoilerWriteState())
    assert (result.status, result.detail) == (SKIPPED, "capability_not_available")
    hass.services.async_call.assert_not_called()


def test_value_is_clamped_to_the_device_limits():
    result = _write(_hass(), 80.0, BoilerWriteState(), base_c=BASE)
    assert result.status == INVALID  # outside the gate range: never sent
    hass = _hass()
    hass.states.get.return_value.attributes["max_temp"] = 55
    result = _write(hass, 60.0, BoilerWriteState())
    assert (result.status, result.payload["temperature"]) == (WRITTEN, 55.0)


def test_read_back_mismatch_is_failed_and_not_recorded():
    hass, state = _hass(), BoilerWriteState()
    hass.services.async_call = AsyncMock()  # the device ignores the write
    result = _write(hass, 55.0, state)
    assert (result.status, result.detail) == (FAILED, "verify_failed")
    assert state.last_written_c is None


# --- ownership read-back through the runner ---------------------------------


def _ro_cycle(runner, hass, now, *, options=OPTIONS, mode=CONTROL_MODE_ACTIVE, kw=2.0):
    coord = SimpleNamespace(
        hass=hass,
        control_mode=mode,
        entry=SimpleNamespace(data={}, options=options),
        boiler_write_store=None,
    )
    inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=45.0, t_max_c=60.0))
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [kw, kw]})
    )
    asyncio.run(runner._write_boiler(coord, now, inputs, outcome))


def _own_write_then(hass, runner):
    """One own write of 60.0 at NOW; the fake device follows it."""
    _ro_cycle(runner, hass, NOW)
    assert hass.services.async_call.await_count == 1
    hass.services.async_call.reset_mock()


LATER = NOW + timedelta(seconds=301)


def _attrs(hass):
    return hass.states.get.return_value.attributes


def test_readback_external_change_yields():
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0
    _ro_cycle(runner, hass, LATER)
    hass.services.async_call.assert_not_called()
    assert runner.boiler_write.last_result.status == YIELD
    assert runner.boiler_ownership.yield_until is not None


def test_readback_small_drift_does_not_yield():
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 59.6
    _ro_cycle(runner, hass, LATER)
    assert runner.boiler_ownership.yield_until is None
    assert runner.boiler_write.last_result.status == UNCHANGED


@pytest.mark.parametrize("missing", ["absent", "none", "text", "unavailable"])
def test_readback_missing_temperature_does_not_yield(missing):
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    attrs = _attrs(hass)
    attrs["current_temperature"] = 40.0
    if missing == "absent":
        del attrs["temperature"]
    elif missing == "none":
        attrs["temperature"] = None
    elif missing == "text":
        attrs["temperature"] = "hot"
    else:
        hass.states.get.return_value.state = "unavailable"
    _ro_cycle(runner, hass, LATER)
    assert runner.boiler_ownership.yield_until is None
    assert runner.boiler_write.last_result.status != YIELD


def test_readback_grace_after_own_write_does_not_yield():
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0
    _ro_cycle(runner, hass, NOW + timedelta(seconds=299))
    assert runner.boiler_ownership.yield_until is None
    assert runner.boiler_write.last_result.status != YIELD


def test_readback_rewrite_once_after_window_expiry():
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0
    _ro_cycle(runner, hass, LATER)
    assert runner.boiler_write.last_written_c is None
    after = runner.boiler_ownership.yield_until + timedelta(seconds=1)
    _ro_cycle(runner, hass, after)
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.await_args.args[2]["temperature"] == 60.0
    hass.services.async_call.reset_mock()
    _ro_cycle(runner, hass, after + timedelta(seconds=900))
    hass.services.async_call.assert_not_called()
    assert runner.boiler_write.last_result.status == UNCHANGED


@pytest.mark.parametrize("kwargs", [{"mode": "shadow"}, {"options": {}}])
def test_readback_permission_off_never_calls_service(kwargs):
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _attrs(hass)["temperature"] = 52.0
    runner.boiler_write.last_written_c = 60.0
    runner.boiler_write.last_written_at = NOW - timedelta(hours=1)
    _ro_cycle(runner, hass, NOW, **kwargs)
    hass.services.async_call.assert_not_called()


def test_read_setpoint_c_reads_only_temperature_and_never_calls():
    hass = _hass()
    attrs = _attrs(hass)
    attrs["current_temperature"] = 33.0
    assert boiler_write.read_setpoint_c(hass, "water_heater.x") == 50.0
    del attrs["temperature"]
    assert boiler_write.read_setpoint_c(hass, "water_heater.x") is None
    assert boiler_write.read_setpoint_c(hass, None) is None
    hass.services.async_call.assert_not_called()


# --- LP suspended: fallback-only boiler write through the runner ------------


def _suspended_cycle(runner, hass, now, *, options=OPTIONS):
    coord = SimpleNamespace(
        hass=hass,
        control_mode=CONTROL_MODE_ACTIVE,
        entry=SimpleNamespace(data={}, options=options),
        boiler_write_store=None,
    )
    inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=BASE, t_max_c=60.0))
    # A fresh plan with boiler load must NOT be used while suspended.
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [2.0, 2.0]})
    )
    asyncio.run(runner._write_boiler(coord, now, inputs, outcome, fallback_only=True))


def _runner_with_write(value=58.0):
    runner = ems_runner.ShadowRunner()
    runner.boiler_write.last_written_c = value
    runner.boiler_write.last_written_at = NOW
    return runner


def test_suspended_ttl_passed_sends_one_base_write():
    runner, hass = _runner_with_write(), _hass()
    hass.states.get.return_value.attributes["temperature"] = 58.0
    _suspended_cycle(runner, hass, NOW + timedelta(seconds=BOILER_WRITE_TTL_S))
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.await_args.args[2]["temperature"] == BASE
    assert runner.boiler_write.last_written_c == BASE


def test_suspended_ttl_not_passed_writes_nothing():
    runner, hass = _runner_with_write(), _hass()
    hass.states.get.return_value.attributes["temperature"] = 58.0
    _suspended_cycle(runner, hass, NOW + timedelta(seconds=BOILER_WRITE_TTL_S - 60))
    hass.services.async_call.assert_not_awaited()


def test_suspended_permission_off_writes_nothing():
    runner, hass = _runner_with_write(), _hass()
    hass.states.get.return_value.attributes["temperature"] = 58.0
    _suspended_cycle(
        runner,
        hass,
        NOW + timedelta(seconds=BOILER_WRITE_TTL_S),
        options={**OPTIONS, "permit_boiler": False},
    )
    hass.services.async_call.assert_not_awaited()


def test_suspended_nothing_written_by_the_ems_writes_nothing():
    runner, hass = ems_runner.ShadowRunner(), _hass()
    _suspended_cycle(runner, hass, NOW + timedelta(seconds=BOILER_WRITE_TTL_S))
    hass.services.async_call.assert_not_awaited()


# --- modelled-price quarter (no new LP intent) --------------------------------

from custom_components.alpha_ems_manager.ems_runner import (  # noqa: E402
    InputGuard,
    _quarter_floor,
)

from .test_ems_shadow_runner import no_registry_cache  # noqa: E402,F401


def _modelled_guard(now=NOW):
    return InputGuard(modelled_starts=frozenset({_quarter_floor(now).astimezone(UTC)}))


def _modelled_cycle(
    runner, now=NOW, kw=2.0, fallback_only=False, guard=None, hass=None
):
    """Run ``_write_boiler`` once; return hass and the values sent to the writer."""
    runner.input_guard = guard
    hass = hass or _hass()
    coord = SimpleNamespace(
        hass=hass,
        control_mode=CONTROL_MODE_ACTIVE,
        entry=SimpleNamespace(data={}, options=OPTIONS),
        boiler_write_store=None,
    )
    inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=45.0, t_max_c=60.0))
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [kw, kw]})
    )
    real = ems_runner.async_write_boiler_setpoint
    seen = []

    async def spy(hass_, value, *a, **k):
        seen.append(value)
        return await real(hass_, value, *a, **k)

    orig = ems_runner.async_write_boiler_setpoint
    ems_runner.async_write_boiler_setpoint = spy
    try:
        asyncio.run(
            runner._write_boiler(
                coord, now, inputs, outcome, fallback_only=fallback_only
            )
        )
    finally:
        ems_runner.async_write_boiler_setpoint = orig
    return hass, seen


def test_modelled_quarter_passes_none_and_records_reason():
    runner = ems_runner.ShadowRunner()
    hass, seen = _modelled_cycle(runner, guard=_modelled_guard())
    assert seen == [None]
    hass.services.async_call.assert_not_called()
    assert runner.would_write["boiler"] == {
        "would_write": False,
        "mode": CONTROL_MODE_ACTIVE,
        "blocked_reason": "modelled_price",
    }


def test_modelled_quarter_keeps_written_setpoint_until_ttl_fallback():
    runner = ems_runner.ShadowRunner()
    hass0 = _hass()  # follows its own writes, so the read-back stays consistent
    _modelled_cycle(runner, hass=hass0)  # published quarter: writes 60
    assert runner.boiler_write.last_written_c == 60.0
    soon = NOW + timedelta(minutes=10)
    hass, seen = _modelled_cycle(
        runner, now=soon, guard=_modelled_guard(soon), hass=hass0
    )
    assert seen == [None]
    assert hass is hass0
    assert hass0.services.async_call.await_count == 1  # only the first write
    assert runner.boiler_write.last_written_c == 60.0
    late = NOW + timedelta(seconds=BOILER_WRITE_TTL_S + 1)
    hass, seen = _modelled_cycle(
        runner, now=late, guard=_modelled_guard(late), hass=hass0
    )
    assert seen == [None]
    assert hass0.services.async_call.await_count == 2
    assert hass0.services.async_call.await_args.args[2]["temperature"] == BASE


def test_published_quarter_is_unchanged_and_has_no_blocked_reason():
    other = NOW + timedelta(hours=5)
    runner = ems_runner.ShadowRunner()
    hass, seen = _modelled_cycle(runner, guard=_modelled_guard(other))
    assert seen == [60.0]
    assert hass.services.async_call.await_args.args[2]["temperature"] == 60.0
    assert runner.would_write["boiler"] == {
        "would_write": True,
        "mode": CONTROL_MODE_ACTIVE,
    }


def test_modelled_quarter_still_advances_the_hysteresis_state():
    runner = ems_runner.ShadowRunner()
    _modelled_cycle(runner, guard=_modelled_guard(), kw=2.0)
    held = runner._boiler_intent
    assert held is not None and held.setpoint_c == 60.0
    # The reference state equals what an unguarded runner computes from the row.
    ref = ems_runner.ShadowRunner()
    _modelled_cycle(ref, kw=2.0)
    assert held == ref._boiler_intent
    # First published quarter afterwards continues from that state.
    nxt = NOW + timedelta(minutes=15)
    _, seen = _modelled_cycle(runner, now=nxt, guard=_modelled_guard(NOW), kw=2.0)
    assert seen == [runner._boiler_intent.setpoint_c]
    assert seen[0] is not None


def test_fallback_only_has_no_intent_and_no_blocked_reason():
    runner = ems_runner.ShadowRunner()
    _, seen = _modelled_cycle(runner, fallback_only=True, guard=_modelled_guard())
    assert seen == [None]
    assert "boiler" not in runner.would_write


@pytest.mark.usefixtures("no_registry_cache")
def test_no_prices_skip_never_reaches_write_boiler(monkeypatch):
    from .test_ems_price_fill import (
        CONFIG_FIELDS,
        TARIFF,
        LearnedState,
        _view_with_supplier,
        dataclasses,
    )
    from .test_ems_price_fill import (
        NOW as PF_NOW,
    )
    from .test_ems_shadow_runner import _coordinator

    coord = _coordinator()
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    coord.config = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    coord.ems_learned = LearnedState()
    monkeypatch.setattr(ems_runner, "async_call_later", lambda *a, **k: lambda: None)
    runner = coord.ems_shadow
    write = AsyncMock()
    monkeypatch.setattr(runner, "_write_boiler", write)
    view = dataclasses.replace(_view_with_supplier(7), price_history={})
    asyncio.run(runner.async_run(coord, PF_NOW, view))
    assert runner.last_reason == "no_prices"
    write.assert_not_called()
