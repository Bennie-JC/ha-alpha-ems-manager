"""The opt-in EV charger write path: gates, payload, no-repeat, and the AST site."""

from __future__ import annotations

import ast
import asyncio
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import easee_write, ems_runner, ev_adapter
from custom_components.alpha_ems_manager.const import (
    EV_WRITE_REFUSED_OWNER_NOT_AUTOMATIC,
    EV_WRITE_TIME_TO_LIVE_MINUTES,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.easee_write import (
    EvWriteState,
    async_write_ev_limit,
)
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent

COMPONENT_DIR = Path("custom_components/alpha_ems_manager")
NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
DEVICE = "synthetic-device-id"
READBACK = "sensor.synthetic_readback"
ALLOWED = {
    "alphaess_adapter",
    "solcast_source",
    "easee_write",
    "ev_adapter",
    "outage_write",
    "backup_reserve",
    "boiler_write",
    "airco_write",
    "weather_source",
}


def _intent(amps: float, on: bool = True) -> EvIntent:
    return EvIntent(on, amps * 690.0, amps, NOW)


def _hass() -> MagicMock:
    """A hass whose charger obeys: ``hass.limit`` follows the last write."""
    hass = MagicMock()
    hass.limit = None

    async def call(domain, service, data, **_):
        if service != "action_command":
            hass.limit = data["current"]

    hass.services.async_call = AsyncMock(side_effect=call)
    # The read-back entity reports a numeric limit (A), 6 A before any write.
    hass.states.get = lambda eid: (
        SimpleNamespace(
            state=str(6.0 if hass.limit is None else hass.limit), attributes={}
        )
        if eid == READBACK
        else SimpleNamespace(attributes={"current": hass.limit})
        if hass.limit is not None
        else None
    )
    return hass


def _options(**extra):
    base = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_charger_device": DEVICE,
        "ev_charger_entity": "sensor.synthetic_charger",
        "ev_limit_readback_entity": READBACK,
    }
    base.update(extra)
    return base


@pytest.fixture
def released(monkeypatch):
    monkeypatch.setattr(ev_adapter, "RETRY_INTERVAL_S", 0.0)


def _echo(hass, state=None):
    """A read_limit that returns the limit the charger last received.

    Before any write in this test the charger still holds what ``state`` says
    the EMS wrote earlier (a restored entry).
    """

    async def read():
        if hass.limit is None and state is not None:
            return state.last_written
        return hass.limit

    return read


def _write(
    hass, intent, options, mode="active", state=None, now=NOW, read=None, owner=None
):
    state = state if state is not None else EvWriteState()
    return asyncio.run(
        async_write_ev_limit(
            hass,
            intent,
            options,
            control_mode=mode,
            state=state,
            owner_state=owner,
            read_limit=read or _echo(hass, state),
            now=now,
        )
    )


# -- AST: the write site ------------------------------------------------------


def _async_calls(tree: ast.AST) -> list[ast.Call]:
    return [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "async_call"
        # A HA Debouncer is not a service call (as in test_ems_write_sites).
        and not (
            isinstance(n.func.value, ast.Attribute)
            and n.func.value.attr.endswith("_debouncer")
        )
    ]


SEAMS = {
    "_call_limit": ("easee", "set_charger_dynamic_limit", None),
    "_call_action": ("easee", "action_command", None),
}


def _check_easee_source(source: str) -> None:
    tree = ast.parse(source)
    helpers = {
        n.name: n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef | ast.FunctionDef) and n.name in SEAMS
    }
    assert set(helpers) == set(SEAMS), "both helpers exist"
    total = _async_calls(tree)
    assert len(total) == 2, "exactly two async_calls"
    for name, helper in helpers.items():
        calls = _async_calls(helper)
        assert len(calls) == 1, f"one async_call in {name}"
        # The call takes its target from the test-only seam, fed with literals.
        assert [ast.unparse(a) for a in calls[0].args[:2]] == ["domain", "service"]
        seams = [
            n
            for n in ast.walk(helper)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "resolve_step"
        ]
        assert len(seams) == 1
        assert (
            tuple(
                a.value if isinstance(a, ast.Constant) else None for a in seams[0].args
            )
            == SEAMS[name]
        )
    # Callers of _call_action pass only a literal ``resume`` or ``start``.
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "_call_action"
        ):
            body = n.args[1] if len(n.args) > 1 else None
            assert isinstance(body, ast.Dict), "literal action body"
            pairs = {
                k.value: v
                for k, v in zip(body.keys, body.values, strict=True)
                if isinstance(k, ast.Constant)
            }
            action = pairs.get("action_command")
            assert isinstance(action, ast.Constant)
            assert action.value in {"resume", "start"}


def _callers() -> set[str]:
    return {
        p.stem
        for p in COMPONENT_DIR.glob("*.py")
        if _async_calls(ast.parse(p.read_text(encoding="utf-8")))
    }


def test_async_call_only_in_the_three_reviewed_modules():
    assert _callers() == ALLOWED


def test_easee_write_has_two_literal_calls():
    _check_easee_source((COMPONENT_DIR / "easee_write.py").read_text("utf-8"))


def test_coordinator_and_runner_have_no_async_call():
    for name in ("coordinator.py", "ems_runner.py"):
        tree = ast.parse((COMPONENT_DIR / name).read_text("utf-8"))
        assert _async_calls(tree) == [], name


GOOD = (
    "async def _call_limit(hass, body, extra):\n"
    "    domain, service, _ = "
    "resolve_step('easee', 'set_charger_dynamic_limit', None)\n"
    "    await hass.services.async_call(domain, service, body, **extra)\n"
    "\n"
    "async def _call_action(hass, body, extra):\n"
    "    domain, service, _ = resolve_step('easee', 'action_command', None)\n"
    "    await hass.services.async_call(domain, service, body, **extra)\n"
    "\n"
    "async def f(hass, d):\n"
    "    await _call_action(hass, {'device_id': d, 'action_command': 'resume'}, {})\n"
)


@pytest.mark.parametrize(
    "mutated",
    [
        GOOD + "async def g(hass):\n    await hass.services.async_call('a', 'b', {})\n",
        GOOD
        + "async def g(hass, s):\n    await hass.services.async_call('easee', s, {})\n",
        GOOD.replace("'action_command', None", "'set_circuit_dynamic_limit', None"),
        GOOD.replace("'set_charger_dynamic_limit', None", "name, None"),
        GOOD.replace("'action_command', None", "name, None"),
        GOOD.replace("'action_command': 'resume'", "'action_command': act"),
        GOOD.replace("'action_command': 'resume'", "'action_command': 'stop'"),
        GOOD.replace("'action_command': 'resume'", "'action_command': 'pause'"),
        GOOD.replace(
            "async def f",
            "async def _call_limit2(hass, b):\n"
            "    domain, service, _ = "
            "resolve_step('easee', 'set_charger_dynamic_limit', None)\n"
            "    await hass.services.async_call(domain, service, b)\n\nasync def f",
        ),
        GOOD.replace(
            "    await hass.services.async_call(domain, service, body, **extra)\n\n"
            "async def _call_action",
            "    await hass.services.async_call(domain, service, body, **extra)\n"
            "    await hass.services.async_call(domain, service, body, **extra)\n\n"
            "async def _call_action",
        ),
        GOOD.replace(
            "async_call(domain, service, body, **extra)",
            "async_call('easee', 'x', body)",
        ),
        "x = 1\n",
    ],
    ids=[
        "call_outside_helpers",
        "computed_call_outside_helpers",
        "circuit_service",
        "computed_limit_service",
        "computed_action_service",
        "computed_action_value",
        "other_action_value",
        "pause_action_value",
        "third_service_helper",
        "second_call_of_same_service",
        "literal_call",
        "none",
    ],
)
def test_mutated_easee_source_fails_the_checker(mutated):
    with pytest.raises(AssertionError):
        _check_easee_source(mutated)


