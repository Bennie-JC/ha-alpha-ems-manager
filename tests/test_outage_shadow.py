"""Outage shadow run: records a decision, makes no service call."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.ems_runtime import outage_shadow as mod
from custom_components.alpha_ems_manager.ems_runtime.hooks import (
    EmsHooks,
    fire_refresh,
    register_refresh,
)


def _state(value, age_s=1.0):
    return SimpleNamespace(
        state=value, last_updated=dt_util.utcnow() - timedelta(seconds=age_s)
    )


def _coord(options, states=None, soc=80.0, house_load_w=None):
    hass = MagicMock()
    hass.states.get.side_effect = lambda e: (states or {}).get(e)
    return SimpleNamespace(
        hass=hass,
        entry=SimpleNamespace(options=options),
        config=SimpleNamespace(battery_capacity_kwh=10.0, battery_min_soc_percent=10),
        _read_soc_percent=lambda: soc,
        _read_house_load_w=lambda: house_load_w,
    )


_ENTITIES = {
    "phase_voltage_1": "sensor.v1",
    "phase_voltage_2": "sensor.v2",
}


def _no_calls(coord):
    assert coord.hass.services.async_call.call_count == 0
    assert coord.hass.services.mock_calls == []
    assert coord.hass.bus.mock_calls == []


def test_not_configured_does_nothing():
    for options in ({}, {"outage_enabled": False}):
        coord = _coord(options)
        mod.run_outage_shadow(coord)
        assert not hasattr(coord, "outage_shadow")
        assert coord.hass.mock_calls == []


def test_enabled_normal_grid_records_shadow_decision_without_calls():
    states = {
        "sensor.v1": _state("230"),
        "sensor.v2": _state("231"),
    }
    coord = _coord(
        {"outage_enabled": True, "outage_reading_entities": _ENTITIES}, states
    )
    mod.run_outage_shadow(coord)
    decision = coord.outage_shadow.decision
    assert decision.shadow is True  # default
    assert decision.state == "normal"
    assert decision.plan is None
    assert decision.applied is False
    assert decision.budget.battery_kwh > 0
    _no_calls(coord)


def test_confirmed_outage_builds_a_plan_and_still_calls_nothing(monkeypatch):
    from custom_components.alpha_ems_manager.ems.outage.detection import SourceState
    from custom_components.alpha_ems_manager.ems.outage.policy_schema import (
        OutagePolicy,
        TargetPolicy,
    )

    # The shadow reads numeric states only, so a work-mode text cannot be fed
    # through it; pin the second bad source at the tri-state level instead.
    real_tri = mod._tri_states

    def with_work_mode(readings, threshold, max_age):
        out = real_tri(readings, threshold, max_age)
        out["work_mode"] = SourceState.BAD
        return out

    monkeypatch.setattr(mod, "_tri_states", with_work_mode)
    states = {
        "sensor.v1": _state("0"),
        "sensor.v2": _state("0"),
    }
    options = {
        "outage_enabled": True,
        "outage_confirm_seconds": 0,
        "outage_reading_entities": _ENTITIES,
        "outage_devices": ["dev1"],
        "outage_mode_loads_kw": {"normal": 9.0, "saving": 9.0, "survival": 9.0},
    }
    coord = _coord(options, states, soc=20.0)
    coord.outage_policy = OutagePolicy(
        targets=(TargetPolicy("dev1", "device", "p4", frozenset({"off"}), False),),
        balance_profile="intelligent",
    )
    mod.run_outage_shadow(coord)
    shadow = coord.outage_shadow
    # confirm window 0: the first bad cycle starts the window, the second confirms
    mod.run_outage_shadow(coord)
    decision = shadow.decision
    assert decision.state == "confirmed"
    assert decision.mode == "vital"  # too little energy for the other modes
    assert [a.target_id for a in decision.plan.actions] == ["dev1"]
    assert decision.plan.actions[0].action == "off"
    _no_calls(coord)


def test_failure_is_logged_and_keeps_previous_decision():
    coord = _coord({"outage_enabled": True})
    coord._read_soc_percent = MagicMock(side_effect=RuntimeError("boom"))
    mod.run_outage_shadow(coord)
    assert getattr(coord.outage_shadow, "decision", None) is None


def test_listener_runs_through_the_refresh_hook():
    hooks = EmsHooks()
    register_refresh(hooks, mod.run_outage_shadow)
    coord = _coord({"outage_enabled": True})
    fire_refresh(hooks, coord, object())
    assert coord.outage_shadow.decision is not None
    _no_calls(coord)


def test_module_never_references_service_calls():
    import inspect

    source = inspect.getsource(mod)
    assert "async_call" not in source
    assert "services" not in source


def _evidence_coord(approval, store=None):
    coord = _coord({"outage_enabled": True})
    coord.outage_approval = approval
    coord.outage_approval_store = store
    # The mocked hass never runs the task: close the coroutine it is handed.
    coord.hass.async_create_task.side_effect = lambda coro, *a, **k: coro.close()
    return coord


def test_a_cycle_records_the_day_and_counts_in_memory():
    approval = {"simulation_approved": True}
    coord = _evidence_coord(approval)
    mod.run_outage_shadow(coord)
    mod.run_outage_shadow(coord)
    assert len(approval["shadow_days"]) == 1
    assert approval["shadow_cycles_total"] == 2
    assert approval["shadow_safety_hits"] == 0
    # Aggregates only: no entity ids in the evidence.
    assert set(approval) == {
        "simulation_approved",
        "shadow_days",
        "shadow_cycles_total",
        "shadow_safety_hits",
    }


def test_a_new_day_is_saved_once_and_later_cycles_are_throttled():
    store = MagicMock()
    coord = _evidence_coord({}, store)
    mod.run_outage_shadow(coord)
    assert coord.hass.async_create_task.call_count == 1
    for _ in range(mod.EVIDENCE_SAVE_EVERY_CYCLES - 1):
        mod.run_outage_shadow(coord)
    assert coord.hass.async_create_task.call_count == 1
    mod.run_outage_shadow(coord)
    assert coord.hass.async_create_task.call_count == 2


def test_no_store_or_approval_means_no_save_and_no_crash():
    coord = _evidence_coord({}, None)
    mod.run_outage_shadow(coord)
    assert coord.hass.async_create_task.call_count == 0
    coord = _evidence_coord(None, MagicMock())
    mod.run_outage_shadow(coord)
    assert coord.outage_shadow.decision is not None
    assert coord.hass.async_create_task.call_count == 0


async def test_async_save_evidence_writes_only_the_evidence_keys():
    from unittest.mock import AsyncMock

    store = MagicMock()
    store.async_save = AsyncMock()
    await mod.async_save_evidence(
        store,
        {
            "simulation_approved": True,
            "shadow_days": ["2026-12-01"],
            "shadow_cycles_total": 4,
            "shadow_safety_hits": 1,
        },
    )
    store.async_save.assert_awaited_once_with(
        {
            "shadow_days": ["2026-12-01"],
            "shadow_cycles_total": 4,
            "shadow_safety_hits": 1,
        }
    )
    store.async_save.side_effect = RuntimeError("disk")
    await mod.async_save_evidence(store, {})  # never raises


def test_the_gate_reads_the_recorded_days():
    base = {"simulation_approved": True}
    base["outage_automatic_control"] = True
    options = {"outage_enabled": True, "outage_automatic_control": True}
    coord = _coord(options)
    coord.outage_approval = {"simulation_approved": True, "shadow_days": ["d"] * 1}
    mod.run_outage_shadow(coord)
    assert coord.outage_shadow.decision.auto_control is False


_GOOD = {"sensor.v1": _state("230")}
_SOURCE = {"outage_detect_phase_voltages": {"phase_1": "sensor.v1"}}


def test_configured_source_without_enabled_key_runs_the_shadow():
    coord = _coord(dict(_SOURCE), _GOOD)
    mod.run_outage_shadow(coord)
    decision = coord.outage_shadow.decision
    assert decision.mode == "normal"
    assert decision.state == "normal"
    _no_calls(coord)


def test_work_mode_source_alone_runs_the_shadow():
    coord = _coord({"outage_detect_inverter_work_mode": "sensor.v1"})
    mod.run_outage_shadow(coord)
    assert coord.outage_shadow.decision is not None


def test_explicit_off_wins_over_a_configured_source():
    coord = _coord({**_SOURCE, "outage_enabled": False}, _GOOD)
    mod.run_outage_shadow(coord)
    assert not hasattr(coord, "outage_shadow")
    assert coord.hass.mock_calls == []


def test_house_load_reaches_the_budget_and_autonomy_is_a_number():
    from custom_components.alpha_ems_manager import sensor as sensor_mod

    coord = _coord(dict(_SOURCE), _GOOD, house_load_w=500.0)
    mod.run_outage_shadow(coord)
    assert coord.outage_shadow.decision.budget.load_w == 500.0
    assert isinstance(sensor_mod._outage_autonomy_value(coord), float)


def test_first_failure_warns_then_debug_and_decision_is_kept(caplog, monkeypatch):
    import logging

    name = "custom_components.alpha_ems_manager.ems_runtime.outage_shadow"
    coord = _coord(dict(_SOURCE), _GOOD)
    mod.run_outage_shadow(coord)
    previous = coord.outage_shadow.decision
    monkeypatch.setattr(mod, "evaluate", MagicMock(side_effect=RuntimeError("boom")))
    with caplog.at_level(logging.DEBUG, logger=name):
        mod.run_outage_shadow(coord)
        mod.run_outage_shadow(coord)
    records = [r for r in caplog.records if r.name == name]
    assert [(r.levelno, r.getMessage()) for r in records] == [
        (logging.WARNING, "outage shadow run failed"),
        (logging.DEBUG, "outage shadow run failed"),
    ]
    assert coord.outage_shadow.decision is previous


def test_derived_run_never_calls_a_service_or_writes_a_register():
    writes = MagicMock()
    coord = _coord(dict(_SOURCE), _GOOD, house_load_w=500.0)
    coord._send = writes
    mod.run_outage_shadow(coord)
    assert coord.outage_shadow.decision is not None
    assert coord.hass.services.async_call.call_count == 0
    assert writes.call_count == 0
