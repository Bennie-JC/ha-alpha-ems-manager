"""Committed-step samples kept by the shadow runner (in memory, never sent)."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.planner import committed as committed_mod
from custom_components.alpha_ems_manager.ems.planner.timing import STATUS_OK

from .test_ems_shadow_comparisons import _economic, _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

SLOT = ems_runner._quarter_floor(NOW) + timedelta(minutes=15)


def _run(coord, view, now=NOW):
    return asyncio.run(coord.ems_shadow.async_run(coord, now, view))


def _with(economic):
    return dataclasses.replace(_view(), economic=economic)


def _by_source(coord):
    return {s.sample.source: s for s in coord.ems_shadow.committed_samples}


def test_one_sample_per_source_with_sequence_one():
    coord = _coordinator(_lp_solver)
    _run(coord, _with(_economic()))
    got = _by_source(coord)
    assert set(got) == {"dp", "lp", "baseline"}
    assert len(coord.ems_shadow.committed_samples) == 3
    assert all(s.sequence == 1 for s in got.values())
    assert all(s.sample.slot_start == SLOT for s in got.values())


def test_second_run_same_slot_replaces_with_higher_sequence():
    coord = _coordinator(_lp_solver)
    _run(coord, _with(_economic()))
    _run(coord, _with(_economic()), NOW + timedelta(minutes=3))
    samples = coord.ems_shadow.committed_samples
    assert len(samples) == 3
    assert {s.sequence for s in samples} == {2}
    assert coord.ems_shadow._sequence == 2


def test_no_economic_records_lp_and_baseline_only():
    coord = _coordinator(_lp_solver)
    _run(coord, _view())
    got = _by_source(coord)
    assert set(got) == {"lp", "baseline"}
    assert all(s.sample.slot_start == SLOT for s in got.values())


def test_misaligned_window_records_lp_and_baseline_only():
    coord = _coordinator(_lp_solver)
    _run(coord, _with(_economic(first_index=45)))  # two quarters after the LP
    assert set(_by_source(coord)) == {"lp", "baseline"}


@pytest.mark.parametrize(
    ("economic", "expected"),
    [
        (_economic(edge_value_eur_per_kwh=0.07), 0.07),
        (None, 0.0),
    ],
)
def test_edge_value_handed_to_committed_steps(monkeypatch, economic, expected):
    seen = []
    real = committed_mod.committed_steps

    def spy(inputs, **kw):
        seen.append(inputs.soc_value_eur_per_kwh)
        return real(inputs, **kw)

    monkeypatch.setattr(ems_runner, "committed_steps", spy)
    coord = _coordinator(_lp_solver)
    _run(coord, _with(economic))
    assert seen == [expected]


def test_edge_value_from_terminal_value(monkeypatch):
    seen = []
    real = committed_mod.committed_steps
    monkeypatch.setattr(
        ems_runner,
        "committed_steps",
        lambda i, **kw: seen.append(i.soc_value_eur_per_kwh) or real(i, **kw),
    )
    eco = _economic()
    eco.desired.terminal_value = SimpleNamespace(edge_value_eur_per_kwh=0.05)
    _run(_coordinator(_lp_solver), _with(eco))
    assert seen == [0.05]


def _outcome_coord(status, plan):
    coord = _coordinator(_lp_solver)
    outcome = SimpleNamespace(
        status=status,
        plan=plan,
        trigger=None,
        solve_ms=1.0,
        reason=None,
        horizon_fallback=False,
    )
    coord.ems_shadow.loop = SimpleNamespace(step=lambda now, inputs: outcome)
    return coord


@pytest.mark.parametrize(
    "status", ["timeout", "error", "infeasible", "no_solver", "idle"]
)
def test_non_ok_status_records_nothing(status):
    coord = _outcome_coord(status, _lp_solver(SimpleNamespace(steps=96), 1.0))
    _run(coord, _with(_economic()))
    assert coord.ems_shadow.committed_samples == []
    assert coord.ems_shadow._sequence == 0


def test_ok_without_plan_records_nothing():
    coord = _outcome_coord(STATUS_OK, None)
    _run(coord, _with(_economic()))
    assert coord.ems_shadow.committed_samples == []
    assert coord.ems_shadow._sequence == 0


def test_baseline_inputs_match_the_problem_at_slot_one(monkeypatch):
    captured = {}
    real = committed_mod.committed_steps

    def spy(inputs, **kw):
        captured["i"] = inputs
        return real(inputs, **kw)

    coord = _coordinator(_lp_solver)
    monkeypatch.setattr(ems_runner, "committed_steps", spy)
    out = _run(coord, _with(_economic()))
    c = captured["i"]
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _with(_economic()))
    problem = ems_runner.build_problem_inputs(snap).inputs.problem
    assert c.load_kwh == problem.load_kwh[1]
    assert c.pv_kwh == problem.pv_kwh[1]
    assert c.import_price_eur_kwh == problem.import_price[1]
    assert c.export_price_eur_kwh == problem.export_price[1]
    assert c.wear_eur_per_dc_kwh == problem.battery.wear_eur_per_dc_kwh
    assert c.soc_start_kwh == out.plan.steps[0].soc_kwh
    # Hand-computed baseline: load 0.2 > pv 0.1, so the battery covers 0.1 kWh.
    base = _by_source(coord)["baseline"].sample
    assert base.slot_start == SLOT
    assert base.import_kwh == pytest.approx(0.0)


def test_slot_zero_uses_measured_soc(monkeypatch):
    seen = {}
    real = committed_mod.committed_steps
    monkeypatch.setattr(
        ems_runner,
        "committed_steps",
        lambda i, **kw: seen.setdefault("i", i) and real(i, **kw),
    )
    # DP head aligned with the LP start (10:00 local = index 40) -> k == 0.
    coord = _coordinator(_lp_solver)
    _run(coord, _with(_economic(first_index=40)))
    assert seen["i"].slot_start == ems_runner._quarter_floor(NOW)
    assert seen["i"].soc_start_kwh == 5.0  # view.plan.state.energy_kwh


def test_runner_construction():
    a, b = ems_runner.ShadowRunner(), ems_runner.ShadowRunner()
    assert a.committed_samples is not b.committed_samples
    assert a._sequence == 0
    with pytest.raises(TypeError):
        ems_runner.ShadowRunner(_sequence=3)


def test_failing_committed_steps_does_not_break_run(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(ems_runner, "committed_steps", boom)
    coord = _coordinator(_lp_solver)
    out = _run(coord, _with(_economic()))
    assert out.plan is not None
    assert coord.ems_shadow.committed_samples == []
    assert coord.ems_shadow._sequence == 0


def _seed(coord, age):
    """An old committed sample, ``age`` before the slot of the next run."""
    seeded = _coordinator(_lp_solver)
    _run(seeded, _with(_economic()))
    old = [
        dataclasses.replace(
            x, sample=dataclasses.replace(x.sample, slot_start=SLOT - age)
        )
        for x in seeded.ems_shadow.committed_samples
    ]
    coord.ems_shadow.committed_samples = old
    return old


def test_samples_older_than_three_days_are_dropped():
    coord = _coordinator(_lp_solver)
    _seed(coord, timedelta(days=3, minutes=15))
    _run(coord, _with(_economic()))
    slots = {s.sample.slot_start for s in coord.ems_shadow.committed_samples}
    assert slots == {SLOT}
    assert len(coord.ems_shadow.committed_samples) == 3


def test_samples_within_three_days_are_kept():
    coord = _coordinator(_lp_solver)
    _seed(coord, timedelta(days=2))
    _run(coord, _with(_economic()))
    assert len(coord.ems_shadow.committed_samples) == 6