def test_start_literal_is_accepted_by_the_checker():
    _check_easee_source(GOOD.replace("'resume'", "'start'"))


def test_good_source_passes_and_coordinator_call_is_detected():
    _check_easee_source(GOOD)
    mutated = (COMPONENT_DIR / "coordinator.py").read_text("utf-8") + (
        "\nasync def _x(hass):\n    await hass.services.async_call('a', 'b', {})\n"
    )
    assert _async_calls(ast.parse(mutated))


# -- gates --------------------------------------------------------------------


def test_defaults_96_cycles_zero_calls():
    hass = _hass()
    state = EvWriteState()
    for i in range(96):
        r = _write(hass, _intent(6.0 + i % 5), {}, state=state)
        assert r.status == "skipped"
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize("mode", ["off", "shadow", "bogus"])
def test_everything_on_but_not_active_zero_calls(released, mode):
    hass = _hass()
    r = _write(hass, _intent(10.0), _options(), mode=mode)
    assert r.status == "skipped"
    hass.services.async_call.assert_not_called()


def test_option_off_with_release_and_active_zero_calls(released):
    hass = _hass()
    _write(hass, _intent(10.0), {"ev_charger_device": DEVICE})
    _write(hass, _intent(10.0), _options(ev_control_enabled=False))
    hass.services.async_call.assert_not_called()


# -- payload and no-repeat ----------------------------------------------------


def test_active_writes_exact_call_and_payload(released):
    hass = _hass()
    r = _write(hass, _intent(10.0), _options())
    assert r.status == "written"
    hass.services.async_call.assert_awaited_once_with(
        "easee",
        "set_charger_dynamic_limit",
        {
            "device_id": DEVICE,
            "current": 10.0,
            "time_to_live": EV_WRITE_TIME_TO_LIVE_MINUTES,
        },
        blocking=True,
    )


def test_one_call_per_changed_limit_none_for_unchanged_over_8_cycles(released):
    hass = _hass()
    state = EvWriteState()
    for amps in (10.0, 10.0, 10.0, 12.0, 12.0, 12.0, 8.0, 8.0):
        _write(hass, _intent(amps), _options(), state=state)
    sent = [c.args[2]["current"] for c in hass.services.async_call.await_args_list]
    assert sent == [10.0, 12.0, 8.0]
    for c in hass.services.async_call.await_args_list:
        assert set(c.args[2]) == {
            "device_id",
            "current",
            "time_to_live",
        }


def test_currents_are_clamped_to_the_configured_maximum(released):
    hass = _hass()
    _write(hass, _intent(40.0), _options(ev_max_current_a=16.0))
    assert hass.services.async_call.await_args.args[2]["current"] == 16.0


def test_default_ceiling_applies_without_option(released):
    hass = _hass()
    _write(hass, _intent(30.0), _options())
    assert hass.services.async_call.await_args.args[2]["current"] == 16.0


@pytest.mark.parametrize(
    ("planned", "sent"),
    [
        (20.0, 16.0),
        (16.0, 16.0),
        (10.0, 10.0),
        (6.0, 6.0),
        (5.9, 0.0),
        (0.1, 0.0),
    ],
)
def test_single_charger_current_clamp_and_pause_threshold(released, planned, sent):
    hass = _hass()
    state = EvWriteState()
    r = _write(hass, _intent(planned), _options(ev_max_current_a=16.0), state=state)
    assert r.status == "written"
    body = hass.services.async_call.await_args.args[2]
    assert body["current"] == sent
    assert not any(k.startswith("current_p") for k in body)
    assert state.last_written == sent


def test_writer_names_no_circuit_or_max_current_service():
    source = (COMPONENT_DIR / "easee_write.py").read_text("utf-8")
    assert "set_circuit_dynamic_limit" not in source
    assert "set_charger_max_current" not in source
    assert "set_circuit_max_current" not in source


def test_external_priority_survives_a_restore_with_the_single_value(released):
    written = _written_state(NOW)
    restored = EvWriteState()
    assert restored.restore(written.snapshot(), NOW + timedelta(minutes=1))
    hass = _hass()
    r = _write(
        hass,
        _intent(12.0),
        _options(),
        state=restored,
        now=NOW + timedelta(minutes=2),
        read=_reader(restored.last_written + 2.0),
    )
    assert (r.status, r.detail) == ("skipped", "yield_external")
    hass.services.async_call.assert_not_called()


def test_off_intent_after_a_write_sends_zero(released):
    hass = _hass()
    state = EvWriteState()
    _write(hass, _intent(10.0), _options(), state=state)
    r = _write(hass, _intent(0.0, on=False), _options(), state=state)
    assert r.status == "written"
    assert hass.services.async_call.await_args.args[2]["current"] == 0.0


def test_off_intent_never_written_leaves_charger_alone(released):
    hass = _hass()
    r = _write(hass, _intent(0.0, on=False), _options())
    assert r.status == "unchanged"
    hass.services.async_call.assert_not_called()


# -- invalid input ------------------------------------------------------------


@pytest.mark.parametrize("amps", [math.nan, -1.0, math.inf, None, "10"])
def test_bad_current_is_invalid_and_sends_nothing(released, amps):
    hass = _hass()
    r = _write(hass, SimpleNamespace(on=True, limit_a=amps), _options())
    assert r.status == "invalid"
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize("device", [None, "", "  ", 5])
def test_missing_device_is_invalid(released, device):
    hass = _hass()
    r = _write(hass, _intent(10.0), _options(ev_charger_device=device))
    assert r.status == "invalid"
    hass.services.async_call.assert_not_called()


def test_missing_intent_is_invalid(released):
    hass = _hass()
    assert _write(hass, None, _options()).status == "invalid"
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize("bad", [0, -3, "x", math.nan])
def test_bad_max_current_option_is_invalid(released, bad):
    hass = _hass()
    r = _write(hass, _intent(10.0), _options(ev_max_current_a=bad))
    assert r.status == "invalid"
    hass.services.async_call.assert_not_called()


# -- failures -----------------------------------------------------------------


def test_raising_service_is_recorded_and_state_unchanged(released):
    hass = _hass()
    obey = hass.services.async_call.side_effect
    hass.services.async_call.side_effect = RuntimeError("boom")
    state = EvWriteState()
    r = _write(hass, _intent(10.0), _options(), state=state)
    assert r.status == "failed"
    assert state.last_written is None
    assert state.last_result is r
    # no retry loop: one attempt per call, and the next cycle may try again
    assert hass.services.async_call.await_count == 1
    hass.services.async_call.side_effect = obey
    assert _write(hass, _intent(10.0), _options(), state=state).status == "written"


