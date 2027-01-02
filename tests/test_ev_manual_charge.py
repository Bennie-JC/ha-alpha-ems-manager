"""The manual EV charge-now switch writes the Easee limit, even in shadow (#4038)."""

from __future__ import annotations

import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import EV_WRITE_TIME_TO_LIVE_MINUTES
from custom_components.alpha_ems_manager.easee_write import (
    EvWriteState,
    async_write_ev_limit,
)
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent

from .test_ev_write_site import DEVICE, READBACK, _coordinator, _options

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
PKG = Path(ems_runner.__file__).parent


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    monkeypatch.setattr(ems_runner, "datetime", _FrozenDatetime)


def _shadow_options(**extra):
    opts = _options(permit_ev=True, ev_max_current_a=13, **extra)
    opts.pop("ev_control_stage")  # default: shadow
    return opts


def _setup(monkeypatch, *, connected=True, on=True, options=None, mode="active"):
    coord = _coordinator(options if options is not None else _shadow_options(), mode)
    coord.ev_charge_now = on
    state = {"connected": connected}
    monkeypatch.setattr(
        ems_runner,
        "read_ev_state",
        lambda *a, **k: SimpleNamespace(connected=state["connected"]),
    )
    return coord, ems_runner.ShadowRunner(), state


def _cycle(runner, coord):
    asyncio.run(runner._write_ev(coord))


def _calls(coord):
    return coord.hass.services.async_call.await_args_list


def _auto_plan(runner):
    runner.ev_plan = ems_runner.EvDevicePlan(
        EvIntent(True, 9000.0, 11.0, NOW), 2.0, 2000.0, None, 1
    )


