from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import snapshot as snap_mod
from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.insight.snapshot import (
    InsightSnapshot,
    build_snapshot,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)

START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
ETA = 0.94


def step(i=0, **kw) -> StepPlan:
    base = {
        "step": i, "import_kwh": 0.0, "export_kwh": 0.0, "charge_ac_kwh": 0.0,
        "discharge_ac_kwh": 0.0, "pv_used_kwh": 0.0, "curtailed_kwh": 0.0,
        "spill_kwh": 0.0, "soc_kwh": 5.0, "stored_energy_value_eur_kwh": 0.2,
    }  # fmt: skip
    base.update(kw)
    return StepPlan(**base)


def plan(n=4, first=None) -> PlanResult:
    steps = tuple(first if i == 0 and first else step(i) for i in range(n))
    return PlanResult(
        status="optimal", objective_eur=0.0,
        breakdown=ObjectiveBreakdown(1.5, -0.7, 0.1, 0.9, -0.4, 0.3),
        steps=steps, end_soc_kwh=5.0, curtailed_kwh=0.0, forced_spill_kwh=0.0,
    )  # fmt: skip


def build(result, **kw) -> InsightSnapshot:
    args = {
        "plan_start": START, "step_h": 0.25, "import_price_now": 0.3,
        "export_price_now": 0.05, "active_strategy": "lp",
        "fallback_reason": None, "solve_time_ms": 12.0,
        "net_today_eur": 1.0, "net_month_eur": 20.0,
    }  # fmt: skip
    args.update(kw)
    return build_snapshot(result, **args)


def test_none_result_keeps_strategy_and_fallback():
    s = build(None, active_strategy="native", fallback_reason="no_solver")
    assert (
        s.plan_horizon_end, s.plan_horizon_h, s.next_action, s.next_action_reason,
        s.plan_net_cost_eur, s.plan_terminal_value_eur,
    ) == (None,) * 6  # fmt: skip
    assert (s.active_strategy, s.fallback_reason) == ("native", "no_solver")
    assert (s.solve_time_ms, s.net_today_eur, s.net_month_eur) == (12.0, 1.0, 20.0)


def test_net_cost_ignores_margin_and_spill():
    s = build(plan())
    assert s.plan_net_cost_eur == pytest.approx(1.5 - 0.7 + 0.1, abs=1e-9)
    assert s.plan_terminal_value_eur == pytest.approx(0.4, abs=1e-9)


def test_horizon():
    s = build(plan(n=6))
    assert s.plan_horizon_h == pytest.approx(6 * 0.25)
    assert s.plan_horizon_end == datetime(2026, 1, 1, 13, 30, tzinfo=UTC)
    assert build(plan(), plan_start=None).plan_horizon_end is None


def test_next_action_from_step_zero():
    s = build(plan(first=step(discharge_ac_kwh=1.0, stored_energy_value_eur_kwh=0.1)))
    assert s.next_action is Action.DISCHARGE
    assert s.next_action_reason.reason_key == "discharge_high_price"


def test_missing_prices_give_action_without_reason():
    s = build(plan(first=step(charge_ac_kwh=1.0)), import_price_now=None)
    assert s.next_action is Action.CHARGE
    assert s.next_action_reason is None


def test_frozen_and_hashable():
    s = build(plan())
    hash(s)
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.solve_time_ms = 1.0  # type: ignore[misc]


def test_no_homeassistant_import():
    assert "homeassistant" not in Path(snap_mod.__file__).read_text()


def test_start_advice_at_is_plan_start_plus_steps():
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.insight.start_advice import (
        StartAdvice,
    )

    advice = StartAdvice(4, 6, 0.2, 0.4)
    s = build(plan(), start_advice=advice)
    assert s.start_advice == advice
    assert s.start_advice_at == START + timedelta(minutes=60)
    assert s.start_advice_at.tzinfo is not None
    assert build(plan(), start_advice=advice, plan_start=None).start_advice_at is None
    assert build(None, start_advice=advice).start_advice_at == START + timedelta(
        minutes=60
    )
    assert build(plan()).start_advice is None
    assert build(plan()).start_advice_at is None