def test_timeout_is_recorded_and_state_unchanged(released, monkeypatch):
    monkeypatch.setattr(easee_write, "WRITE_TIMEOUT_S", 0.01)
    hass = _hass()

    async def slow(*a, **k):
        await asyncio.sleep(1)

    hass.services.async_call.side_effect = slow
    state = EvWriteState(last_written=8.0)
    r = _write(hass, _intent(10.0), _options(), state=state)
    assert r.status == "timeout"
    assert state.last_written == 8.0


# -- runner wiring ------------------------------------------------------------


def _coordinator(options, mode):
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.hass = _hass()
    coord.entry = SimpleNamespace(data={}, options=options)
    coord.control_mode = mode
    return coord


def _runner(intent):
    runner = ems_runner.ShadowRunner()
    runner.ev_plan = ems_runner.EvDevicePlan(intent, 2.0, 2000.0, None, 1)
    return runner


def test_runner_writes_through_the_gate_and_records_the_result(released):
    coord = _coordinator(_options(), "active")
    runner = _runner(_intent(10.0))
    asyncio.run(runner._write_ev(coord))
    asyncio.run(runner._write_ev(coord))
    assert coord.hass.services.async_call.await_count == 1
    assert runner.ev_write.last_written == 10.0


def test_runner_default_options_never_call(released):
    coord = _coordinator({"ev_planning_enabled": True}, "active")
    runner = _runner(_intent(10.0))
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()


def test_runner_without_shadow_record_does_nothing(released):
    coord = _coordinator(_options(), "active")
    runner = ems_runner.ShadowRunner()
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()


def test_runner_never_raises_when_the_write_path_does(released, monkeypatch):
    monkeypatch.setattr(
        ems_runner, "async_write_ev_limit", AsyncMock(side_effect=ValueError)
    )
    coord = _coordinator(_options(), "active")
    asyncio.run(_runner(_intent(10.0))._write_ev(coord))


@pytest.mark.parametrize("owner", ["manual", "external", "returning"])
def test_ev_write_refused_when_owner_not_automatic(released, owner):
    hass = _hass()
    state = EvWriteState()
    r = _write(hass, _intent(10.0), _options(), state=state, owner=owner)
    assert r.status == "skipped"
    assert r.detail == (
        "foreign_dispatch"
        if owner == "external"
        else EV_WRITE_REFUSED_OWNER_NOT_AUTOMATIC
    )
    hass.services.async_call.assert_not_called()
    assert state.last_written is None


def test_owner_refusal_keeps_last_written(released):
    hass = _hass()
    state = EvWriteState()
    _write(hass, _intent(10.0), _options(), state=state)
    r = _write(hass, _intent(6.0), _options(), state=state, owner="manual")
    assert r.detail == EV_WRITE_REFUSED_OWNER_NOT_AUTOMATIC
    assert state.last_written == 10.0
    assert hass.services.async_call.await_count == 1


def test_automatic_and_none_unchanged(released):
    hass = _hass()
    state = EvWriteState()
    assert _write(hass, _intent(10.0), _options(), state=state).status == "written"
    r = _write(hass, _intent(10.0), _options(), state=state, owner="automatic")
    assert r.status == "unchanged"
    r = _write(hass, _intent(10.0), _options(), state=state, owner=None)
    assert r.status == "unchanged"
    assert hass.services.async_call.await_count == 1
    r = _write(hass, _intent(5.0), _options(), state=state, owner="automatic")
    assert r.status == "written"


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        (SimpleNamespace(state="manual"), "manual"),
        (SimpleNamespace(state=MagicMock()), None),
        (None, None),
    ],
)
def test_runner_passes_owner_state(monkeypatch, owner, expected):
    spy = AsyncMock()
    monkeypatch.setattr(ems_runner, "async_write_ev_limit", spy)
    coord = _coordinator(_options(), "active")
    if owner is not None:
        coord.battery_owner = owner
    asyncio.run(_runner(_intent(10.0))._write_ev(coord))
    assert spy.await_args.kwargs["owner_state"] == expected


def test_runner_passes_none_when_the_attribute_is_absent(monkeypatch):
    spy = AsyncMock()
    monkeypatch.setattr(ems_runner, "async_write_ev_limit", spy)
    coord = SimpleNamespace(
        hass=_hass(),
        entry=SimpleNamespace(data={}, options=_options()),
        control_mode="active",
        own_contexts=None,
    )
    asyncio.run(_runner(_intent(10.0))._write_ev(coord))
    assert spy.await_args.kwargs["owner_state"] is None


# -- config: defaults and upgrade --------------------------------------------


def test_existing_entry_without_the_option_stays_off_and_keeps_settings(released):
    legacy = {
        "ev_planning_enabled": True,
        "ev_power_max_w": 7400.0,
        "ev_charger_entity": "sensor.<charger>_status",
    }
    coord = _coordinator(legacy, "active")
    merged = ems_runner.ev_options(coord)
    assert merged == legacy  # nothing added or dropped by reading
    runner = _runner(_intent(10.0))
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()


def test_option_defaults_and_schema():
    import voluptuous as vol

    from custom_components.alpha_ems_manager import config_flow, const

    assert const.DEFAULT_EV_CONTROL_ENABLED is False
    assert const.DEFAULT_EV_MAX_CURRENT_A == 16.0
    schema = config_flow._ev_schema(lambda key, default: default)
    keys = {str(k): k for k in schema.schema}
    assert keys["ev_control_enabled"].default() is False
    assert keys["ev_max_current_a"].default() == 16.0
    assert isinstance(keys["ev_charger_device"], vol.Optional)
    assert keys["ev_charger_device"].default is vol.UNDEFINED
    assert keys["ev_charger_device"].description == {"suggested_value": None}


def test_translations_name_the_new_options():
    import json

    for lang in ("en", "nl"):
        path = COMPONENT_DIR / "translations" / f"{lang}.json"
        steps = json.loads(path.read_text("utf-8"))["options"]["step"]
        # The options moved to the control and control_targets steps.
        for step_id, key in (
            ("control", "ev_control_enabled"),
            ("control_targets", "ev_charger_device"),
            ("ev", "ev_max_current_a"),
        ):
            assert steps[step_id]["data"][key]
            assert steps[step_id]["data_description"][key]


# -- time to live and restore after a restart ---------------------------------


def test_time_to_live_constant_is_within_the_service_range():
    assert EV_WRITE_TIME_TO_LIVE_MINUTES == 30
    assert 0 < EV_WRITE_TIME_TO_LIVE_MINUTES <= 1080


def _restart(state: EvWriteState, at: datetime) -> EvWriteState:
    restored = EvWriteState()
    assert restored.restore(state.snapshot(), at)
    return restored


def _written_state(released_at: datetime) -> EvWriteState:
    state = EvWriteState()
    hass = _hass()
    asyncio.run(
        async_write_ev_limit(
            hass,
            _intent(10.0),
            _options(),
            control_mode="active",
            state=state,
            read_limit=_echo(hass),
            now=released_at,
        )
    )
    return state


