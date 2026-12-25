"""The opt-in airco write path: gates, payload, no-repeat, yield, TTL, AST site."""

from __future__ import annotations

import ast
import asyncio
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import airco_write
from custom_components.alpha_ems_manager.airco_write import (
    FAILED,
    INVALID,
    SKIPPED,
    TIMEOUT,
    UNCHANGED,
    WRITTEN,
    YIELD,
    AircoWriteState,
    async_write_airco_setpoint,
)
from custom_components.alpha_ems_manager.ems.execution.airco import AircoIntent
from custom_components.alpha_ems_manager.ems.execution.airco_devices import (
    read_airco_devices,
)
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision

SOURCE = Path("custom_components/alpha_ems_manager/airco_write.py")
NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
DEVICE = "synthetic-device-id"


def _intent(mode="heat", offset=1.0) -> AircoIntent:
    return AircoIntent(mode, offset, NOW)


def _hass() -> MagicMock:
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    return hass


def _options(stage="active", **extra):
    """Options with every configured unit in a room at ``stage``."""
    base = {"airco_control_enabled": True, "airco_device": DEVICE}
    base.update(extra)
    if "rooms" not in base:
        base["rooms"] = [
            {"airco_entity": d, "name": d, "stage": stage}
            for d in read_airco_devices(base)
        ]
    return base


def _write(
    hass,
    intent,
    options=None,
    *,
    mode="active",
    ownership=Decision.WRITE,
    state=None,
    now=NOW,
    base_c=21.0,
    violations=(),
    room_stage="active",
    room_block=None,
):
    state = state if state is not None else AircoWriteState()
    return asyncio.run(
        async_write_airco_setpoint(
            hass,
            intent,
            _options() if options is None else options,
            control_mode=mode,
            ownership=ownership,
            state=state,
            now=now,
            base_c=base_c,
            violations=violations,
            room_stage=room_stage,
            room_block=room_block,
        )
    )


def test_shadow_mode_makes_no_call():
    hass = _hass()
    result = _write(hass, _intent(), mode="shadow")
    assert result.status == SKIPPED
    hass.services.async_call.assert_not_called()


def test_option_mode_and_device_gates():
    hass = _hass()
    assert _write(hass, _intent(), _options(airco_control_enabled=False)).status == (
        SKIPPED
    )
    assert _write(hass, _intent(), mode="shadow").status == SKIPPED
    assert _write(hass, _intent(), {"airco_control_enabled": True}).status == INVALID
    assert _write(hass, _intent(), _options(airco_device=" ")).status == INVALID
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    ("intent", "base"),
    [
        (_intent(offset=2.5), 21.0),
        (_intent(offset=-2.5, mode="cool"), 21.0),
        (_intent(offset=math.nan), 21.0),
        (_intent(offset=math.inf), 21.0),
        (_intent(mode="dry"), 21.0),
        (_intent(), 9.9),
        (_intent(), 35.1),
        (_intent(), math.nan),
        (None, 50.0),
    ],
)
def test_bad_offset_or_base_is_invalid(intent, base):
    hass = _hass()
    assert _write(hass, intent, base_c=base).status == INVALID
    hass.services.async_call.assert_not_called()


def test_positive_path_writes_once():
    hass = _hass()
    state = AircoWriteState()
    result = _write(hass, _intent(), state=state)
    assert result.status == WRITTEN
    hass.services.async_call.assert_awaited_once_with(
        "climate",
        "set_temperature",
        {"device_id": DEVICE, "temperature": 22.0, "hvac_mode": "heat"},
        blocking=True,
    )
    assert state.last_written == ("heat", 22.0)


def test_cool_payload():
    hass = _hass()
    _write(hass, _intent("cool", -1.5))
    data = hass.services.async_call.await_args.args[2]
    assert data == {"device_id": DEVICE, "temperature": 19.5, "hvac_mode": "cool"}


def test_off_intent_payload():
    hass = _hass()
    state = AircoWriteState()
    # Nothing written yet: an off intent leaves the airco alone.
    first = _write(hass, _intent("off", 0.0), state=state)
    assert (first.status, first.detail) == (UNCHANGED, "never_written")
    hass.services.async_call.assert_not_called()
    _write(hass, _intent(), state=state)
    result = _write(hass, _intent("off", 0.0), state=state)
    assert result.status == WRITTEN
    data = hass.services.async_call.await_args.args[2]
    assert data == {"device_id": DEVICE, "temperature": 21.0}


