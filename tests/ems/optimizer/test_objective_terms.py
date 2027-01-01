"""The LP objective counts losses, wear and residual value; the hurdle gates trades.

Facts verified in code (ems/optimizer) and pinned below with small synthetic
problems. Assertions are directional, never exact objective coefficients.

* Conversion losses: charge and discharge are split per efficiency band and
  each segment column carries its own efficiency in the SoC equation
  (``model.py`` module docstring, ``BatterySpec.charge_segments``).
* Wear: ``wear_eur_per_dc_kwh`` is charged per DC kWh taken out of the
  battery, on each discharge segment column (``model.py``, objective block).
* Residual value: ``Problem.terminal`` adds the concave value of the end SoC
  above the minimum SoC (``optimizer/terminal.py``).
* Minimum trade gain: ``margins.effective_hurdle`` collapses trade gain, grid
  charge margin and wear into one EUR per AC kWh charged from the grid, which
  the LP adds as the cost of ``grid_charge`` (``Problem.hurdle_eur_kwh``).

No term was found missing, so there is no xfail here. No fixture builds a
reserve floor, so the three emergency-reserve states do not apply.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    TerminalValue,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    effective_hurdle,
)

N = 8
HALF = N // 2
INV = InverterSpec(max_ac_kw=10.0, curtail_supported=False)


def _battery(eta: float = 1.0, wear: float = 0.0) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=8.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, eta, eta),),
        wear_eur_per_dc_kwh=wear,
    )


def _solve(
    low: float,
    high: float,
    *,
    eta: float = 1.0,
    wear: float = 0.0,
    hurdle: float = 0.0,
    terminal: TerminalValue | None = None,
    flat_load: float = 0.0,
):
    """Cheap first half, expensive second half; load only in the second half."""
    problem = Problem(
        steps=N,
        step_h=0.25,
        import_price=[low] * HALF + [high] * HALF,
        export_price=[0.0] * N,
        load_kwh=[flat_load] * HALF + [max(flat_load, 0.5)] * HALF,
        pv_kwh=[0.0] * N,
        battery=_battery(eta, wear),
        inverter=INV,
        soc0_kwh=0.0,
        terminal=terminal,
        hurdle_eur_kwh=hurdle,
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return sol


def _cycled_kwh(sol) -> float:
    return float(sol.discharge_ac_kwh.sum())


def test_conversion_losses_remove_a_thin_spread_cycle():
    # Spread 0.02: profitable lossless, not after a 0.9 * 0.9 round trip.
    assert _cycled_kwh(_solve(0.10, 0.12, eta=1.0)) > 1.0
    assert _cycled_kwh(_solve(0.10, 0.12, eta=0.9)) == pytest.approx(0.0, abs=1e-6)


def test_wear_per_dc_kwh_removes_a_cycle():
    assert _cycled_kwh(_solve(0.10, 0.20, wear=0.0)) > 1.0
    # Wear 0.15 per DC kWh exceeds the 0.10 spread.
    assert _cycled_kwh(_solve(0.10, 0.20, wear=0.15)) == pytest.approx(0.0, abs=1e-6)


def test_terminal_slope_raises_end_soc():
    # Flat price, load every step: without residual value the battery ends empty.
    def end_soc(slope: float) -> float:
        term = TerminalValue.constant(8.0, slope)
        return _solve(0.30, 0.30, terminal=term, flat_load=0.1).end_soc_kwh

    assert end_soc(0.0) == pytest.approx(0.0, abs=1e-6)
    low, high = end_soc(0.2), end_soc(0.5)
    assert high > 1.0
    assert high >= low


@pytest.mark.parametrize("min_trade_gain_eur", [0.5])
def test_minimum_trade_gain_blocks_marginal_cycle(min_trade_gain_eur):
    cycle_kwh = 5.0
    hurdle = effective_hurdle(min_trade_gain_eur, cycle_kwh, 0.0, 0.0, 1.0)
    assert hurdle == pytest.approx(0.1)
    low = 0.10
    below = _solve(low, low + hurdle - 0.01, hurdle=hurdle)
    above = _solve(low, low + hurdle + 0.01, hurdle=hurdle)
    assert float(below.charge_ac_kwh[:HALF].sum()) == pytest.approx(0.0, abs=1e-6)
    assert _cycled_kwh(below) == pytest.approx(0.0, abs=1e-6)
    assert float(above.charge_ac_kwh[:HALF].sum()) > 1.0
    assert _cycled_kwh(above) > 1.0


def test_wear_is_charged_once_on_the_discharge_leg_only():
    from custom_components.alpha_ems_manager.ems.optimizer import model as m

    eta, w = 0.9, 0.0965
    problem = Problem(
        steps=N,
        step_h=0.25,
        import_price=[0.1] * N,
        export_price=[0.0] * N,
        load_kwh=[0.0] * N,
        pv_kwh=[0.0] * N,
        battery=_battery(eta, w),
        inverter=INV,
        soc0_kwh=0.0,
    )
    idx = m._index(problem)
    wear = m._objective(problem, idx)["wear"]
    assert wear[idx["discharge_ac"]] == pytest.approx(w / eta)
    mask = np.ones(wear.shape, dtype=bool)
    mask[idx["discharge_ac"].ravel()] = False
    assert not wear[mask].any()  # no charge column, no house leg, nothing else
    assert not wear[idx["charge_ac"]].any()
    # The hurdle takes off the share the later discharge carries, exactly once.
    assert effective_hurdle(0.0, 8.0, 0.2, w, eta) == pytest.approx(0.2 - w * eta)


# --- export margin on battery-sourced export --------------------------------


def _export_problem(margin, *, pv: float = 0.0, soc0: float = 2.0, late_load=True):
    """Export now at 0.3515 vs self-consumption later worth 0.345 (gap 0.0065)."""
    return Problem(
        steps=N,
        step_h=0.25,
        import_price=[0.36] * HALF + [0.345] * HALF,
        export_price=[0.3515] * HALF + [0.1] * HALF,
        load_kwh=[0.0] * HALF + ([0.5] * HALF if late_load else [0.0] * HALF),
        pv_kwh=[pv] * HALF + [0.0] * HALF,
        battery=_battery(),
        inverter=INV,
        soc0_kwh=soc0,
        export_margin_eur_kwh=margin,
    )


def _exported(problem: Problem) -> float:
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return float(sol.export_kwh.sum())


def test_export_margin_default_is_zero_and_exports():
    assert Problem.__dataclass_fields__["export_margin_eur_kwh"].default == 0.0
    assert _exported(_export_problem(0.0)) == pytest.approx(2.0, abs=1e-6)


def test_export_margin_below_gap_exports_above_gap_self_consumes():
    assert _exported(_export_problem(0.003)) == pytest.approx(2.0, abs=1e-6)
    assert _exported(_export_problem(0.01)) == pytest.approx(0.0, abs=1e-6)


def test_export_margin_does_not_charge_pv_export():
    # soc0 = 0: all export is PV surplus, so even a huge margin changes nothing.
    base = _exported(_export_problem(0.0, pv=0.5, soc0=0.0, late_load=False))
    assert base == pytest.approx(0.5 * HALF, abs=1e-6)
    got = _exported(_export_problem(5.0, pv=0.5, soc0=0.0, late_load=False))
    assert got == pytest.approx(base, abs=1e-6)


def test_export_margin_charges_only_the_battery_share_beside_pv():
    # PV 0.5 kWh per step is exported free of margin; battery energy is held.
    got = _exported(_export_problem(0.01, pv=0.5, soc0=2.0))
    assert got == pytest.approx(0.5 * HALF, abs=1e-6)


def test_export_margin_per_step_holds_back_only_that_quarter():
    margins = [0.01] + [0.0] * (N - 1)
    sol = build_and_solve(_export_problem(margins, late_load=False))
    assert sol.export_kwh[0] == pytest.approx(0.0, abs=1e-6)
    assert float(sol.export_kwh.sum()) == pytest.approx(2.0, abs=1e-6)


def test_export_margin_term_value_reported():
    sol = build_and_solve(_export_problem(0.003))
    assert sol.term_values["export_margin"] == pytest.approx(0.003 * 2.0, abs=1e-6)


@pytest.mark.parametrize(
    "bad",
    [
        -0.01,
        float("nan"),
        float("inf"),
        [0.0] * (N - 1),
        [0.0] * (N + 1),
        [*[0.0] * (N - 1), -1.0],
        [float("nan"), *[0.0] * (N - 1)],
        [float("inf"), *[0.0] * (N - 1)],
    ],
)
def test_export_margin_rejects_bad_values(bad):
    with pytest.raises(ValueError, match="export_margin_eur_kwh"):
        build_and_solve(_export_problem(bad))


# --- per-load comfort slack in degC next to penalty_eur (record-only) --------


def _slack_problem(*, boiler_start=None, airco_start=None, comfort=None):
    import dataclasses

    from tests.ems.test_joint_flexible_loads import N, _airco, _boiler, _problem

    loads = []
    if boiler_start is not None:
        b = dataclasses.replace(_boiler(), start_temp_c=boiler_start)
        if comfort is not None:
            b = dataclasses.replace(b, t_comfort_c=comfort)
        loads.append(b)
    if airco_start is not None:
        loads.append(dataclasses.replace(_airco([5.0] * N), start_temp_c=airco_start))
    return _problem(loads, import_price=[0.30] * N, pv_kwh=[0.0] * N)


def _breakdown(problem):
    from custom_components.alpha_ems_manager.ems.insight.snapshot import (
        objective_breakdown,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    plan = solve_plan(problem)
    return plan, dict(objective_breakdown(plan, 0.95, 0.0))


def test_boiler_slack_reported_in_degrees_per_load():
    plan, d = _breakdown(_slack_problem(boiler_start=40.7))
    tot, peak, steps, first = plan.breakdown.slack_c_by_load["boiler"]
    assert d["slack_boiler_total_c"] == pytest.approx(tot) and tot > 0
    assert d["slack_boiler_max_c"] == pytest.approx(peak)
    assert peak <= tot
    assert d["slack_boiler_steps"] == steps >= 1
    assert d["slack_boiler_first_step"] == first
    assert d["slack_penalty_units_c"] * 1000.0 == pytest.approx(
        d["penalty_eur"], abs=1e-9
    )
    assert "slack_airco_total_c" not in d


def test_comfort_columns_are_not_counted_as_slack():
    _, d = _breakdown(_slack_problem(boiler_start=40.7, comfort=60.0))
    # comfort columns are priced apart: the slack units still match the
    # slack penalty alone (penalty_eur excludes the comfort cost).
    assert d["slack_penalty_units_c"] * 1000.0 == pytest.approx(
        d["penalty_eur"], abs=1e-9
    )
    assert d["slack_boiler_total_c"] == pytest.approx(d["slack_penalty_units_c"])


def test_airco_and_boiler_give_two_key_groups():
    _, d = _breakdown(_slack_problem(boiler_start=40.7, airco_start=30.0))
    assert "slack_boiler_total_c" in d and "slack_airco_total_c" in d
    assert d["slack_penalty_units_c"] == pytest.approx(
        d["slack_boiler_total_c"] + d["slack_airco_total_c"]
    )


def test_no_slack_has_no_keys_and_zero_units():
    _, d = _breakdown(_slack_problem(boiler_start=55.0))
    assert d["slack_penalty_units_c"] == 0.0
    assert not [k for k in d if k.startswith("slack_") and k != "slack_penalty_units_c"]


def test_report_renders_slack_keys_as_numbers():
    from custom_components.alpha_ems_manager.ems.insight.report import _detail
    from custom_components.alpha_ems_manager.ems.insight.snapshot import (
        objective_breakdown,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    plan = solve_plan(_slack_problem(boiler_start=40.7))
    out = _detail(objective_breakdown(plan, 0.95, 0.0))
    for k in ("total_c", "max_c", "steps", "first_step"):
        assert isinstance(out[f"slack_boiler_{k}"], (int, float))
    assert isinstance(out["slack_penalty_units_c"], float)


def test_night_plan_unchanged_by_slack_reporting(monkeypatch):
    from custom_components.alpha_ems_manager.ems.optimizer import model as m
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    problem = _slack_problem(boiler_start=40.7, airco_start=30.0)
    with_rec = solve_plan(problem)
    monkeypatch.setattr(m, "_slack_by_load", lambda *a, **k: {})
    without = solve_plan(problem)
    assert with_rec.breakdown.slack_c_by_load and not without.breakdown.slack_c_by_load
    for f in ("charge_ac_kwh", "discharge_ac_kwh", "soc_kwh"):
        assert np.allclose(getattr(with_rec, f, []), getattr(without, f, []))
    assert with_rec.breakdown.total_eur == without.breakdown.total_eur
    assert with_rec.breakdown.penalty_eur == without.breakdown.penalty_eur
