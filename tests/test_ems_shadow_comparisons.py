"""The ring of DP-versus-LP comparisons kept by the shadow runner."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import diagnostics, ems_runner
from custom_components.alpha_ems_manager.ems.insight.comparison import Comparison
from custom_components.alpha_ems_manager.ems.planner import compare as compare_mod

from .test_ems_shadow_runner import NOW, _coordinator, _view


def _economic(first_index=None, count=150, **extra):
    """A synthetic outcome whose DP head is the quarter after ``NOW``."""
    if first_index is None:
        first_index = 41  # 10:15 local, NOW is 10:07 so the LP starts at 10:00
    ivs = tuple(
        SimpleNamespace(
            index=first_index + k,
            start_energy_dc_kwh=5.0,
            grid_import_kwh=0.2,
            grid_export_kwh=0.0,
            battery_charge_ac_kwh=0.0,
            battery_discharge_ac_kwh=0.0,
        )
        for k in range(count)
    )
    desired = SimpleNamespace(
        intervals=ivs,
        available=True,
        end_energy_dc_kwh=6.0,
        terminal_value=None,
    )
    return SimpleNamespace(desired=desired, capability=None, **extra)


def _lp_solver(problem, limit):
    steps = tuple(
        SimpleNamespace(
            step=t,
            import_kwh=0.1,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=0.0,
            soc_kwh=5.0,
        )
        for t in range(problem.steps)
    )
    return SimpleNamespace(
        steps=steps,
        end_soc_kwh=5.0,
        breakdown=SimpleNamespace(total_eur=1.0),
        status="optimal",
    )


def _run(coord, view, now=NOW):
    return asyncio.run(coord.ems_shadow.async_run(coord, now, view))


def _view_with(economic):
    return dataclasses.replace(_view(), economic=economic)


def test_view_without_economic_defaults_to_none():
    assert _view().economic is None


def test_normal_case_appends_one_record():
    coord = _coordinator(_lp_solver)
    out = _run(coord, _view_with(_economic(edge_value_eur_per_kwh=0.07)))
    assert out.plan is not None
    shadow = coord.ems_shadow
    assert shadow.last_comparison_skip is None
    assert len(shadow.comparisons) == 1
    rec = shadow.comparisons[-1]
    assert isinstance(rec, Comparison)
    assert rec.soc_price_eur_kwh == 0.07
    assert (rec.a_end_soc_kwh, rec.b_end_soc_kwh) == (6.0, 5.0)
    assert rec.label == "shadow-estimate"


def test_edge_value_fallbacks():
    terminal = SimpleNamespace(edge_value_eur_per_kwh=0.05)
    eco = _economic()
    eco.desired.terminal_value = terminal
    assert ems_runner._edge_value(eco) == 0.05
    assert ems_runner._edge_value(_economic()) == 0.0
    eco2 = _economic(edge_value_eur_per_kwh=float("nan"))
    eco2.desired.terminal_value = terminal
    assert ems_runner._edge_value(eco2) == 0.05


def test_dp_side_is_the_desired_plan():
    eco = _economic(count=20)
    eco.capability = _economic(count=3, first_index=50).desired
    coord = _coordinator(_lp_solver)
    _run(coord, _view_with(eco))
    assert coord.ems_shadow.last_comparison_skip is None
    rec = coord.ems_shadow.comparisons[-1]
    # desired: 20 steps import 0.2; a capability-built record would span 3 steps
    expected_dp_cost = sum(0.2 * (0.3 + 0.001 * ((41 + k) % 10)) for k in range(20))
    lp_cost = sum(0.1 * (0.3 + 0.001 * ((41 + k) % 10)) for k in range(20))
    assert rec.a_net_eur == pytest.approx(-expected_dp_cost)
    assert rec.b_net_eur == pytest.approx(-lp_cost)


def _tick(coord, i, **kw):
    """Run at quarter ``i`` after NOW with a DP head one step after the LP."""
    return _run(
        coord,
        _view_with(_economic(first_index=41 + i, count=20, **kw)),
        NOW + timedelta(minutes=15 * i),
    )


def test_ring_is_bounded_and_evicts_oldest():
    coord = _coordinator(_lp_solver)
    shadow = coord.ems_shadow
    for i in range(97):
        # a fresh runner state per call; the DP cost differs per record
        eco = _economic(count=20)
        eco.desired.intervals = tuple(
            _with_import(iv, 0.2 + 0.01 * i) for iv in eco.desired.intervals
        )
        _compare_once(coord, eco)
        assert len(shadow.comparisons) == min(i + 1, 96)
    nets = [c.a_net_eur for c in shadow.comparisons]
    assert nets == sorted(nets, reverse=True)
    assert nets[0] == pytest.approx(_net_for(1))  # record 0 was evicted


def _with_import(iv, value):
    return SimpleNamespace(**{**vars(iv), "grid_import_kwh": value})


def _compare_once(coord, eco):
    view = _view_with(eco)
    result = ems_runner.build_problem_inputs(
        ems_runner.snapshot_from_refresh(coord, NOW, view)
    )
    plan = _lp_solver(result.inputs.problem, 1.0)
    coord.ems_shadow._compare(result.inputs, plan, NOW, view)


def _net_for(i):
    return -sum((0.2 + 0.01 * i) * (0.3 + 0.001 * ((41 + k) % 10)) for k in range(20))


def test_skips_leave_ring_and_outcome_unchanged(monkeypatch):
    coord = _coordinator(_lp_solver)
    shadow = coord.ems_shadow
    _tick(coord, 0)
    before = list(shadow.comparisons)

    out = _run(coord, _view(), NOW + timedelta(minutes=15))
    assert shadow.last_comparison_skip == "no_dp_plan"
    assert out is shadow.last_outcome and out.status == "ok"
    assert list(shadow.comparisons) == before

    _run(
        coord,
        _view_with(_economic(first_index=99, count=20)),
        NOW + timedelta(minutes=30),
    )
    assert shadow.last_comparison_skip == "misaligned"
    assert list(shadow.comparisons) == before

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(ems_runner, "compare_summaries", boom)
    out = _tick(coord, 3)
    assert shadow.last_comparison_skip == "error"
    assert out.status == "ok" and out is shadow.last_outcome
    assert list(shadow.comparisons) == before


def test_no_plan_adds_nothing():
    def boom(p, s):
        raise RuntimeError("solver exploded")

    coord = _coordinator(boom)
    _run(coord, _view_with(_economic()))
    assert len(coord.ems_shadow.comparisons) == 0
    assert coord.ems_shadow.last_comparison_skip is None


def test_diagnostics_reads_the_ring():
    coord = _coordinator(_lp_solver)
    _run(coord, _view_with(_economic()))
    report = diagnostics._insight_report(coord)
    block = report["comparison"]
    assert block["dp_end_soc_kwh"] is not None
    assert block["lp_end_soc_kwh"] is not None
    assert block["soc_adjusted_delta_eur"] is not None


def test_compare_module_stays_importable_without_economic():
    assert compare_mod.comparison_for_insight