def test_writes_on_change_only():
    hass = _hass()
    state = AircoWriteState()
    assert _write(hass, _intent(), state=state).status == WRITTEN
    assert _write(hass, _intent(), state=state).status == UNCHANGED
    assert hass.services.async_call.await_count == 1


def test_external_change_yields():
    hass = _hass()
    state = AircoWriteState()
    _write(hass, _intent(), state=state)
    hass.services.async_call.reset_mock()
    late = NOW + timedelta(hours=2)
    for intent in (_intent("cool", -1.0), None):
        result = _write(hass, intent, state=state, ownership=Decision.YIELD, now=late)
        assert result.status == YIELD
    hass.services.async_call.assert_not_called()


def test_ttl_falls_back_to_the_base_setpoint():
    hass = _hass()
    state = AircoWriteState()
    _write(hass, _intent(), state=state)
    hass.services.async_call.reset_mock()
    early = _write(hass, None, state=state, now=NOW + timedelta(seconds=3599))
    assert (early.status, early.detail) == (UNCHANGED, "no_intent")
    hass.services.async_call.assert_not_called()
    due = _write(hass, None, state=state, now=NOW + timedelta(seconds=3600))
    assert due.status == WRITTEN
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.await_args.args[2] == {
        "device_id": DEVICE,
        "temperature": 21.0,
    }
    # Already at the base setpoint: no second fallback write.
    again = _write(hass, None, state=state, now=NOW + timedelta(hours=3))
    assert again.status == UNCHANGED
    assert hass.services.async_call.await_count == 1


def test_no_intent_and_never_written_is_unchanged():
    hass = _hass()
    result = _write(hass, None, now=NOW + timedelta(hours=5))
    assert result.status == UNCHANGED
    hass.services.async_call.assert_not_called()


def test_violation_blocks_the_write():
    hass = _hass()
    result = _write(hass, _intent(), violations=["x"])
    assert (result.status, result.detail) == (INVALID, "not_executable")
    hass.services.async_call.assert_not_called()


def test_timeout_and_failure_are_contained(monkeypatch):
    state = AircoWriteState()
    hass = _hass()
    hass.services.async_call = AsyncMock(side_effect=RuntimeError("boom"))
    assert _write(hass, _intent(), state=state).status == FAILED
    assert state.last_written is None
    monkeypatch.setattr(airco_write, "WRITE_TIMEOUT_S", 0.01)

    async def _slow(*args, **kwargs):
        await asyncio.sleep(1)

    hass.services.async_call = _slow
    assert _write(hass, _intent(), state=state).status == TIMEOUT
    assert state.last_written is None


def test_ownership_decision_precedence():
    d = airco_write.airco_write_decision
    kw = {
        "control_mode": "active",
        "ownership": Decision.YIELD,
        "base_c": 21.0,
        "room_stage": "active",
    }
    assert d(_intent(), _options(), **kw).status == YIELD
    assert d(_intent(), _options(), violations=[1], **kw).status == YIELD
    assert d(_intent(offset=9.0), _options(), **kw).status == INVALID
    assert d(_intent(), _options(airco_device=None), **kw).status == INVALID


# -- AST: the write site ------------------------------------------------------


def _async_calls(tree: ast.AST) -> list[ast.Call]:
    return [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "async_call"
    ]


def test_exactly_one_service_call_site_with_literals():
    calls = _async_calls(ast.parse(SOURCE.read_text("utf-8")))
    assert len(calls) == 1
    first = [a.value if isinstance(a, ast.Constant) else None for a in calls[0].args]
    assert first[:2] == ["climate", "set_temperature"]


# --- runner call site -------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from custom_components.alpha_ems_manager import ems_runner  # noqa: E402
from custom_components.alpha_ems_manager.ems.execution.ownership import (  # noqa: E402
    OwnershipState,
)

RUNNER_OPTIONS = _options()


