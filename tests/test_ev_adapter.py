"""The generic EV charger adapter: gates, service table, ownership, conflicts."""

from __future__ import annotations

import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner, ev_adapter
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
from custom_components.alpha_ems_manager.ev_adapter import (
    EV_YIELD_FOR,
    EvAdapterState,
    async_write_ev,
    ev_capabilities,
)

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
SWITCH = "switch.synthetic_charge"
NUMBER_A = "number.synthetic_current"
NUMBER_W = "number.synthetic_power"
SELECT = "select.synthetic_mode"

CURRENT = {
    "ev_control_enabled": True,
    "ev_control_stage": "live",
    "ev_charge_switch_entity": SWITCH,
    "ev_current_number_entity": NUMBER_A,
}
POWER = {
    "ev_control_enabled": True,
    "ev_control_stage": "live",
    "ev_power_number_entity": NUMBER_W,
}
SWITCH_ONLY = {
    "ev_control_enabled": True,
    "ev_control_stage": "live",
    "ev_charge_switch_entity": SWITCH,
}


def _intent(amps: float = 10.0, on: bool = True) -> EvIntent:
    return EvIntent(on, amps * 690.0, amps, NOW)


def _hass(states: dict[str, str] | None = None) -> MagicMock:
    """A hass whose services echo into the states, like a charger that obeys."""
    live = dict(states or {})

    async def call(domain, service, data, **_):
        entity = data["entity_id"]
        if service == "set_value":
            live[entity] = str(data["value"])
        elif service == "select_option":
            live[entity] = data["option"]
        else:
            live[entity] = "on" if service == "turn_on" else "off"

    hass = MagicMock()
    hass.services.async_call = AsyncMock(side_effect=call)
    hass.states.get = lambda eid: (
        SimpleNamespace(state=live[eid]) if eid in live else None
    )
    return hass


@pytest.fixture(autouse=True)
def _release(monkeypatch):
    monkeypatch.setattr(ev_adapter, "RETRY_INTERVAL_S", 0.0)


def _write(hass, options, intent=None, state=None, *, now=NOW, **kw):
    state = state if state is not None else EvAdapterState()
    kw.setdefault("control_mode", "active")
    result = asyncio.run(
        async_write_ev(
            hass,
            ev_capabilities(options),
            _intent() if intent is None else intent,
            state,
            options=options,
            now=now,
            **kw,
        )
    )
    return result, state


def _calls(hass):
    return [c.args[:3] for c in hass.services.async_call.call_args_list]


@pytest.mark.parametrize("gate", ["option", "mode", "owner"])
def test_any_closed_gate_makes_no_call(monkeypatch, gate):
    options = dict(CURRENT)
    kw: dict = {}
    if gate == "option":
        options["ev_control_enabled"] = False
    elif gate == "mode":
        kw["control_mode"] = "dry_run"
    else:
        kw["owner_state"] = "manual"
    hass = _hass()
    result, state = _write(hass, options, **kw)
    assert result.status == "skipped"
    hass.services.async_call.assert_not_called()
    assert state.last_on is None


def test_current_charger_sets_the_number_then_starts():
    hass = _hass()
    result, state = _write(hass, CURRENT)
    assert result.status == "written"
    assert _calls(hass) == [
        ("number", "set_value", {"entity_id": NUMBER_A, "value": 10.0}),
        ("switch", "turn_on", {"entity_id": SWITCH}),
    ]
    assert (state.last_value, state.last_on) == (10.0, True)


def test_current_is_clamped_to_the_max_current_option():
    hass = _hass()
    _write(hass, {**CURRENT, "ev_max_current_a": 8}, _intent(20.0))
    assert _calls(hass)[0][2]["value"] == 8.0


def test_power_charger_sets_watts():
    hass = _hass()
    result, _ = _write(hass, POWER, _intent(10.0))
    assert result.status == "written"
    assert _calls(hass) == [
        ("number", "set_value", {"entity_id": NUMBER_W, "value": 6900.0})
    ]


def test_power_charger_off_without_switch_writes_zero():
    hass = _hass({NUMBER_W: "6900"})
    state = EvAdapterState(last_value=6900.0, last_on=True, written_at=NOW)
    later = NOW + timedelta(hours=1)
    _write(hass, POWER, _intent(0.0, on=False), state, now=later)
    assert _calls(hass)[0][2] == {"entity_id": NUMBER_W, "value": 0.0}


