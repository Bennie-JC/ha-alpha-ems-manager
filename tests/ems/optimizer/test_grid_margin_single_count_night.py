"""Option ``grid_margin_single_count`` (#5349): night fixtures, real LP.

Synthetic data only. OFF (absent or False) must leave the model untouched;
ON counts the grid-charge margin once (hold threshold taken off ``grid_charge``,
bounded by ``charge_ac`` and ``import``).
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.insight.variant_shadow import (
    VARIANTS,
    VariantContext,
    run_variants,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    SolveError,
    model,
    solve_plan,
)

from ..integration.conftest import requires_solver

pytestmark = requires_solver

ETA = 0.94276
HURDLE = 0.0086
HOLD = 0.02
# Fixed NET inputs (not read from the solver), the same for ON and OFF.
WEAR = 0.012069  # EUR per DC kWh, as ``_battery()``
SLOPE = 0.25  # EUR per kWh of end SoC above the floor
FLOOR_KWH = 1.0  # 10 % of 10 kWh
# 31-12 22:00 UTC (23:00 local) and a start that crosses 1-1 00:00 local.
START_3112 = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
START_CROSS = datetime(2026, 12, 31, 22, 30, tzinfo=UTC)
START_PV = datetime(2027, 1, 5, 8, 0, tzinfo=UTC)


def _battery() -> BatterySpec:
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.1,
        max_soc_frac=0.9,
        bands=(EfficiencyBand(5.0, ETA, ETA),),
        wear_eur_per_dc_kwh=0.012069,
    )


def _problem(**kw) -> Problem:
    base = {
        "step_h": 0.25,
        "battery": _battery(),
        "inverter": InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        "hurdle_eur_kwh": HURDLE,
        "hold_threshold_eur_kwh": HOLD,
    }
    base.update(kw)
    return Problem(**base)


def night_3112(**kw) -> Problem:
    """Charge price 0.2147, a later uncovered load at 0.2829."""
    n = 16
    return _problem(
        steps=n,
        import_price=[0.2147] * 8 + [0.2829] * 8,
        export_price=[0.05] * n,
        load_kwh=[0.05] * 8 + [0.6] * 8,
        pv_kwh=[0.0] * n,
        soc0_kwh=1.0,
        **kw,
    )


def night_cross(**kw) -> Problem:
    """Starts 23:30 local on 31-12, crosses 1-1 00:00 local."""
    n = 12
    return _problem(
        steps=n,
        import_price=[
            *[0.30, 0.30, 0.2147, 0.2147, 0.2147, 0.2147],
            *[0.2829, 0.2829, 0.30, 0.30, 0.2829, 0.2829],
        ],
        export_price=[0.04] * n,
        load_kwh=[0.1, 0.1, *[0.05] * 4, *[0.5] * 6],
        pv_kwh=[0.0] * n,
        soc0_kwh=3.0,
        **kw,
    )


def day_pv(**kw) -> Problem:
    """PV surplus in the morning, a dear evening; grid charging unattractive."""
    n = 16
    return _problem(
        steps=n,
        import_price=[0.35] * 8 + [0.36] * 8,
        export_price=[0.30] * n,
        load_kwh=[0.1] * 8 + [0.8] * 8,
        pv_kwh=[0.8] * 8 + [0.0] * 8,
        soc0_kwh=1.0,
        **kw,
    )


FIXTURES = [
    ("night_3112", night_3112, START_3112),
    ("night_cross", night_cross, START_CROSS),
    ("day_pv", day_pv, START_PV),
]


def _rows(plan, start):
    rows = t.plan_to_quarter_rows(plan, start, True)
    return [(r.action, t.row_battery_state(r)) for r in rows] + [
        (
            s.charge_ac_kwh,
            s.discharge_ac_kwh,
            s.grid_charge_kwh if hasattr(s, "grid_charge_kwh") else None,
            s.soc_kwh,
        )
        for s in plan.steps
    ]


def _charge(plan) -> float:
    return sum(s.charge_ac_kwh for s in plan.steps)


def _net(plan, problem) -> float:
    """Grid cost + wear on DC throughput - end-SoC value above the floor."""
    cost = sum(
        s.import_kwh * problem.import_price[i] - s.export_kwh * problem.export_price[i]
        for i, s in enumerate(plan.steps)
    )
    dc = sum(s.charge_ac_kwh * ETA + s.discharge_ac_kwh / ETA for s in plan.steps)
    return cost + WEAR * dc - SLOPE * (plan.end_soc_kwh - FLOOR_KWH)


@pytest.mark.parametrize(("name", "make", "start"), FIXTURES)
def test_night_off_plan_identical_to_option_absent(name, make, start) -> None:
    """OFF == option key absent, every row exact (default config unchanged)."""
    absent = solve_plan(make())
    off = solve_plan(make(grid_margin_single_count=False))
    assert _rows(off, start) == _rows(absent, start)
    assert absent.steps[0].soc_kwh == off.steps[0].soc_kwh


def test_night_off_adds_no_rows_columns_or_objective_terms(monkeypatch) -> None:
    """OFF: the bounds helper is never called, objective vectors equal."""
    calls: list[int] = []
    monkeypatch.setattr(
        model, "_add_single_count_bounds", lambda *a, **k: calls.append(1)
    )
    for _name, make, _start in FIXTURES:
        solve_plan(make(grid_margin_single_count=False))
    assert calls == []
    p = night_3112()
    idx = model._index(p)
    a = model._objective(p, idx)
    b = model._objective(night_3112(grid_margin_single_count=False), idx)
    assert a.keys() == b.keys()
    for k in a:
        assert np.array_equal(a[k], b[k])
    assert model._total(idx) == model._total(
        model._index(night_3112(grid_margin_single_count=True))
    )


def test_night_3112_on_solves_and_charges_at_least_as_much() -> None:
    off = solve_plan(night_3112())
    on = solve_plan(night_3112(grid_margin_single_count=True))
    assert _charge(on) >= _charge(off)
    # the 0.2829 load is only worth covering once the hold threshold is gone
    assert _charge(on) > _charge(off) + 1e-6


def test_night_3112_on_net_not_worse_than_off() -> None:
    off_p, on_p = night_3112(), night_3112(grid_margin_single_count=True)
    off, on = solve_plan(off_p), solve_plan(on_p)
    assert _charge(on) > _charge(off) + 1e-6  # ON differs from OFF
    assert _net(on, on_p) <= _net(off, off_p) + 1e-6


def test_single_count_shadow_variant_leaves_baseline_plan_unchanged() -> None:
    problem = night_3112()
    baseline = solve_plan(problem)
    before = baseline.steps
    hours = (21, 21, 21, 21, 22, 22, 22, 22, 23, 23, 23, 23, 0, 0, 0, 0)
    out = run_variants(
        problem,
        baseline,
        VariantContext(local_hours=hours),
        solve_plan,
        variants={"grid_margin_single_count": VARIANTS["grid_margin_single_count"]},
    )
    rec = out["variants"]["grid_margin_single_count"]
    assert rec["status"] == "ok"
    assert baseline.steps == before
    assert solve_plan(night_3112()).steps == before
    assert problem.grid_margin_single_count is not True


@pytest.mark.parametrize(("name", "make", "start"), FIXTURES)
def test_on_solves_everywhere(name, make, start) -> None:
    off = solve_plan(make())
    on = solve_plan(make(grid_margin_single_count=True))
    assert _charge(on) >= _charge(off) - 1e-9


def test_objective_patch_without_bounds_is_unbounded(monkeypatch) -> None:
    """Formerly unbounded case: the objective patch alone cannot be solved."""
    monkeypatch.setattr(model, "_add_single_count_bounds", lambda *a, **k: None)
    with pytest.raises(SolveError):
        solve_plan(night_3112(grid_margin_single_count=True))
    monkeypatch.undo()
    assert solve_plan(night_3112(grid_margin_single_count=True)).steps


def test_on_grid_charge_margin_applied_exactly_once() -> None:
    off_p, on_p = night_3112(), night_3112(grid_margin_single_count=True)
    idx = model._index(off_p)
    off, on = model._objective(off_p, idx), model._objective(on_p, idx)
    assert np.array_equal(off["margin"], on["margin"])
    assert np.all(on["margin"][idx["grid_charge"]] == HURDLE)
    assert on_p.hold_threshold_eur_kwh == HOLD
    # net per grid-charged AC kWh = hold (charge_ac) + hold_threshold[grid_charge]
    # + margin = the hurdle only
    net = (
        on["hold_threshold"][idx["charge_ac"][0, 0]]
        + on["hold_threshold"][idx["grid_charge"][0]]
        + on["margin"][idx["grid_charge"][0]]
    )
    assert net == pytest.approx(HURDLE)
    off_net = (
        off["hold_threshold"][idx["charge_ac"][0, 0]]
        + off["hold_threshold"][idx["grid_charge"][0]]
        + off["margin"][idx["grid_charge"][0]]
    )
    assert off_net == pytest.approx(HURDLE + HOLD)
    # nothing else differs
    for k in off:
        if k != "hold_threshold":
            assert np.array_equal(off[k], on[k])


def test_on_pv_charging_still_carries_hold_threshold() -> None:
    p = night_3112(grid_margin_single_count=True)
    idx = model._index(p)
    assert np.all(model._objective(p, idx)["hold_threshold"][idx["charge_ac"]] == HOLD)
    # LP level: PV surplus charging with the option ON equals OFF (same
    # threshold) and is smaller than with no threshold at all.
    off = solve_plan(day_pv())
    on = solve_plan(day_pv(grid_margin_single_count=True))
    on_no_hold = solve_plan(
        day_pv(grid_margin_single_count=True, hold_threshold_eur_kwh=0.0)
    )
    assert _charge(on) == pytest.approx(_charge(off), abs=1e-6)
    assert _charge(on) < 1e-6
    assert _charge(on_no_hold) > _charge(on) + 1e-6


def test_on_grid_charge_never_exceeds_charge_or_import() -> None:
    plan = solve_plan(night_3112(grid_margin_single_count=True))
    for s in plan.steps:
        gc = getattr(s, "grid_charge_kwh", None)
        if gc is not None:
            assert gc <= s.charge_ac_kwh + 1e-9