def _cycle(
    *, options=RUNNER_OPTIONS, mode="active", kw=2.0, t_out=5.0, runner=None, store=None
):
    runner = runner or ems_runner.ShadowRunner()
    hass = _hass()
    coord = SimpleNamespace(
        hass=hass,
        control_mode=mode,
        entry=SimpleNamespace(data={}, options=options),
        airco_write_store=store,
    )
    inputs = SimpleNamespace(
        airco=SimpleNamespace(
            t_out_c=(t_out, t_out),
            start_temp_c=21.0,
            heat_below_c=15.0,
            cool_above_c=22.0,
        )
    )
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"airco": [kw, kw]})
    )
    asyncio.run(runner._write_airco(coord, NOW, inputs, outcome))
    return runner, hass


def test_runner_shadow_mode_calls_no_service():
    _, hass = _cycle(mode="shadow")
    hass.services.async_call.assert_not_called()


def test_runner_writes_once_then_unchanged():
    runner, hass = _cycle()
    hass.services.async_call.assert_awaited_once()
    data = hass.services.async_call.await_args.args[2]
    assert data["hvac_mode"] == "heat"
    assert data["temperature"] > 21.0
    assert runner.airco_write.last_result.status == WRITTEN
    _, hass2 = _cycle(runner=runner)
    hass2.services.async_call.assert_not_called()
    assert runner.airco_write.last_result.status == UNCHANGED


def test_runner_cool_when_only_cool_allowed():
    _, hass = _cycle(t_out=30.0)
    data = hass.services.async_call.await_args.args[2]
    assert data["hvac_mode"] == "cool"
    assert data["temperature"] < 21.0


@pytest.mark.parametrize("t_out", [18.0, 10.0])
def test_runner_neither_or_both_allowed_is_off_and_no_write(t_out):
    runner = ems_runner.ShadowRunner()
    inputs_kwargs = {}
    if t_out == 10.0:  # both allowed: heat below 15 and cool above 5
        inputs_kwargs = {"cool_above_c": 5.0}
    hass = _hass()
    coord = SimpleNamespace(
        hass=hass,
        control_mode="active",
        entry=SimpleNamespace(data={}, options=RUNNER_OPTIONS),
    )
    airco = SimpleNamespace(
        t_out_c=(t_out,),
        start_temp_c=21.0,
        heat_below_c=15.0,
        **{"cool_above_c": 22.0, **inputs_kwargs},
    )
    outcome = SimpleNamespace(status="ok", plan=SimpleNamespace(loads={"airco": [2.0]}))
    asyncio.run(runner._write_airco(coord, NOW, SimpleNamespace(airco=airco), outcome))
    assert runner._airco_intent.mode == "off"
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    "kwargs", [{"mode": "shadow"}, {"options": {"airco_control_enabled": True}}]
)
def test_runner_blocked_inputs_write_nothing(kwargs):
    _, hass = _cycle(**kwargs)
    hass.services.async_call.assert_not_called()


def test_runner_open_yield_window_writes_nothing():
    runner = ems_runner.ShadowRunner()
    runner.airco_ownership = OwnershipState(yield_until=NOW + timedelta(hours=1))
    _, hass = _cycle(runner=runner)
    hass.services.async_call.assert_not_called()
    assert runner.airco_write.last_result.status == YIELD


def test_runner_exception_does_not_break_cycle():
    runner = ems_runner.ShadowRunner()
    coord = SimpleNamespace(hass=None, control_mode=None, entry=None)
    inputs = SimpleNamespace(airco=SimpleNamespace(t_out_c=(5.0,), start_temp_c=21.0))
    asyncio.run(runner._write_airco(coord, NOW, inputs, None))


def test_changed_write_saves_once_and_unchanged_saves_nothing():
    store = SimpleNamespace(async_save=AsyncMock())
    runner, _ = _cycle(store=store)
    store.async_save.assert_awaited_once_with(runner.airco_write.snapshot())
    assert store.async_save.await_args.args[0]["last_written"][0] == "heat"
    _cycle(runner=runner, store=store)
    store.async_save.assert_awaited_once()


def test_shadow_mode_saves_nothing():
    store = SimpleNamespace(async_save=AsyncMock())
    _cycle(store=store, mode="shadow")
    store.async_save.assert_not_called()