def test_reset_and_soc_revaluation_fields_default_to_none_and_are_the_last() -> None:
    from dataclasses import fields

    from custom_components.alpha_ems_manager.ems.insight.snapshot import (
        InsightSnapshot,
    )

    names = [f.name for f in fields(InsightSnapshot)]
    assert names[-2:] == ["plan_terminal_detail", "plan_objective_breakdown"]
    assert names[-3] == "plan_terminal_breakeven_avoided_ac_eur_kwh"
    assert names[-6:-3] == [
        "plan_horizon_steps",
        "plan_horizon_limit_reason",
        "plan_day2_pv_used",
    ]
    assert names[-8:-6] == ["plan_terminal_slope_eur_kwh", "plan_terminal_basis"]
    assert names[-10:-8] == ["net_today_reset", "net_month_reset"]
    snap = build_snapshot(
        None,
        plan_start=None,
        step_h=0.25,
        import_price_now=None,
        export_price_now=None,
        active_strategy="lp",
        fallback_reason=None,
        solve_time_ms=None,
        net_today_eur=None,
        net_month_eur=None,
    )
    assert snap.net_today_reset is None and snap.net_month_reset is None
    assert snap.plan_terminal_slope_eur_kwh is None
    assert snap.plan_terminal_basis is None
    assert snap.plan_horizon_steps is None
    assert snap.plan_horizon_limit_reason is None
    assert snap.plan_day2_pv_used is None
    assert snap.soc_revaluation_today_eur is None


def test_terminal_slope_and_basis_pass_through():
    s = build(plan(), terminal_slope_eur_kwh=0.21, terminal_basis="horizon_tail")
    assert s.plan_terminal_slope_eur_kwh == 0.21
    assert s.plan_terminal_basis == "horizon_tail"
    assert s.plan_terminal_value_eur == pytest.approx(0.4, abs=1e-9)
    default = build(plan())
    assert default.plan_terminal_slope_eur_kwh is None
    assert default.plan_terminal_basis is None


def test_horizon_steps_reason_and_day2_pass_through():
    s = build(plan(), horizon_limit_reason="pv_forecast_short", day2_pv_used=True)
    assert s.plan_horizon_steps == len(plan().steps)
    assert s.plan_horizon_h == pytest.approx(s.plan_horizon_steps * 0.25)
    assert s.plan_horizon_limit_reason == "pv_forecast_short"
    assert s.plan_day2_pv_used is True


def test_no_plan_drops_terminal_slope_and_basis():
    s = build(None, terminal_slope_eur_kwh=0.21, terminal_basis="horizon_tail")
    assert s.plan_terminal_slope_eur_kwh is None
    assert s.plan_terminal_basis is None


def test_recovery_label_on_step_zero_with_params():
    from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
        RecoveryContext,
    )

    first = step(charge_ac_kwh=1.0, soc_kwh=2.0)
    ctx = RecoveryContext(floor_kwh=4.0, shortfall_kwh=3.0, soc_start_kwh=1.0)
    s = build(plan(first=first), recovery=ctx)
    r = s.next_action_reason
    assert s.next_action is Action.CHARGE
    assert r.reason_key == "reserve_recovery_buy"
    assert dict(r.params) == {
        "shortfall_kwh": 3.0, "budget_kwh": 3.0, "floor_kwh": 4.0,
    }  # fmt: skip
    assert build(plan(first=first)).next_action_reason.reason_key == (
        "charge_cheap_vs_future"
    )


def test_recovery_label_not_applied_at_or_above_the_floor():
    from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
        RecoveryContext,
    )

    first = step(charge_ac_kwh=1.0, soc_kwh=5.0)
    ctx = RecoveryContext(floor_kwh=4.0, shortfall_kwh=3.0, soc_start_kwh=4.5)
    s = build(plan(first=first), recovery=ctx)
    assert s.next_action_reason.reason_key == "charge_cheap_vs_future"


def test_build_snapshot_forwards_hold_conversion_to_the_label():
    # AC-5 (snapshot half): value 0.2802 vs price 0.2920 converted to DC
    held = plan(first=step(stored_energy_value_eur_kwh=0.2802))
    kw = {"import_price_now": 0.2920}
    assert build(held, **kw).next_action_reason.reason_key == "hold_no_spread"
    converted = build(held, eta_discharge=ETA, wear_eur_per_dc_kwh=0.01564, **kw)
    assert converted.next_action_reason.reason_key == "hold_value_above_price"


def test_breakeven_avoided_price_is_computed_from_slope_wear_and_eta():
    slope, wear = 0.134, 0.0157
    s = build(
        plan(),
        terminal_slope_eur_kwh=slope,
        wear_eur_per_dc_kwh=wear,
        eta_discharge=ETA,
    )
    assert s.plan_terminal_breakeven_avoided_ac_eur_kwh == pytest.approx(
        (slope + wear) / ETA, abs=0.001
    )
    assert build(plan()).plan_terminal_breakeven_avoided_ac_eur_kwh is None
    zero_eta = build(plan(), terminal_slope_eur_kwh=0.134, eta_discharge=0.0)
    assert zero_eta.plan_terminal_breakeven_avoided_ac_eur_kwh is None


def _terminal(slopes, edges, usable=10.0):
    from custom_components.alpha_ems_manager.ems.optimizer.terminal import (
        TerminalValue,
    )

    return TerminalValue(usable, tuple(edges), tuple(slopes))


