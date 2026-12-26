"""EV dashboard sensors read the runner's plan view (#1007)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.ev.plan_view import build_view
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

START = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)


def _coordinator(view, ev_planning=True):
    entry = SimpleNamespace(data={}, options={"ev_planning_enabled": ev_planning})
    return SimpleNamespace(ems_shadow=SimpleNamespace(ev_view=view), entry=entry)


def test_sensors_follow_a_synthetic_plan():
    view = build_view([0.0, 8.0, 8.0], START, 0.25, 3, 0.9, 40.0, 0.4, "charging")
    coord = _coordinator(view)
    assert sensor_module._ev_charge_plan_value(coord) == datetime(
        2027, 1, 5, 22, 15, tzinfo=UTC
    )
    attrs = sensor_module._ev_charge_plan_attributes(coord)
    assert attrs["next_kwh"] == 4.0
    assert attrs["planned_total_kwh"] == 4.0
    assert sensor_module._ev_expected_soc_value(coord) == 49.0
    assert sensor_module._ev_decision_reason_value(coord) == "charging"


def test_sensors_are_unknown_without_a_view_or_without_soc():
    empty = _coordinator(None)
    assert sensor_module._ev_charge_plan_value(empty) is None
    assert (
        sensor_module._ev_charge_plan_attributes(empty)["unavailable_reason"]
        == "not_configured"
    )
    assert sensor_module._ev_expected_soc_value(empty) is None
    assert sensor_module._ev_decision_reason_value(empty) is None
    assert sensor_module._ev_decision_reason_attributes(empty) == {
        "unavailable_reason": "no_ev_plan",
        "unavailable_reason_text": (
            "EV planning is on but no EV plan is available yet."
        ),
    }
    no_soc = _coordinator(build_view([8.0], START, 0.25, 1, 0.9, 40.0, None, "waiting"))
    assert sensor_module._ev_expected_soc_value(no_soc) is None
    assert sensor_module._ev_decision_reason_value(no_soc) == "waiting"


def test_decision_reason_is_disabled_only_when_ev_planning_is_off():
    off = _coordinator(None, ev_planning=False)
    assert sensor_module._ev_decision_reason_value(off) == "disabled"
    assert sensor_module._ev_decision_reason_attributes(off) == {}
    on = _coordinator(None, ev_planning=True)
    assert sensor_module._ev_decision_reason_value(on) is None
    # A view always wins over the option.
    view = build_view([8.0], START, 0.25, 1, 0.9, 40.0, 0.4, "charging")
    assert (
        sensor_module._ev_decision_reason_value(_coordinator(view, False)) == "charging"
    )


def test_runner_view_is_none_without_a_shadow():
    runner = ShadowRunner()
    assert runner.ev_view is None
    assert runner._ev_plan_view(SimpleNamespace(), START) is None


def test_charge_plan_exposes_running_since_only_while_charging():
    since = datetime(2027, 1, 5, 21, 30, tzinfo=UTC)
    view = build_view(
        [0.0, 8.0],
        START,
        0.25,
        2,
        0.9,
        40.0,
        0.4,
        "waiting",
        charging=True,
        running_since=since,
    )
    coord = _coordinator(view)
    attrs = sensor_module._ev_charge_plan_attributes(coord)
    assert attrs["running_since"] == since.isoformat()
    assert attrs["next_start"] is None
    assert sensor_module._ev_decision_reason_value(coord) == "charging"
    idle = _coordinator(
        build_view([0.0, 8.0], START, 0.25, 2, 0.9, 40.0, 0.4, "waiting")
    )
    assert sensor_module._ev_charge_plan_attributes(idle)["running_since"] is None


def _session(plan, kwh=61.53, day=23):
    from custom_components.alpha_ems_manager.ems.ev.sessions import ChargeSession

    start = datetime(2026, 12, day, 23, 0)
    return ChargeSession(
        start,
        2,
        23,
        kwh,
        10.6,
        "winter",
        plug_in=None,
        run_end=start,
        charging_min=370.0,
        soc_plug_in=20.0,
        soc_unplug=83.0,
        power_max_kw=10.6,
        plan=plan,
    )


def test_last_session_planned_actual_delta_with_and_without_view():
    plan = {"kwh": 62.0, "kwh_per_pct": 1.056, "max_kw": 11.0, "cost_eur": 12.5}
    for view in (None, build_view([0.0, 8.0], START, 0.25, 2, 0.9, 40.0, 0.4, "x")):
        coord = _coordinator(view)
        coord.ev_sessions = [_session(plan), _session(None, day=22)]
        coord.price_history = {}
        last = sensor_module._ev_charge_plan_attributes(coord)["last_session"]
        pct = last["kwh_per_pct"]
        assert pct["planned"] == 1.056
        assert pct["actual"] == pytest.approx(0.9767, abs=1e-3)
        assert pct["delta"] == pytest.approx(-0.079, abs=1e-3)
        assert last["session_start"] == "2026-12-23T23:00:00"
        assert last["cost_eur"]["delta"] is None
        assert last["cost_eur"]["reason"]


def test_last_session_without_plan_is_none_delta_with_reason_and_no_session_none():
    coord = _coordinator(None)
    assert sensor_module._ev_charge_plan_attributes(coord)["last_session"] is None
    coord.ev_sessions = [_session(None)]
    coord.price_history = {}
    last = sensor_module._ev_charge_plan_attributes(coord)["last_session"]
    assert last["kwh"]["delta"] is None
    assert last["kwh"]["reason"] == "no_plan"
    coord.ev_sessions = object()  # broken input never raises
    assert sensor_module._ev_charge_plan_attributes(coord)["last_session"] is None


# --- #3952: the combined EV status sensor ----------------------------------

from custom_components.alpha_ems_manager.dashboard import (  # noqa: E402
    InstallationProfile,
    build_dashboard,
)
from custom_components.alpha_ems_manager.easee_write import (  # noqa: E402
    FAILED,
    SKIPPED,
    WriteResult,
)
from custom_components.alpha_ems_manager.ems.ev.plan_view import (  # noqa: E402
    STATUS_STATES,
)

STATUS_ID = "sensor.alpha_ems_ev_status"
SINCE = datetime(2027, 1, 5, 21, 30, tzinfo=UTC)


def _status_view(reason, plan=(0.0, 8.0, 8.0), detail=None, running=False, soc=0.4):
    return build_view(
        list(plan),
        START,
        0.25,
        len(plan),
        0.9,
        40.0,
        soc,
        reason,
        detail,
        charging=running,
        running_since=SINCE if running else None,
    )


# (name, view, last write result or None, expected state, expected reason)
STATUS_CASES = [
    ("no_car", _status_view("not_connected", (0.0,)), None, "no_car", "not_connected"),
    (
        "waiting",
        _status_view("waiting", detail="below_min"),
        None,
        "waiting",
        "below_min",
    ),
    ("planned", _status_view("charging", (8.0, 8.0)), None, "planned", None),
    (
        "awaiting_authorization",
        _status_view("awaiting_authorization", (0.0,)),
        None,
        "awaiting_authorization",
        "awaiting_authorization",
    ),
    ("charging", _status_view("charging", running=True), None, "charging", None),
    (
        "target",
        _status_view("at_target", (0.0,), "already_at_target"),
        None,
        "target_reached",
        "already_at_target",
    ),
    (
        "fault_input",
        _status_view("input_problem", (0.0,), "no_input"),
        None,
        "fault",
        "no_input",
    ),
    (
        "fault_write",
        _status_view("charging", (8.0,), running=True),
        WriteResult(FAILED, "service_error"),
        "fault",
        "service_error",
    ),
]


def test_status_sensor_reaches_each_of_the_six_states():
    seen = set()
    for name, view, write, state, reason in STATUS_CASES:
        coord = _coordinator(view)
        coord.ems_shadow.ev_write = SimpleNamespace(last_result=write)
        assert sensor_module._ev_status_value(coord) == state, name
        assert sensor_module._ev_status_attributes(coord)["reason"] == reason, name
        seen.add(state)
    # The two states without a view are covered below: not_configured
    # (planning off) and no_plan (planning on, no view yet).
    assert seen == set(STATUS_STATES) - {"not_configured", "no_plan"}


async def test_status_sensor_through_the_real_sensor_entity(hass, setup_integration):
    """Each state reaches the registered entity; the unknown view has a reason."""
    coord = setup_integration.runtime_data
    for name, view, write, state, reason in STATUS_CASES:
        coord.ems_shadow.ev_view = view
        coord.ems_shadow.ev_write.last_result = write
        coord.async_update_listeners()
        await hass.async_block_till_done()
        current = hass.states.get(STATUS_ID)
        assert current.state == state, name
        assert current.attributes["reason"] == reason, name
    coord.ems_shadow.ev_view = None
    coord.ems_shadow.ev_write.last_result = None
    coord.async_update_listeners()
    await hass.async_block_till_done()
    current = hass.states.get(STATUS_ID)
    # EV planning is off in this setup: a defined state, never unknown.
    assert current.state == "not_configured"
    assert current.attributes["reason"] == "not_configured"


async def test_status_sensor_attributes_start_end_energy_cost(hass, setup_integration):
    view = replace(
        _status_view("waiting", (0.0, 8.0, 8.0), "below_min"), expected_cost_eur=1.23
    )
    coord = setup_integration.runtime_data
    coord.ems_shadow.ev_view = view
    coord.async_update_listeners()
    await hass.async_block_till_done()
    attrs = hass.states.get(STATUS_ID).attributes
    assert (
        attrs["planned_start"] == datetime(2027, 1, 5, 22, 15, tzinfo=UTC).isoformat()
    )
    assert attrs["expected_end"] == datetime(2027, 1, 5, 22, 45, tzinfo=UTC).isoformat()
    assert attrs["energy_needed_kwh"] == 4.0
    assert attrs["expected_cost_eur"] == 1.23
    assert attrs["target_source"] is None and attrs["need_source"] is None
    coord.ems_shadow.ev_view = replace(
        view, target_source="car_limit", need_source="energy_option"
    )
    coord.async_update_listeners()
    await hass.async_block_till_done()
    attrs = hass.states.get(STATUS_ID).attributes
    assert attrs["target_source"] == "car_limit"
    assert attrs["need_source"] == "energy_option"
    assert attrs["target_mismatch"] is False
    assert attrs["target_mismatch_reason"] is None
    assert attrs["car_limit_pct"] is None and attrs["planned_target_pct"] is None
    coord.ems_shadow.ev_view = replace(
        view, car_limit_pct=100.0, planned_target_pct=80.0
    )
    coord.async_update_listeners()
    await hass.async_block_till_done()
    attrs = hass.states.get(STATUS_ID).attributes
    assert attrs["car_limit_pct"] == 100.0 and attrs["planned_target_pct"] == 80.0
    assert attrs["target_mismatch"] is True
    assert attrs["target_mismatch_reason"] == "car_limit_above_plan"
    coord.ems_shadow.ev_view = view
    coord.async_update_listeners()
    await hass.async_block_till_done()
    # Unknown stays None, never 0.
    coord.ems_shadow.ev_view = replace(view, expected_cost_eur=None)
    coord.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(STATUS_ID).attributes["expected_cost_eur"] is None


def test_status_sensor_fault_reason_includes_soc_fallback():
    for code in ("soc_unavailable", "soc_stale", "soc_implausible"):
        coord = _coordinator(_status_view("input_problem", (0.0,), code, soc=None))
        assert sensor_module._ev_status_value(coord) == "fault"
        attrs = sensor_module._ev_status_attributes(coord)
        assert attrs["reason"] == code
        assert attrs["soc_fallback"] is True
    # While the fallback plan still charges it is no fault, but stays visible.
    coord = _coordinator(
        _status_view("charging", detail="soc_fallback_min_target", running=True)
    )
    assert sensor_module._ev_status_value(coord) == "charging"
    attrs = sensor_module._ev_status_attributes(coord)
    assert attrs["reason"] == "soc_fallback_min_target"
    assert attrs["soc_fallback"] is True
    # A charger awaiting authorization is its own state, not a fault.
    blocked = _coordinator(_status_view("awaiting_authorization", (0.0,)))
    assert sensor_module._ev_status_value(blocked) == "awaiting_authorization"
    assert (
        sensor_module._ev_status_attributes(blocked)["reason"]
        == "awaiting_authorization"
    )
    assert sensor_module._ev_status_attributes(blocked)["soc_fallback"] is False


async def test_status_sensor_makes_no_service_call_in_shadow(hass, setup_integration):
    calls = []
    hass.bus.async_listen(
        "call_service",
        lambda event: calls.append((event.data["domain"], event.data["service"])),
    )
    coord = setup_integration.runtime_data
    assert coord.entry.options.get("ev_control_stage", "shadow") == "shadow"
    for _name, view, _write, _state, _reason in STATUS_CASES:
        coord.ems_shadow.ev_view = view
        coord.ems_shadow.ev_write.last_result = WriteResult(SKIPPED, "ev_shadow")
        coord.async_update_listeners()
        await hass.async_block_till_done()
        assert hass.states.get(STATUS_ID) is not None
    assert calls == []
    # A skipped shadow write is not a fault.
    shadow = _coordinator(_status_view("waiting", detail="below_min"))
    shadow.ems_shadow.ev_write = SimpleNamespace(
        last_result=WriteResult(SKIPPED, "ev_shadow")
    )
    assert sensor_module._ev_status_value(shadow) == "waiting"


def test_dashboard_has_the_ev_status_card():
    profile = InstallationProfile(has_pv=True, has_battery=True, has_ev=True)
    config = build_dashboard(profile, lambda key: f"sensor.x_{key}")
    ev_view = next(v for v in config["views"] if v["path"] == "ev")
    entities = [
        e
        for section in ev_view["sections"]
        for card in section["cards"]
        for e in card.get("entities", [])
    ]
    assert "sensor.x_ev_status" in entities


def test_status_without_a_view_is_never_unknown():
    """Planning off is not_configured; planning on without a view is no_plan."""
    off = _coordinator(None, ev_planning=False)
    assert sensor_module._ev_status_value(off) == "not_configured"
    assert sensor_module._ev_status_attributes(off)["reason"] == "not_configured"
    on = _coordinator(None, ev_planning=True)
    assert sensor_module._ev_status_value(on) == "no_plan"
    assert sensor_module._ev_status_attributes(on) == {
        "reason": "no_ev_plan",
        "soc_fallback": False,
    }
    # A view always wins over the option.
    view = _status_view("waiting", detail="below_min")
    assert sensor_module._ev_status_value(_coordinator(view, False)) == "waiting"


async def _setup_with_ev_planning(hass, entry):
    from homeassistant.config_entries import ConfigEntryState

    from .conftest import TEST_TIMEZONE

    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "ev_planning_enabled": True}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.options["ev_planning_enabled"] is True


async def _status_after_refresh(hass, coord):
    coord.async_update_listeners()
    await hass.async_block_till_done()
    return hass.states.get(STATUS_ID)


async def test_status_with_planning_on_and_no_view_survives_a_reload(
    hass, mock_config_entry, source_entities
):
    """Planning on, no plan view: no_plan on the entity, also after a reload."""
    await _setup_with_ev_planning(hass, mock_config_entry)
    first = mock_config_entry.runtime_data
    first.ems_shadow.ev_view = None
    current = await _status_after_refresh(hass, first)
    assert current.state == "no_plan"
    assert current.attributes["reason"] == "no_ev_plan"

    # A reload rebuilds the coordinator and the runner (a restart).
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    rebuilt = mock_config_entry.runtime_data
    assert rebuilt is not first
    current = hass.states.get(STATUS_ID)
    assert current.state not in ("unknown", "unavailable")
    rebuilt.ems_shadow.ev_view = None
    current = await _status_after_refresh(hass, rebuilt)
    assert current.state == "no_plan"


async def test_a_failing_ev_shadow_cycle_shows_no_plan(
    hass, mock_config_entry, source_entities, monkeypatch
):
    """The runner clears the view when its EV cycle raises; the entity says so."""
    await _setup_with_ev_planning(hass, mock_config_entry)
    coord = mock_config_entry.runtime_data
    runner = coord.ems_shadow
    runner.ev_view = _status_view("waiting", detail="below_min")
    assert (await _status_after_refresh(hass, coord)).state == "waiting"

    def _boom(*_args, **_kwargs):
        raise RuntimeError("ev plan failed")

    monkeypatch.setattr(runner, "_ev_device_plan", _boom)
    runner._record_device_plans(coord, START, None)
    assert runner.ev_view is None
    current = await _status_after_refresh(hass, coord)
    assert current.state == "no_plan"
    assert current.attributes["reason"] == "no_ev_plan"


def test_status_attributes_carry_soc_unchanged_min():
    view = _status_view("charging", running=True)
    attrs = sensor_module._ev_status_attributes(_coordinator(view))
    assert attrs["soc_unchanged_min"] is None
    coord = _coordinator(replace(view, soc_unchanged_min=120.0))
    assert sensor_module._ev_status_attributes(coord)["soc_unchanged_min"] == 120.0


def test_status_attributes_carry_soc_source_and_reason():
    view = _status_view("charging", running=True)
    attrs = sensor_module._ev_status_attributes(_coordinator(view))
    assert attrs["soc_source"] is None and attrs["soc_reason"] is None
    coord = _coordinator(
        replace(view, soc_source="estimated_from_session", soc_reason="ok")
    )
    attrs = sensor_module._ev_status_attributes(coord)
    assert attrs["soc_source"] == "estimated_from_session"
    assert attrs["soc_reason"] == "ok"
