"""Tests for the DP versus LP comparison record (synthetic plans)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.compare import (
    CommonWindow,
    PlanSummary,
    common_window,
    compare_plans,
    compare_summaries,
    comparison_for_insight,
    soc_adjustment,
    summary_from_legacy_plan,
    summary_from_plan,
    window_summary,
)

IMP = [0.30, 0.10, 0.25]
EXP = [0.05, 0.02, 0.04]


def _plan(charge0=0.0, discharge0=0.0, end_soc=3.0, objective=1.5) -> PlanResult:
    imps, exps = [1.0, 2.0, 0.5], [0.0, 0.5, 0.2]
    steps = tuple(
        StepPlan(
            step=t,
            import_kwh=imps[t],
            export_kwh=exps[t],
            charge_ac_kwh=charge0 if t == 0 else 0.0,
            discharge_ac_kwh=discharge0 if t == 0 else 0.0,
            pv_used_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=end_soc,
            stored_energy_value_eur_kwh=0.0,
        )
        for t in range(3)
    )
    return PlanResult(
        status="optimal",
        objective_eur=objective,
        breakdown=ObjectiveBreakdown(objective, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=steps,
        end_soc_kwh=end_soc,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )


def test_identical_plans() -> None:
    lp = _plan(charge0=1.0)
    r = compare_plans(summary_from_plan(lp), lp, IMP, EXP, 0.2)
    assert r.delta_eur == 0
    assert r.soc_adjusted_delta_eur == 0
    assert r.first_action_agrees is True
    assert r.dp_cost_eur == pytest.approx(0.30 + 0.20 + 0.125 - 0.01 - 0.008)


def test_higher_end_soc_is_credited() -> None:
    lp = _plan(end_soc=5.0)
    dp = summary_from_plan(_plan(end_soc=3.0))
    r = compare_plans(dp, lp, IMP, EXP, 0.17)
    assert r.soc_adjusted_delta_eur == pytest.approx(2 * 0.17, abs=1e-9)
    assert (r.dp_end_soc_kwh, r.lp_end_soc_kwh) == (3.0, 5.0)
    assert r.lp_objective_eur == 1.5


def test_mismatched_lengths_raise() -> None:
    lp = _plan()
    with pytest.raises(ValueError, match="sequences must have"):
        compare_plans(summary_from_plan(lp), lp, IMP[:2], EXP, 0.2)
    dp = summary_from_plan(lp)
    short = type(dp)(
        dp.grid_import_kwh[:2],
        dp.grid_export_kwh,
        dp.battery_charge_kwh,
        dp.battery_discharge_kwh,
        dp.end_soc_kwh,
    )
    with pytest.raises(ValueError, match="sequences must have"):
        compare_plans(short, lp, IMP, EXP, 0.2)


@pytest.mark.parametrize(("gap", "agrees"), [(0.04, True), (0.06, False)])
def test_first_action_tolerance(gap: float, agrees: bool) -> None:
    dp = summary_from_plan(_plan(charge0=1.0))
    lp = _plan(charge0=1.0 + gap)
    assert compare_plans(dp, lp, IMP, EXP, 0.2).first_action_agrees is agrees
    dp2 = summary_from_plan(_plan())
    lp2 = _plan(discharge0=gap)
    assert compare_plans(dp2, lp2, IMP, EXP, 0.2).first_action_agrees is agrees


STEP = timedelta(minutes=15)
T0 = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)


def _legacy(indices=(10, 11, 12), available=True):
    ivs = tuple(
        SimpleNamespace(
            index=i,
            start_energy_dc_kwh=2.0 + k,
            grid_import_kwh=1.0 + k,
            grid_export_kwh=0.1 * k,
            battery_charge_ac_kwh=0.5 * k,
            battery_discharge_ac_kwh=0.25 * k,
        )
        for k, i in enumerate(indices)
    )
    return SimpleNamespace(intervals=ivs, available=available, end_energy_dc_kwh=9.0)


def test_legacy_plan_maps_to_summary() -> None:
    s = summary_from_legacy_plan(_legacy())
    assert s is not None
    assert s.grid_import_kwh == (1.0, 2.0, 3.0)
    assert s.battery_discharge_kwh == (0.0, 0.25, 0.5)
    assert s.soc_kwh == (3.0, 4.0, 9.0)
    assert s.end_soc_kwh == 9.0


def test_legacy_plan_unusable_cases_give_none() -> None:
    assert summary_from_legacy_plan(None) is None
    assert summary_from_legacy_plan(_legacy(available=False)) is None
    assert summary_from_legacy_plan(_legacy(indices=())) is None
    assert summary_from_legacy_plan(_legacy(indices=(10, 12))) is None


def test_summary_from_plan_carries_soc_and_old_form_has_none() -> None:
    assert summary_from_plan(_plan(end_soc=3.0)).soc_kwh == (3.0, 3.0, 3.0)
    assert PlanSummary((), (), (), (), 0.0).soc_kwh == ()


def test_common_window_alignment() -> None:
    def starts(first, n):
        return [first + i * STEP for i in range(n)]

    assert common_window(starts(T0 + STEP, 150), T0, 150, 192, STEP) == CommonWindow(
        0, 1, 150
    )
    assert common_window(starts(T0, 5), T0, 5, 5, STEP) == CommonWindow(0, 0, 5)
    assert common_window(starts(T0 - 2 * STEP, 8), T0, 8, 192, STEP) == CommonWindow(
        2, 0, 6
    )
    assert common_window(starts(T0 + 2 * STEP, 5), T0, 5, 9, STEP) == "misaligned"
    assert (
        common_window(starts(T0 + timedelta(minutes=5), 5), T0, 5, 9, STEP)
        == "misaligned"
    )
    assert common_window(starts(T0 - STEP, 1), T0, 1, 9, STEP) == "misaligned"


def test_common_window_length_and_gap() -> None:
    dp = [T0 + STEP + i * STEP for i in range(200)]
    assert common_window(dp, T0, 200, 192, STEP) == CommonWindow(0, 1, 191)
    gapped = [T0 + STEP, T0 + 2 * STEP, T0 + 4 * STEP, T0 + 5 * STEP]
    assert common_window(gapped, T0, 4, 50, STEP) == CommonWindow(0, 1, 2)


def test_window_summary_end_soc_and_errors() -> None:
    s = summary_from_legacy_plan(_legacy())
    w = window_summary(s, 0, 2)
    assert w.end_soc_kwh == 4.0 and w.grid_import_kwh == (1.0, 2.0)
    assert window_summary(s, 1, 2).end_soc_kwh == s.end_soc_kwh == 9.0
    with pytest.raises(ValueError, match="window"):
        window_summary(s, 2, 2)
    with pytest.raises(ValueError, match="window"):
        window_summary(PlanSummary((1.0,), (0.0,), (0.0,), (0.0,), 1.0), 0, 1)


def test_four_step_window_hand_computed_comparison() -> None:
    dp = PlanSummary(
        (1.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 0.5, 0.5),
        (0.0,) * 4,
        (0.0,) * 4,
        2.0,
        (2.0,) * 4,
    )
    lp = PlanSummary(
        (0.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0,) * 4,
        (0.0,) * 4,
        3.0,
        (3.0,) * 4,
    )
    imp, exp = [0.3] * 4, [0.1] * 4
    r = compare_summaries(dp, lp, imp, exp, 0.2)
    # dp cost 0.6 - 0.1 = 0.5, lp cost 0.3 - 0.1 = 0.2
    c = comparison_for_insight(r, 0.2)
    assert c.a_net_eur == pytest.approx(-0.5 + 2.0 * 0.2)
    assert c.b_net_eur == pytest.approx(-0.2 + 3.0 * 0.2)
    assert c.delta_eur == pytest.approx(-0.3 - 0.2)
    assert c.delta_eur == pytest.approx(-r.soc_adjusted_delta_eur)
    assert (c.a_end_soc_kwh, c.b_end_soc_kwh) == (2.0, 3.0)
    assert c.soc_price_eur_kwh == 0.2 and c.label == "shadow-estimate"


def test_soc_adjustment() -> None:
    assert soc_adjustment(2.0, 1.0, 0.2) == pytest.approx(0.2)
    assert soc_adjustment(1.0, 2.0, 0.2) == pytest.approx(-0.2)


def test_soc_kwh_length_is_checked_only_when_non_empty() -> None:
    lp = _plan()
    base = summary_from_plan(lp)
    for field in ("dp", "lp"):
        bad = PlanSummary(
            base.grid_import_kwh,
            base.grid_export_kwh,
            base.battery_charge_kwh,
            base.battery_discharge_kwh,
            base.end_soc_kwh,
            (1.0, 2.0),
        )
        dp_s, lp_s = (bad, base) if field == "dp" else (base, bad)
        with pytest.raises(ValueError, match=f"{field} soc_kwh"):
            compare_summaries(dp_s, lp_s, IMP, EXP, 0.2)
    empty = PlanSummary(
        base.grid_import_kwh,
        base.grid_export_kwh,
        base.battery_charge_kwh,
        base.battery_discharge_kwh,
        base.end_soc_kwh,
    )
    compare_summaries(empty, base, IMP, EXP, 0.2)
    compare_summaries(base, empty, IMP, EXP, 0.2)