def test_switch_only_charger_turns_on_and_off():
    hass = _hass({SWITCH: "on"})
    _, state = _write(hass, SWITCH_ONLY)
    assert _calls(hass) == [("switch", "turn_on", {"entity_id": SWITCH})]
    later = NOW + timedelta(hours=1)
    _write(hass, SWITCH_ONLY, _intent(0.0, on=False), state, now=later)
    assert _calls(hass)[-1] == ("switch", "turn_off", {"entity_id": SWITCH})


def test_select_only_charger_uses_the_configured_options():
    hass = _hass()
    options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_mode_select_entity": SELECT,
        "ev_mode_select_on_option": "Charge",
        "ev_mode_select_off_option": "Stop",
    }
    _write(hass, options)
    assert _calls(hass) == [
        ("select", "select_option", {"entity_id": SELECT, "option": "Charge"})
    ]


def test_select_without_option_names_is_invalid():
    hass = _hass()
    options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_mode_select_entity": SELECT,
    }
    result, _ = _write(hass, options)
    assert result.status == "invalid"
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    "options",
    [
        {**POWER, "ev_power_number_entity": "sensor.synthetic_power"},
        {**SWITCH_ONLY, "ev_charge_switch_entity": "light.synthetic"},
    ],
)
def test_wrong_entity_domain_is_refused_before_any_call(options):
    hass = _hass()
    result, state = _write(hass, options)
    assert (result.status, result.detail) == ("invalid", "wrong_domain")
    hass.services.async_call.assert_not_called()
    assert state.last_on is None


def test_no_configured_entity_is_invalid():
    hass = _hass()
    result, _ = _write(hass, {"ev_control_enabled": True, "ev_control_stage": "live"})
    assert (result.status, result.detail) == ("invalid", "no_control")
    hass.services.async_call.assert_not_called()


def test_identical_intent_does_not_write_again():
    hass = _hass({NUMBER_A: "10.0"})
    _, state = _write(hass, CURRENT)
    hass.services.async_call.reset_mock()
    result, _ = _write(hass, CURRENT, state=state, now=NOW + timedelta(minutes=15))
    assert result.status == "unchanged"
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize("conflict", ["unplanned_charging", "external_override"])
def test_a_reported_conflict_prevents_a_write(conflict):
    hass = _hass()
    result, state = _write(hass, CURRENT, conflict=conflict)
    assert (result.status, result.detail) == ("skipped", "conflict")
    hass.services.async_call.assert_not_called()
    assert state.last_on is None


def test_external_change_blocks_writes_for_four_hours():
    hass = _hass({NUMBER_A: "10.0"})
    _, state = _write(hass, CURRENT)
    hass.services.async_call.reset_mock()
    hass.states.get = lambda eid: SimpleNamespace(state="16.0")
    t1 = NOW + timedelta(minutes=15)
    result, _ = _write(hass, CURRENT, _intent(12.0), state, now=t1)
    assert (result.status, result.detail) == ("skipped", "yield_external")
    assert state.ownership.yield_until == t1 + EV_YIELD_FOR
    inside = t1 + EV_YIELD_FOR - timedelta(minutes=1)
    result, _ = _write(hass, CURRENT, _intent(12.0), state, now=inside)
    assert result.detail == "yield_external"
    hass.services.async_call.assert_not_called()
    after = t1 + EV_YIELD_FOR
    hass = _hass({NUMBER_A: "10.0", SWITCH: "on"})
    result, _ = _write(hass, CURRENT, _intent(12.0), state, now=after)
    assert result.status == "written"


@pytest.mark.parametrize("raw", ["unavailable", "unknown", "abc", "nan"])
def test_unreadable_read_back_fails_closed(raw):
    hass = _hass({NUMBER_A: "10.0"})
    _, state = _write(hass, CURRENT)
    hass.services.async_call.reset_mock()
    hass.states.get = lambda eid: SimpleNamespace(state=raw)
    result, _ = _write(
        hass, CURRENT, _intent(12.0), state, now=NOW + timedelta(minutes=15)
    )
    assert (result.status, result.detail) == ("skipped", "read_failed")
    hass.services.async_call.assert_not_called()


