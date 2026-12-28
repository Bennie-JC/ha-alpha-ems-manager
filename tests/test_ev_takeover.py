"""EV charge now, part 2: resume a paused Easee charger and confirm charging (#4039)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.alpha_ems_manager import easee_status, ems_runner
from custom_components.alpha_ems_manager.easee_write import (
    EV_TAKEOVER_CONFIRM_S,
    EvWriteState,
    async_write_ev_limit,
)
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent

from .test_ems_shadow_runner import NOW as T0
from .test_ev_manual_charge import _cycle_coord
from .test_ev_write_site import READBACK

DEV = "device-xyz-7"
STATUS_ID = "sensor.charger_xyz_status"
POWER_ID = "sensor.synthetic_ev_power"
ev_readback = READBACK
CLOCK = {"now": T0}


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return CLOCK["now"]


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    CLOCK["now"] = T0
    monkeypatch.setattr(ems_runner, "datetime", _Clock)


def _entry(entity_id, *, device=DEV, platform="easee", key="status", domain="sensor"):
    return SimpleNamespace(
        entity_id=entity_id,
        device_id=device,
        platform=platform,
        translation_key=key,
        domain=domain,
    )


def _registry(monkeypatch, entries):
    monkeypatch.setattr(
        easee_status,
        "er",
        SimpleNamespace(
            async_get=lambda hass: None,
            async_entries_for_device=lambda reg, did: [
                e for e in entries if e.device_id == did
            ],
        ),
    )


def _world(monkeypatch, *, status="paused", power="0", entries=None, **extra):
    """A real coordinator cycle with a controllable charger status and power."""
    coord, _word, calls = _cycle_coord(
        planning=False, ev_charger_device=DEV, ev_power_entity=POWER_ID, **extra
    )
    live = {"status": status, "power": power}
    base_get = coord.hass.states.get

    def get(eid):
        if eid == STATUS_ID:
            return (
                None
                if live["status"] is None
                else SimpleNamespace(state=live["status"], attributes={})
            )
        if eid == POWER_ID:
            return SimpleNamespace(state=live["power"], attributes={})
        return base_get(eid)

    coord.hass.states = SimpleNamespace(get=get)
    limit_side_effect = calls.side_effect

    async def charger(domain, service, data, **kw):
        if service != "action_command":
            await limit_side_effect(domain, service, data, **kw)

    calls.side_effect = charger
    coord.hass.services.has_service = lambda d, s: True
    _registry(
        monkeypatch,
        [_entry(STATUS_ID), _entry("sensor.other", key="other")]
        if entries is None
        else entries,
    )
    return coord, live, calls


def _round(coord, at):
    CLOCK["now"] = at
    from .test_ems_shadow_runner import _view

    asyncio.run(coord.ems_shadow.async_run(coord, at, _view()))


def _sent(calls):
    return [(c.args[0], c.args[1], dict(c.args[2])) for c in calls.await_args_list]


def test_ac1_paused_resume_precedes_the_limit_with_the_device_id(monkeypatch):
    coord, _, calls = _world(monkeypatch)
    _round(coord, T0)
    sent = _sent(calls)
    assert [(d, s) for d, s, _ in sent] == [
        ("easee", "action_command"),
        ("easee", "set_charger_dynamic_limit"),
    ]
    assert sent[0][2] == {"device_id": DEV, "action_command": "resume"}
    assert sent[1][2]["device_id"] == DEV and sent[1][2]["current"] == 13.0


def test_awaiting_start_also_resumes(monkeypatch):
    coord, _, calls = _world(monkeypatch, status="awaiting_start")
    _round(coord, T0)
    assert next(s for _, s, _ in _sent(calls)) == "action_command"


def test_ac8_already_charging_sends_only_the_limit(monkeypatch):
    coord, _, calls = _world(monkeypatch, status="charging", power="5")
    _round(coord, T0)
    assert [s for _, s, _ in _sent(calls)] == ["set_charger_dynamic_limit"]


def test_unknown_status_at_switch_on_sends_no_resume(monkeypatch):
    coord, _, calls = _world(monkeypatch, status="unavailable")
    _round(coord, T0)
    assert [s for _, s, _ in _sent(calls)] == ["set_charger_dynamic_limit"]


def test_ac2_automatic_intent_in_shadow_never_resumes(monkeypatch):
    coord, _, calls = _world(monkeypatch)
    hass = coord.hass
    res = asyncio.run(
        async_write_ev_limit(
            hass,
            EvIntent(True, 9000.0, 13.0, T0),
            {**coord.entry.options},
            control_mode="active",
            state=EvWriteState(),
            read_limit=AsyncMock(return_value=6.0),
            now=T0,
            manual=False,
        )
    )
    assert res.detail == "ev_shadow"
    assert calls.await_count == 0


@pytest.mark.parametrize(
    ("mode", "extra", "owner"),
    [
        ("off", {}, None),
        ("active", {"permit_ev": False}, None),
        ("active", {}, "manual"),
        ("active", {"ev_charger_device": ""}, None),
    ],
)
def test_ac2_other_gates_block_resume_even_when_manual(monkeypatch, mode, extra, owner):
    coord, _, calls = _world(monkeypatch)
    coord.control_mode = mode
    coord.entry.options = {**coord.entry.options, **extra}
    if owner:
        coord.battery_owner = SimpleNamespace(state=owner)
    _round(coord, T0)
    assert calls.await_count == 0


def test_ac3_skipped_limit_write_sends_no_resume(monkeypatch):
    coord, live, calls = _world(monkeypatch, status="charging", power="5")
    _round(coord, T0)
    live["status"] = "paused"  # limit already written: UNCHANGED next cycle
    calls.reset_mock()
    _round(coord, T0 + timedelta(seconds=10))
    assert calls.await_count == 0


def test_ac3_read_failed_sends_no_resume(monkeypatch):
    coord, live, calls = _world(monkeypatch, status="charging", power="5")
    _round(coord, T0)
    live["status"] = "paused"
    calls.reset_mock()
    # The held limit can no longer be read back (renewal is due).
    coord.ems_shadow.ev_write.written_at = T0 - timedelta(minutes=20)
    get = coord.hass.states.get
    coord.hass.states = SimpleNamespace(
        get=lambda eid: None if eid == ev_readback else get(eid)
    )
    _round(coord, T0 + timedelta(seconds=10))
    assert coord.ems_shadow.ev_write.last_result.detail == "read_failed"
    assert calls.await_count == 0


def test_ac3_resume_ok_limit_fails_stops_with_takeover_failed(monkeypatch):
    coord, _, calls = _world(monkeypatch)
    real = calls.side_effect

    async def flaky(domain, service, data, **kw):
        if service == "set_charger_dynamic_limit" and data["current"] != 0:
            raise RuntimeError("boom")
        await real(domain, service, data, **kw)

    calls.side_effect = flaky
    _round(coord, T0)
    runner = coord.ems_shadow
    sent = _sent(calls)
    assert (
        sent[-1][1:]
        == (
            "set_charger_dynamic_limit",
            sent[-1][2],
        )
        and sent[-1][2]["current"] == 0.0
    )
    assert coord.ev_charge_now is False
    assert runner.ev_takeover_failure == "takeover_failed"
    assert runner.ev_write.last_result.detail == "takeover_failed"


def test_ac6_confirmed_at_299s_nothing_stopped(monkeypatch):
    coord, live, calls = _world(monkeypatch)
    _round(coord, T0)
    live.update(status="charging", power="6.5")
    calls.reset_mock()
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S - 1))
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1))
    assert coord.ev_charge_now is True
    assert calls.await_count == 0


def test_ac6_not_charging_at_301s_fails_and_switches_off(monkeypatch):
    coord, _, calls = _world(monkeypatch)
    _round(coord, T0)
    calls.reset_mock()
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S - 1))
    assert coord.ev_charge_now is True and calls.await_count == 0
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1))
    runner = coord.ems_shadow
    assert coord.ev_charge_now is False
    sent = _sent(calls)
    assert sent[-1][2]["current"] == 0.0
    assert runner.ev_takeover_failure == "takeover_failed"
    assert runner.ev_write.last_result.detail == "takeover_failed"


def test_charging_with_zero_power_is_not_confirmed(monkeypatch):
    coord, live, _ = _world(monkeypatch)
    _round(coord, T0)
    live.update(status="charging", power="0")
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1))
    assert coord.ev_charge_now is False


def test_ac7_status_unavailable_at_deadline(monkeypatch):
    coord, live, calls = _world(monkeypatch)
    _round(coord, T0)
    live["status"] = "unavailable"
    calls.reset_mock()
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1))
    runner = coord.ems_shadow
    assert coord.ev_charge_now is False
    assert _sent(calls)[-1][2]["current"] == 0.0
    assert runner.ev_takeover_failure == "status_unavailable"
    assert runner.ev_write.last_result.detail == "status_unavailable"


# -- the status helper (AC-5) -------------------------------------------------


def _hass(state):
    return SimpleNamespace(
        states=SimpleNamespace(
            get=lambda eid: None if state is None else SimpleNamespace(state=state)
        )
    )


def test_ac5_resolves_by_platform_device_and_translation_key(monkeypatch):
    _registry(
        monkeypatch,
        [
            _entry(STATUS_ID),
            _entry("sensor.second_charger_status", device="other-dev"),
            _entry("sensor.wrong_platform", platform="zha"),
            _entry("sensor.wrong_domain", domain="binary_sensor"),
        ],
    )
    assert (
        easee_status.read_easee_status(_hass("Paused"), {"ev_charger_device": DEV})
        == "paused"
    )


@pytest.mark.parametrize(
    "entries",
    [[], [_entry(STATUS_ID), _entry("sensor.dup_status")]],
    ids=["zero", "two"],
)
def test_ac5_zero_or_two_candidates_are_unavailable(monkeypatch, entries):
    _registry(monkeypatch, entries)
    assert (
        easee_status.read_easee_status(_hass("paused"), {"ev_charger_device": DEV})
        is None
    )


@pytest.mark.parametrize("state", ["unavailable", "unknown", None])
def test_ac5_unavailable_state(monkeypatch, state):
    _registry(monkeypatch, [_entry(STATUS_ID)])
    assert (
        easee_status.read_easee_status(_hass(state), {"ev_charger_device": DEV}) is None
    )


def test_ac5_registry_error_and_no_device_are_unavailable(monkeypatch):
    assert easee_status.read_easee_status(_hass("paused"), {}) is None
    monkeypatch.setattr(easee_status, "er", None)
    assert (
        easee_status.read_easee_status(_hass("paused"), {"ev_charger_device": DEV})
        is None
    )


def _auth_world(monkeypatch):
    coord, live, calls = _world(monkeypatch, status="awaiting_authorization")
    _round(coord, T0)
    calls.reset_mock()
    return coord, live, calls


def test_authorization_at_299s_nothing_fails_yet(monkeypatch):
    coord, _, calls = _auth_world(monkeypatch)
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S - 1))
    assert coord.ev_charge_now is True
    assert coord.ems_shadow.ev_takeover_failure is None
    assert calls.await_count == 0


def test_authorization_at_301s_reports_authorization_required(monkeypatch):
    coord, _, calls = _auth_world(monkeypatch)
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1))
    runner = coord.ems_shadow
    assert coord.ev_charge_now is False
    assert runner.ev_takeover_failure == "authorization_required"
    assert runner.ev_write.last_result.detail == "authorization_required"
    sent = _sent(calls)
    assert sent[-1][2]["current"] == 0.0
    # No Easee action (resume/start) is sent for this state.
    assert all(s[1] != "action_command" for s in sent)


def test_authorization_required_reaches_switch_attribute(monkeypatch):
    from custom_components.alpha_ems_manager.switch import AlphaEmsEvChargeNowSwitch

    coord, _, _ = _auth_world(monkeypatch)
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1))
    sw = AlphaEmsEvChargeNowSwitch.__new__(AlphaEmsEvChargeNowSwitch)
    sw.coordinator = coord
    assert sw.extra_state_attributes == {"takeover_failure": "authorization_required"}


@pytest.mark.parametrize("word", ["error", "disconnected", "ready_to_charge"])
def test_other_words_at_deadline_still_takeover_failed(monkeypatch, word):
    coord, _, _ = _world(monkeypatch, status=word)
    _round(coord, T0)
    _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1))
    assert coord.ems_shadow.ev_takeover_failure == "takeover_failed"


def _start_calls(calls):
    return [
        s
        for s in _sent(calls)
        if s[1] == "action_command" and s[2]["action_command"] == "start"
    ]


def test_ac1_awaiting_authorization_sends_one_start_before_the_limit(monkeypatch):
    coord, _, calls = _world(monkeypatch, status="awaiting_authorization")
    _round(coord, T0)
    sent = _sent(calls)
    assert [(d, s) for d, s, _ in sent] == [
        ("easee", "action_command"),
        ("easee", "set_charger_dynamic_limit"),
    ]
    assert sent[0][2] == {"device_id": DEV, "action_command": "start"}


def test_ac6_start_count_stays_one_over_ten_cycles_until_authorization_required(
    monkeypatch,
):
    coord, _, calls = _world(monkeypatch, status="awaiting_authorization")
    _round(coord, T0)
    for i in range(10):
        _round(coord, T0 + timedelta(seconds=EV_TAKEOVER_CONFIRM_S + 1 + i))
    assert coord.ems_shadow.ev_takeover_failure == "authorization_required"
    assert coord.ev_charge_now is False
    assert len(_start_calls(calls)) == 1


# -- Planned-quarter release: authorization_required marker (#4438) ----------


def _planned(monkeypatch, *, status="awaiting_authorization", **extra):
    """A live-stage runner with a planned (not manual) EV intent that is on."""
    coord, live, calls = _world(
        monkeypatch, status=status, on=False, ev_control_stage="live", **extra
    )
    coord.ems_shadow.ev_plan = SimpleNamespace(
        intent=EvIntent(True, 9000.0, 13.0, T0), would_write={}
    )
    return coord, live, calls


def _cycle(coord, at):
    CLOCK["now"] = at
    asyncio.run(coord.ems_shadow._write_ev(coord))


def _off(coord, at):
    coord.ems_shadow.ev_plan = SimpleNamespace(
        intent=EvIntent(False, 0.0, 0.0, at), would_write={}
    )


def _after(s):
    return T0 + timedelta(seconds=s)


def test_planned_ac1_marker_only_at_300s(monkeypatch):
    coord, _, _ = _planned(monkeypatch)
    _cycle(coord, T0)
    runner = coord.ems_shadow
    assert runner.ev_write.resume_sent is True
    assert runner._ev_planned_release_at == T0
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S - 1))
    assert runner.ev_planned_release_failure is None
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S))
    assert runner.ev_planned_release_failure == "authorization_required"


def test_planned_ac2_marker_persists_and_no_second_start(monkeypatch):
    coord, _, calls = _planned(monkeypatch)
    _cycle(coord, T0)
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S))
    for i in range(10):
        _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S + 1 + i))
        assert coord.ems_shadow.ev_planned_release_failure == "authorization_required"
    assert coord.ems_shadow._ev_planned_release_at is None
    assert len(_start_calls(calls)) == 1


def test_planned_ac3_charging_before_deadline_no_marker(monkeypatch):
    coord, live, _ = _planned(monkeypatch)
    _cycle(coord, T0)
    live["status"], live["power"] = "charging", "2.5"
    _cycle(coord, _after(60))
    live["status"] = "awaiting_authorization"
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S + 60))
    assert coord.ems_shadow.ev_planned_release_failure is None


def test_planned_ac4_switch_and_charge_now_untouched(monkeypatch):
    coord, _, _ = _planned(monkeypatch)
    _cycle(coord, T0)
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S))
    assert coord.ems_shadow.ev_planned_release_failure == "authorization_required"
    assert coord.ems_shadow.ev_takeover_failure is None
    assert coord.ev_charge_now is False


def test_planned_ac5_off_intent_clears_and_next_release_restarts(monkeypatch):
    coord, _, calls = _planned(monkeypatch)
    runner = coord.ems_shadow
    _cycle(coord, T0)
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S))
    assert runner.ev_planned_release_failure is not None
    _off(coord, _after(400))
    _cycle(coord, _after(400))
    assert runner.ev_write.resume_sent is False
    assert runner.ev_planned_release_failure is None
    assert runner._ev_planned_release_at is None
    coord.ems_shadow.ev_plan = SimpleNamespace(
        intent=EvIntent(True, 9000.0, 13.0, _after(500)), would_write={}
    )
    _cycle(coord, _after(500))
    assert runner._ev_planned_release_at == _after(500)
    assert len(_start_calls(calls)) == 2


@pytest.mark.parametrize("how", ["unplug", "charge_now", "manual_active"])
def test_planned_ac8_ac9_unplug_or_charge_now_clears(monkeypatch, how):
    coord, _, calls = _planned(monkeypatch)
    runner = coord.ems_shadow
    _cycle(coord, T0)
    runner.ev_planned_release_failure = "authorization_required"
    if how == "unplug":
        monkeypatch.setattr(
            ems_runner,
            "read_ev_state",
            lambda *a, **k: SimpleNamespace(connected=False, power_kw=0.0),
        )
        calls.reset_mock()
        _cycle(coord, _after(10))
        assert calls.await_count == 0
    elif how == "charge_now":
        coord.ev_charge_now = True
        _cycle(coord, _after(10))
    else:
        runner._ev_manual_active = True
        _cycle(coord, _after(10))
    assert runner.ev_planned_release_failure is None
    assert runner._ev_planned_release_at is None
    assert runner._ev_planned_release_confirmed is False


def test_planned_ac10_start_sent_limit_failed_then_timer_starts(monkeypatch):
    coord, _, calls = _planned(monkeypatch)
    runner = coord.ems_shadow
    inner = calls.side_effect
    fail = {"on": True}

    async def flaky(domain, service, data, **kw):
        if fail["on"] and service == "set_charger_dynamic_limit":
            raise RuntimeError("boom")
        await inner(domain, service, data, **kw)

    calls.side_effect = flaky
    _cycle(coord, T0)
    assert runner.ev_write.resume_sent is True
    assert runner._ev_planned_release_at is None
    fail["on"] = False
    _cycle(coord, _after(30))
    assert runner._ev_planned_release_at == _after(30)
    _cycle(coord, _after(30 + EV_TAKEOVER_CONFIRM_S))
    assert runner.ev_planned_release_failure == "authorization_required"
    assert len(_start_calls(calls)) == 1


def test_planned_ac6_shadow_stage_starts_no_timer_and_clears_marker(monkeypatch):
    coord, _, _calls = _planned(monkeypatch)
    runner = coord.ems_shadow
    _cycle(coord, T0)
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S))
    assert runner.ev_planned_release_failure == "authorization_required"
    coord.entry.options["ev_control_stage"] = "shadow"
    _cycle(coord, _after(EV_TAKEOVER_CONFIRM_S + 5))
    assert runner.ev_planned_release_failure is None
    assert runner._ev_planned_release_at is None
    # A fresh runner in shadow never starts a timer.
    coord2, _, calls2 = _planned(monkeypatch, status="awaiting_authorization")
    coord2.entry.options["ev_control_stage"] = "shadow"
    _cycle(coord2, T0)
    assert coord2.ems_shadow._ev_planned_release_at is None
    assert _start_calls(calls2) == []