def test_failing_save_does_not_break_the_cycle():
    store = SimpleNamespace(async_save=AsyncMock(side_effect=OSError("disk")))
    runner, _ = _cycle(store=store)
    assert runner.airco_write.last_written is not None


def test_snapshot_restore_round_trip():
    state = AircoWriteState(last_written=("cool", 23.5), last_written_at=NOW)
    restored = AircoWriteState()
    assert restored.restore(state.snapshot(), NOW + timedelta(hours=3))
    assert restored.last_written == ("cool", 23.5)
    assert restored.last_written_at == NOW
    assert AircoWriteState().snapshot() == {}


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        "x",
        {"last_written": ["heat"], "last_written_at": NOW.isoformat()},
        {"last_written": ["bogus", 20.0], "last_written_at": NOW.isoformat()},
        {"last_written": ["heat", "warm"], "last_written_at": NOW.isoformat()},
        {"last_written": ["heat", 20.0], "last_written_at": "garbage"},
        {
            "last_written": ["heat", 20.0],
            "last_written_at": (NOW + timedelta(1)).isoformat(),
        },
    ],
)
def test_restore_tolerates_corrupt_payload(data):
    state = AircoWriteState()
    assert not state.restore(data, NOW)
    assert state.last_written is None and state.last_written_at is None


# --- several units ----------------------------------------------------------

UNIT_A = "climate.living"
UNIT_B = "climate.bedroom"


class _FakeClimates:
    """Fake hass: ``climate.set_temperature`` updates the unit's reported state."""

    def __init__(self, units, features=None):
        self.temps = dict.fromkeys(units, 20.0)
        self.features = features or {}
        self.calls = []
        self.services = SimpleNamespace(async_call=self._call)
        self.states = SimpleNamespace(get=self._get)

    async def _call(self, domain, service, data, blocking=False):
        self.calls.append(data)
        self.temps[data["device_id"]] = data["temperature"]

    def _get(self, device):
        if device not in self.temps:
            return None
        attrs = {"temperature": self.temps[device]}
        if device in self.features:
            attrs["supported_features"] = self.features[device]
        return SimpleNamespace(attributes=attrs)


def _multi_cycle(runner, hass, now=NOW, t_out=5.0, options=None, kw=2.0):
    opts = options or _options(airco_devices=[UNIT_A, UNIT_B])
    coord = SimpleNamespace(
        hass=hass,
        control_mode="active",
        entry=SimpleNamespace(data={}, options=opts),
        airco_write_store=None,
    )
    airco = SimpleNamespace(
        t_out_c=(t_out, t_out),
        start_temp_c=21.0,
        heat_below_c=15.0,
        cool_above_c=22.0,
    )
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"airco": [kw, kw]})
    )
    asyncio.run(runner._write_airco(coord, now, SimpleNamespace(airco=airco), outcome))


def test_each_unit_is_written_independently():
    hass = _FakeClimates([UNIT_A, UNIT_B])
    runner = ems_runner.ShadowRunner()
    _multi_cycle(runner, hass)
    assert sorted(c["device_id"] for c in hass.calls) == [UNIT_B, UNIT_A]
    assert runner.airco_units[UNIT_A] is not runner.airco_units[UNIT_B]
    assert all(s.last_result.status == WRITTEN for s in runner.airco_units.values())
    hass.calls.clear()
    _multi_cycle(runner, hass)
    assert hass.calls == []


def test_manual_change_yields_only_that_unit():
    hass = _FakeClimates([UNIT_A, UNIT_B])
    runner = ems_runner.ShadowRunner()
    _multi_cycle(runner, hass)
    hass.calls.clear()
    hass.temps[UNIT_A] = 25.0  # someone changed unit A by hand
    _multi_cycle(runner, hass, now=NOW + timedelta(minutes=15), kw=4.0)
    assert runner.airco_units[UNIT_A].last_result.status == YIELD
    assert runner.airco_units[UNIT_B].last_result.status == WRITTEN
    assert [c["device_id"] for c in hass.calls] == [UNIT_B]
    assert hass.temps[UNIT_A] == 25.0