def test_missing_entity_state_fails_closed():
    hass = _hass()
    state = EvAdapterState(last_value=10.0, last_on=True, written_at=NOW)
    result, _ = _write(
        hass, CURRENT, _intent(12.0), state, now=NOW + timedelta(hours=1)
    )
    assert result.detail == "read_failed"


def test_min_on_and_min_off_hold():
    hass = _hass({SWITCH: "on"})
    _, state = _write(hass, SWITCH_ONLY)
    hass.services.async_call.reset_mock()
    soon = NOW + timedelta(seconds=60)
    result, _ = _write(hass, SWITCH_ONLY, _intent(0.0, on=False), state, now=soon)
    assert result.detail == "cooldown"
    later = NOW + timedelta(seconds=400)
    result, state = _write(hass, SWITCH_ONLY, _intent(0.0, on=False), state, now=later)
    assert result.status == "written"
    hass.states.get = lambda eid: SimpleNamespace(state="off")
    result, _ = _write(
        hass, SWITCH_ONLY, state=state, now=later + timedelta(seconds=30)
    )
    assert result.detail == "cooldown"


def test_off_intent_before_any_write_sends_nothing():
    hass = _hass()
    result, _ = _write(hass, CURRENT, _intent(0.0, on=False))
    assert (result.status, result.detail) == ("unchanged", "never_written")
    hass.services.async_call.assert_not_called()


def test_failed_and_timed_out_calls_are_recorded_and_not_retried(monkeypatch):
    hass = _hass()
    hass.services.async_call = AsyncMock(side_effect=ValueError)
    result, state = _write(hass, POWER)
    assert (result.status, result.detail) == ("failed", "ValueError")
    assert hass.services.async_call.await_count == 1
    assert state.last_on is None

    async def slow(*a, **k):
        await asyncio.sleep(1)

    monkeypatch.setattr(ev_adapter, "WRITE_TIMEOUT_S", 0.01)
    hass.services.async_call = AsyncMock(side_effect=slow)
    result, _ = _write(hass, POWER)
    assert result.status == "timeout"


def test_own_context_is_passed():
    hass = _hass()
    registry = MagicMock()
    registry.new_context.return_value = "ctx"
    _write(hass, POWER, context_registry=registry)
    assert hass.services.async_call.call_args.kwargs["context"] == "ctx"


def test_single_dynamic_call_site_taking_values_from_the_table():
    tree = ast.parse(Path(ev_adapter.__file__).read_text(encoding="utf-8"))
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "async_call"
    ]
    assert len(calls) == 1
    assert all(not isinstance(a, ast.Constant) for a in calls[0].args[:2])
    assert {d for d, _, _ in ev_adapter._SERVICES.values()} == {
        "switch",
        "number",
        "select",
    }


# -- runner wiring ------------------------------------------------------------


def _runner(intent):
    from custom_components.alpha_ems_manager import ems_runner

    runner = ems_runner.ShadowRunner()
    runner.ev_plan = ems_runner.EvDevicePlan(intent, 0.0, 0.0, None, 1)
    return runner


def _coordinator(options, hass, mode="active"):
    return SimpleNamespace(
        hass=hass,
        entry=SimpleNamespace(data={}, options=options),
        control_mode=mode,
        own_contexts=None,
    )


def test_runner_uses_the_generic_adapter_when_entities_are_configured():
    hass = _hass()
    runner = _runner(_intent(10.0))
    asyncio.run(runner._write_ev(_coordinator(CURRENT, hass)))
    assert [c[:2] for c in _calls(hass)] == [
        ("number", "set_value"),
        ("switch", "turn_on"),
    ]
    assert runner.ev_adapter.last_on is True
    assert runner.ev_plan.conflict == "none"


def test_runner_reports_a_conflict_in_the_shadow_and_does_not_write():
    # Charging at 3 kW while the plan says 0 kW: unplanned charging.
    options = {**CURRENT, "ev_power_entity": "sensor.synthetic_ev_power"}
    hass = _hass()
    hass.states.get = lambda eid: SimpleNamespace(
        state="3.0",
        last_changed=datetime.now(UTC),
        attributes={"unit_of_measurement": "kW"},
    )
    runner = _runner(_intent(10.0))
    asyncio.run(runner._write_ev(_coordinator(options, hass)))
    assert runner.ev_plan.conflict == "unplanned_charging"
    assert runner.ev_plan.diagnostics()["conflict"] == "unplanned_charging"
    hass.services.async_call.assert_not_called()