def _off(hass, state, at):
    return asyncio.run(
        async_write_ev_limit(
            hass,
            _intent(0.0, on=False),
            _options(),
            control_mode="active",
            state=state,
            read_limit=_echo(hass, state),
            now=at,
        )
    )


def test_restored_unexpired_entry_lets_off_clear_the_limit(released):
    restored = _restart(_written_state(NOW), NOW + timedelta(minutes=5))
    assert restored.restored_at == NOW
    hass = _hass()
    r = _off(hass, restored, NOW + timedelta(minutes=5))
    assert r.status == "written"
    data = hass.services.async_call.await_args.args[2]
    assert data["current"] == 0.0
    assert data["time_to_live"] == EV_WRITE_TIME_TO_LIVE_MINUTES


def test_restore_drops_an_expired_entry(released):
    state = _written_state(NOW)
    restored = EvWriteState()
    assert not restored.restore(
        state.snapshot(), NOW + timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES)
    )
    assert restored.last_written is None


def test_expired_entry_sends_nothing_on_off_and_is_cleared(released):
    state = _written_state(NOW)
    hass = _hass()
    r = _off(hass, state, NOW + timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES + 1))
    assert (r.status, r.detail) == ("unchanged", "never_written")
    hass.services.async_call.assert_not_called()
    assert state.last_written is None and state.written_at is None


def test_unchanged_limit_is_renewed_before_it_expires(released):
    state = _written_state(NOW)
    hass = _hass()
    at = NOW + timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES - 5)
    r = asyncio.run(
        async_write_ev_limit(
            hass,
            _intent(10.0),
            _options(),
            control_mode="active",
            state=state,
            read_limit=_echo(hass, state),
            now=at,
        )
    )
    assert r.status == "written"
    assert state.written_at == at


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_restored_entry_with_a_closed_gate_causes_no_call(released, mode):
    restored = _restart(_written_state(NOW), NOW)
    hass = _hass()
    r = asyncio.run(
        async_write_ev_limit(
            hass,
            _intent(0.0, on=False),
            _options(),
            control_mode=mode,
            state=restored,
            read_limit=_echo(hass, restored),
            now=NOW,
        )
    )
    assert r.status == "skipped"
    hass.services.async_call.assert_not_called()
    assert restored.last_written == 10.0


def test_restored_entry_with_option_off_or_shadow_causes_no_call(monkeypatch):
    restored = EvWriteState()
    assert restored.restore(
        {"last_written": [10.0], "written_at": NOW.isoformat()}, NOW
    )
    hass = _hass()
    _write(hass, _intent(0.0, on=False), _options(), mode="shadow", state=restored)
    _write(
        hass, _intent(0.0, on=False), _options(ev_control_enabled=False), state=restored
    )
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"last_written": [1, 2], "written_at": NOW.isoformat()},
        {"last_written": [-3], "written_at": NOW.isoformat()},
        {"last_written": [float("nan")], "written_at": NOW.isoformat()},
        {"last_written": [3], "written_at": "nope"},
        # An old three-phase snapshot: no known last write, no error.
        {"last_written": [10.0, 10.0, 10.0], "written_at": NOW.isoformat()},
    ],
)
def test_malformed_persisted_entry_is_ignored(bad):
    state = EvWriteState()
    assert not state.restore(bad, NOW)
    assert state.last_written is None


def test_runner_persists_the_write_and_a_restart_restores_it(released, monkeypatch):
    saved: list[dict] = []

    class _Store:
        async def async_save(self, data):
            saved.append(data)

    runner = ems_runner.ShadowRunner()
    runner.ev_plan = SimpleNamespace(intent=_intent(10.0))
    coordinator = SimpleNamespace(
        hass=_hass(),
        control_mode="active",
        own_contexts=None,
        ev_write_store=_Store(),
        options=_options(),
    )
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: c.options)
    asyncio.run(runner._write_ev(coordinator))
    assert len(saved) == 1 and saved[0]["last_written"] == [10.0]
    restored = EvWriteState()
    assert restored.restore(saved[0], datetime.now(UTC))
    assert restored.last_written == 10.0


# -- external change: yield ---------------------------------------------------


def _reader(value):
    async def read():
        if isinstance(value, Exception):
            raise value
        return value

    return read


def _ext(hass, value):
    """The charger reads ``value`` until the EMS writes, then what it received."""

    async def read():
        if hass.services.async_call.await_count == 0:
            return value
        return hass.limit

    return read


def _written(hass=None):
    hass = hass or _hass()
    state = EvWriteState()
    assert _write(hass, _intent(16.0), _options(), state=state).status == "written"
    hass.services.async_call.reset_mock()
    return hass, state


def test_yield_on_external_limit_change(released):
    hass, state = _written()
    r = _write(hass, _intent(10.0), _options(), state=state, read=_reader(8.0))
    assert (r.status, r.detail) == ("skipped", "yield_external")
    assert state.last_result == r
    hass.services.async_call.assert_not_called()


def test_yield_lasts_four_hours_then_writes(released):
    hass, state = _written()
    ext = _ext(hass, 8.0)
    _write(hass, _intent(10.0), _options(), state=state, read=ext)
    r = _write(
        hass,
        _intent(12.0),
        _options(),
        state=state,
        read=ext,
        now=NOW + timedelta(hours=3, minutes=59),
    )
    assert r.detail == "yield_external"
    r = _write(
        hass,
        _intent(12.0),
        _options(),
        state=state,
        read=ext,
        now=NOW + timedelta(hours=4),
    )
    assert r.status == "written"
    assert hass.services.async_call.await_count == 1


@pytest.mark.parametrize("read", [16.0, 16.4, 15.6])
def test_no_external_change_writes(released, read):
    hass, state = _written()
    r = _write(hass, _intent(10.0), _options(), state=state, read=_ext(hass, read))
    assert r.status == "written"
    assert hass.services.async_call.await_count == 1


@pytest.mark.parametrize(
    "bad",
    [None, float("nan"), "x", RuntimeError()],
)
def test_read_limit_failure_fails_closed(released, bad):
    hass, state = _written()
    r = _write(hass, _intent(10.0), _options(), state=state, read=_reader(bad))
    assert (r.status, r.detail) == ("skipped", "read_failed")
    hass.services.async_call.assert_not_called()
    assert state.last_written == 16.0


def test_first_write_needs_no_read(released):
    hass = _hass()
    r = _write(hass, _intent(10.0), _options(), read=_ext(hass, None))
    assert r.status == "written"


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_read_limit_not_called_when_gate_closed(released, mode):
    read = AsyncMock()
    hass, state = _written()
    _write(hass, _intent(10.0), _options(), mode=mode, state=state, read=read)
    read.assert_not_called()


def test_read_limit_not_called_when_not_permitted(monkeypatch):
    read = AsyncMock()
    _write(_hass(), _intent(10.0), _options(), mode="shadow", read=read)
    read.assert_not_called()