def test_ttl_fallback_restores_that_units_base_setpoint():
    hass = _FakeClimates([UNIT_A, UNIT_B])
    runner = ems_runner.ShadowRunner()
    _multi_cycle(runner, hass)
    hass.calls.clear()
    state_a = runner.airco_units[UNIT_A]
    state_b = runner.airco_units[UNIT_B]
    state_b.last_written_at = NOW + timedelta(hours=1)  # unit B written later
    runner._airco_intent = None
    late = NOW + timedelta(seconds=3600)
    coord_opts = _options(airco_devices=[UNIT_A, UNIT_B])
    for unit, state in ((UNIT_A, state_a), (UNIT_B, state_b)):
        asyncio.run(
            async_write_airco_setpoint(
                hass,
                None,
                coord_opts,
                control_mode="active",
                ownership=Decision.WRITE,
                state=state,
                now=late,
                base_c=21.0,
                device=unit,
                room_stage="active",
            )
        )
    assert hass.calls == [{"device_id": UNIT_A, "temperature": 21.0}]


def test_unit_without_setpoint_support_is_not_written():
    hass = _FakeClimates([UNIT_A, UNIT_B], features={UNIT_B: 0})
    runner = ems_runner.ShadowRunner()
    _multi_cycle(runner, hass)
    assert [c["device_id"] for c in hass.calls] == [UNIT_A]
    result = runner.airco_units[UNIT_B].last_result
    assert (result.status, result.detail) == (INVALID, "capability_not_available")


def test_unverified_write_is_not_remembered():
    hass = _FakeClimates([UNIT_A])

    async def _ignore(domain, service, data, blocking=False):
        hass.calls.append(data)

    hass.services = SimpleNamespace(async_call=_ignore)
    state = AircoWriteState()
    result = _write(hass, _intent(), _options(airco_devices=[UNIT_A]), state=state)
    assert (result.status, result.detail) == (FAILED, "verify_failed")
    assert state.last_written is None


@pytest.mark.parametrize(
    ("mode", "enabled"),
    [("shadow", True), ("trial", True), ("off", True), ("active", False)],
)
def test_multi_unit_trial_off_or_no_permit_writes_nothing(mode, enabled):
    hass = _FakeClimates([UNIT_A, UNIT_B])
    runner = ems_runner.ShadowRunner()
    opts = _options(airco_control_enabled=enabled, airco_devices=[UNIT_A, UNIT_B])
    coord = SimpleNamespace(
        hass=hass,
        control_mode=mode,
        entry=SimpleNamespace(data={}, options=opts),
    )
    airco = SimpleNamespace(
        t_out_c=(5.0, 5.0), start_temp_c=21.0, heat_below_c=15.0, cool_above_c=22.0
    )
    outcome = SimpleNamespace(status="ok", plan=SimpleNamespace(loads={"airco": [2.0]}))
    asyncio.run(runner._write_airco(coord, NOW, SimpleNamespace(airco=airco), outcome))
    assert hass.calls == []


def test_snapshot_round_trip_keeps_every_unit():
    hass = _FakeClimates([UNIT_A, UNIT_B])
    runner = ems_runner.ShadowRunner()
    _multi_cycle(runner, hass)
    snap = airco_write.snapshot_airco_units(runner.airco_units, runner.airco_write)
    assert snap["last_written"][0] == "heat" and UNIT_B in snap["units"]
    fresh: dict = {}
    airco_write.restore_airco_units(fresh, snap, NOW + timedelta(hours=1))
    assert fresh[UNIT_B].last_written == runner.airco_units[UNIT_B].last_written


# --- per-room gate (stage and blocks) ----------------------------------------

from custom_components.alpha_ems_manager import outage_write  # noqa: E402
from custom_components.alpha_ems_manager.ems.execution.room_block import (  # noqa: E402
    RoomBlock,
    RoomBlockState,
)

PACKAGE = Path("custom_components/alpha_ems_manager")
LATER = NOW + timedelta(hours=1)