def test_ac1_on_writes_max_current_in_shadow_without_plan(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    assert runner.ev_plan is None
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1
    body = _calls(coord)[0].args[2]
    assert body["current"] == 13.0 and "time_to_live" in body
    assert runner.ev_write.last_result.status == "written"


def test_ac2_automatic_plan_stays_shadow(monkeypatch):
    coord, runner, _ = _setup(monkeypatch, on=False)
    _auto_plan(runner)
    _cycle(runner, coord)
    assert _calls(coord) == []
    result = runner.ev_write.last_result
    assert (result.status, result.detail) == ("skipped", "ev_shadow")
    assert runner.write_attempts_blocked == 1
    res = asyncio.run(
        async_write_ev_limit(
            coord.hass,
            EvIntent(True, 1.0, 13.0, NOW),
            _shadow_options(),
            control_mode="active",
            state=EvWriteState(),
            read_limit=AsyncMock(return_value=6.0),
            now=NOW,
            manual=False,
        )
    )
    assert res.detail == "ev_shadow"


def test_ac3_running_session_is_adopted_by_manual_only(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    runner._ev_charging = True
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1
    assert runner.ev_write.session_decision == "adopted"
    # Automatic path with the same state: left running.
    coord2, runner2, _ = _setup(monkeypatch, on=False)
    runner2._ev_charging = True
    _auto_plan(runner2)
    coord2.hass.limit = 11.0
    opts = {**_shadow_options(), "ev_control_stage": "live"}
    coord2.entry.options = opts
    _cycle(runner2, coord2)
    assert _calls(coord2) == []
    assert runner2.ev_write.last_result.detail == "session_left_running"


@pytest.mark.parametrize(
    ("mode", "extra", "owner", "code"),
    [
        ("off", {}, None, None),
        ("active", {"permit_ev": False}, None, None),
        ("active", {}, "manual", None),
        ("active", {"ev_charger_device": ""}, None, "no_device"),
    ],
)
def test_ac4_other_gates_still_block_and_switch_stays_on(
    monkeypatch, mode, extra, owner, code
):
    opts = {**_shadow_options(), **extra}
    coord, runner, _ = _setup(monkeypatch, options=opts, mode=mode)
    if owner:
        coord.battery_owner = SimpleNamespace(state=owner)
    _cycle(runner, coord)
    assert _calls(coord) == []
    assert coord.ev_charge_now is True
    result = runner.ev_write.last_result
    assert result.detail and result.detail != "ev_shadow"
    if code:
        assert result.detail == code


def test_ac5_generic_adapter_is_unsupported(monkeypatch):
    opts = {**_shadow_options(), "ev_start_stop_switch": "switch.x"}
    monkeypatch.setattr(ems_runner, "choose_control", lambda caps: "switch")
    coord, runner, _ = _setup(monkeypatch, options=opts)
    _cycle(runner, coord)
    assert _calls(coord) == []
    assert runner.ev_write.last_result.detail == "manual_unsupported"


@pytest.mark.parametrize("connected", [None, False])
def test_ac5_unresolved_or_disconnected_cable_sends_nothing(monkeypatch, connected):
    coord, runner, _ = _setup(monkeypatch, connected=connected)
    _cycle(runner, coord)
    assert _calls(coord) == []
    assert runner.ev_write.last_result.detail == "ev_not_connected"
    assert coord.ev_charge_now is True


def _unreadable(coord):
    orig = coord.hass.states.get
    coord.hass.states.get = lambda eid: (
        None if eid in (READBACK, "sensor.synthetic_charger") else orig(eid)
    )


def test_ac6_first_write_goes_through_unreadable_limit(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    _unreadable(coord)
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1


def test_ac6_on_with_held_limit_unreadable_sends_nothing(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    _cycle(runner, coord)
    _unreadable(coord)
    runner.ev_write.written_at = NOW - timedelta(
        minutes=EV_WRITE_TIME_TO_LIVE_MINUTES * 0.6
    )
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1
    assert runner.ev_write.last_result.detail == "read_failed"
    assert coord.ev_charge_now is True


def test_ac6_off_unreadable_retries_stop(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    _cycle(runner, coord)
    coord.ev_charge_now = False
    orig = coord.hass.states.get
    _unreadable(coord)
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1
    assert runner.ev_write.last_result.detail == "read_failed"
    assert runner._ev_manual_stop_pending is True
    coord.hass.states.get = orig
    _cycle(runner, coord)
    assert len(_calls(coord)) == 2 and _calls(coord)[1].args[2]["current"] == 0.0
    assert runner._ev_manual_stop_pending is False
    _cycle(runner, coord)
    assert len(_calls(coord)) == 2


@pytest.mark.parametrize("planning", [True, False])
def test_ac7_user_off_writes_zero_with_or_without_planning(monkeypatch, planning):
    opts = {**_shadow_options(), "ev_planning_enabled": planning}
    coord, runner, _ = _setup(monkeypatch, options=opts)
    _cycle(runner, coord)
    coord.ev_charge_now = False
    _cycle(runner, coord)
    assert _calls(coord)[-1].args[2]["current"] == 0.0
    assert len(_calls(coord)) == 2


@pytest.mark.parametrize("planning", [True, False])
def test_ac7_unplug_while_active_stops_and_switch_goes_off(monkeypatch, planning):
    opts = {**_shadow_options(), "ev_planning_enabled": planning}
    coord, runner, state = _setup(monkeypatch, options=opts)
    _cycle(runner, coord)
    state["connected"] = False
    _cycle(runner, coord)
    assert _calls(coord)[-1].args[2]["current"] == 0.0
    assert coord.ev_charge_now is False
    assert runner.ev_write.last_result.detail == "ev_unplugged"


def test_ac7_planning_on_target_reached_clear_writes_zero(monkeypatch):
    # _with_ev clears the flag at target reached; the manual branch then stops.
    coord, runner, _ = _setup(monkeypatch)
    _cycle(runner, coord)
    coord.ev_charge_now = False  # what the _with_ev target-reached clear does
    assert runner.ev_plan is None
    _cycle(runner, coord)
    assert _calls(coord)[-1].args[2]["current"] == 0.0


def test_ac7_unresolved_cable_does_not_stop(monkeypatch):
    coord, runner, state = _setup(monkeypatch)
    _cycle(runner, coord)
    state["connected"] = None
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1 and coord.ev_charge_now is True


def test_ac8_off_with_nothing_written_sends_nothing(monkeypatch):
    coord, runner, _ = _setup(monkeypatch, on=False)
    runner._ev_manual_stop_pending = True
    _cycle(runner, coord)
    assert _calls(coord) == []
    assert runner.ev_write.last_result.detail == "never_written"
    assert runner._ev_manual_stop_pending is False


def test_ac8_off_while_yielding_sends_nothing(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    _cycle(runner, coord)
    coord.hass.limit = 9.0  # someone else changed the limit
    coord.ev_charge_now = False
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1
    assert runner.ev_write.last_result.detail == "yield_external"
    assert coord.ev_charge_now is False


@pytest.mark.parametrize("exc", [RuntimeError("boom"), TimeoutError()])
def test_ac9_failing_stop_write_is_retried(monkeypatch, exc):
    coord, runner, _ = _setup(monkeypatch)
    _cycle(runner, coord)
    coord.ev_charge_now = False
    ok = coord.hass.services.async_call.side_effect

    async def broken(*a, **k):
        raise exc

    coord.hass.services.async_call.side_effect = broken
    _cycle(runner, coord)
    assert coord.ev_charge_now is False
    assert runner.ev_write.last_result.status in ("failed", "timeout")
    assert runner._ev_manual_stop_pending is True
    coord.hass.services.async_call.side_effect = ok
    _cycle(runner, coord)
    assert runner.ev_write.last_result.status == "written"
    assert runner._ev_manual_stop_pending is False


def test_ac10_renews_after_half_the_ttl(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    _cycle(runner, coord)
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1
    runner.ev_write.written_at = NOW - timedelta(
        minutes=EV_WRITE_TIME_TO_LIVE_MINUTES * 0.6
    )
    _cycle(runner, coord)
    assert len(_calls(coord)) == 2 and _calls(coord)[1].args[2]["current"] == 13.0


@pytest.mark.parametrize("planning", [True, False])
def test_ac10_restored_on_connected_writes_first_cycle(monkeypatch, planning):
    opts = {**_shadow_options(), "ev_planning_enabled": planning}
    coord, runner, _ = _setup(monkeypatch, options=opts)
    coord.ev_charge_now_restored = True
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1


@pytest.mark.parametrize("planning", [True, False])
def test_ac10_restored_on_unplugged_writes_nothing_and_ends_off(monkeypatch, planning):
    opts = {**_shadow_options(), "ev_planning_enabled": planning}
    coord, runner, _ = _setup(monkeypatch, options=opts, connected=False)
    coord.ev_charge_now_restored = True
    if planning:
        coord.ev_charge_now = False  # the _with_ev unplug clear
    _cycle(runner, coord)
    assert _calls(coord) == []
    assert coord.ev_charge_now is False


def test_outage_suppression_call_site_is_unchanged():
    src = (PKG / "ems_runner.py").read_text("utf-8")
    assert "await self._write_ev(coordinator)" in src


def test_ac11_manual_true_has_exactly_one_call_site():
    assert _manual_sites_in(PKG) == [("ems_runner.py", "_write_ev_manual_call")]


def _manual_sites_in(root: Path):
    sites = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and any(
                    k.arg == "manual"
                    and isinstance(k.value, ast.Constant)
                    and k.value.value is True
                    for k in node.keywords
                ):
                    sites.append((path.relative_to(root).as_posix(), fn.name))
    return sites


def test_ac11_scan_detects_an_injected_second_caller(tmp_path):
    (tmp_path / "evil.py").write_text(
        "async def go(h):\n    await async_write_ev_limit(h, manual=True)\n"
    )
    assert _manual_sites_in(tmp_path) == [("evil.py", "go")]


# -- through the real runner cycle (ShadowRunner.async_run) --------------------
def _cycle_coord(
    *, planning: bool, plug: str = "on", on: bool = True, solver_fails=False, **extra
):
    """A real coordinator whose ``async_run`` cycle reaches ``_write_ev``."""
    from .test_ems_ev_bridge import OPTS as BRIDGE_OPTS
    from .test_ems_shadow_runner import _coordinator

    def solver(problem, seconds):
        if solver_fails:
            raise RuntimeError("no plan")
        return SimpleNamespace(steps=problem.steps, loads={})

    coord = _coordinator(solver)
    word = {"plug": plug, "limit": None}

    def get(eid):
        if eid == "binary_sensor.stub_charger":
            return SimpleNamespace(state=word["plug"], attributes={})
        if eid == READBACK:
            limit = 6.0 if word["limit"] is None else word["limit"]
            return SimpleNamespace(state=str(limit), attributes={})
        return None

    async def charger(domain, service, data, **_):
        word["limit"] = data["current"]

    coord.hass.states = SimpleNamespace(get=get)
    calls = AsyncMock(side_effect=charger)
    coord.hass.services = SimpleNamespace(async_call=calls)
    options = {
        **BRIDGE_OPTS,
        "ev_planning_enabled": planning,
        "ev_charger_device": DEVICE,
        "permit_ev": True,
        "ev_max_current_a": 13,
        "ev_limit_readback_entity": READBACK,
        **extra,
    }
    coord.entry = SimpleNamespace(entry_id="e", data={}, options=options)
    coord.control_mode = "active"
    coord.own_contexts = None
    coord.battery_owner = None
    coord.ev_charge_now = on
    coord.ev_charge_now_restored = False
    return coord, word, calls


def _round(coord):
    from .test_ems_shadow_runner import NOW as RUN_NOW
    from .test_ems_shadow_runner import _view

    asyncio.run(coord.ems_shadow.async_run(coord, RUN_NOW, _view()))


def test_cycle_ac1_shadow_no_plan_planning_off_writes_13_amps_once():
    coord, _, calls = _cycle_coord(planning=False)
    _round(coord)
    assert coord.ems_shadow.ev_plan is None
    assert len(calls.await_args_list) == 1
    body = calls.await_args_list[0].args[2]
    assert body["current"] == 13.0 and body["time_to_live"]
    _round(coord)  # unchanged next cycle: no repeat write
    assert len(calls.await_args_list) == 1


def test_cycle_ac7a_unplug_with_planning_on_and_failed_plan_stops(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("plan failed")

    # A failed EV plan leaves ``ev_plan`` None while planning is on.
    monkeypatch.setattr(ems_runner.ShadowRunner, "_ev_device_plan", boom)
    coord, word, calls = _cycle_coord(planning=True)
    _round(coord)
    assert coord.ems_shadow.ev_plan is None
    assert [c.args[2]["current"] for c in calls.await_args_list] == [13.0]
    word["plug"] = "off"
    _round(coord)  # _with_ev clears the flag, the manual branch writes 0
    assert [c.args[2]["current"] for c in calls.await_args_list] == [13.0, 0.0]
    assert coord.ev_charge_now is False


def test_cycle_ac7a_target_reached_with_planning_on_stops():
    coord, _, calls = _cycle_coord(planning=True)
    _round(coord)
    assert [c.args[2]["current"] for c in calls.await_args_list] == [13.0]
    # The target is reached: nothing is left to charge (needs 0 kWh).
    coord.entry.options["ev_required_energy_kwh"] = 0.0
    _round(coord)
    assert coord.ev_charge_now is False
    assert [c.args[2]["current"] for c in calls.await_args_list] == [13.0, 0.0]


def test_cycle_ac10_restored_on_unplugged_planning_on_writes_nothing():
    coord, _, calls = _cycle_coord(planning=True, plug="off")
    coord.ev_charge_now_restored = True
    _round(coord)
    assert calls.await_args_list == []
    assert coord.ev_charge_now is False


def test_cycle_ac10_restored_on_unplugged_planning_off_writes_nothing():
    coord, _, calls = _cycle_coord(planning=False, plug="off")
    coord.ev_charge_now_restored = True
    _round(coord)
    assert calls.await_args_list == []
    assert coord.ev_charge_now is False


def test_cycle_ac10_restored_on_connected_writes_on_first_cycle():
    coord, _, calls = _cycle_coord(planning=True)
    coord.ev_charge_now_restored = True
    _round(coord)
    assert len(calls.await_args_list) == 1


def test_cycle_restored_on_with_unresolved_cable_still_stops_on_unplug():
    coord, word, calls = _cycle_coord(planning=False, plug="unavailable")
    coord.ev_charge_now_restored = True
    _round(coord)
    assert calls.await_args_list == [] and coord.ev_charge_now is True
    word["plug"] = "off"
    _round(coord)
    assert calls.await_args_list == [] and coord.ev_charge_now is False


def test_4434_ac4_flip_to_trial_while_active_makes_no_stop_write(monkeypatch):
    coord, runner, _ = _setup(monkeypatch)
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1 and runner._ev_manual_active is True
    coord.control_mode = "trial"
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1  # no limit-0 stop write
    assert coord.ev_charge_now is False
    assert runner._ev_manual_active is False
    assert runner._ev_manual_stop_pending is False
    assert runner.ev_takeover_failure == "mode_trial"


# -- no read-back source at all (#5735): the manual path needs no option -------


def _blind_setup(monkeypatch, status="awaiting_authorization"):
    from custom_components.alpha_ems_manager import easee_write

    from .test_ev_write_site import TRACKER, _nosource_coordinator, _nosource_options

    monkeypatch.setattr(easee_write, "read_easee_status", lambda h, o: status)
    opts = _nosource_options(permit_ev=True, ev_max_current_a=16)
    opts.pop("ev_control_stage")  # shadow: the manual path does not need live
    coord = _nosource_coordinator(opts)
    assert TRACKER in opts.values()
    coord.ev_charge_now = True
    monkeypatch.setattr(
        ems_runner, "read_ev_state", lambda *a, **k: SimpleNamespace(connected=True)
    )
    return coord, ems_runner.ShadowRunner()


def test_blind_charge_now_sends_one_start_then_one_16a_limit(monkeypatch):
    coord, runner = _blind_setup(monkeypatch)
    _cycle(runner, coord)
    calls = _calls(coord)
    assert [c.args[1] for c in calls] == ["action_command", "set_charger_dynamic_limit"]
    assert calls[0].args[2]["action_command"] == "start"
    assert calls[1].args[2]["current"] == 16.0
    assert calls[1].args[2]["time_to_live"] == 30
    assert runner.ev_write.last_result.status == "written"
    assert runner.ev_write.readback_none is True
    assert runner.ev_write.readback_matches_write is None
    assert runner.ev_write.last_written == 16.0
    assert runner.ev_takeover_failure is None


def test_blind_charge_now_renews_after_half_the_ttl(monkeypatch):
    coord, runner = _blind_setup(monkeypatch, status="charging")
    _cycle(runner, coord)
    _cycle(runner, coord)
    assert len(_calls(coord)) == 1
    runner.ev_write.written_at = NOW - timedelta(
        minutes=EV_WRITE_TIME_TO_LIVE_MINUTES * 0.6
    )
    _cycle(runner, coord)
    assert len(_calls(coord)) == 2 and _calls(coord)[1].args[2]["current"] == 16.0