def test_runner_keeps_the_legacy_path_for_the_brand_device_option(monkeypatch):
    from custom_components.alpha_ems_manager import ems_runner

    spy = AsyncMock()
    monkeypatch.setattr(ems_runner, "async_write_ev_limit", spy)
    monkeypatch.setattr(ems_runner, "_ev_limit_now", lambda _c: 6.0)
    options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_charger_device": "synthetic",
    }
    asyncio.run(_runner(_intent(10.0))._write_ev(_coordinator(options, _hass())))
    spy.assert_awaited_once()


def test_a_mismatch_on_read_back_retries_once_then_falls_back():
    hass = _hass({NUMBER_A: "6.0", SWITCH: "off"})
    live = hass.states.get
    hass.services.async_call = AsyncMock()  # the charger ignores every write
    result, state = _write(hass, CURRENT)
    assert (result.status, result.detail) == ("fallback", "verify_failed")
    # set_value + turn_on, then the one retry of both
    assert [c[1] for c in _calls(hass)] == ["set_value", "turn_on"] * 2
    assert state.last_on is None and state.last_value is None
    assert live(NUMBER_A).state == "6.0"


def test_a_retry_that_lands_is_written():
    hass = _hass({NUMBER_A: "6.0", SWITCH: "off"})
    obey = hass.services.async_call.side_effect
    seen = []

    async def flaky(domain, service, data, **kw):
        seen.append(service)
        if len(seen) > 2:  # the first attempt (two services) is ignored
            await obey(domain, service, data, **kw)

    hass.services.async_call = AsyncMock(side_effect=flaky)
    result, state = _write(hass, CURRENT)
    assert result.status == "written"
    assert len(seen) == 4 and state.last_value == 10.0


def test_the_written_value_is_clamped_by_the_shared_layer():
    hass = _hass({NUMBER_A: "6.0", SWITCH: "off"})
    result, _ = _write(hass, {**CURRENT, "ev_max_current_a": 8}, _intent(20.0))
    assert result.status == "written"
    assert _calls(hass)[0][2]["value"] == 8.0


@pytest.mark.parametrize(
    ("mode", "code"),
    [("trial", "mode_trial"), ("off", "mode_off"), ("shadow", "mode_trial")],
)
def test_trial_and_off_write_nothing_and_return_a_blocker_code(mode, code):
    hass = _hass()
    result, _ = _write(hass, CURRENT, control_mode=mode)
    assert (result.status, result.detail) == ("skipped", code)
    hass.services.async_call.assert_not_called()


def test_no_permit_writes_nothing_and_returns_not_permitted():
    hass = _hass()
    result, _ = _write(hass, {**CURRENT, "ev_control_enabled": False})
    assert (result.status, result.detail) == ("skipped", "not_permitted")
    hass.services.async_call.assert_not_called()


def test_a_manual_change_yields_and_nothing_more_is_written():
    hass = _hass({NUMBER_A: "6.0", SWITCH: "off"})
    _, state = _write(hass, CURRENT)
    hass.services.async_call.reset_mock()
    hass.states.get = lambda eid: SimpleNamespace(state="16.0")  # a user's change
    result, _ = _write(
        hass, CURRENT, _intent(12.0), state, now=NOW + timedelta(minutes=15)
    )
    assert (result.status, result.detail) == ("skipped", "yield_external")
    hass.services.async_call.assert_not_called()


# -- fake charger end to end (real hass, tests/fakes) --------------------------


async def _fake_write(hass, ev, options, state, intent, now):
    return await async_write_ev(
        hass,
        ev_capabilities(options),
        intent,
        state,
        options=options,
        control_mode="active",
        now=now,
    )


def _fake_options(ev):
    return {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_charge_switch_entity": ev.switch,
        "ev_current_number_entity": ev.current,
    }


async def test_fake_charger_receives_the_limit_and_changes_state(hass):
    from tests.fakes import FakeEvCharger

    ev = FakeEvCharger(hass)
    state = EvAdapterState()
    result = await _fake_write(hass, ev, _fake_options(ev), state, _intent(12.0), NOW)
    assert result.status == "written"
    assert float(hass.states.get(ev.current).state) == 12.0
    assert hass.states.get(ev.switch).state == "on"
    assert ev.calls_for("number", "set_value") == [
        {"entity_id": ev.current, "value": 12.0}
    ]