def test_runner_passes_read_limit_and_survives_failure(released, monkeypatch):
    seen = {}

    async def fake(*args, **kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(ems_runner, "async_write_ev_limit", fake)
    coord = _coordinator(_options(ev_charger_entity="sensor.c"), "active")
    coord.hass.states.get = MagicMock(
        return_value=SimpleNamespace(attributes={"current": 8})
    )
    asyncio.run(_runner(_intent(10.0))._write_ev(coord))
    assert seen["now"].tzinfo is not None
    assert asyncio.run(seen["read_limit"]()) == 8.0
    coord.hass.states.get.return_value = SimpleNamespace(attributes={})
    assert asyncio.run(seen["read_limit"]()) is None
    coord.hass.states.get.side_effect = RuntimeError
    monkeypatch.undo()
    asyncio.run(_runner(_intent(10.0))._write_ev(coord))


# -- shared actuation layer: read-back, retry, fallback, yield -----------------


def test_easee_mismatch_retries_once_then_falls_back_as_verify_failed(released):
    hass = _hass()
    ignore = AsyncMock()
    hass.services.async_call = ignore  # the charger never takes the limit
    state = EvWriteState()
    r = _write(hass, _intent(10.0), _options(), state=state, read=_reader(6.0))
    assert (r.status, r.detail) == ("fallback", "verify_failed")
    assert ignore.await_count == 2  # the write and its one retry
    assert state.last_written is None


def test_easee_trial_and_off_write_nothing_and_return_a_blocker_code(released):
    for mode, code in (("trial", "mode_trial"), ("off", "mode_off")):
        hass = _hass()
        r = _write(hass, _intent(10.0), _options(), mode=mode)
        assert (r.status, r.detail) == ("skipped", code)
        hass.services.async_call.assert_not_called()


def test_easee_no_permit_returns_not_permitted(released):
    hass = _hass()
    r = _write(hass, _intent(10.0), _options(ev_control_enabled=False))
    assert (r.status, r.detail) == ("skipped", "not_permitted")
    hass.services.async_call.assert_not_called()


# -- unified permit key ------------------------------------------------------------


def test_easee_live_path_permit_ev_false_beats_legacy_true_zero_calls(released):
    hass = _hass()
    r = _write(hass, _intent(10.0), _options(permit_ev=False))
    assert r.status == "skipped"
    hass.services.async_call.assert_not_called()


def test_easee_live_path_permit_ev_true_alone_writes(released):
    hass = _hass()
    options = _options(permit_ev=True)
    del options["ev_control_enabled"]
    assert _write(hass, _intent(10.0), options).status == "written"


# -- unload clears the written limit (best effort) ---------------------------


def _ev_unload_options(**extra):
    return _options(permit_ev=True, **extra)


async def run_real_unload(
    hass,
    entry,
    monkeypatch,
    *,
    options=None,
    mode="active",
    written=True,
    handler=None,
    disable=False,
):
    """Unload ``entry`` through the real ``async_unload_entry``.

    A recording fake registered as the Easee service sees every call; the
    runner holds a written limit (10 A) unless ``written`` is False.
    Returns ``(calls, coordinator, unload_result)``.
    """
    from homeassistant.config_entries import ConfigEntryDisabler

    from custom_components.alpha_ems_manager import async_unload_entry

    calls: list[dict] = []

    async def record(call):
        calls.append(dict(call.data))
        if handler is not None:
            await handler(call)
        # The charger obeys: its read-back follows the written limit.
        hass.states.async_set(READBACK, str(call.data["current"]))

    hass.services.async_register("easee", "set_charger_dynamic_limit", record)
    options = _ev_unload_options() if options is None else options
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)
    coordinator = entry.runtime_data
    coordinator.control_mode = mode
    state = coordinator.ems_shadow.ev_write
    if written:
        state.last_written = 10.0
        state.written_at = datetime.now(UTC)
        hass.states.async_set(READBACK, "10.0")
    if disable:
        await hass.config_entries.async_set_disabled_by(
            entry.entry_id, ConfigEntryDisabler.USER
        )
        return calls, coordinator, True
    result = await async_unload_entry(hass, entry)
    return calls, coordinator, result


async def test_unload_clears_written_limit(hass, setup_integration, monkeypatch):
    calls, coordinator, result = await run_real_unload(
        hass, setup_integration, monkeypatch
    )
    assert result is True
    assert len(calls) == 1
    assert calls[0]["device_id"] == DEVICE
    assert calls[0]["current"] == 0.0
    assert not any(k.startswith("current_p") for k in calls[0])
    assert coordinator.ems_shadow.ev_write.last_written == 0.0


async def test_unload_without_written_limit_sends_nothing(
    hass, setup_integration, monkeypatch
):
    calls, _, result = await run_real_unload(
        hass, setup_integration, monkeypatch, written=False
    )
    assert result is True
    assert calls == []


@pytest.mark.parametrize("mode", ["shadow", "off"])
async def test_unload_with_other_gates_closed_sends_nothing(
    hass, setup_integration, monkeypatch, mode
):
    calls, _, _ = await run_real_unload(hass, setup_integration, monkeypatch, mode=mode)
    assert calls == []


async def test_unload_skips_the_generic_adapter_path(
    hass, setup_integration, monkeypatch
):
    options = _ev_unload_options(ev_current_number_entity="number.synthetic_current")
    assert options["ev_charger_device"] == DEVICE
    calls, _, result = await run_real_unload(
        hass, setup_integration, monkeypatch, options=options
    )
    assert result is True
    assert calls == []


def test_ev_docs_describe_unload_clear():
    en = Path("docs/en/ev-charging.md").read_text(encoding="utf-8").lower()
    nl = Path("docs/nl/ev-charging.md").read_text(encoding="utf-8").lower()
    for text in (en, nl):
        assert "30 min" in text
    assert "unload clears the limit" in en and "never written at startup" in en
    assert (
        "uitladen wist de limiet" in nl and "nooit geschreven bij het opstarten" in nl
    )