def _room_cycle(
    options, block_state=None, runner=None, hass=None, now=NOW, units=(UNIT_A, UNIT_B)
):
    """One real runner cycle with a recording fake climate service."""
    runner = runner or ems_runner.ShadowRunner()
    hass = hass or _FakeClimates(units)
    coord = SimpleNamespace(
        hass=hass,
        control_mode="active",
        entry=SimpleNamespace(data={}, options=options),
        airco_write_store=None,
        room_block_state=block_state or RoomBlockState(),
    )
    airco = SimpleNamespace(
        t_out_c=(5.0, 5.0), start_temp_c=21.0, heat_below_c=15.0, cool_above_c=22.0
    )
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"airco": [2.0, 2.0]})
    )
    asyncio.run(runner._write_airco(coord, now, SimpleNamespace(airco=airco), outcome))
    return runner, hass


def _rooms(stage_a="active", stage_b="active"):
    return _options(
        airco_devices=[UNIT_A, UNIT_B],
        rooms=[
            {"id": "living", "airco_entity": UNIT_A, "stage": stage_a},
            {"id": "bedroom", "airco_entity": UNIT_B, "stage": stage_b},
        ],
    )


@pytest.mark.parametrize(
    ("stage", "detail"),
    [("off", "room_stage_off"), ("shadow", "room_stage_shadow")],
)
def test_stage_off_and_shadow_write_nothing_with_reason(stage, detail):
    """AC-1."""
    hass = _hass()
    result = _write(hass, _intent(), room_stage=stage)
    assert (result.status, result.detail) == (SKIPPED, detail)
    hass.services.async_call.assert_not_called()


def test_default_room_stage_is_shadow():
    """AC-4 at the function level: no room information never writes."""
    hass = _hass()
    state = AircoWriteState()
    result = asyncio.run(
        async_write_airco_setpoint(
            hass,
            _intent(),
            _options(),
            control_mode="active",
            ownership=Decision.WRITE,
            state=state,
            now=NOW,
            base_c=21.0,
        )
    )
    assert result.status == SKIPPED
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    "reason", ["central_off", "permanent_off", "override", "excluded"]
)
def test_blocked_room_writes_nothing_and_no_ttl_fallback(reason):
    """AC-2: neither a fresh write nor the TTL fallback reaches the service."""
    hass = _hass()
    state = AircoWriteState()
    assert _write(hass, _intent(), state=state).status == WRITTEN
    hass.services.async_call.reset_mock()
    # The TTL has passed and no intent arrives: unblocked this would write base.
    result = _write(hass, None, state=state, now=LATER, room_block=reason)
    assert (result.status, result.detail) == (SKIPPED, f"room_blocked_{reason}")
    result = _write(hass, _intent(), state=state, now=LATER, room_block=reason)
    assert result.status == SKIPPED
    hass.services.async_call.assert_not_called()
    # Control: without the block the same call falls back to base.
    assert _write(hass, None, state=state, now=LATER).status == WRITTEN
    assert hass.services.async_call.call_count == 1


def test_active_unblocked_room_is_unchanged():
    """AC-3."""
    hass = _hass()
    result = _write(hass, _intent(), room_stage="active", room_block=None)
    assert result.status == WRITTEN
    assert hass.services.async_call.call_args.args[2] == {
        "device_id": DEVICE,
        "temperature": 22.0,
        "hvac_mode": "heat",
    }


def test_runner_stage_off_and_shadow_rooms_never_write_live_does():
    """AC-1/AC-3 through the real write path; shadow differs from live."""
    for stage in ("off", "shadow"):
        runner, hass = _room_cycle(_rooms(stage_a=stage, stage_b="active"))
        assert [c["device_id"] for c in hass.calls] == [UNIT_B]
        assert runner.airco_units[UNIT_A].last_result.status == SKIPPED
        assert runner.airco_units[UNIT_A].last_result.detail == f"room_stage_{stage}"
        assert runner.airco_units[UNIT_B].last_result.status == WRITTEN
    runner, hass = _room_cycle(_rooms("shadow", "shadow"))
    assert hass.calls == []


