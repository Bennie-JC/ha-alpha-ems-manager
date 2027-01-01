"""Single frozen snapshot of the current plan for sensors and diagnostics (pure Python).

``active_strategy`` says whose plan is used (``native`` is the AlphaESS own
mode). It is independent of the control mode (off/shadow/active), which says
whether commands may be sent; the dashboard shows both. Every unknown value
is ``None``, never 0.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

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
    #: Realised cash of this local week (Monday start) and year: sealed days plus
    #: the open day, no SoC revaluation. ``None`` without any day in the period.
    net_week_eur: float | None = None
    net_year_eur: float | None = None
    net_week_reset: datetime | None = None
    net_year_reset: datetime | None = None
    incomplete_minutes_week: float = 0.0
    incomplete_minutes_year: float = 0.0
    soc_revaluation_week_eur: float | None = None
    soc_revaluation_year_eur: float | None = None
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
    #: Shadow diagnostics: building blocks of the terminal value and the full
    #: objective breakdown, as ``(name, value)`` pairs so the
    #: snapshot stays hashable (values: number, str, tuple of numbers or None).
    #: ``None`` without a plan; the terminal block also without a terminal value.
    plan_terminal_detail: tuple[tuple[str, Any], ...] | None = None
    plan_objective_breakdown: tuple[tuple[str, Any], ...] | None = None


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def terminal_detail(
    terminal: Any,
    soc_end_kwh: Any,
    soc_lo_kwh: Any,
    basis: str | None,
    outlook: Any = None,
    shadow: Any = None,
) -> tuple[tuple[str, Any], ...] | None:
    """Building blocks of the terminal value ``min_i(a_i + s_i * x)`` (shadow).

    ``x = soc_end - soc_lo`` (unclamped, as in the LP segment rows).
    ``binding_segment`` is the index of the minimising
    segment. ``outlook`` is the conservative-outlook price detail (mean, p25,
    trailing mean, clamp, binding) or ``None`` on other paths. ``shadow`` is the
    day-type shadow ``(proxy, target, shadow_slope, reason)`` or ``None`` (option
    off): the shadow delta fields are the shadow slope minus the first live slope,
    and that times ``x_kwh``; all ``None`` without the shadow. Read-only;
    ``None`` without a terminal value.
    """
    if terminal is None:
        return None
    slopes = tuple(float(v) for v in terminal.slopes_eur_kwh)
    intercepts = tuple(float(v) for v in terminal.intercepts())
    end, lo = _finite(soc_end_kwh), _finite(soc_lo_kwh)
    x = None if end is None or lo is None else end - lo
    binding = None
    if x is not None and slopes:
        values = [a + s * x for a, s in zip(intercepts, slopes, strict=True)]
        binding = values.index(min(values))
    ol = outlook if isinstance(outlook, tuple) and len(outlook) == 5 else None
    sh = shadow if isinstance(shadow, tuple) and len(shadow) == 4 else None
    sh_slope = None if sh is None else _finite(sh[2])
    sh_delta = None
    if sh_slope is not None and slopes:
        sh_delta = sh_slope - slopes[0]
    return (
        ("soc_end_kwh", end),
        ("soc_lo_kwh", lo),
        ("x_kwh", x),
        ("usable_kwh", _finite(terminal.usable_kwh)),
        ("breakpoints_kwh", tuple(float(v) for v in terminal.breakpoints_kwh)),
        ("slopes_eur_kwh", slopes),
        ("intercepts_eur", intercepts),
        ("binding_segment", binding),
        ("terminal_basis", basis),
        ("outlook_price_eur_kwh", None if ol is None else _finite(ol[0])),
        ("outlook_p25_eur_kwh", None if ol is None else _finite(ol[1])),
        ("trailing_mean_eur_kwh", None if ol is None else _finite(ol[2])),
        ("clamp_eur_kwh", None if ol is None else _finite(ol[3])),
        ("clamp_binding", None if ol is None else ol[4]),
        ("daytype_proxy", None if sh is None else sh[0]),
        ("daytype_target", None if sh is None else sh[1]),
        ("shadow_slope_eur_kwh", sh_slope),
        ("shadow_slope_delta_eur_kwh", sh_delta),
        (
            "shadow_value_delta_eur",
            None if sh_delta is None or x is None else sh_delta * x,
        ),
        ("shadow_reason", None if sh is None else sh[3]),
    )


def objective_breakdown(
    result: Any, eta_discharge: float, wear_eur_per_dc_kwh: float
) -> tuple[tuple[str, Any], ...]:
    """Raw LP objective terms in EUR plus the wear inputs (shadow, read-only).

    ``discharge_dc_kwh`` is the planned AC discharge divided by
    ``eta_discharge`` (the DC form of the wear term).
    """
    b = result.breakdown
    eta = _finite(eta_discharge)
    ac = sum(s.discharge_ac_kwh for s in result.steps)
    slack = dict(getattr(b, "slack_c_by_load", None) or {})
    slack_keys: list[tuple[str, Any]] = []
    for name, (total, peak, steps, first) in slack.items():
        key = re.sub(r"[^a-z0-9]", "_", str(name).lower())
        slack_keys += [
            (f"slack_{key}_total_c", _finite(total)),
            (f"slack_{key}_max_c", _finite(peak)),
            (f"slack_{key}_steps", int(steps)),
            (f"slack_{key}_first_step", int(first)),
        ]
    return (
        ("import_eur", b.import_eur),
        ("export_eur", b.export_eur),
        ("wear_eur", b.wear_eur),
        ("margin_eur", b.margin_eur),
        ("spill_eur", b.spill_penalty_eur),
        ("terminal_eur", b.terminal_eur),
        ("penalty_eur", b.penalty_eur),
        ("slack_penalty_units_c", _finite(sum(v[0] for v in slack.values()))),
        *slack_keys,
        ("discharge_dc_kwh", None if not eta else ac / eta),
        ("wear_eur_per_dc_kwh", _finite(wear_eur_per_dc_kwh)),
        ("eta_discharge", eta),
    )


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
    net_week_eur: float | None = None,
    net_year_eur: float | None = None,
    net_week_reset: datetime | None = None,
    net_year_reset: datetime | None = None,
    incomplete_minutes_week: float = 0.0,
    incomplete_minutes_year: float = 0.0,
    soc_revaluation_week_eur: float | None = None,
    soc_revaluation_year_eur: float | None = None,
    terminal_slope_eur_kwh: float | None = None,
    terminal_basis: str | None = None,
    terminal_outlook: Any = None,
    terminal_shadow: Any = None,
    horizon_limit_reason: str | None = None,
    day2_pv_used: bool | None = None,
    recovery: RecoveryContext | None = None,
    net_today: NetReturn | None = None,
    net_month: NetReturn | None = None,
    eta_discharge: float = 1.0,
    wear_eur_per_dc_kwh: float = 0.0,
    terminal: Any = None,
    soc_lo_kwh: float | None = None,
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
        "net_week_eur": net_week_eur,
        "net_year_eur": net_year_eur,
        "net_week_reset": net_week_reset,
        "net_year_reset": net_year_reset,
        "incomplete_minutes_week": incomplete_minutes_week,
        "incomplete_minutes_year": incomplete_minutes_year,
        "soc_revaluation_week_eur": soc_revaluation_week_eur,
        "soc_revaluation_year_eur": soc_revaluation_year_eur,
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
        plan_terminal_detail=terminal_detail(
            terminal,
            result.end_soc_kwh,
            soc_lo_kwh,
            terminal_basis,
            terminal_outlook,
            terminal_shadow,
        ),
        plan_objective_breakdown=objective_breakdown(
            result, eta_discharge, wear_eur_per_dc_kwh
        ),
        **common,
    )