def test_awaiting_authorization_sends_no_write(released):
    from .test_ev_shadow import _coord, _run

    coord = _coord("awaiting_authorization")
    coord.entry = SimpleNamespace(
        data={}, options={**coord.entry.options, **_options()}
    )
    coord.control_mode = "active"
    coord.own_contexts = None
    _run(coord)
    plan = coord.ems_shadow.ev_plan
    assert plan.plan_reason == "awaiting_authorization"
    assert plan.reason_off != "state_unknown"
    assert not plan.intent.on
    asyncio.run(coord.ems_shadow._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    view = coord.ems_shadow._ev_plan_view(coord, NOW)
    assert view.reason == "awaiting_authorization"
    assert view.detail == "awaiting_authorization"


async def test_diagnostics_shows_session_decision(hass, setup_integration):
    from custom_components.alpha_ems_manager.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    runner = setup_integration.runtime_data.ems_shadow
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["ev_write"]["session"] == {"decision": "none", "since": None}
    runner._ev_charging = True
    runner.ev_plan = ems_runner.EvDevicePlan(_intent(10.0), 2.0, 2000.0, None, 1)
    await runner._write_ev(setup_integration.runtime_data)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    session = payload["ev_write"]["session"]
    assert session["decision"] == "left_running"
    assert isinstance(session["since"], str)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_ev_docs_state_adopt_rule(lang):
    text = Path(f"docs/{lang}/ev-charging.md").read_text(encoding="utf-8")
    for word in (
        "session_left_running",
        "session_adopted",
        "awaiting_authorization",
        "ev_write.session",
    ):
        assert word in text


def test_write_above_max_current_is_clamped_and_counter_stays_zero(released):
    hass = _hass()
    state = EvWriteState()
    _write(hass, _intent(20.0), _options(), state=state)
    assert hass.services.async_call.call_args.args[2]["current"] == 16
    assert state.max_written == 16.0
    assert state.writes_over_limit == 0


# -- Easee release: start (awaiting authorization) and resume (#4435) ---------


def _status(monkeypatch, word):
    monkeypatch.setattr(easee_write, "read_easee_status", lambda hass, options: word)


def _actions(hass):
    return [
        c.args[2]["action_command"]
        for c in hass.services.async_call.await_args_list
        if c.args[1] == "action_command"
    ]


def _order(hass):
    return [c.args[1] for c in hass.services.async_call.await_args_list]


@pytest.mark.parametrize("manual", [True, False], ids=["manual", "planned"])
def test_ac2_awaiting_authorization_sends_one_start_before_the_limit(
    released, monkeypatch, manual
):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    r = _write_manual(hass, _intent(10.0), _options(), manual=manual)
    assert r.status == "written"
    assert _order(hass)[0] == "action_command"
    assert _actions(hass) == ["start"]
    assert hass.services.async_call.await_args_list[0].args[2] == {
        "device_id": DEVICE,
        "action_command": "start",
    }


def _write_manual(hass, intent, options, *, manual, state=None, now=NOW):
    state = state if state is not None else EvWriteState()
    return asyncio.run(
        async_write_ev_limit(
            hass,
            intent,
            options,
            control_mode="active",
            state=state,
            read_limit=_echo(hass, state),
            now=now,
            manual=manual,
        )
    )


@pytest.mark.parametrize("word", ["paused", "awaiting_start"])
def test_ac3_resumable_status_manual_resume_planned_nothing(
    released, monkeypatch, word
):
    _status(monkeypatch, word)
    hass = _hass()
    _write_manual(hass, _intent(10.0), _options(), manual=True)
    assert _actions(hass) == ["resume"]
    hass = _hass()
    _write_manual(hass, _intent(10.0), _options(), manual=False)
    assert _actions(hass) == []


def test_start_is_once_per_off_on_cycle(released, monkeypatch):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    state = EvWriteState()
    for i, amps in enumerate((10.0, 12.0, 8.0)):
        later = NOW + timedelta(minutes=i)
        _write_manual(
            hass, _intent(amps), _options(), manual=False, state=state, now=later
        )
    assert _actions(hass) == ["start"]
    r = _write_manual(
        hass, _intent(0.0, on=False), _options(), manual=False, state=state
    )
    assert r.status == "written"
    assert _actions(hass) == ["start"]
    _write_manual(hass, _intent(10.0), _options(), manual=False, state=state)
    assert _actions(hass) == ["start", "start"]


def test_ac5_unchanged_limit_sends_no_release(released, monkeypatch):
    hass = _hass()
    state = EvWriteState()
    _status(monkeypatch, "awaiting_start")
    _write_manual(hass, _intent(10.0), _options(), manual=False, state=state)
    state.resume_sent = False
    _status(monkeypatch, "awaiting_authorization")
    hass.services.async_call.reset_mock()
    r = _write_manual(hass, _intent(10.0), _options(), manual=False, state=state)
    assert r.status == "unchanged"
    assert _actions(hass) == []


def test_ac7_off_intent_sends_no_release(released, monkeypatch):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    state = EvWriteState(last_written=10.0, written_at=NOW)
    for manual in (True, False):
        _write_manual(
            hass, _intent(0.0, on=False), _options(), manual=manual, state=state
        )
    assert _actions(hass) == []


@pytest.mark.parametrize(
    "extra",
    [{"ev_control_stage": "shadow"}, {"ev_control_enabled": False}],
    ids=["shadow", "disabled"],
)
def test_ac8_shadow_or_disabled_sends_no_release(monkeypatch, extra):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    _write_manual(hass, _intent(10.0), _options(**extra), manual=False)
    hass.services.async_call.assert_not_called()


def test_ac8_trial_mode_sends_no_release(monkeypatch):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    state = EvWriteState()
    asyncio.run(
        async_write_ev_limit(
            hass,
            _intent(10.0),
            _options(),
            control_mode="trial",
            state=state,
            read_limit=_echo(hass, state),
            now=NOW,
            manual=True,
        )
    )
    hass.services.async_call.assert_not_called()


def test_ac11_manual_resume_repeats_on_every_non_unchanged_write(released, monkeypatch):
    _status(monkeypatch, "paused")
    hass = _hass()
    state = EvWriteState(resume_sent=True)
    _write_manual(hass, _intent(10.0), _options(), manual=True, state=state)
    _write_manual(
        hass,
        _intent(12.0),
        _options(),
        manual=True,
        state=state,
        now=NOW + timedelta(minutes=1),
    )
    assert _actions(hass) == ["resume", "resume"]


def test_start_failure_and_missing_service_are_reported(released, monkeypatch):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    hass.services.has_service = lambda d, s: False
    r = _write_manual(hass, _intent(10.0), _options(), manual=False)
    assert r.detail == "resume_unavailable"
    hass = _hass()
    hass.services.has_service = lambda d, s: True
    hass.services.async_call.side_effect = RuntimeError("boom")
    r = _write_manual(hass, _intent(10.0), _options(), manual=False)
    assert r.detail == "resume_failed"


# -- Hold outside planned quarters when nothing was ever written (#4436) ------

HOLD = {"ev_hold_when_idle_enabled": True}


def test_off_intent_never_written_charging_sends_one_zero_write(released, monkeypatch):
    _status(monkeypatch, "charging")
    hass = _hass()
    state = EvWriteState()
    r = _write(hass, _intent(0.0, on=False), _options(**HOLD), state=state)
    assert r.status == "written"
    assert hass.services.async_call.await_count == 1
    assert hass.services.async_call.await_args.args[1] == "set_charger_dynamic_limit"
    assert hass.services.async_call.await_args.args[2]["current"] == 0.0
    assert state.last_written == 0.0
    assert state.last_readback == 0.0


@pytest.mark.parametrize(
    "word", ["ready_to_charge", "awaiting_start", "paused", "disconnected", None]
)
def test_off_intent_never_written_not_charging_sends_nothing(
    released, monkeypatch, word
):
    _status(monkeypatch, word)
    hass = _hass()
    r = _write(hass, _intent(0.0, on=False), _options(**HOLD))
    assert (r.status, r.detail) == ("unchanged", "never_written")
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_hold_never_reads_status_or_sends_in_shadow_or_off(released, monkeypatch, mode):
    def boom(hass, options):
        raise AssertionError("status read before the gates")

    monkeypatch.setattr(easee_write, "read_easee_status", boom)
    hass = _hass()
    r = _write(
        hass, _intent(0.0, on=False), _options(**HOLD, ev_control_stage="shadow")
    )
    assert r.status == "skipped"
    r = _write(hass, _intent(0.0, on=False), _options(**HOLD), mode=mode)
    assert r.status == "skipped"
    hass.services.async_call.assert_not_called()


def test_hold_readback_mismatch_is_recorded_not_looped(released, monkeypatch):
    _status(monkeypatch, "charging")
    hass = _hass()
    state = EvWriteState()

    async def stuck():
        return 10.0

    r = _write(hass, _intent(0.0, on=False), _options(**HOLD), state=state, read=stuck)
    # The mismatch is recorded (bounded actuator retry, then fallback), never
    # counted as written and never looped.
    assert (r.status, r.detail) == ("fallback", "verify_failed")
    assert hass.services.async_call.await_count == 2
    assert all(
        c.args[2]["current"] == 0.0 for c in hass.services.async_call.await_args_list
    )
    assert state.last_readback == 10.0
    assert state.last_written is None


@pytest.mark.parametrize("opts", [{}, {"ev_hold_when_idle_enabled": False}])
def test_hold_option_off_keeps_never_written_even_when_charging(
    released, monkeypatch, opts
):
    def boom(hass, options):
        raise AssertionError("status read with the hold option off")

    monkeypatch.setattr(easee_write, "read_easee_status", boom)
    hass = _hass()
    state = EvWriteState()
    r = _write(hass, _intent(0.0, on=False), _options(**opts), state=state)
    assert (r.status, r.detail) == ("unchanged", "never_written")
    hass.services.async_call.assert_not_called()
    assert state.last_written is None


def test_hold_option_defaults_off_and_planned_limit_write_unchanged(released):
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED,
    )

    assert DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED is False
    hass = _hass()
    r = _write(hass, _intent(10.0), _options())
    assert r.status == "written"
    assert hass.services.async_call.await_args.args[2]["current"] == 10.0


