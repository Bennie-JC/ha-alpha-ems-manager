"""Learned grid kWh per SoC point: validity, median, range, runner wiring."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.ev import const as c
from custom_components.alpha_ems_manager.ems.ev.learn import (
    learned_kwh_per_pct,
    model_kwh_per_pct,
)
from custom_components.alpha_ems_manager.ems.ev.sessions import ChargeSession
from custom_components.alpha_ems_manager.ems.insight.shadow_joint import (
    NEED_SOURCE_DEPARTURE,
)
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    ev_spec_from_state,
)

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
BASE = datetime(2026, 12, 1, 18, 0, tzinfo=TZ)
# 95 kWh at 0.9 is 1.0556 kWh per point.
MODEL = model_kwh_per_pct(95.0, 0.9)


def _s(day, per_pct=0.98, gain=40.0, *, plug_shift=0, **kw) -> ChargeSession:
    plug = BASE + timedelta(days=day)
    start = plug + timedelta(minutes=plug_shift)
    base = {
        "start": start,
        "weekday": start.weekday(),
        "start_hour": start.hour,
        "kwh": per_pct * gain,
        "peak_kw": 7.0,
        "season": "winter",
        "plug_in": plug,
        "unplug": plug + timedelta(hours=10),
        "run_end": plug + timedelta(hours=9, minutes=40),
        "soc_plug_in": 30.0,
        "soc_unplug": 30.0 + gain,
    }
    return ChargeSession(**{**base, **kw})


def _learn(sessions):
    return learned_kwh_per_pct(sessions, 95.0, 0.9)


def test_model_value():
    assert pytest.approx(95 / 100 / 0.9) == MODEL
    assert model_kwh_per_pct(None, 0.9) is None
    assert model_kwh_per_pct(95, 0.0) is None


def test_median_of_valid_sessions():
    sessions = [_s(0, 0.90), _s(1, 0.98), _s(2, 1.10)]
    assert _learn(sessions) == pytest.approx(0.98)


def test_fewer_than_min_sessions_uses_model():
    assert _learn([_s(0), _s(1)]) is None
    assert _learn([]) is None
    assert _learn(None) is None


def test_window_takes_newest_n():
    old = [_s(d, 0.6) for d in range(0, 4)]  # oldest, would pull the median down
    new = [_s(d, 1.0) for d in range(10, 10 + c.LEARN_WINDOW)]
    assert _learn(old + new) == pytest.approx(1.0)


def test_median_outside_range_uses_model():
    assert _learn([_s(d, MODEL * 0.4) for d in range(3)]) is None
    assert _learn([_s(d, MODEL * 1.6) for d in range(3)]) is None
    assert _learn([_s(d, MODEL * 0.6) for d in range(3)]) == pytest.approx(MODEL * 0.6)
    assert learned_kwh_per_pct([_s(d) for d in range(3)], None, 0.9) is None


def _three_good():
    return [_s(d) for d in range(3)]


@pytest.mark.parametrize(
    "bad",
    [
        _s(9, gain=9.0),  # gain below the minimum
        _s(9, soc_plug_in=None),
        _s(9, soc_unplug=None),
        _s(9, unplug=None),
        _s(9, plug_in=None),
        _s(9, run_end=None),
        _s(9, plug_shift=46),  # run starts too long after plug-in
        _s(9, run_end=BASE + timedelta(days=9, hours=11)),  # ends after unplug
    ],
)
def test_invalid_sessions_are_ignored(bad):
    # Two good sessions plus an invalid one stay below the minimum count ...
    assert _learn([_s(0), _s(1), bad]) is None
    # ... and with a third good one the invalid one does not move the median.
    bad_wild = replace(bad, kwh=bad.kwh * 5)
    assert _learn([*_three_good(), bad_wild]) == pytest.approx(0.98)


def test_shared_plug_in_is_ignored():
    twin = replace(_s(9), start=_s(9).start + timedelta(minutes=10))
    assert _learn([_s(0), _s(1), _s(9), twin]) is None
    assert _learn([*_three_good(), _s(9), twin]) == pytest.approx(0.98)


def test_tolerance_edge_is_valid():
    edge = [_s(d, plug_shift=45) for d in range(3)]
    assert _learn(edge) == pytest.approx(0.98)


# --- need and inputs -------------------------------------------------------

SOC_OPTS = {
    "ev_planning_enabled": True,
    "ev_departure_time": "23:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
    "ev_soc_entity": "sensor.soc",
    "ev_battery_kwh": 95.0,
    "ev_target_soc": 0.8,
    "ev_min_soc": 0.3,
    "ev_charge_efficiency": 0.9,
}
STATE = EvState(True, soc=20.0, soc_health="ok")


def test_inputs_use_learned_value_and_source():
    r = ev_spec_from_state(SOC_OPTS, STATE, NOW, learned_kwh_per_pct=0.977)
    assert r.source == "learned_efficiency"
    assert r.need_kwh_per_pct == pytest.approx(0.977)
    # 60 points at 0.977 grid kWh; the spec holds the battery side (x 0.9).
    assert r.spec.soft_target_kwh == pytest.approx(60 * 0.977 * 0.9)


def test_inputs_without_learned_value_keep_the_model():
    r = ev_spec_from_state(SOC_OPTS, STATE, NOW)
    assert r.source == "soc"
    assert r.need_kwh_per_pct == pytest.approx(MODEL)
    assert r.spec.soft_target_kwh == pytest.approx(60 * 0.95)


def test_manual_need_ignores_learned_value():
    opts = {k: v for k, v in SOC_OPTS.items() if k != "ev_soc_entity"}
    opts["ev_manual_kwh"] = 20.0
    r = ev_spec_from_state(opts, EvState(True), NOW, learned_kwh_per_pct=0.5)
    assert r.source == "manual_kwh"


# --- runner call site ------------------------------------------------------


@dataclass(frozen=True)
class _P:
    steps: int = 96
    step_h: float = 0.25
    loads: tuple = ()
    max_import_kw: float | None = None
    discharge_house_only_steps: tuple | None = None


@dataclass(frozen=True)
class _Inp:
    problem: _P
    fallback_problem: object = None


def _runner(monkeypatch, stage, sessions):
    options = {**SOC_OPTS, "ev_control_stage": stage}
    monkeypatch.setattr(ems_runner, "ev_options", lambda c_: options)
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: STATE)
    coordinator = SimpleNamespace(
        data=None, ev_charge_now=False, hass=None, ev_sessions=sessions
    )
    return ems_runner.ShadowRunner(), coordinator


def _learned_sessions():
    return [_s(d, 0.977) for d in range(3)]


def test_runner_shadow_uses_learned_need_and_reports_it(monkeypatch):
    runner, coordinator = _runner(monkeypatch, "shadow", _learned_sessions())
    result = runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert result.problem.loads == ()  # shadow adds no LP load
    assert runner.ev_source == "learned_efficiency"
    assert runner._ev_spec.soft_target_kwh == pytest.approx(60 * 0.977 * 0.9)
    runner.ev_plan = SimpleNamespace(diagnostics=lambda: {})
    block = runner.ev_shadow_diagnostics(coordinator)
    assert block["need_kwh_per_pct"] == pytest.approx(0.977)


def test_runner_without_learned_sessions_reports_model(monkeypatch):
    runner, coordinator = _runner(monkeypatch, "shadow", [])
    runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert runner.ev_source == "soc"
    runner.ev_plan = SimpleNamespace(diagnostics=lambda: {})
    block = runner.ev_shadow_diagnostics(coordinator)
    assert block["need_kwh_per_pct"] == pytest.approx(MODEL)


def test_runner_live_lp_ignores_learned_value(monkeypatch):
    runner, coordinator = _runner(monkeypatch, "live", _learned_sessions())
    result = runner._with_ev(coordinator, NOW, _Inp(_P()))
    assert len(result.problem.loads) == 1
    assert runner.ev_source == "soc"
    assert result.problem.loads[0].soft_target_kwh == pytest.approx(60 * 0.95)


def test_shadow_joint_spec_reports_learned_source(monkeypatch):
    runner, coordinator = _runner(monkeypatch, "shadow", _learned_sessions())
    monkeypatch.setattr(runner, "_learned_ev_kwh", lambda *a: 0.0)
    spec, _, _, source, _ = runner._shadow_joint_spec(coordinator, NOW, _P())
    assert source == "learned_efficiency"
    assert spec.soft_target_kwh == pytest.approx(60 * 0.977 * 0.9)
    runner2, coord2 = _runner(monkeypatch, "shadow", [])
    monkeypatch.setattr(runner2, "_learned_ev_kwh", lambda *a: 0.0)
    assert runner2._shadow_joint_spec(coord2, NOW, _P())[3] == NEED_SOURCE_DEPARTURE