async def test_fake_charger_that_ignores_writes_falls_back(hass, monkeypatch):
    from tests.fakes import FakeEvCharger

    monkeypatch.setattr(ev_adapter, "RETRY_INTERVAL_S", 0.0)
    ev = FakeEvCharger(hass)
    ev.ignore_writes = True
    state = EvAdapterState()
    result = await _fake_write(hass, ev, _fake_options(ev), state, _intent(12.0), NOW)
    assert (result.status, result.detail) == ("fallback", "verify_failed")
    assert len(ev.calls_for("number", "set_value")) == 2  # the write and one retry
    assert state.last_on is None


async def test_fake_charger_manual_change_yields(hass):
    from tests.fakes import FakeEvCharger

    ev = FakeEvCharger(hass)
    options = _fake_options(ev)
    state = EvAdapterState()
    await _fake_write(hass, ev, options, state, _intent(12.0), NOW)
    ev.manual_change(ev.current, 20.0)
    ev.calls.clear()
    later = NOW + timedelta(minutes=15)
    result = await _fake_write(hass, ev, options, state, _intent(8.0), later)
    assert (result.status, result.detail) == ("skipped", "yield_external")
    assert ev.calls == []


# -- unified permit key (permit_ev, legacy ev_control_enabled fallback) ----------


def test_ev_permit_reads_the_legacy_key_when_permit_ev_is_absent():
    assert ev_adapter.ev_permit({"ev_control_enabled": True}) is True
    assert ev_adapter.ev_permit({"ev_control_enabled": False}) is False
    assert ev_adapter.ev_permit({}) is False


@pytest.mark.parametrize(
    ("permit_ev", "legacy"),
    [(True, False), (False, True), (True, True), (False, False)],
)
def test_ev_permit_prefers_permit_ev_when_both_keys_are_present(permit_ev, legacy):
    options = {"permit_ev": permit_ev, "ev_control_enabled": legacy}
    assert ev_adapter.ev_permit(options) is permit_ev


def test_adapter_live_path_permit_ev_false_beats_legacy_true_zero_calls():
    hass = _hass()
    result, _ = _write(hass, {**CURRENT, "permit_ev": False})
    assert (result.status, result.detail) == ("skipped", "not_permitted")
    hass.services.async_call.assert_not_called()


def test_adapter_live_path_permit_ev_true_alone_writes():
    hass = _hass()
    options = {k: v for k, v in CURRENT.items() if k != "ev_control_enabled"}
    result, _ = _write(hass, {**options, "permit_ev": True})
    assert result.detail != "not_permitted"
    assert _calls(hass)


# -- unload: best effort, never blocks ----------------------------------------


@pytest.mark.parametrize("failure", ["raises", "hangs"])
async def test_unload_clear_failure_does_not_block_unload(
    hass, setup_integration, monkeypatch, failure
):
    import asyncio

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.const import RELOAD_TOKEN_DATA_KEY

    from .test_ev_write_site import run_real_unload

    async def handler(call):
        if failure == "raises":
            raise RuntimeError("service down")
        await asyncio.sleep(30)

    monkeypatch.setattr(ems_runner, "EV_UNLOAD_CLEAR_TIMEOUT_S", 0.05)
    calls, _, result = await run_real_unload(
        hass, setup_integration, monkeypatch, handler=handler
    )
    assert result is True
    assert len(calls) == 1
    # A later step of the unload still ran.
    assert setup_integration.entry_id in hass.data[RELOAD_TOKEN_DATA_KEY]


@pytest.mark.parametrize("failure", [False, True])
async def test_unload_clear_for_disabled_entry(
    hass, setup_integration, monkeypatch, failure
):
    from homeassistant.config_entries import ConfigEntryState

    from .test_ev_write_site import run_real_unload

    async def handler(call):
        raise RuntimeError("service down")

    calls, _, _ = await run_real_unload(
        hass,
        setup_integration,
        monkeypatch,
        handler=handler if failure else None,
        disable=True,
    )
    await hass.async_block_till_done()
    assert setup_integration.state is ConfigEntryState.NOT_LOADED
    assert len(calls) == 1
    assert calls[0]["current"] == 0.0


# -- A session that is already running: left running, then adopted -----------