# -- read-back verdict --------------------------------------------------------


def test_snapshot_round_trips_the_verdict_and_old_snapshots_load():
    state = EvWriteState(
        last_written=10.0, written_at=NOW, readback_matches_write=False
    )
    snap = state.snapshot()
    assert snap["readback_matches_write"] is False
    back = EvWriteState()
    assert back.restore(snap, NOW)
    assert back.readback_matches_write is False
    old = {k: v for k, v in snap.items() if k != "readback_matches_write"}
    fresh = EvWriteState()
    assert fresh.restore(old, NOW)
    assert fresh.readback_matches_write is None
    assert "readback_matches_write" not in EvWriteState().snapshot()
    junk = EvWriteState()
    junk.restore({**snap, "readback_matches_write": "yes"}, NOW)
    assert junk.readback_matches_write is None


def test_live_write_with_matching_readback_sets_true(released):
    state = EvWriteState()
    r = _write(_hass(), _intent(10.0), _options(), state=state)
    assert r.status == "written"
    assert state.readback_matches_write is True


def test_live_write_with_mismatching_readback_sets_false(released):
    hass = _hass()
    state = EvWriteState()

    async def stale():
        return 6.0

    r = _write(hass, _intent(10.0), _options(), state=state, read=stale)
    assert r.status != "written"
    assert state.readback_matches_write is False


def test_shadow_read_test_records_verdict_without_a_service_call(released):
    coord = _coordinator(_options(ev_control_stage="shadow"), "active")
    coord.hass.limit = 10.0
    runner = _runner(_intent(10.0))
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.readback_matches_write is True
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.last_written is None
    coord.hass.limit = 16.0
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.readback_matches_write is False
    coord.hass.services.async_call.assert_not_called()


def test_shadow_read_test_keeps_verdict_when_charger_unreadable(released):
    coord = _coordinator(_options(ev_control_stage="shadow"), "active")
    coord.hass.states.get = lambda eid: None
    runner = _runner(_intent(10.0))
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.readback_matches_write is None


# -- switch-over order and dead-man fallback ----------------------------------


def test_first_live_cycle_reads_status_before_any_write(released, monkeypatch):
    order: list[str] = []
    hass = _hass()
    inner = hass.services.async_call.side_effect

    async def call(domain, service, data, **kw):
        order.append(f"write:{service}")
        return await inner(domain, service, data, **kw)

    hass.services.async_call = AsyncMock(side_effect=call)
    hass.services.has_service = lambda *_: True

    def status(_hass, _options):
        order.append("read_status")
        return "awaiting_start"

    monkeypatch.setattr(easee_write, "read_easee_status", status)
    r = _write(hass, _intent(10.0), _options())
    assert r.status == "written"
    assert order[0] == "read_status"
    assert order.index("read_status") < min(
        i for i, e in enumerate(order) if e.startswith("write:")
    )


def test_restored_entry_past_ttl_is_expired_and_off_intent_sends_nothing(released):
    written = _written_state(NOW)
    later = NOW + timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES)
    restored = EvWriteState()
    assert restored.restore(written.snapshot(), later) is False
    assert restored.last_written is None
    # An entry that expires after the restore is cleared by the next cycle.
    held = EvWriteState()
    assert held.restore(written.snapshot(), NOW + timedelta(minutes=1))
    hass = _hass()
    r = _write(hass, _intent(0.0, on=False), _options(), state=held, now=later)
    assert r.status == "unchanged"
    assert held.last_written is None and held.written_at is None
    hass.services.async_call.assert_not_called()


# -- exit-check write gate (ev_require_exit_checks) ---------------------------


def _green_runner(intent):
    runner = _runner(intent)
    runner._ev_plan_restore_outcome = "restored"
    return runner


def test_red_exit_check_blocks_the_first_live_write_through_the_runner(released):
    coord = _coordinator(
        _options(ev_require_exit_checks=True, ev_grid_import_limit_kw=9.0), "active"
    )
    runner = _runner(_intent(10.0))  # no restart measured: plan_restore is unknown
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.last_written is None
    assert (runner.ev_write.last_result.status, runner.ev_write.last_result.detail) == (
        "skipped",
        "exit_check_blocked",
    )


def test_missing_import_limit_blocks_and_names_the_check(released):
    coord = _coordinator(_options(ev_require_exit_checks=True), "active")
    runner = _green_runner(_intent(10.0))
    assert runner._ev_exit_blocker(coord, _options(ev_require_exit_checks=True)) == (
        "import_limit_known"
    )
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()


def test_green_checks_let_the_first_write_through_without_a_readback(released):
    # charger_write_readback is unknown before any write: it is exempt.
    coord = _coordinator(
        _options(ev_require_exit_checks=True, ev_grid_import_limit_kw=9.0), "active"
    )
    runner = _green_runner(_intent(10.0))
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.last_written == 10.0
    assert coord.hass.services.async_call.await_count == 1


def test_gate_is_off_by_default_so_a_red_check_changes_nothing(released):
    coord = _coordinator(_options(), "active")
    runner = _runner(_intent(10.0))  # same red state as the blocked test
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.last_written == 10.0


def test_a_held_limit_is_still_released_while_a_check_is_red(released):
    hass = _hass()
    state = EvWriteState()
    _write(hass, _intent(10.0), _options(), state=state)
    r = asyncio.run(
        async_write_ev_limit(
            hass,
            _intent(0.0, on=False),
            _options(),
            control_mode="active",
            state=state,
            read_limit=_echo(hass, state),
            now=NOW,
            exit_blocker="import_limit_known",
        )
    )
    assert r.status == "written"
    assert hass.services.async_call.await_args.args[2]["current"] == 0.0


