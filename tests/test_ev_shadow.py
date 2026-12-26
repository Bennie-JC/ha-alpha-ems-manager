"""EV shadow record: would-be charger command in diagnostics, never sent."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.ev.connection import DISAGREEMENT_FLAG_S
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent

from .test_ems_ev_bridge import OPTS
from .test_ems_shadow_runner import NOW, _coordinator, _view

_SHADOW_FIELDS = (
    "mode",
    "write_attempts_blocked",
    "soc_age_min",
    "soc_age_source",
    "soc_unchanged_min",
    "soc_source",
    "soc_reason",
    "soc_energy_entity",
    "plan_restore",
    "session_kwh",
    "session_cost_eur",
    "session_coverage",
    "car_limit_pct",
    "planned_target_pct",
    "plan_car_limit_pct",
    "plan_target_source",
    "target_mismatch",
    "target_mismatch_reason",
    "shadow_note",
    "power_cap_source",
    "power_cap_w",
    "window_source",
    "need_kwh_per_pct",
    "connected_source",
    "connection_mismatch_s",
    "source_disagreement",
    "connection_disagreement_s",
    "connection_disagreement_flag",
    "expected_cost_eur",
    "registered_kwh_today",
    "counter_delta_kwh_today",
    "counter_delta_reason",
)


def _coord(state="on", kw=3.0, options=None):
    def solver(problem, seconds):
        return SimpleNamespace(
            steps=problem.steps,
            loads={"ev": (kw,) * problem.steps},
        )

    coord = _coordinator(solver)
    states = MagicMock()
    states.get.return_value = None if state is None else SimpleNamespace(state=state)
    coord.hass.states = states
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(data={}, options=OPTS if options is None else options)
    return coord


def _fixed_side_plan(monkeypatch, kw):
    """Pin the side plan to ``kw`` in every quarter (the LP no longer plans it)."""
    monkeypatch.setattr(
        ems_runner,
        "shadow_side_plan",
        lambda charger, prices: (kw,) * len(prices),
    )


def _run(coord, now=NOW):
    asyncio.run(coord.ems_shadow.async_run(coord, now, _view()))


def test_connected_charger_records_intent_and_diagnostics_block(monkeypatch):
    _fixed_side_plan(monkeypatch, 3.0)
    coord = _coord()
    _run(coord)
    shadow = coord.ems_shadow.ev_plan
    assert shadow.intent.on and shadow.planned_kw == 3.0
    assert shadow.would_be_limit_w == 3000.0
    assert shadow.reason_off is None
    block = shadow.diagnostics()
    assert block["intent"] == "limit" and block["cycles"] == 1


def test_below_min_is_off(monkeypatch):
    _fixed_side_plan(monkeypatch, 0.5)
    coord = _coord()
    _run(coord)
    shadow = coord.ems_shadow.ev_plan
    assert not shadow.intent.on
    assert shadow.reason_off == "below_min"
    assert shadow.would_be_limit_w is None


def test_not_connected_and_unknown_reasons():
    for state, reason in (("off", "not_connected"), ("unavailable", "state_unknown")):
        coord = _coord(state)
        _run(coord)
        assert coord.ems_shadow.ev_plan.reason_off == reason
        assert not coord.ems_shadow.ev_plan.intent.on


def test_cycles_increase_by_one_per_refresh():
    coord = _coord()
    for n in range(1, 5):
        _run(coord)
        assert coord.ems_shadow.ev_plan.cycles == n


def test_no_service_call_over_96_cycles():
    coord = _coord()
    for i in range(96):
        _run(coord, NOW + timedelta(minutes=i))
    assert coord.ems_shadow.ev_plan.cycles == 96
    coord.hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    ("stage", "car", "plan", "note", "mismatch", "reason"),
    [
        (
            "shadow",
            100.0,
            80.0,
            "shadow_car_may_exceed_target",
            True,
            "car_limit_above_plan",
        ),
        ("live", 100.0, 80.0, None, True, "car_limit_above_plan"),
        ("shadow", 60.0, 80.0, None, True, "car_limit_below_plan"),
        ("shadow", 80.0, 80.0, None, False, None),
        ("shadow", None, 80.0, None, False, None),
    ],
)
def test_target_mismatch_and_shadow_note(stage, car, plan, note, mismatch, reason):
    runner = _coord().ems_shadow
    runner.ev_plan = ems_runner.EvDevicePlan(
        EvIntent(True, 3000.0, 4.3, NOW), 3.0, 3000.0, None, 1
    )
    runner.ev_view = SimpleNamespace(car_limit_pct=car, planned_target_pct=plan)
    block = runner.ev_shadow_diagnostics(
        SimpleNamespace(
            entry=SimpleNamespace(data={}, options={"ev_control_stage": stage}),
        )
    )
    assert block["car_limit_pct"] == car
    assert block["planned_target_pct"] == plan
    assert block["target_mismatch"] is mismatch
    assert block["target_mismatch_reason"] == reason
    assert block["shadow_note"] == note


def test_planning_off_has_no_shadow_record():
    coord = _coord(options={**OPTS, "ev_planning_enabled": False})
    _run(coord)
    assert coord.ems_shadow.ev_plan is None
    assert coord.ems_shadow._ev_cycles == 0


async def test_diagnostics_block_only_when_planning_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    runner = setup_integration.runtime_data.ems_shadow
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "ev_shadow" not in payload
    runner.ev_plan = ems_runner.EvDevicePlan(
        EvIntent(True, 3000.0, 4.3, NOW), 3.0, 3000.0, None, 1
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["ev_shadow"]["intent"] == "limit"
    assert payload["ev_shadow"]["cycles"] == 1
    block = payload["ev_shadow"]
    for key in _SHADOW_FIELDS:
        assert key in block
    assert block["mode"] == "shadow"
    assert block["write_attempts_blocked"] == 0
    # Unknown values are None, never 0.
    assert block["soc_age_min"] is None
    assert block["soc_age_source"] is None
    assert block["soc_unchanged_min"] is None
    assert block["soc_source"] is None
    assert block["soc_reason"] is None
    assert block["soc_energy_entity"] is None
    assert block["plan_restore"] is None
    # No running session: the persisted session figures are None, never 0.
    assert block["session_kwh"] is None
    assert block["session_cost_eur"] is None
    assert block["session_coverage"] is None
    assert block["connected_source"] is None
    assert block["connection_mismatch_s"] is None
    assert block["source_disagreement"] is None
    assert block["connection_disagreement_s"] is None
    assert block["connection_disagreement_flag"] is None
    assert block["expected_cost_eur"] is None
    assert block["counter_delta_kwh_today"] is None
    json.dumps(payload["ev_shadow"])


async def test_diagnostics_shadow_fields_carry_the_runner_state(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    runner = setup_integration.runtime_data.ems_shadow
    runner.ev_plan = ems_runner.EvDevicePlan(
        EvIntent(True, 3000.0, 4.3, NOW), 3.0, 3000.0, None, 1
    )
    runner.write_attempts_blocked = 4
    runner._ev_soc_age_min = 12.5
    runner._ev_soc_age_source = "car"
    runner._ev_soc_unchanged_min = 120.0
    runner._ev_soc_source = "estimated_from_session"
    runner._ev_soc_reason = "ok"
    runner._ev_soc_energy_entity = "sensor.wallbox_session_energy"
    runner._ev_connected_source = "ev_state_entity"
    runner.ev_view = SimpleNamespace(expected_cost_eur=1.25)
    block = runner.ev_shadow_diagnostics(
        SimpleNamespace(
            entry=SimpleNamespace(data={}, options={"ev_control_stage": "live"}),
            ev_counter_reconciliation=lambda: {
                "registered_kwh_today": 2.0,
                "counter_delta_kwh_today": None,
                "counter_delta_reason": "energy_entity_unset",
            },
        )
    )
    assert block["mode"] == "live"
    assert block["write_attempts_blocked"] == 4
    assert block["soc_age_min"] == 12.5
    assert block["soc_age_source"] == "car"
    assert block["soc_unchanged_min"] == 120.0
    assert block["soc_source"] == "estimated_from_session"
    assert block["soc_reason"] == "ok"
    assert block["soc_energy_entity"] == "sensor.wallbox_session_energy"
    assert block["connected_source"] == "ev_state_entity"
    assert block["expected_cost_eur"] == 1.25
    assert block["registered_kwh_today"] == 2.0
    assert block["counter_delta_kwh_today"] is None
    assert block["counter_delta_reason"] == "energy_entity_unset"
    json.dumps(block)


def test_soc_energy_entity_follows_the_configured_option() -> None:
    entity = "sensor.wallbox_session_energy"
    coord = _coord(options={**OPTS, "ev_energy_added_entity": entity})
    _run(coord)
    assert coord.ems_shadow._ev_soc_energy_entity == entity
    coord.hass.services.async_call.assert_not_called()
    for unset in (None, ""):
        coord = _coord(options={**OPTS, "ev_energy_added_entity": unset})
        _run(coord)
        assert coord.ems_shadow._ev_soc_energy_entity is None


def test_changed_modules_add_no_notification_or_repairs_call() -> None:
    root = Path(ems_runner.__file__).parent
    for rel in (
        "steering_status.py",
        "ems/status/steering_blockers.py",
        "ems/status/device_blockers.py",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        assert "persistent_notification" not in text
        assert "issue_registry" not in text
    runner = (root / "ems_runner.py").read_text(encoding="utf-8")
    start = runner.index("def ev_shadow_diagnostics")
    body = runner[start : runner.index("async def _write_ev", start)]
    assert "persistent_notification" not in body and "issue_registry" not in body


def test_trial_publishes_would_write_with_zero_service_calls() -> None:
    coord = _coord()
    coord.control_mode = "trial"
    _run(coord)
    runner = coord.ems_shadow
    assert runner.ev_plan.would_write is runner.ev_plan.intent.on
    assert runner.would_write["ev"] == {
        "would_write": runner.ev_plan.intent.on,
        "mode": "trial",
    }
    coord.hass.services.async_call.assert_not_called()


def test_one_ev_plan_per_cycle() -> None:
    coord = _coord()
    coord.control_mode = "trial"
    _run(coord)
    assert coord.ems_shadow._ev_cycles == 1


def test_would_write_is_cleared_when_planning_is_off() -> None:
    coord = _coord(options={**OPTS, "ev_planning_enabled": False})
    coord.control_mode = "trial"
    coord.ems_shadow.would_write["ev"] = {"would_write": True, "mode": "trial"}
    _run(coord)
    assert coord.ems_shadow.would_write.get("ev") is None


async def test_diagnostics_publish_would_write_map(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    runner = setup_integration.runtime_data.ems_shadow
    runner.would_write["boiler"] = {"would_write": True, "mode": "trial"}
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["would_write"]["boiler"] == {"would_write": True, "mode": "trial"}


def test_ev_off_intent_counts_as_would_write_while_a_limit_is_in_force(
    monkeypatch,
) -> None:
    _fixed_side_plan(monkeypatch, 0.5)  # below the minimum: the intent is off
    coord = _coord()
    coord.control_mode = "trial"
    _run(coord)
    assert coord.ems_shadow.would_write["ev"]["would_write"] is False
    coord.ems_shadow.ev_write.last_written = 6.0
    _run(coord)
    assert coord.ems_shadow.would_write["ev"]["would_write"] is True


def test_one_cycle_solves_one_joint_plan() -> None:
    calls = []

    def solver(problem, seconds):
        calls.append(problem)
        return SimpleNamespace(
            steps=problem.steps, loads={"ev": (3.0,) * problem.steps}
        )

    coord = _coordinator(solver)
    coord.hass.states = MagicMock()
    coord.hass.states.get.return_value = SimpleNamespace(state="on")
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(data={}, options=OPTS)
    coord.control_mode = "trial"
    _run(coord)
    assert len(calls) == 1
    assert coord.ems_shadow._ev_cycles == 1
    coord.hass.services.async_call.assert_not_called()


def test_en_and_nl_docs_name_the_same_shadow_fields() -> None:
    docs = Path(ems_runner.__file__).parents[2] / "docs"
    for lang in ("en", "nl"):
        for name in ("diagnostics.md", "ev-charging.md"):
            text = (docs / lang / name).read_text(encoding="utf-8")
            for key in _SHADOW_FIELDS:
                assert f"`{key}`" in text, (lang, name, key)
        assert "`ev.shadow`" in (docs / lang / "diagnostics.md").read_text(
            encoding="utf-8"
        )


def _charging_coord(monkeypatch, word, since):
    _fixed_side_plan(monkeypatch, 3.0)
    coord = _coord(state=word)
    coord.hass.states.get.return_value = SimpleNamespace(state=word, last_changed=since)
    return coord


def test_charging_status_shows_running_since_and_no_next_start(monkeypatch):
    since = NOW - timedelta(minutes=40)
    coord = _charging_coord(monkeypatch, "charging", since)
    _run(coord)
    view = coord.ems_shadow.ev_view
    assert view.next_start is None and view.reason == "charging"
    assert view.running_since == since


def test_other_status_words_are_not_charging(monkeypatch):
    coord = _charging_coord(monkeypatch, "on", NOW - timedelta(minutes=40))
    _run(coord)
    view = coord.ems_shadow.ev_view
    assert view.running_since is None and view.next_start is not None


def test_manual_charge_now_does_not_mark_the_session_as_charging(monkeypatch):
    coord = _charging_coord(monkeypatch, "on", NOW)
    coord.ev_charge_now = True
    _run(coord)
    assert coord.ems_shadow.ev_view.running_since is None


def _session_coord(monkeypatch, power_kw, soc_pct=20.0, word="charging"):
    """A charging session with a SoC need and a measured car power."""
    _fixed_side_plan(monkeypatch, 3.0)
    options = {
        **OPTS,
        "ev_state_entity": "sensor.status",
        "ev_soc_entity": "sensor.soc",
        "ev_power_entity": "sensor.power",
        "ev_battery_kwh": 50.0,
        "ev_target_soc": 0.8,
        "ev_min_soc": 0.3,
        "ev_charge_efficiency": 1.0,
    }
    coord = _coord(options=options)
    changed = NOW - timedelta(minutes=2)
    states = {
        "sensor.status": SimpleNamespace(state=word, last_changed=changed),
        "sensor.soc": SimpleNamespace(state=str(soc_pct), last_changed=changed),
        "sensor.power": SimpleNamespace(state=str(power_kw), last_changed=NOW),
    }
    coord.hass.states.get.side_effect = states.get
    return coord


def test_running_session_plans_only_the_energy_not_yet_delivered(monkeypatch):
    coord = _session_coord(monkeypatch, 6.0)
    _run(coord)
    first = coord.ems_shadow._ev_spec.required_kwh
    assert first == pytest.approx(30.0)  # (0.8 - 0.2) * 50, nothing delivered yet
    _run(coord, NOW + timedelta(seconds=120))
    # 6 kW for 120 s = 0.2 kWh delivered since the SoC reading.
    assert coord.ems_shadow._ev_spec.required_kwh == pytest.approx(29.8)


def test_a_session_that_is_not_charging_plans_the_full_need(monkeypatch):
    coord = _session_coord(monkeypatch, 6.0, word="on")
    _run(coord)
    _run(coord, NOW + timedelta(seconds=120))
    assert coord.ems_shadow._ev_spec.required_kwh == pytest.approx(30.0)


def test_target_mismatch_reaches_view_and_diagnostics_through_a_runner_round(
    monkeypatch,
):
    coord = _session_coord(monkeypatch, 6.0)
    options = {
        **coord.entry.options,
        "ev_charge_limit_entity": "sensor.car_limit",
        "ev_target_soc": 0.7,
        "ev_target_soc_override": True,
        "ev_control_stage": "shadow",
    }
    coord.entry = SimpleNamespace(data={}, options=options)
    getter = coord.hass.states.get.side_effect
    limit = SimpleNamespace(state="100", last_changed=NOW)
    coord.hass.states.get.side_effect = lambda e: (
        limit if e == "sensor.car_limit" else getter(e)
    )
    _run(coord)
    runner = coord.ems_shadow
    view = runner._ev_plan_view(coord, NOW)
    assert view.car_limit_pct == 100.0
    assert view.planned_target_pct == pytest.approx(70.0)
    runner.ev_view = view
    block = runner.ev_shadow_diagnostics(coord)
    assert block["target_mismatch"] is True
    assert block["target_mismatch_reason"] == "car_limit_above_plan"
    assert block["shadow_note"] == "shadow_car_may_exceed_target"


def _age_diag(coord):
    return coord.ems_shadow.ev_shadow_diagnostics(coord)


def test_runner_round_reports_the_car_soc_age_source(monkeypatch):
    coord = _session_coord(monkeypatch, 6.0)
    coord.entry.options["ev_soc_age_entity"] = "sensor.age"
    real = coord.hass.states.get.side_effect
    age = SimpleNamespace(
        state=(NOW - timedelta(minutes=95)).isoformat(),
        attributes={},
        last_changed=NOW,
    )
    coord.hass.states.get.side_effect = lambda e: age if e == "sensor.age" else real(e)
    _run(coord)
    block = _age_diag(coord)
    assert block["soc_age_source"] == "car"
    assert block["soc_age_min"] == 95.0


def test_runner_round_reports_last_changed_without_the_age_entity(monkeypatch):
    coord = _session_coord(monkeypatch, 6.0)
    _run(coord)
    block = _age_diag(coord)
    assert block["soc_age_source"] == "last_changed"
    assert block["soc_age_min"] == 2.0


def _plug_coord(monkeypatch, plug_word, with_option=True):
    coord = _session_coord(monkeypatch, 6.0)
    if with_option:
        coord.entry.options["ev_plug_entity"] = "sensor.plug"
    real = coord.hass.states.get.side_effect
    plug = SimpleNamespace(state=plug_word, attributes={}, last_changed=NOW)
    coord.hass.states.get.side_effect = lambda e: (
        plug if e == "sensor.plug" else real(e)
    )
    return coord


def test_runner_round_reports_plug_disagreement_time(monkeypatch):
    coord = _plug_coord(monkeypatch, "off")
    _run(coord)
    assert _age_diag(coord)["connection_mismatch_s"] == 0.0
    _run(coord, NOW + timedelta(seconds=77))
    block = _age_diag(coord)
    assert block["connection_mismatch_s"] == 77.0
    assert block["source_disagreement"] is True
    assert coord.ems_shadow._ev_spec is not None  # connected stayed True


def test_runner_round_plug_agreement_or_unknown_resets(monkeypatch):
    coord = _plug_coord(monkeypatch, "off")
    _run(coord)
    _run(coord, NOW + timedelta(seconds=60))
    for word in ("on", "banana"):
        coord = _plug_coord(monkeypatch, "off")
        _run(coord)
        _run(coord, NOW + timedelta(seconds=60))
        coord.hass.states.get.side_effect = (
            lambda e, w=word, r=coord.hass.states.get.side_effect: (
                SimpleNamespace(state=w, attributes={}, last_changed=NOW)
                if e == "sensor.plug"
                else r(e)
            )
        )
        _run(coord, NOW + timedelta(seconds=90))
        block = _age_diag(coord)
        assert block["connection_mismatch_s"] == 0.0
        assert block["source_disagreement"] is False


def test_runner_round_without_plug_option_reports_none(monkeypatch):
    coord = _plug_coord(monkeypatch, "off", with_option=False)
    _run(coord)
    _run(coord, NOW + timedelta(seconds=77))
    block = _age_diag(coord)
    assert block["connection_mismatch_s"] is None
    assert block["source_disagreement"] is None


def test_window_source_reaches_the_diagnostics_block_through_a_runner_round(
    monkeypatch,
):
    _fixed_side_plan(monkeypatch, 3.0)
    windowed = {**OPTS, "ev_window_start": "22:00:00", "ev_window_end": "06:00:00"}
    coord = _coord(options=windowed)
    _run(coord)
    assert coord.ems_shadow.ev_shadow_diagnostics(coord)["window_source"] == "option"
    coord = _coord()
    _run(coord)
    assert coord.ems_shadow.ev_shadow_diagnostics(coord)["window_source"] == "none"


def _awaiting(stage, monkeypatch=None):
    options = {**OPTS, "ev_control_stage": stage}
    coord = _coord("awaiting_authorization", options=options)
    _run(coord)
    return coord


def test_shadow_stage_plans_while_awaiting_authorization():
    coord = _awaiting("shadow")
    runner = coord.ems_shadow
    assert runner.ev_planner_calls >= 1
    assert runner._ev_spec is not None
    assert runner.ev_reason is None
    view = runner._ev_plan_view(coord, NOW)
    assert view.reason == "awaiting_authorization"
    assert view.detail == "awaiting_authorization"
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()


def test_live_stage_keeps_the_executed_path_closed_while_awaiting():
    coord = _awaiting("live")
    runner = coord.ems_shadow
    assert runner.ev_reason == "awaiting_authorization"
    assert runner._ev_spec is None
    assert not runner.ev_plan.intent.on
    view = runner._ev_plan_view(coord, NOW)
    assert view.reason == "awaiting_authorization"
    coord.hass.services.async_call.assert_not_called()


def test_shadow_plans_while_awaiting_with_a_learned_efficiency(monkeypatch):
    monkeypatch.setattr(
        ems_runner.ShadowRunner, "_learned_kwh_per_pct", lambda *a, **k: 0.6
    )
    coord = _awaiting("shadow")
    assert coord.ems_shadow._ev_spec is not None


# --- #4208: shadow actual follows the running charge run ---------------------


def _actual_coord(monkeypatch, closed, open_run, prices=None):
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: {})
    monkeypatch.setattr(
        ems_runner,
        "read_ev_state",
        lambda *a: SimpleNamespace(energy_kwh=None, power_health="ok"),
    )

    def _open():
        if isinstance(open_run, Exception):
            raise open_run
        return open_run

    return SimpleNamespace(
        hass=None,
        ev_sessions=closed,
        price_history=prices or {},
        ev_open_run=_open,
    )


def _charge(start, kwh, minutes, quarter_kwh=None):
    from custom_components.alpha_ems_manager.ems.ev.sessions import ChargeSession

    return ChargeSession(
        start,
        start.weekday(),
        start.hour,
        kwh,
        kwh,
        "w",
        run_end=start + timedelta(minutes=minutes),
        charging_min=float(minutes),
        quarter_kwh=quarter_kwh,
    )


def test_shadow_actual_prefers_the_open_run(monkeypatch) -> None:
    old = _charge(NOW - timedelta(days=2), 0.6, 375)
    began = NOW - timedelta(hours=2)
    running = _charge(began, 9.0, 120, quarter_kwh=(1.0,) * 8)
    # Prices only for the running run's quarters: a closed-session report
    # could not produce a cost at all.
    prices = {began + timedelta(minutes=15 * i): 0.10 + 0.01 * i for i in range(8)}
    coord = _actual_coord(monkeypatch, [old], running, prices)
    actual = ems_runner.ShadowRunner._shadow_actual(coord, NOW)
    assert actual["kwh"] == pytest.approx(9.0)
    assert actual["quarters"] == 8
    assert actual["cost_basis"] == "weighted"
    assert actual["cost_eur"] == pytest.approx(sum(prices.values()))
    assert actual["unknown_reason"] is None


def test_shadow_actual_keeps_the_newest_closed_session_without_open_run(
    monkeypatch,
) -> None:
    old = _charge(NOW - timedelta(days=2), 0.6, 375)
    newest = _charge(NOW - timedelta(days=1), 4.0, 60)
    coord = _actual_coord(monkeypatch, [old, newest], None)
    actual = ems_runner.ShadowRunner._shadow_actual(coord, NOW)
    assert actual["kwh"] == pytest.approx(4.0)
    assert actual["quarters"] == 4


def test_shadow_actual_without_any_session_reports_no_session(monkeypatch) -> None:
    coord = _actual_coord(monkeypatch, [], None)
    actual = ems_runner.ShadowRunner._shadow_actual(coord, NOW)
    assert actual["kwh"] is None
    assert actual["unknown_reason"] == "no_session"


def test_shadow_actual_survives_a_failing_open_run_accessor(monkeypatch) -> None:
    newest = _charge(NOW - timedelta(days=1), 4.0, 60)
    coord = _actual_coord(monkeypatch, [newest], RuntimeError("boom"))
    actual = ems_runner.ShadowRunner._shadow_actual(coord, NOW)
    assert actual["kwh"] == pytest.approx(4.0)
    broken = SimpleNamespace(hass=None, ev_sessions=object())
    assert ems_runner.ShadowRunner._shadow_actual(broken, NOW) == {}


def test_ev_quarter_shadow_row_builder() -> None:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
        ev_quarter_shadow_row,
    )
    from custom_components.alpha_ems_manager.ems.insight.shadow_log import valid_row

    slot = datetime(2030, 1, 1, 8, 0, tzinfo=UTC)
    full = ev_quarter_shadow_row(slot, 1.5, 1.25, 0.2)
    assert full["c"] == "ev_q" and full["wk"] == 1.5 and full["ak"] == 1.25
    assert full["r"] is None and valid_row(full)
    bare = ev_quarter_shadow_row(slot, None, None, 0.2)
    assert bare["wk"] is None and bare["ak"] is None
    assert bare["r"] == "no_plan,no_actual"


def test_runner_round_flags_prolonged_disagreement_and_clears(monkeypatch):
    coord = _plug_coord(monkeypatch, "off")
    _run(coord)
    block = _age_diag(coord)
    assert block["connected_source"] == "ev_state_entity"
    assert block["connection_disagreement_flag"] is False
    _run(coord, NOW + timedelta(seconds=DISAGREEMENT_FLAG_S))
    block = _age_diag(coord)
    assert block["connection_disagreement_s"] == DISAGREEMENT_FLAG_S
    assert block["connection_disagreement_flag"] is False  # not above yet
    _run(coord, NOW + timedelta(seconds=DISAGREEMENT_FLAG_S + 1))
    block = _age_diag(coord)
    assert block["connection_disagreement_flag"] is True
    assert coord.ems_shadow._ev_spec is not None  # the charger verdict still wins
    coord.hass.states.get.side_effect = lambda e, r=coord.hass.states.get.side_effect: (
        SimpleNamespace(state="on", attributes={}, last_changed=NOW)
        if e == "sensor.plug"
        else r(e)
    )
    _run(coord, NOW + timedelta(seconds=DISAGREEMENT_FLAG_S + 60))
    block = _age_diag(coord)
    assert block["connection_disagreement_s"] == 0.0
    assert block["connection_disagreement_flag"] is False


def test_runner_round_plug_only_verdict_is_agreement(monkeypatch):
    coord = _plug_coord(monkeypatch, "on")
    coord.entry.options["ev_state_entity"] = "sensor.status"
    real = coord.hass.states.get.side_effect
    coord.hass.states.get.side_effect = lambda e: (
        SimpleNamespace(state="unavailable", attributes={}, last_changed=NOW)
        if e == "sensor.status"
        else real(e)
    )
    _run(coord)
    _run(coord, NOW + timedelta(seconds=DISAGREEMENT_FLAG_S + 60))
    block = _age_diag(coord)
    assert block["connected_source"] == "ev_plug_entity"
    assert block["connection_disagreement_s"] == 0.0
    assert block["connection_disagreement_flag"] is False


_PLUG_KEYS = {
    "connection_mismatch_s",
    "source_disagreement",
    "connection_disagreement_s",
    "connection_disagreement_flag",
}


def _full_round(monkeypatch, status, plug_word):
    """Two real rounds; returns the whole EV decision output and the sends."""
    coord = _session_coord(monkeypatch, 6.0, word=status)
    if plug_word is not None:
        coord.entry.options["ev_plug_entity"] = "sensor.plug"
        real = coord.hass.states.get.side_effect
        plug = SimpleNamespace(state=plug_word, attributes={}, last_changed=NOW)
        coord.hass.states.get.side_effect = lambda e: (
            plug if e == "sensor.plug" else real(e)
        )
    _run(coord)
    _run(coord, NOW + timedelta(seconds=120))
    runner = coord.ems_shadow
    diag = {
        k: v
        for k, v in runner.ev_shadow_diagnostics(coord).items()
        if k not in _PLUG_KEYS
    }
    return {
        "plan": runner.ev_plan,
        "spec": runner._ev_spec,
        "diag": diag,
        "connected_source": runner._ev_connected_source,
        "shadow_outcome": runner.diagnostics(),
        "sends": coord.hass.services.mock_calls,
    }


@pytest.mark.parametrize(
    ("status", "plug_word"),
    [
        ("charging", "on"),
        ("awaiting_start", "on"),
        ("awaiting_authorization", "on"),
        ("disconnected", "off"),
        ("charging", "banana"),
        ("disconnected", "banana"),
    ],
)
def test_agreement_cases_leave_the_full_ev_decision_unchanged(
    monkeypatch, status, plug_word
):
    """AC-4: plan, SHADOW outcome, source and sends equal those without a plug."""
    before = _full_round(monkeypatch, status, None)
    after = _full_round(monkeypatch, status, plug_word)
    assert after == before
    assert after["connected_source"] == "ev_state_entity"
    assert after["sends"] == []


def _ev_q_rows(plan, snapshot=None):
    from datetime import UTC, datetime

    start = datetime(2030, 1, 1, 8, 0, tzinfo=UTC)
    run = SimpleNamespace(start=start, quarter_kwh=(1.0, 2.0, 3.0), plan=plan)
    rows = []

    class _Log:
        def put(self, row):
            rows.append(row)
            return True

    coordinator = SimpleNamespace(
        ev_open_run=lambda: run, ev_start_plan_snapshot=lambda: snapshot
    )
    ems_runner.ShadowRunner._record_shadow_ev_quarter_rows(
        coordinator,
        _Log(),
        set(),
        {start + timedelta(minutes=15 * i): 0.2 for i in range(3)},
    )
    return rows


def test_ev_q_planned_kwh_comes_from_the_start_plan_entry_of_the_slot() -> None:
    """AC-3: kwh of the matching entry; no plan or no slot gives None / no_plan."""
    from datetime import UTC, datetime, timedelta

    start = datetime(2030, 1, 1, 8, 0, tzinfo=UTC)
    entries = [
        {
            "slot": (start + timedelta(minutes=15 * i)).isoformat(),
            "kwh": k,
            "price": 0.2,
        }
        for i, k in ((0, 0.5), (2, 0.0))
    ]
    rows = _ev_q_rows(None, {"start_plan": entries})
    assert [r["wk"] for r in rows] == [0.5, None, 0.0]
    assert [r["r"] for r in rows] == [None, "no_plan", None]
    for snapshot in (None, {}, {"start_plan": []}):
        rows = _ev_q_rows(None, snapshot)
        assert [r["wk"] for r in rows] == [None] * 3
        assert {r["r"] for r in rows} == {"no_plan"}
    # a run plan that carries the start plan is used first
    rows = _ev_q_rows({"start_plan": entries}, None)
    assert rows[0]["wk"] == 0.5