@pytest.mark.parametrize(
    ("end", "lo", "binding"),
    [(1.0, 0.5, 0), (4.0, 0.0, 1), (9.0, 0.0, 2), (5.0, 4.0, 0), (9.0, 4.0, 1)],
)
def test_terminal_detail_binding_segment_and_recompute(end, lo, binding):
    tv = _terminal((0.30, 0.20, 0.05), (2.0, 6.0))
    d = dict(snap_mod.terminal_detail(tv, end, lo, "horizon_tail"))
    assert d["binding_segment"] == binding
    assert d["x_kwh"] == end - lo
    assert d["breakpoints_kwh"] == (2.0, 6.0)
    assert d["terminal_basis"] == "horizon_tail"
    assert list(d)[-11:] == [
        "outlook_price_eur_kwh",
        "outlook_p25_eur_kwh",
        "trailing_mean_eur_kwh",
        "clamp_eur_kwh",
        "clamp_binding",
        "daytype_proxy",
        "daytype_target",
        "shadow_slope_eur_kwh",
        "shadow_slope_delta_eur_kwh",
        "shadow_value_delta_eur",
        "shadow_reason",
    ]
    assert all(d[k] is None for k in list(d)[-11:])
    value = min(
        a + s * d["x_kwh"]
        for a, s in zip(d["intercepts_eur"], d["slopes_eur_kwh"], strict=True)
    )
    assert value == pytest.approx(tv.value(d["x_kwh"]))


def test_snapshot_reproduces_terminal_value_and_net_cost_from_blocks():
    tv = _terminal((0.30, 0.20, 0.05), (2.0, 6.0))
    r = plan()
    x = 5.0 - 1.0
    value = tv.value(x)
    bd = dataclasses.replace(r.breakdown, terminal_eur=-value)
    r = dataclasses.replace(r, breakdown=bd)
    s = build(
        r, terminal=tv, soc_lo_kwh=1.0, eta_discharge=0.9, wear_eur_per_dc_kwh=0.02
    )
    d = dict(s.plan_terminal_detail)
    o = dict(s.plan_objective_breakdown)
    recomputed = min(
        a + sl * d["x_kwh"]
        for a, sl in zip(d["intercepts_eur"], d["slopes_eur_kwh"], strict=True)
    )
    assert s.plan_terminal_value_eur == pytest.approx(recomputed)
    assert s.plan_net_cost_eur == pytest.approx(
        o["import_eur"] + o["export_eur"] + o["wear_eur"]
    )
    assert o["margin_eur"] == 0.9 and o["spill_eur"] == 0.3
    assert o["eta_discharge"] == 0.9 and o["wear_eur_per_dc_kwh"] == 0.02
    hash(s)


def test_terminal_detail_none_without_terminal_or_plan():
    assert build(plan()).plan_terminal_detail is None
    assert build(plan()).plan_objective_breakdown is not None
    s = build(None)
    assert s.plan_terminal_detail is None and s.plan_objective_breakdown is None


def test_terminal_detail_carries_the_outlook_price_fields():
    tv = _terminal((0.30, 0.20, 0.05), (2.0, 6.0))
    outlook = (0.40, 0.20, 0.30, 0.20, "p25")
    d = dict(snap_mod.terminal_detail(tv, 1.0, 0.5, "conservative_outlook", outlook))
    assert d["outlook_price_eur_kwh"] == 0.40
    assert d["outlook_p25_eur_kwh"] == 0.20
    assert d["trailing_mean_eur_kwh"] == 0.30
    assert d["clamp_eur_kwh"] == 0.20
    assert d["clamp_binding"] == "p25"


def test_terminal_detail_day_type_shadow_fields() -> None:
    tv = _terminal((0.30, 0.20, 0.05), (2.0, 6.0))
    d = dict(
        snap_mod.terminal_detail(
            tv,
            5.0,
            1.0,
            "conservative_outlook",
            None,
            ("weekend", "weekend", 0.25, None),
        )
    )
    assert (d["daytype_proxy"], d["daytype_target"]) == ("weekend", "weekend")
    assert d["shadow_slope_eur_kwh"] == 0.25
    assert d["shadow_slope_delta_eur_kwh"] == pytest.approx(-0.05)
    assert d["shadow_value_delta_eur"] == pytest.approx(-0.05 * 4.0)
    assert d["shadow_reason"] is None
    r = dict(
        snap_mod.terminal_detail(
            tv,
            5.0,
            1.0,
            "conservative_outlook",
            None,
            ("weekday", "weekend", None, "insufficient_history"),
        )
    )
    assert r["shadow_slope_eur_kwh"] is None
    assert r["shadow_value_delta_eur"] is None
    assert r["shadow_reason"] == "insufficient_history"