@pytest.mark.parametrize(
    ("block", "reason"),
    [
        (RoomBlock(permanent_off=True), "permanent_off"),
        (RoomBlock(override_until=NOW + timedelta(hours=2)), "override"),
        (RoomBlock(auto_included=False), "excluded"),
    ],
)
def test_runner_blocked_room_is_not_written_and_other_room_is(block, reason):
    """AC-2 through the runner: only the blocked room is skipped."""
    state = RoomBlockState(rooms={"living": block})
    runner, hass = _room_cycle(_rooms(), state)
    assert [c["device_id"] for c in hass.calls] == [UNIT_B]
    result = runner.airco_units[UNIT_A].last_result
    assert (result.status, result.detail) == (SKIPPED, f"room_blocked_{reason}")


def test_runner_central_off_blocks_every_room():
    runner, hass = _room_cycle(_rooms(), RoomBlockState(central_on=False))
    assert hass.calls == []
    assert {s.last_result.detail for s in runner.airco_units.values()} == {
        "room_blocked_central_off"
    }


def test_runner_block_after_write_skips_ttl_fallback():
    """AC-2: a room blocked after a write is never switched back by the EMS."""
    runner, hass = _room_cycle(_rooms())
    assert len(hass.calls) == 2
    hass.calls.clear()
    state = RoomBlockState(rooms={"living": RoomBlock(permanent_off=True)})
    assert runner.airco_units[UNIT_A].last_written is not None
    for unit in (UNIT_A, UNIT_B):
        runner.airco_units[unit].last_written_at = NOW
    # No fresh intent (kw=0) and the TTL has passed.
    coord = SimpleNamespace(
        hass=hass,
        control_mode="active",
        entry=SimpleNamespace(data={}, options=_rooms()),
        room_block_state=state,
    )
    for unit in (UNIT_A, UNIT_B):
        asyncio.run(runner._write_airco_unit(coord, unit, None, _rooms(), LATER, 21.0))
    assert [c["device_id"] for c in hass.calls] == [UNIT_B]
    assert hass.calls[0]["temperature"] == 21.0


def test_unit_without_room_is_shadow():
    """AC-4: the room list names only unit A; unit B has no room."""
    options = _options(
        airco_devices=[UNIT_A, UNIT_B],
        rooms=[{"id": "living", "airco_entity": UNIT_A, "stage": "active"}],
    )
    runner, hass = _room_cycle(options)
    assert [c["device_id"] for c in hass.calls] == [UNIT_A]
    result = runner.airco_units[UNIT_B].last_result
    assert (result.status, result.detail) == (SKIPPED, "room_stage_shadow")


def test_fallback_rooms_from_airco_devices_are_shadow():
    """AC-4: options without ``rooms`` write nothing by default."""
    options = {"airco_control_enabled": True, "airco_devices": [UNIT_A, UNIT_B]}
    _, hass = _room_cycle(options)
    assert hass.calls == []


def test_room_entity_is_the_readback_capability_and_payload_target():
    """AC-6: one id for the capability check, the call and the read-back."""
    hass = _FakeClimates([UNIT_A, UNIT_B], features={UNIT_B: 0})
    runner, _ = _room_cycle(_rooms(), hass=hass)
    assert [c["device_id"] for c in hass.calls] == [UNIT_A]
    assert hass.temps[UNIT_A] == hass.calls[0]["temperature"]
    assert runner.airco_units[UNIT_A].last_result.status == WRITTEN
    assert runner.airco_units[UNIT_B].last_result.detail == "capability_not_available"
    assert set(runner.airco_units) == {UNIT_A, UNIT_B}


def _service_call_sites() -> dict[str, list[tuple[str, str]]]:
    sites: dict[str, list[tuple[str, str]]] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        for call in _async_calls(ast.parse(path.read_text("utf-8"))):
            args = [a.value for a in call.args if isinstance(a, ast.Constant)]
            if len(args) >= 2 and args[0] == "climate":
                sites.setdefault(path.name, []).append((args[0], args[1]))
    return sites


def test_airco_write_py_is_the_only_literal_climate_caller():
    """AC-5/AC-7: no new place calls ``climate.*``; the outage table is as it was."""
    assert _service_call_sites() == {"airco_write.py": [("climate", "set_temperature")]}
    climate = {k: v for k, v in outage_write._SERVICES.items() if v[0] == "climate"}
    assert climate == {
        "set_temperature": ("climate", "set_temperature", "temperature"),
        "set_hvac_mode": ("climate", "set_hvac_mode", "hvac_mode"),
    }
