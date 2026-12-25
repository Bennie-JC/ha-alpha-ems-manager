"""Single frozen snapshot of the current plan for sensors and diagnostics (pure Python).

``active_strategy`` says whose plan is used (``native`` is the AlphaESS own
mode). It is independent of the control mode (off/shadow/active), which says
whether commands may be sent; the dashboard shows both. Every unknown value
is ``None``, never 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from ..optimizer.result import PlanResult
from .accounting import NetReturn
from .explain import Action, Explanation, _action, explain_step
from .recovery_label import RecoveryContext, classify_recovery
from .start_advice import StartAdvice
from .terminal_share import breakeven_avoided_ac

Strategy = Literal["lp", "dp", "native", "off"]


@dataclass(frozen=True)
class InsightSnapshot:
    plan_horizon_end: datetime | None
    plan_horizon_h: float | None
    next_action: Action | None
    next_action_reason: Explanation | None
    plan_net_cost_eur: float | None
    plan_terminal_value_eur: float | None
    solve_time_ms: float | None
    active_strategy: Strategy
    fallback_reason: str | None
    net_today_eur: float | None
    net_month_eur: float | None
    #: Components behind the two totals, when the accounting provides them.
    net_today: NetReturn | None = None
    net_month: NetReturn | None = None
    #: Advisory cheapest start window of one deferrable appliance; advice only.
    start_advice: StartAdvice | None = None
    #: Absolute start of that window (tz-aware); ``None`` without a plan start.
    start_advice_at: datetime | None = None
    #: Minutes of today / this month that could not be integrated into the totals.
    incomplete_minutes_today: float = 0.0
    incomplete_minutes_month: float = 0.0
    #: Revaluation of the stored energy, kept apart from the realized totals.
    soc_revaluation_today_eur: float | None = None
    soc_revaluation_month_eur: float | None = None
    #: Local start of the day / month the totals belong to; they change in the
    #: same cycle as the values (``None`` until the first totals).
    net_today_reset: datetime | None = None
    net_month_reset: datetime | None = None
    #: First (highest) terminal slope in EUR per kWh and where it came from
    #: (``None`` without a plan or, for the slope, without a terminal value).
    plan_terminal_slope_eur_kwh: float | None = None
    plan_terminal_basis: str | None = None
    plan_horizon_steps: int | None = None
    plan_horizon_limit_reason: str | None = None
    plan_day2_pv_used: bool | None = None
    #: Avoided import price (EUR per kWh AC) at which a kWh stored at the plan
    #: end breaks even: ``(slope + wear) / eta_d``; ``None`` without a slope.
    plan_terminal_breakeven_avoided_ac_eur_kwh: float | None = None


def build_snapshot(
    result: PlanResult | None,
    *,
    plan_start: datetime | None,
    step_h: float,
    import_price_now: float | None,
    export_price_now: float | None,
    active_strategy: Strategy,
    fallback_reason: str | None,
    solve_time_ms: float | None,
    net_today_eur: float | None,
    net_month_eur: float | None,
    start_advice: StartAdvice | None = None,
    incomplete_minutes_today: float = 0.0,
    incomplete_minutes_month: float = 0.0,
    soc_revaluation_today_eur: float | None = None,
    soc_revaluation_month_eur: float | None = None,
    net_today_reset: datetime | None = None,
    net_month_reset: datetime | None = None,
    terminal_slope_eur_kwh: float | None = None,
    terminal_basis: str | None = None,
    horizon_limit_reason: str | None = None,
    day2_pv_used: bool | None = None,
    recovery: RecoveryContext | None = None,
    net_today: NetReturn | None = None,
    net_month: NetReturn | None = None,
    eta_discharge: float = 1.0,
    wear_eur_per_dc_kwh: float = 0.0,
) -> InsightSnapshot:
    """Build the snapshot; step 0 of ``result`` is the current quarter.

    With ``recovery`` a step-0 grid charge inside the reserve-recovery budget
    is labelled ``reserve_recovery_buy``; later steps are not shown here.

    ``plan_net_cost_eur`` is import + export + wear (real cash flows plus
    wear; export is negative revenue). Margin and spill penalty are virtual
    planning terms and left out. ``plan_terminal_value_eur`` is the value of
    the energy left at the horizon end (sign flipped from the cost term).
    """
    common = {
        "active_strategy": active_strategy,
        "fallback_reason": fallback_reason,
        "solve_time_ms": solve_time_ms,
        "net_today_eur": net_today_eur,
        "net_month_eur": net_month_eur,
        "net_today": net_today,
        "net_month": net_month,
        "incomplete_minutes_today": incomplete_minutes_today,
        "incomplete_minutes_month": incomplete_minutes_month,
        "soc_revaluation_today_eur": soc_revaluation_today_eur,
        "soc_revaluation_month_eur": soc_revaluation_month_eur,
        "net_today_reset": net_today_reset,
        "net_month_reset": net_month_reset,
    }
    advice_at = (
        None
        if plan_start is None or start_advice is None
        else plan_start + start_advice.start_step * timedelta(hours=step_h)
    )
    common["start_advice"] = start_advice
    common["start_advice_at"] = advice_at
    if result is None or not result.steps:
        return InsightSnapshot(None, None, None, None, None, None, **common)
    horizon_h = len(result.steps) * step_h
    horizon_end = (
        None if plan_start is None else plan_start + timedelta(hours=horizon_h)
    )
    if import_price_now is None or export_price_now is None:
        action, reason = _action(result.steps[0], 1e-3), None
    else:
        reason = explain_step(
            result,
            0,
            import_price=import_price_now,
            export_price=export_price_now,
            eta_discharge=eta_discharge,
            wear_eur_per_dc_kwh=wear_eur_per_dc_kwh,
        )
        action = reason.action
        if recovery is not None:
            label = classify_recovery(result, recovery)[0]
            if label is not None:
                reason = Explanation(
                    Action.CHARGE,
                    "reserve_recovery_buy",
                    (
                        ("shortfall_kwh", recovery.shortfall_kwh),
                        ("budget_kwh", label.remaining_kwh),
                        ("floor_kwh", recovery.floor_kwh),
                    ),
                    reason.binding,
                    recovery.mode,
                )
                action = reason.action
    b = result.breakdown
    return InsightSnapshot(
        plan_horizon_end=horizon_end,
        plan_horizon_h=horizon_h,
        next_action=action,
        next_action_reason=reason,
        plan_net_cost_eur=b.import_eur + b.export_eur + b.wear_eur,
        plan_terminal_value_eur=-b.terminal_eur,
        plan_terminal_slope_eur_kwh=terminal_slope_eur_kwh,
        plan_terminal_basis=terminal_basis,
        plan_horizon_steps=len(result.steps),
        plan_horizon_limit_reason=horizon_limit_reason,
        plan_day2_pv_used=day2_pv_used,
        plan_terminal_breakeven_avoided_ac_eur_kwh=breakeven_avoided_ac(
            terminal_slope_eur_kwh, wear_eur_per_dc_kwh, eta_discharge
        ),
        **common,
    )