def _running_session(limit_a: float = 6.0):
    """Runner, coordinator and hass of a live Easee charger at ``limit_a``."""
    from .test_ev_write_site import _coordinator as site_coordinator
    from .test_ev_write_site import _options as site_options

    coord = site_coordinator(site_options(), "active")
    # The charger obeys writes; before any write it holds ``limit_a``.
    coord.hass.limit = limit_a
    runner = ems_runner.ShadowRunner()
    runner._ev_charging = True
    return runner, coord


def _plan(runner, amps: float, on: bool = True) -> None:
    runner.ev_plan = ems_runner.EvDevicePlan(_intent(amps, on), 2.0, 2000.0, None, 1)


def test_running_session_is_left_running(monkeypatch):
    runner, coord = _running_session(6.0)
    _plan(runner, 6.0)
    for _ in range(3):
        asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.last_written is None
    assert runner.ev_write.last_result.detail == "session_left_running"
    assert runner.ev_write.session_decision == "left_running"
    assert runner.ev_write.session_since is not None


def test_running_session_with_unreadable_limit_is_left_running():
    runner, coord = _running_session(6.0)
    coord.hass.states.get = lambda eid: None
    _plan(runner, 10.0)
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.session_decision == "left_running"


def test_running_session_with_an_off_plan_is_left_running():
    runner, coord = _running_session(6.0)
    _plan(runner, 0.0, on=False)
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.session_decision == "left_running"


def test_running_session_is_adopted_on_first_write():
    runner, coord = _running_session(6.0)
    _plan(runner, 6.0)
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.session_decision == "left_running"
    since = runner.ev_write.session_since
    _plan(runner, 10.0)
    asyncio.run(runner._write_ev(coord))
    assert coord.hass.services.async_call.await_count == 1
    assert runner.ev_write.last_written == 10.0
    assert runner.ev_write.last_result.status == "written"
    assert runner.ev_write.last_result.detail == "session_adopted"
    assert runner.ev_write.session_decision == "adopted"
    assert runner.ev_write.session_since >= since
    # The next cycle neither writes again nor turns it back into left_running.
    asyncio.run(runner._write_ev(coord))
    assert coord.hass.services.async_call.await_count == 1
    assert runner.ev_write.session_decision == "adopted"


def test_blocked_write_does_not_adopt():
    runner, coord = _running_session(6.0)
    coord.control_mode = "trial"  # the ownership gate refuses the write
    _plan(runner, 10.0)
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.ev_write.session_decision == "left_running"


def test_own_session_is_not_adopted():
    runner, coord = _running_session(6.0)
    runner._ev_charging = False
    _plan(runner, 10.0)
    asyncio.run(runner._write_ev(coord))  # the EMS starts the session itself
    assert coord.hass.services.async_call.await_count == 1
    runner._ev_charging = True
    _plan(runner, 12.0)
    asyncio.run(runner._write_ev(coord))
    assert coord.hass.services.async_call.await_count == 2
    assert runner.ev_write.session_decision == "none"
    assert runner.ev_write.session_since is None


def test_session_decision_resets_when_the_session_ends():
    runner, coord = _running_session(6.0)
    _plan(runner, 6.0)
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.session_decision == "left_running"
    runner._ev_charging = False
    asyncio.run(runner._write_ev(coord))
    assert runner.ev_write.session_decision == "none"
    assert runner.ev_write.session_since is None


def test_running_session_on_the_generic_adapter_is_left_running():
    hass = _hass()
    runner = _runner(_intent(10.0))
    runner._ev_charging = True
    coord = _coordinator(CURRENT, hass)
    coord.hass.states.get = lambda eid: None
    asyncio.run(runner._write_ev(coord))
    assert _calls(hass) == []
    assert runner.ev_write.session_decision == "left_running"


def test_intent_off_after_the_target_stops_a_charging_car_once():
    hass = _hass({SWITCH: "on"})
    _, state = _write(hass, SWITCH_ONLY)
    hass.services.async_call.reset_mock()
    later = NOW + timedelta(seconds=400)
    off = _intent(0.0, on=False)
    result, state = _write(hass, SWITCH_ONLY, off, state, now=later)
    assert result.status == "written"
    assert _calls(hass) == [("switch", "turn_off", {"entity_id": SWITCH})]
    hass.services.async_call.reset_mock()
    again = later + timedelta(seconds=400)
    result, _ = _write(hass, SWITCH_ONLY, off, state, now=again)
    assert result.status == "unchanged"
    hass.services.async_call.assert_not_called()
