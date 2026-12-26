"""recovery_floor_frac sizes the recovery budget and never adds an LP floor."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer import model as m

N = 8
BATTERY = BatterySpec(capacity_kwh=10.0, min_soc_frac=0.2, max_soc_frac=0.95)
INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)


def _problem(**kw) -> Problem:
    base = {
        "steps": N,
        "step_h": 0.25,
        "import_price": [0.1, 0.4] * (N // 2),
        "export_price": [0.05] * N,
        "load_kwh": [0.3] * N,
        "pv_kwh": [0.0] * N,
        "battery": BATTERY,
        "inverter": INV,
        "soc0_kwh": 5.0,
    }
    base.update(kw)
    return Problem(**base)


def _shortfall_problem(**kw) -> Problem:
    return _problem(
        soc0_kwh=1.0,
        block_arbitrage=True,
        allow_grid_charging=True,
        grid_charge_write_path=True,
        **kw,
    )


def test_recovery_floor_sizes_the_budget():
    p = _shortfall_problem(recovery_floor_frac=(0.2,) * N)
    assert m.recovery_shortfall_kwh(p) == pytest.approx(1.0)


def test_recovery_floor_wins_over_emergency_floor():
    p = _shortfall_problem(
        recovery_floor_frac=(0.2,) * N, emergency_floor_frac=(0.5,) * N
    )
    assert m.recovery_shortfall_kwh(p) == pytest.approx(1.0)


def test_budget_is_capped_at_max_soc():
    p = _shortfall_problem(recovery_floor_frac=(1.0,) * N)
    assert m.recovery_shortfall_kwh(p) == pytest.approx(9.5 - 1.0)


def test_recovery_floor_length_is_validated():
    with pytest.raises(ValueError, match="recovery_floor_frac"):
        solve_plan(_problem(recovery_floor_frac=(0.2,)))


def test_applied_floors_ignore_recovery_floor():
    base = _shortfall_problem()
    with_rec = dataclasses.replace(base, recovery_floor_frac=(0.9,) * N)
    ub = np.zeros(1)
    assert m._applied_floors(with_rec, ub, {}, [], frozenset()) == (None, False)
    assert m._applied_floors(base, ub, {}, [], frozenset()) == (None, False)


def test_lp_result_is_identical_without_block():
    base = _problem()
    other = dataclasses.replace(base, recovery_floor_frac=(0.2,) * N)
    a, b = solve_plan(base), solve_plan(other)
    assert a.steps == b.steps
    assert a.objective_eur == b.objective_eur


def test_recovery_soc0_sizes_the_budget_but_not_the_lp():
    base = _shortfall_problem(recovery_floor_frac=(0.2,) * N)
    base = dataclasses.replace(base, soc0_kwh=2.0)  # clamped LP start
    assert m.recovery_shortfall_kwh(base) == 0.0
    measured = dataclasses.replace(base, recovery_soc0_kwh=1.0)
    assert m.recovery_shortfall_kwh(measured) == pytest.approx(1.0)
    nan = dataclasses.replace(base, recovery_soc0_kwh=float("nan"))
    assert m.recovery_shortfall_kwh(nan) == 0.0
    unblocked = dataclasses.replace(
        base, block_arbitrage=False, allow_grid_charging=True
    )
    other = dataclasses.replace(unblocked, recovery_soc0_kwh=1.0)
    a, b = solve_plan(unblocked), solve_plan(other)
    assert a.steps == b.steps
    assert a.objective_eur == b.objective_eur


# --- start below the minimum SoC: soft, charge-only recovery window ----------


def _below(**kw) -> Problem:
    base = {
        "soc0_kwh": 1.0,
        "allow_grid_charging": True,
        "grid_charge_write_path": True,
        "recovery_grid_charge_kwh": 1.0,
        "import_price": [0.4, 0.4, 0.1, 0.4, 0.4, 0.4, 0.4, 0.4],
        "export_price": [0.05] * N,
    }
    base.update(kw)
    return _problem(**base)


def test_shortfall_without_block():
    p = _below(recovery_floor_frac=(0.2,) * N)
    assert m.recovery_shortfall_kwh(p) == pytest.approx(1.0)
    assert m._recovery_open(p)


def test_shortfall_zero_without_permission_or_above_floor():
    f = (0.2,) * N
    assert (
        m.recovery_shortfall_kwh(
            _below(recovery_floor_frac=f, allow_grid_charging=False)
        )
        == 0.0
    )
    assert (
        m.recovery_shortfall_kwh(
            _below(recovery_floor_frac=f, grid_charge_write_path=False)
        )
        == 0.0
    )
    assert m.recovery_shortfall_kwh(_below(recovery_floor_frac=f, soc0_kwh=2.0)) == 0.0


def test_start_below_floor_recovers_in_cheapest_quarters_without_block():
    p = _below(
        load_kwh=[0.0] * N,
        max_import_kw=0.8,
        import_price=[0.4, 0.4, 0.1, 0.4, 0.6, 0.4, 0.4, 0.4],
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    assert raw.recovery_slack_kwh == pytest.approx(0.0, abs=1e-6)
    # Window ends at step 5; the dearest quarter in it is charged the least.
    assert raw.charge_ac_kwh[4] < raw.charge_ac_kwh[2] - 1e-6
    assert raw.charge_ac_kwh[4] < raw.charge_ac_kwh[0] - 1e-6
    assert raw.soc_kwh[5] >= 2.0 - 1e-6
    assert (raw.soc_kwh[5:] >= 2.0 - 1e-6).all()
    assert raw.discharge_ac_kwh[:6].max() < 1e-9


def test_no_export_or_discharge_below_the_floor():
    p = _below(
        export_price=[0.39] * N,
        pv_kwh=[2.0] * N,
        import_price=[0.4] * N,
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    reach = next(t for t in range(N) if raw.soc_kwh[t] >= 2.0 - 1e-6)
    assert raw.export_kwh[: reach + 1].max() < 1e-9
    assert raw.discharge_ac_kwh[: reach + 1].max() < 1e-9


@pytest.mark.parametrize("soc0", [0.0, 1.0, 1.9])
def test_below_floor_has_no_export_or_discharge_in_any_step(soc0):
    # Confirmed-tariff style prices: dear quarters with a cheap one, and an
    # export price that tempts the LP to sell PV and stored energy early.
    p = _below(
        soc0_kwh=soc0,
        recovery_grid_charge_kwh=2.0 - soc0,
        import_price=[0.4, 0.4, 0.1, 0.4, 0.4, 0.4, 0.4, 0.4],
        export_price=[0.09] * N,
        pv_kwh=[0.5] * N,
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    # soc_kwh[t] is the SoC after step t; the step that starts below the floor
    # is covered by the start value.
    below = [
        t for t in range(N) if (soc0 if t == 0 else raw.soc_kwh[t - 1]) < 2.0 - 1e-6
    ]
    assert below, "the start must be below the floor"
    for t in below:
        assert raw.export_kwh[t] < 1e-9, t
        assert raw.discharge_ac_kwh[t] < 1e-9, t
    for t in range(N):
        if raw.soc_kwh[t] < 2.0 - 1e-6:
            assert raw.export_kwh[t] < 1e-9, t
            assert raw.discharge_ac_kwh[t] < 1e-9, t


def test_start_at_floor_charges_from_grid_only_in_the_cheap_quarter():
    p = _below(
        soc0_kwh=2.0,
        recovery_grid_charge_kwh=0.0,
        import_price=[0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.1, 0.4],
        export_price=[0.05] * N,
        load_kwh=[0.0] * 7 + [0.5],
        pv_kwh=[0.0] * N,
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    assert raw.charge_ac_kwh[6] > 1e-6
    for t in range(N):
        if t != 6:
            assert raw.charge_ac_kwh[t] < 1e-9, t


def test_unreachable_floor_is_feasible_and_charges_at_max():
    p = _below(
        steps=2,
        import_price=[0.2, 0.2],
        export_price=[0.1, 0.1],
        load_kwh=[0.0, 0.0],
        pv_kwh=[0.0, 0.0],
        max_import_kw=0.4,
        soc0_kwh=0.0,
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    assert raw.recovery_slack_kwh > 0.5
    assert raw.import_kwh[0] == pytest.approx(0.1)
    assert raw.import_kwh[1] == pytest.approx(0.1)
    assert raw.discharge_ac_kwh.max() < 1e-9


def test_slack_penalty_is_not_in_the_reported_cost():
    p = _below(
        steps=2,
        import_price=[0.2, 0.2],
        export_price=[0.1, 0.1],
        load_kwh=[0.0, 0.0],
        pv_kwh=[0.0, 0.0],
        max_import_kw=0.4,
        soc0_kwh=0.0,
    )
    raw = m.build_and_solve(p)
    assert raw.recovery_slack_kwh > 0
    assert raw.objective == pytest.approx(0.2 * float(raw.import_kwh.sum()), abs=1e-6)


def test_bridge_input_charges_gap_and_never_discharges_below_floor():
    p = _below(
        soc0_kwh=2.0,
        recovery_soc0_kwh=1.0,
        import_price=[0.4, 0.1, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4],
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    assert raw.charge_ac_kwh[0] >= 1.0 - 1e-6  # interim: gap charged in step 0
    assert raw.soc_kwh.min() >= 2.0 - 1e-6


def test_start_at_floor_is_unchanged_by_the_window():
    base = _below(soc0_kwh=2.0)
    raw = m.build_and_solve(base)
    assert raw.recovery_slack_kwh == 0.0
    assert raw.soc_kwh.min() >= 2.0 - 1e-6


def test_soc_below_zero_is_rejected():
    with pytest.raises(ValueError, match=r"soc0_kwh must lie"):
        m.build_and_solve(_below(soc0_kwh=-0.5))


# --- rounding tolerance: a sub-point gap is not a shortfall (#4122) ----------


def _tolerance_problem(soc_pct: float) -> Problem:
    # Rounded floor 41 % of a synthetic 10 kWh pack, as for a 40 % reserve.
    p = _shortfall_problem(recovery_floor_frac=(0.41,) * N)
    return dataclasses.replace(p, soc0_kwh=soc_pct / 100.0 * 10.0)


def test_gap_inside_rounding_tolerance_is_no_shortfall():
    assert m.recovery_shortfall_kwh(_tolerance_problem(40.4)) == 0.0


def test_real_shortfall_is_recovered_in_full():
    assert m.recovery_shortfall_kwh(_tolerance_problem(39.5)) == pytest.approx(0.15)


def test_tolerance_boundary_is_exclusive_of_the_gap():
    # gap exactly 1 point of capacity -> 0.0; just above -> the full gap.
    assert m.recovery_shortfall_kwh(_tolerance_problem(40.0)) == 0.0
    assert m.recovery_shortfall_kwh(_tolerance_problem(39.9)) == pytest.approx(0.11)


def _solve_like_runtime(soc_pct: float):
    """Size the budget as ``emergency_reserve/runtime.py`` does, then solve."""
    p = _tolerance_problem(soc_pct)
    p = dataclasses.replace(
        p,
        emergency_floor_frac=(0.41,) * N,
        recovery_grid_charge_kwh=m.recovery_shortfall_kwh(p),
        load_kwh=[0.0] * N,
        import_price=[0.4, 0.4, 0.1, 0.4, 0.4, 0.4, 0.4, 0.4],
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    return p, raw


def test_no_recovery_buy_is_planned_inside_the_tolerance():
    p, raw = _solve_like_runtime(40.4)
    assert p.recovery_grid_charge_kwh == 0.0
    assert not m._recovery_open(p)
    assert float(raw.charge_ac_kwh.max()) < 1e-9


def test_recovery_buy_is_planned_for_a_real_shortfall():
    p, raw = _solve_like_runtime(39.5)
    assert p.recovery_grid_charge_kwh == pytest.approx(0.15)
    assert m._recovery_open(p)
    assert float(raw.charge_ac_kwh.sum()) > 1e-6
    assert raw.soc_kwh[-1] > 3.95 + 1e-3


# --- hard floor: a start gap inside the tolerance forces no charge (#4163) ---

_BIG = BatterySpec(capacity_kwh=20.0, min_soc_frac=0.1, max_soc_frac=0.95)


def _hard_floor_plan(soc_pct: float, **kw):
    p = _problem(
        battery=_BIG,
        soc0_kwh=soc_pct / 100.0 * 20.0,
        emergency_floor_frac=(0.41,) * N,
        allow_grid_charging=True,
        grid_charge_write_path=True,
        load_kwh=[0.0] * N,
        import_price=[0.4, 0.4, 0.1, 0.4, 0.4, 0.4, 0.4, 0.4],
        export_price=[0.05] * N,
        **kw,
    )
    raw = m.build_and_solve(p)
    assert raw.status == "Optimal"
    return p, raw


@pytest.mark.parametrize("block", [False, True])
def test_hard_floor_inside_tolerance_forces_no_step0_charge(block):
    _, raw = _hard_floor_plan(40.4, block_arbitrage=block)
    assert float(raw.charge_ac_kwh[0]) < 1e-9
    assert float(raw.charge_ac_kwh.max()) < 1e-9


def test_hard_floor_real_gap_is_still_recovered():
    # 2 points under the floor (0.4 kWh): outside the tolerance, full recovery.
    _, raw = _hard_floor_plan(39.0, block_arbitrage=False)
    assert float(raw.charge_ac_kwh.sum()) > 0.4 - 1e-6
    assert raw.soc_kwh.min() >= 0.0
    assert raw.soc_kwh[1:].min() >= 0.41 * 20.0 - 1e-6


def test_hard_floor_never_below_physical_minimum():
    lo = _BIG.capacity_kwh * _BIG.min_soc_frac
    for pct in (40.4, 39.0, 5.0):
        _, raw = _hard_floor_plan(pct, block_arbitrage=False)
        assert float(raw.soc_kwh.min()) >= min(lo, pct / 100.0 * 20.0) - 1e-6
