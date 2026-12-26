"""EV executor: hold/start per plan, replan triggers, shadow records only."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.execution import ev_executor
from custom_components.alpha_ems_manager.ems.execution.ev import (
    EvIntent,
    ev_intent,
)
from custom_components.alpha_ems_manager.ems.execution.ev_executor import (
    REPLAN_DEVIATION_KWH,
    executor_decision,
    planned_kwh_since,
    price_signature,
    replan_reason,
)
from custom_components.alpha_ems_manager.ems.planner import loop as planner_loop
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop

from .test_ems_shadow_runner import NOW, _view
from .test_ev_shadow import OPTS, _coord, _run

KW = {"min_kw": 1.4, "max_kw": 11.0}


# AC-1 -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("planned_kw", "state", "lo", "hi"),
    [
        (0.0, "hold", 0.0, 0.0),
        (1.0, "hold", 0.0, 0.0),  # below the charger minimum
        (2.0, "hold", 0.0, 0.0),  # above min_kw but below 6 A
        (4.2, "start", 6.0, 16.0),
        (7.0, "start", 6.0, 16.0),
        (11.0, "start", 6.0, 16.0),
        (50.0, "start", 6.0, 16.0),
    ],
)
def test_hold_outside_planned_quarters_and_6_to_16_a_inside(planned_kw, state, lo, hi):
    intent = ev_intent(planned_kw, None, now=NOW, **KW)
    decision = executor_decision(intent)
    assert decision.state == state
    assert lo <= decision.current_a <= hi
    assert intent.hold is (not intent.on) or state == "start"


def test_plan_quarters_table():
    plan = [0.0, 0.0, 7.0, 7.0, 0.0]
    states = [executor_decision(ev_intent(p, None, now=NOW, **KW)).state for p in plan]
    assert states == ["hold", "hold", "start", "start", "hold"]


# AC-5 -----------------------------------------------------------------------
@pytest.mark.parametrize(
    "planned", [-5.0, 0.0, 3.0, 11.0, 11.1, 100.0, 1e9, float("inf"), float("nan")]
)
@pytest.mark.parametrize("max_kw", [11.0, 22.0, 1000.0])
def test_intent_never_exceeds_16_a_or_11_kw(planned, max_kw):
    intent = ev_intent(planned, None, now=NOW, min_kw=1.4, max_kw=max_kw)
    assert intent.limit_w <= 11000.0 + 1e-6
    assert intent.limit_a <= 16.0 + 1e-6
    assert executor_decision(intent).current_a <= 16.0


def test_other_voltage_and_phases_stay_within_16_a():
    intent = ev_intent(11.0, None, now=NOW, volts=230.0, phases=1, **KW)
    assert intent.limit_a <= 16.0 + 1e-6


# AC-2 / AC-3 pure ------------------------------------------------------------
def _reason(**over):
    base = {
        "have_plan": True,
        "prices_changed": False,
        "spec_changed": False,
        "exhausted": False,
        "planned_kwh": 2.0,
        "delivered_kwh": 2.0,
    }
    return replan_reason(**{**base, **over})


def test_replan_reasons():
    assert _reason() == "none"
    assert _reason(have_plan=False) == "no_plan"
    assert _reason(prices_changed=True) == "prices"
    assert _reason(spec_changed=True) == "spec"
    assert _reason(exhausted=True) == "exhausted"
    assert _reason(need_changed=True) == "need"
    assert _reason(need_changed=False) == "none"


def test_need_reason_sits_between_spec_and_exhausted():
    assert _reason(need_changed=True, spec_changed=True) == "spec"
    assert _reason(need_changed=True, prices_changed=True) == "prices"
    assert _reason(need_changed=True, have_plan=False) == "no_plan"
    assert _reason(need_changed=True, exhausted=True) == "need"
    assert _reason(need_changed=True, delivered_kwh=99.0) == "need"


def test_deviation_threshold_is_strict_and_symmetric():
    t = REPLAN_DEVIATION_KWH
    assert _reason(delivered_kwh=2.0 + t) == "none"
    assert _reason(delivered_kwh=2.0 + t + 0.01) == "deviation"
    assert _reason(planned_kwh=2.0 + t + 0.01, delivered_kwh=2.0) == "deviation"
    assert _reason(delivered_kwh=None, planned_kwh=99.0) == "none"


def test_planned_kwh_since_and_price_signature():
    assert planned_kwh_since([4.0, 4.0], NOW, NOW, 900.0) == 0.0
    assert planned_kwh_since([4.0, 4.0], NOW, NOW + timedelta(minutes=30), 900.0) == 2.0
    assert planned_kwh_since([4.0], NOW, NOW + timedelta(hours=2), 900.0) == 1.0
    assert price_signature([0.1, float("nan"), 1]) == (0.1, None, 1.0)


# Through the real runner ------------------------------------------------------
def _prices_plan(monkeypatch, calls, kw=3.0):
    def plan(charger, prices):
        calls.append(tuple(prices))
        return (kw,) * len(prices)

    monkeypatch.setattr(ems_runner, "shadow_side_plan", plan)


def _repriced(view, delta):
    forecasts = {}
    for day, fc in view.price_forecasts.items():
        ivs = tuple(
            replace(
                i,
                import_price_eur_kwh=i.import_price_eur_kwh + delta,
                market_price_eur_kwh=i.market_price_eur_kwh + delta,
            )
            for i in fc.intervals
        )
        forecasts[day] = replace(fc, intervals=ivs)
    return replace(view, price_forecasts=forecasts)


def _run_view(coord, now, view):
    asyncio.run(coord.ems_shadow.async_run(coord, now, view))


def test_same_prices_do_not_replan_new_prices_replan_in_the_same_cycle(monkeypatch):
    calls: list = []
    _prices_plan(monkeypatch, calls)
    coord = _coord()
    runner = coord.ems_shadow
    _run_view(coord, NOW, _view())
    _run_view(coord, NOW + timedelta(minutes=1), _view())
    assert len(calls) == 1
    assert runner.ev_last_replan == "no_plan"
    # a new price series arrives: the very next cycle replans once
    _run_view(coord, NOW + timedelta(minutes=2), _repriced(_view(), 0.05))
    assert len(calls) == 2
    assert runner.ev_last_replan == "prices"
    assert runner.ev_planner_calls == 2
    _run_view(coord, NOW + timedelta(minutes=3), _repriced(_view(), 0.05))
    assert len(calls) == 2


def test_executor_diagnostics_block_records_decision_without_service_call(
    monkeypatch,
):
    calls: list = []
    _prices_plan(monkeypatch, calls, kw=7.0)
    coord = _coord()
    _run(coord)
    block = coord.ems_shadow.ev_plan.diagnostics()
    assert block["executor"]["state"] == "start"
    assert 6.0 <= block["executor"]["current_a"] <= 16.0
    diag = coord.ems_shadow.ev_shadow_diagnostics(coord)
    assert diag["planner_calls"] == 1 and diag["last_replan"] == "no_plan"
    assert diag["executor"]["state"] == "start"
    coord.hass.services.async_call.assert_not_called()


def test_hold_decision_recorded_when_not_planned(monkeypatch):
    _prices_plan(monkeypatch, [], kw=0.0)
    coord = _coord()
    _run(coord)
    block = coord.ems_shadow.ev_plan.diagnostics()
    assert block["executor"] == {
        "state": "hold",
        "current_a": 0.0,
        "reason": "not_planned",
    }
    assert EvIntent(False, 0.0, 0.0, NOW).hold
    coord.hass.services.async_call.assert_not_called()


def test_deviation_replans_through_the_runner(monkeypatch):
    calls: list = []
    _prices_plan(monkeypatch, calls, kw=4.0)
    coord = _coord()
    runner = coord.ems_shadow
    _run(coord, NOW)
    assert len(calls) == 1
    # Fix the delivered counter: 0 kWh at plan time, then far below the plan.
    runner._ev_side_cache = (*runner._ev_side_cache[:5], 0.0, runner._ev_side_cache[6])
    # This test isolates the deviation trigger: the fake car keeps its required
    # energy while the counter moves, so the need trigger must not fire here.
    monkeypatch.setattr(ems_runner, "REPLAN_NEED_KWH", 100.0)
    delivered = {"v": 0.0}
    monkeypatch.setattr(
        ems_runner.RunningEnergy, "update", lambda self, *a, **k: delivered["v"]
    )
    # The plan anchor is the quarter start (10:00): 37 min at 4 kW = 2.47 kWh
    # planned; delivered 1.0 -> deviation 1.47 (not beyond)
    delivered["v"] = 1.0
    _run(coord, NOW + timedelta(minutes=30))
    assert len(calls) == 1
    # delivered 0.9 -> deviation 1.57, beyond the threshold
    delivered["v"] = 0.9
    _run(coord, NOW + timedelta(minutes=30, seconds=10))
    assert len(calls) == 2 and runner.ev_last_replan == "deviation"


def test_prices_changed_compares_only_the_overlapping_quarters():
    old = (0.1, 0.2, 0.3, 0.4)
    assert not ev_executor.prices_changed(old, (0.3, 0.4, 0.9), 2)
    assert ev_executor.prices_changed(old, (0.3, 0.5, 0.9), 2)
    assert ev_executor.prices_changed(old, (0.1, 0.2, 0.3, 0.4, 0.5), 0) is False
    assert ev_executor.prices_changed(old, (0.1, 0.2, 0.35, 0.4), 0)


def _live_coord(monkeypatch, kw):
    solved: list = []

    def solver(problem, seconds):
        solved.append(problem)
        return SimpleNamespace(steps=problem.steps, loads={"ev": (kw,) * problem.steps})

    # The test view's forecast stamp moves with the clock; keep only the
    # quarter boundary and the externally passed events (the EV deviation).
    monkeypatch.setattr(planner_loop, "_detect_events", lambda *a: [])
    coord = _coord(options={**OPTS, "ev_control_stage": "live"})
    coord.ems_shadow.loop = PlannerLoop(solver, 10.0, lambda: 0.0, lambda: True)
    return coord, solved


@pytest.mark.parametrize(
    ("delivered", "extra_solves"),
    [(0.5, 1), (0.8, 0)],  # planned 2.2 kWh in 12 min at 11 kW: dev 1.7 / 1.4
)
def test_live_deviation_replans_through_the_runner(
    monkeypatch, delivered, extra_solves
):
    start = NOW.replace(minute=0)
    coord, solved = _live_coord(monkeypatch, 11.0)
    runner = coord.ems_shadow
    deliv = {"v": 0.0}
    monkeypatch.setattr(
        ems_runner.RunningEnergy, "update", lambda self, *a, **k: deliv["v"]
    )
    _run(coord, start)
    assert len(solved) == 1 and runner._ev_live_delivered0 == 0.0
    deliv["v"] = delivered
    # same quarter, past the debounce: only the deviation can fire a solve
    _run(coord, start + timedelta(minutes=12))
    assert len(solved) == 1 + extra_solves
    if extra_solves:
        assert runner.last_outcome.trigger == "ev_deviation"
    coord.hass.services.async_call.assert_not_called()


def test_live_deviation_threshold_is_the_shared_constant(monkeypatch):
    start = NOW.replace(minute=0)
    coord, solved = _live_coord(monkeypatch, 11.0)
    deliv = {"v": 0.0}
    monkeypatch.setattr(
        ems_runner.RunningEnergy, "update", lambda self, *a, **k: deliv["v"]
    )
    _run(coord, start)
    planned = 11.0 * 12 / 60  # kWh after 12 minutes
    # just inside the threshold does not replan; just beyond it does
    deliv["v"] = planned - ev_executor.REPLAN_DEVIATION_KWH + 0.01
    _run(coord, start + timedelta(minutes=12))
    assert len(solved) == 1
    deliv["v"] = planned - ev_executor.REPLAN_DEVIATION_KWH - 0.01
    _run(coord, start + timedelta(minutes=12, seconds=5))
    assert len(solved) == 2


def _soc_coord(monkeypatch, calls, soc):
    from .test_ev_shadow import _session_coord

    coord = _session_coord(monkeypatch, 0.0, soc_pct=soc["v"], word="on")
    _prices_plan(monkeypatch, calls)
    coord.hass.states.get.side_effect = lambda eid: (
        SimpleNamespace(state=str(soc["v"]), last_changed=NOW - timedelta(minutes=2))
        if eid == "sensor.soc"
        else {
            "sensor.status": SimpleNamespace(state="on", last_changed=NOW),
            "sensor.power": SimpleNamespace(state="0", last_changed=NOW),
        }.get(eid)
    )
    return coord


def test_soc_series_replans_once_per_qualifying_need_change(monkeypatch):
    calls: list = []
    soc = {"v": 20.0}  # need (0.8 - soc) * 50 kWh
    coord = _soc_coord(monkeypatch, calls, soc)
    runner = coord.ems_shadow
    _run(coord, NOW)
    assert len(calls) == 1 and runner.ev_last_replan == "no_plan"
    # +0.5 kWh exactly (1 % of 50 kWh): not beyond the threshold
    soc["v"] = 19.0
    _run(coord, NOW + timedelta(minutes=1))
    assert len(calls) == 1
    # a repeated identical reading does not replan either
    _run(coord, NOW + timedelta(minutes=2))
    assert len(calls) == 1
    # SoC up by 5 %: need down 2.5 kWh -> one replan
    soc["v"] = 25.0
    _run(coord, NOW + timedelta(minutes=3))
    assert len(calls) == 2 and runner.ev_last_replan == "need"
    assert runner.ev_planner_calls == 2
    _run(coord, NOW + timedelta(minutes=4))
    assert len(calls) == 2
    # SoC down by 5 %: need up -> one replan
    soc["v"] = 20.0
    _run(coord, NOW + timedelta(minutes=5))
    assert len(calls) == 3 and runner.ev_last_replan == "need"


def test_delivered_energy_alone_is_not_a_changed_need(monkeypatch):
    calls: list = []
    soc = {"v": 20.0}
    coord = _soc_coord(monkeypatch, calls, soc)
    runner = coord.ems_shadow
    _run(coord, NOW)
    first_need = runner._ev_side_cache[6]
    spec = runner._ev_spec
    # required_kwh shrinks by what was delivered; the cached total stays put
    delivered = SimpleNamespace(delivered_kwh=2.0)
    smaller = replace(spec, required_kwh=spec.required_kwh - 2.0)
    prices = (0.1,) * 8
    runner._ev_side_cache = (*runner._ev_side_cache[:5], 0.0, first_need)
    runner._ev_side_plan(smaller, prices, delivered, NOW + timedelta(minutes=1))
    assert runner.ev_last_replan != "need"