def test_shadow_stage_keeps_its_own_reason_with_a_blocker(released):
    r = asyncio.run(
        async_write_ev_limit(
            _hass(),
            _intent(10.0),
            _options(ev_control_stage="shadow"),
            control_mode="active",
            state=EvWriteState(),
            read_limit=_echo(_hass()),
            now=NOW,
            exit_blocker="import_limit_known",
        )
    )
    assert (r.status, r.detail) == ("skipped", "ev_shadow")


# -- No read-back source: write blind behind ev_write_without_readback (#5735) --

TRACKER = "device_tracker.synthetic_charger"
BLIND = {"ev_write_without_readback": True}


def _nosource_options(**extra):
    """Options without a read-back entity; the charger entity has network data."""
    opts = _options(ev_charger_entity=TRACKER, **extra)
    opts.pop("ev_limit_readback_entity")
    return opts


def _nosource_coordinator(options):
    coord = _coordinator(options, "active")
    coord.hass.states.get = lambda eid: (
        SimpleNamespace(state="home", attributes={"ip_address": "192.0.2.1"})
        if eid == TRACKER
        else None
    )
    return coord


def _blind_read(_=None):
    async def read():
        raise AssertionError("the charger limit must not be read without a source")

    return read


def _blind_write(hass, intent, options, state, *, now=NOW, manual=False):
    return asyncio.run(
        async_write_ev_limit(
            hass,
            intent,
            options,
            control_mode="active",
            state=state,
            read_limit=_blind_read(),
            now=now,
            manual=manual,
            readback_none=True,
        )
    )


def test_blind_write_is_written_without_a_readback_verdict(released, monkeypatch):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    state = EvWriteState()
    r = _blind_write(hass, _intent(16.0), _nosource_options(), state, manual=True)
    assert r.status == "written"
    assert _actions(hass) == ["start"]
    assert _order(hass) == ["action_command", "set_charger_dynamic_limit"]
    body = hass.services.async_call.await_args.args[2]
    assert body["current"] == 16.0 and body["time_to_live"] == 30
    assert state.readback_matches_write is None
    assert state.last_written == 16.0 and state.written_at == NOW
    assert state.max_written == 16.0 and state.readback_none is True


def test_blind_write_renews_and_clears_on_the_ttl(released, monkeypatch):
    _status(monkeypatch, "charging")
    hass = _hass()
    state = EvWriteState()
    opts = _nosource_options()
    _blind_write(hass, _intent(16.0), opts, state)
    r = _blind_write(hass, _intent(16.0), opts, state, now=NOW + timedelta(minutes=5))
    assert r.status == "unchanged"
    later = NOW + timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES * 0.6)
    r = _blind_write(hass, _intent(16.0), opts, state, now=later)
    assert r.status == "written" and hass.services.async_call.await_count == 2
    assert state.written_at == later
    # Past the TTL the limit is gone: it is forgotten, then written again.
    state.written_at = NOW
    r = _blind_write(
        hass,
        _intent(16.0),
        opts,
        state,
        now=NOW + timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES + 1),
    )
    assert r.status == "written" and hass.services.async_call.await_count == 3


def test_configured_source_returning_none_still_fails_read(released, monkeypatch):
    _status(monkeypatch, "charging")
    hass = _hass()
    state = EvWriteState()
    state.last_written, state.written_at = 10.0, NOW
    r = _write(
        hass, _intent(12.0), _options(), state=state, read=AsyncMock(return_value=None)
    )
    assert (r.status, r.detail) == ("skipped", "read_failed")


def test_plan_path_live_blind_hold_then_plan_in_the_runner(released, monkeypatch):
    _status(monkeypatch, "charging")
    coord = _nosource_coordinator(_nosource_options(**HOLD, **BLIND))
    runner = _runner(_intent(0.0, on=False))
    asyncio.run(runner._write_ev(coord))
    calls = coord.hass.services.async_call.await_args_list
    assert [c.args[1] for c in calls] == ["set_charger_dynamic_limit"]
    assert calls[0].args[2]["current"] == 0.0 and calls[0].args[2]["time_to_live"]
    assert runner.ev_write.last_written == 0.0
    assert runner.ev_write.last_result.status == "written"
    runner.ev_plan = ems_runner.EvDevicePlan(_intent(16.0), 2.0, 2000.0, None, 1)
    asyncio.run(runner._write_ev(coord))
    calls = coord.hass.services.async_call.await_args_list
    assert [c.args[1] for c in calls] == ["set_charger_dynamic_limit"] * 2
    assert calls[1].args[2]["current"] == 16.0 and calls[1].args[2]["time_to_live"]
    assert runner.ev_write.last_result.status == "written"
    assert runner.ev_write.readback_matches_write is None


def test_plan_path_without_the_option_writes_nothing_blind(released, monkeypatch):
    _status(monkeypatch, "charging")
    coord = _nosource_coordinator(_nosource_options(**HOLD))
    runner = _runner(_intent(16.0))
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.last_result.detail == "ev_shadow"


def test_plan_path_with_a_configured_source_is_not_blind(released, monkeypatch):
    """The option alone never opens the gate while a source is configured."""
    _status(monkeypatch, "charging")
    coord = _coordinator(_options(**BLIND), "active")
    coord.hass.states.get = lambda eid: None  # configured but unreadable
    runner = _runner(_intent(16.0))
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()


def test_blind_plan_path_awaiting_authorization_sends_start_once(released, monkeypatch):
    _status(monkeypatch, "awaiting_authorization")
    hass = _hass()
    state = EvWriteState()
    _blind_write(hass, _intent(16.0), _nosource_options(), state)
    assert _actions(hass) == ["start"]


@pytest.mark.parametrize("word", ["paused", "awaiting_start"])
def test_blind_plan_path_never_resumes_a_user_pause(released, monkeypatch, word):
    _status(monkeypatch, word)
    hass = _hass()
    r = _blind_write(hass, _intent(16.0), _nosource_options(), EvWriteState())
    assert r.status == "written"
    assert _actions(hass) == []


def test_diagnostics_report_readback_none(released, monkeypatch):
    from custom_components.alpha_ems_manager.diagnostics import ev_write_evidence

    _status(monkeypatch, "charging")
    hass = _hass()
    state = EvWriteState()
    _blind_write(hass, _intent(16.0), _nosource_options(), state)
    evidence = ev_write_evidence(state, NOW)
    assert evidence["readback_matches_write"] is None
    assert evidence["last_written_a"] == 16.0


def test_echoing_source_still_verifies_zero_and_sixteen(released, monkeypatch):
    _status(monkeypatch, "charging")
    hass = _hass()
    state = EvWriteState()
    opts = _options(**HOLD)
    r = _write(hass, _intent(0.0, on=False), opts, state=state)
    assert r.status == "written" and state.readback_matches_write is True
    r = _write(hass, _intent(16.0), opts, state=state)
    assert r.status == "written" and state.readback_matches_write is True
