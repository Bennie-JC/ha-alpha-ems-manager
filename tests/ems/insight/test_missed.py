"""Missed value versus perfect foresight."""

from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
)
from custom_components.alpha_ems_manager.ems.insight.comparison import (
    StrategyRun,
)
from custom_components.alpha_ems_manager.ems.insight.missed import (
    StepActual,
    curtailment_value,
    missed_value,
    plan_to_flows,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    solve_plan,
)

DT = 0.25
T0 = datetime(2026, 1, 1, tzinfo=UTC)
BATT = BatterySpec(
    capacity_kwh=2.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    max_charge_kw=2.0,
    max_discharge_kw=2.0,
    bands=(EfficiencyBand(2.0, 1.0, 1.0),),
)
INV = InverterSpec(max_ac_kw=10.0, curtail_supported=False)
SOC0 = 1.0
IMP = [0.10, 0.10, 0.30, 0.30, 0.10, 0.20]
LOAD = [0.5, 0.0, 0.5, 0.5, 0.0, 0.5]


def _actuals(imp=IMP, load=LOAD):
    return [
        StepActual(T0 + timedelta(minutes=15 * i), load[i], 0.0, imp[i], 0.0)
        for i in range(len(imp))
    ]


def _make(actuals, soc0, min_end, allow_curtail=False, wear=0.0):
    n = len(actuals)
    assert min_end >= 0
    return Problem(
        steps=n,
        step_h=DT,
        import_price=[a.import_price for a in actuals],
        export_price=[a.export_price for a in actuals],
        load_kwh=[a.load_kwh for a in actuals],
        pv_kwh=[a.pv_kwh for a in actuals],
        battery=replace(BATT, wear_eur_per_dc_kwh=wear),
        inverter=replace(INV, curtail_supported=allow_curtail),
        soc0_kwh=soc0,
        terminal=_floor(min_end),
    )


def _floor(min_end):
    from custom_components.alpha_ems_manager.ems.optimizer.terminal import (
        TerminalValue,
    )

    # Steep value up to the required end SoC, none above: a floor of min_end.
    return TerminalValue(
        usable_kwh=2.0, breakpoints_kwh=(min_end,), slopes_eur_kwh=(10.0, 0.0)
    )


def _hold_run(actuals, soc=SOC0):
    flows = [
        StepFlow(
            a.start,
            DT,
            a.load_kwh,
            a.pv_kwh,
            max(0.0, a.load_kwh - a.pv_kwh),
            0.0,
            0.0,
            soc,
            discharge_dc_kwh=0.0,
        )
        for a in actuals
    ]
    return StrategyRun("hold", flows, soc, "simulated")


def _enumerated_best(actuals) -> float:
    """Best saving versus no battery on a 0.5 kWh grid (efficiency 1, wear 0)."""
    best = 0.0
    for acts in itertools.product((-0.5, 0.0, 0.5), repeat=len(actuals)):
        soc, saving, ok = SOC0, 0.0, True
        for a, x in zip(actuals, acts, strict=True):
            soc += x
            imp = a.load_kwh + x
            if not 0.0 <= soc <= 2.0 or imp < 0:
                ok = False
                break
            saving += a.import_price * (a.load_kwh - imp)
        if ok and soc >= SOC0 - 1e-9:
            best = max(best, saving)
    return best


def test_hold_through_peak_matches_enumeration() -> None:
    actuals = _actuals()
    rep = missed_value(_hold_run(actuals), actuals, _make, 0.0, 0.0, True)
    assert rep.realised_eur == pytest.approx(0.0, abs=1e-9)
    assert rep.lost_eur == pytest.approx(_enumerated_best(actuals), abs=0.01)
    assert rep.lost_eur > 0.05
    assert rep.bound_label == "upper-bound"
    assert rep.end_soc_actual_kwh == SOC0
    assert rep.end_soc_perfect_kwh >= SOC0 - 1e-6
    assert isinstance(rep.lp_objective_eur, float)


def test_realised_equals_perfect_loses_nothing() -> None:
    actuals = _actuals()
    plan = solve_plan(_make(actuals, SOC0, SOC0))
    run = StrategyRun(
        "perfect", plan_to_flows(plan, actuals, DT, SOC0), SOC0, "simulated"
    )
    rep = missed_value(run, actuals, _make, 0.0, 0.0, True)
    assert abs(rep.lost_eur) <= 0.01


def test_not_same_physics_is_near_upper_bound() -> None:
    actuals = _actuals()
    rep = missed_value(_hold_run(actuals), actuals, _make, 0.0, 0.0, False)
    assert rep.bound_label == "near-upper-bound"


@pytest.mark.parametrize("flat", [True, False])
def test_lost_not_negative(flat: bool) -> None:
    imp = [0.2] * 6 if flat else [0.3, 0.1, 0.1, 0.4, 0.2, 0.1]
    actuals = _actuals(imp)
    rep = missed_value(
        _hold_run(actuals), actuals, partial(_make, wear=0.01), 0.01, 0.1, True
    )
    assert rep.lost_eur >= -0.01


def test_length_mismatch_raises() -> None:
    actuals = _actuals()
    with pytest.raises(ValueError, match="same number"):
        missed_value(_hold_run(actuals[:-1]), actuals, _make, 0.0, 0.0, True)


def _pv_actuals(exp_price):
    # PV surplus with no load: exports earn exp_price per kWh.
    return [
        StepActual(T0 + timedelta(minutes=15 * i), 0.0, 1.0, 0.30, exp_price)
        for i in range(6)
    ]


def test_curtailment_value_positive_with_negative_export_prices() -> None:
    actuals = _pv_actuals(-0.10)
    val = curtailment_value(actuals, 1.0, 1.0, _make)
    assert val.eur > 0
    assert val.kwh_curtailed > 0
    assert val.executable is False


def test_curtailment_value_zero_with_positive_export_prices() -> None:
    val = curtailment_value(_pv_actuals(0.05), 1.0, 1.0, _make)
    assert val.eur == 0.0
    assert val.kwh_curtailed == 0.0
    assert val.executable is False


def test_curtailment_replays_end_at_or_above_the_floor() -> None:
    seen = []

    def spy(actuals, soc0, min_end, allow_curtail):
        seen.append((min_end, allow_curtail))
        return _make(actuals, soc0, min_end, allow_curtail)

    curtailment_value(_pv_actuals(-0.10), 1.0, 1.5, spy)
    assert seen == [(1.5, False), (1.5, True)]

    def no_floor(actuals, soc0, min_end, allow_curtail):
        return replace(_make(actuals, soc0, 1.0, allow_curtail), terminal=None)

    with pytest.raises(ValueError, match="min_end_soc_kwh"):
        curtailment_value(_pv_actuals(0.05), 0.0, 1.0, no_floor)


def test_make_default_builds_the_same_problem() -> None:
    actuals = _actuals()
    assert _make(actuals, SOC0, SOC0) == _make(actuals, SOC0, SOC0, False)
    assert _make(actuals, SOC0, SOC0, True).inverter.curtail_supported is True


def test_missed_report_carries_the_hindsight_flows():
    actuals = _actuals()
    run = StrategyRun(
        "actual",
        [
            StepFlow(
                a.start,
                DT,
                a.load_kwh,
                0.0,
                a.load_kwh,
                0.0,
                0.0,
                SOC0,
                discharge_dc_kwh=0.0,
            )
            for a in actuals
        ],
        SOC0,
        "measured",
    )
    report = missed_value(run, actuals, _make, 0.0, 0.0, True)
    assert len(report.perfect_flows) == len(actuals)
    assert report.perfect_flows[-1].soc_end_kwh >= SOC0 - 1e-6
