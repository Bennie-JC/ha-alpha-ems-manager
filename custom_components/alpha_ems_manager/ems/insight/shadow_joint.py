"""Outcome of the EV shadow joint solve (battery, boiler, EV, export).

Pure data and arithmetic: nothing here reads Home Assistant or calls a service.
The shadow solve is a second problem beside the executed LP; its result is kept
in memory on ``ShadowRunner.shadow_joint`` and never reaches an actuator.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

STATUS_OK = "ok"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"

REASON_RECOGNITION_NOT_OK = "recognition_not_ok"
REASON_NO_EV_SPEC = "no_ev_spec"

#: Where the shadow EV need came from (``ShadowJointResult.need_source``).
NEED_SOURCE_LEARNED = "learned"
NEED_SOURCE_DEPARTURE = "departure"
NEED_SOURCE_NONE = "none"

#: Where the grid import limit of the shadow solve came from.
LIMIT_SOURCE_OPTION = "option"
LIMIT_SOURCE_UNKNOWN = "unknown"

#: Hint reported when no grid import limit is set.
LIMIT_HINT_SET_LIMIT = "set_ev_grid_import_limit_kw"


def limit_source(limit_kw: float | None) -> str:
    """``option`` when the solve was given a limit, else ``unknown`` (never assumed)."""
    return LIMIT_SOURCE_UNKNOWN if limit_kw is None else LIMIT_SOURCE_OPTION


@dataclass(frozen=True)
class ShadowJointResult:
    """One shadow joint outcome. Values are ``None`` unless ``status == "ok"``.

    ``dead_band_steps`` counts the EV steps with ``0 < p < minimum`` (the LP only
    relaxes the minimum, so the shadow cost is a lower bound) and
    ``dead_band_kwh`` is the energy a charger clamping them to off would lose.
    Both are ``None`` without a minimum. ``need_source`` is set by the runner.
    """

    status: str
    reason: str | None = None
    net_cost_eur: float | None = None
    ev_kwh: float | None = None
    boiler_kwh: float | None = None
    battery_charge_kwh: float | None = None
    battery_discharge_kwh: float | None = None
    export_kwh: float | None = None
    dead_band_steps: int | None = None
    dead_band_kwh: float | None = None
    #: Battery discharge above the house load without the EV, in EV quarters
    #: (kWh and quarters); 0 for a plan that obeys the rule.
    battery_to_car_kwh: float | None = None
    battery_to_car_quarters: int | None = None
    need_source: str | None = None
    #: Car charge stop time (local ``HH:MM``, ``None`` = bound off) and the kWh
    #: the bound removes from the reachable need; set by the runner.
    stop_time_local: str | None = None
    stop_shortfall_kwh: float | None = None
    import_limit_kw: float | None = None
    import_limit_source: str | None = None
    #: Joint and side plan priced on one basis (``price_plan_kw`` dicts) and the
    #: common assumptions (numbers or ``None``); set by the runner.
    joint: dict[str, Any] | None = None
    side: dict[str, Any] | None = None
    assumptions: dict[str, float | None] | None = None
    #: Actual charge of the current or last session (``cost_eur``, ``kwh``,
    #: ``quarters``, ``unknown_reason``); set by the runner.
    actual: dict[str, Any] | None = None
    #: Shadow peak of car + battery charge + house load (grid side, kW), the
    #: quarters above the import limit (``None`` without a limit) and a hint
    #: when no limit is set; set by the runner, never read by the executed LP.
    peak_sum_max_kw: float | None = None
    quarters_above_limit: int | None = None
    import_limit_hint: str | None = None
    #: Quarters in which a phase row of the shadow problem binds (``None`` without
    #: a per-phase connection value); set by the runner, never read by the live LP.
    phase_limit_binding_quarters: int | None = None
    #: LP cost per load, the battery and the house remainder (EUR); they add up
    #: to the plan's ``total_eur``. ``None`` when the plan carries none.
    per_load_eur: dict[str, float] | None = None
    #: Slack penalty of loads (EUR), reported apart from ``per_load_eur``.
    penalty_eur: float | None = None
    #: Shadow what-if (``surplus_routing``): surplus the battery cannot absorb,
    #: routed boiler first and the car second, and the export left over, to
    #: compare with ``export_kwh``. ``None`` without surplus data. Memory only,
    #: never executable, never read by an LP, plan or actuator.
    surplus_routed_kwh: float | None = None
    surplus_export_after_kwh: float | None = None
    #: Real EV cause (``EvInputs.reason``, e.g. ``not_connected``) beside
    #: ``reason == no_ev_spec``; ``None`` otherwise. Set by the runner.
    ev_reason: str | None = None
    #: Negative-price counters (``negative_bare_quarters``,
    #: ``negative_all_in_quarters``, ``exception_quarters_used``); set by the
    #: runner, memory only. ``None`` without them.
    negative_price: dict[str, int | None] | None = None
    #: Boiler-before-EV ordering: extra cost of the ordered plan against the same
    #: problem solved without the ordering (EUR; ``None`` when no ordering applied
    #: or the counterfactual solve failed) and whether the ordering had to be
    #: dropped as infeasible (``None`` without an ordering). Set by the runner.
    boiler_ordering_extra_eur: float | None = None
    boiler_ordering_relaxed: bool | None = None


def skipped(reason: str) -> ShadowJointResult:
    return ShadowJointResult(STATUS_SKIPPED, reason)


def failed(exc: BaseException) -> ShadowJointResult:
    return ShadowJointResult(STATUS_FAILED, type(exc).__name__)


def _load_kwh(plan: Any, kind: str, step_h: float) -> float:
    return float(
        sum(
            sum(i.kw) * step_h
            for i in plan.intents.values()
            if getattr(i, "kind", None) == kind
        )
    )


def dead_band(plan: Any, step_h: float, min_kw: float) -> tuple[int, float]:
    """Steps and kWh of the EV plan below ``min_kw`` (same rule as ``ev_intent``)."""
    steps = 0
    kwh = 0.0
    for i in plan.intents.values():
        if getattr(i, "kind", None) != "ev":
            continue
        for p in i.kw:
            if 1e-6 < p < min_kw - 1e-6:
                steps += 1
                kwh += p * step_h
    return steps, kwh


def battery_to_car(plan: Any, load_kwh: Any, ev_threshold_kw: float = 1e-6):
    """``(kWh, quarters)`` of discharge above the house load in EV quarters.

    Per quarter ``max(0, discharge - house load without the EV)``, summed over
    the quarters where the plan charges the EV.
    """
    ev = [i.kw for i in plan.intents.values() if getattr(i, "kind", None) == "ev"]
    if not ev:
        return 0.0, 0
    kwh = 0.0
    quarters = 0
    for t, sp in enumerate(plan.steps):
        if t >= len(load_kwh) or sum(col[t] for col in ev) <= ev_threshold_kw:
            continue
        excess = sp.discharge_ac_kwh - float(load_kwh[t])
        if excess > 1e-6:
            kwh += excess
            quarters += 1
    return kwh, quarters


def from_plan(
    plan: Any,
    step_h: float,
    min_kw: float | None = None,
    load_kwh: Any = None,
) -> ShadowJointResult:
    """Summarise a solved joint ``PlanResult``."""
    b = plan.breakdown
    steps, kwh = (None, None) if not min_kw else dead_band(plan, step_h, min_kw)
    b2c = battery_to_car(plan, load_kwh) if load_kwh is not None else (None, None)
    return ShadowJointResult(
        STATUS_OK,
        None,
        net_cost_eur=float(b.import_eur + b.export_eur),
        ev_kwh=_load_kwh(plan, "ev", step_h),
        boiler_kwh=_load_kwh(plan, "boiler", step_h),
        battery_charge_kwh=float(sum(s.charge_ac_kwh for s in plan.steps)),
        battery_discharge_kwh=float(sum(s.discharge_ac_kwh for s in plan.steps)),
        export_kwh=float(sum(s.export_kwh for s in plan.steps)),
        dead_band_steps=steps,
        dead_band_kwh=kwh,
        battery_to_car_kwh=b2c[0],
        battery_to_car_quarters=b2c[1],
        per_load_eur=dict(getattr(b, "per_load_eur", None) or {}) or None,
        penalty_eur=float(getattr(b, "penalty_eur", 0.0) or 0.0) or None,
    )


def joint_ev_kw(plan: Any) -> tuple[float, ...] | None:
    """Summed EV grid-side kW per quarter of a joint plan; ``None`` without an EV."""
    series = [i.kw for i in plan.intents.values() if getattr(i, "kind", None) == "ev"]
    if not series:
        return None
    return tuple(float(sum(col)) for col in zip(*series, strict=True))


def comparison_assumptions(problem: Any, efficiency: float | None) -> dict[str, Any]:
    """Numbers both variants share; a part that is not set stays ``None``."""

    def _num(value: Any) -> float | None:
        ok = isinstance(value, int | float) and not isinstance(value, bool)
        return round(float(value), 4) if ok and math.isfinite(value) else None

    terminal = getattr(problem, "terminal", None)
    slopes = getattr(terminal, "slopes_eur_kwh", None)
    floors = getattr(problem, "emergency_floor_frac", None)
    return {
        "charger_efficiency": _num(efficiency),
        "wear_eur_per_dc_kwh": _num(
            getattr(getattr(problem, "battery", None), "wear_eur_per_dc_kwh", None)
        ),
        "stored_energy_value_eur_kwh": _num(max(slopes)) if slopes else None,
        "reserve_floor_pct": _num(max(floors) * 100.0) if floors else None,
    }


def peak_sum(plan: Any, problem: Any, limit_kw: float | None) -> dict[str, Any]:
    """Shadow peak metrics: per quarter car + battery charge + house kW (grid side).

    ``quarters_above_limit`` is ``None`` without a limit. Pure arithmetic on the
    solved plan and the problem it was built from.
    """
    step_h = float(problem.step_h)
    ev = joint_ev_kw(plan)
    n = min(len(plan.steps), len(problem.load_kwh))
    sums = [
        (0.0 if ev is None or i >= len(ev) else ev[i])
        + float(plan.steps[i].charge_ac_kwh) / step_h
        + float(problem.load_kwh[i]) / step_h
        for i in range(n)
    ]
    return {
        "peak_sum_max_kw": max(sums) if sums else None,
        "quarters_above_limit": (
            None if limit_kw is None else sum(1 for v in sums if v > limit_kw + 1e-6)
        ),
        "import_limit_hint": (
            LIMIT_HINT_SET_LIMIT
            if limit_source(limit_kw) == LIMIT_SOURCE_UNKNOWN
            else None
        ),
    }


#: Causes reported with ``no_shadow`` by ``executed_import_check``.
CAUSE_OPTION_OFF = "option_off"
CAUSE_RECOGNITION_NOT_OK = "recognition_not_ok"
CAUSE_NO_EV_SPEC = "no_ev_spec"

EXECUTED_IMPORT_NO_LIMIT = "no_limit"
EXECUTED_IMPORT_NO_SHADOW = "no_shadow"
EXECUTED_IMPORT_INFEASIBLE = "infeasible"
EXECUTED_IMPORT_BINDING = "binding"
EXECUTED_IMPORT_OK = "ok"


def executed_import_check(
    plan: Any,
    problem: Any,
    limit_kw: float | None,
    shadow: Any,
    cause: str | None,
    cap_dropped: bool = False,
    ev_load_deducted_kw: float = 0.0,
) -> dict[str, Any]:
    """Would the import limit bind the plan that is actually executed? Read-only.

    The series is ``StepPlan.import_kwh / step_h`` of the executed plan (kW per
    quarter-step): house load and battery grid charge, in shadow mode without
    the EV. ``binding`` therefore never means "the EV causes it". Status, first
    match wins: ``no_limit``; ``no_shadow`` (with ``cause``; the executed numbers
    are still given); ``infeasible`` (the shadow solve failed with the limit
    applied; its reason is passed on as is); ``binding``; ``ok``.
    """
    step_h = float(problem.step_h)
    series = [float(step.import_kwh) / step_h for step in plan.steps]
    over = (
        []
        if limit_kw is None
        else [v - limit_kw for v in series if v > limit_kw + 1e-6]
    )
    out: dict[str, Any] = {
        "source": "executed_plan",
        "series_unit": "kW per quarter-step",
        "series": series,
        "limit_kw": limit_kw,
        "quarters_over": len(over),
        "max_excess_kw": max(over) if over else 0.0,
        "cap_applied": getattr(problem, "max_import_kw", None) is not None,
        "cap_dropped": bool(cap_dropped),
        "ev_load_deducted_kw": float(ev_load_deducted_kw),
    }
    if limit_kw is None:
        out["status"] = EXECUTED_IMPORT_NO_LIMIT
    elif shadow is None or getattr(shadow, "status", None) == STATUS_SKIPPED:
        out["status"] = EXECUTED_IMPORT_NO_SHADOW
        out["cause"] = cause
    elif getattr(shadow, "status", None) == STATUS_FAILED:
        out["status"] = EXECUTED_IMPORT_INFEASIBLE
        out["reason"] = getattr(shadow, "reason", None)
    elif over:
        out["status"] = EXECUTED_IMPORT_BINDING
    else:
        out["status"] = EXECUTED_IMPORT_OK
    return out


def negative_price_counts(
    plan: Any, problem: Any, bare_prices: Any = None
) -> dict[str, Any]:
    """Quarters with a negative bare and a negative all-in price, and the used ones.

    ``exception_quarters_used`` counts the negative-all-in quarters in which the
    plan runs two or more of grid charge, EV and boiler. ``bare_prices`` is the
    market price per step (``None`` entries or ``None``: not known, reported as
    ``None``). Diagnostics only.
    """
    all_in = getattr(problem, "all_in_import_price", None)
    if all_in is None:
        return {}
    negative = {t for t, p in enumerate(all_in) if float(p) < 0.0}
    used = 0
    for t in negative:
        if t >= len(plan.steps):
            continue
        count = int(plan.steps[t].grid_charge_kwh > 1e-5)
        for kind in ("ev", "boiler"):
            series = plan.loads.get(kind)
            if series is not None and t < len(series) and series[t] > 1e-5:
                count += 1
        used += int(count >= 2)
    bare = None
    if bare_prices is not None:
        known = [p for p in bare_prices if p is not None]
        if len(known) == len(bare_prices):
            bare = sum(1 for p in known if float(p) < 0.0)
    return {
        "negative_price": {
            "negative_bare_quarters": bare,
            "negative_all_in_quarters": len(negative),
            "exception_quarters_used": used,
        }
    }


def phase_limit_binding(plan: Any, problem: Any) -> dict[str, Any]:
    """Quarters in which a phase row of the shadow problem binds.

    A phase binds when the flexible load on it plus the house load reaches the
    phase limit while some flexible load is drawing. A load without
    ``load_phases`` counts in full on every phase, as the LP rows do. The count is
    ``None`` when the problem carries no phase limit.
    """
    limits = getattr(problem, "phase_limit_kw", None)
    if limits is None:
        return {"phase_limit_binding_quarters": None}
    step_h = float(problem.step_h)
    n = min(len(plan.steps), len(problem.load_kwh))
    phases_of = getattr(problem, "load_phases", None) or {}
    base_rows = getattr(problem, "phase_base_kw", None)
    binding = 0
    for t in range(n):
        for p, limit in enumerate(limits):
            house = (
                float(problem.load_kwh[t]) / step_h
                if base_rows is None
                else float(base_rows[p][t])
            )
            flex = 0.0
            for name, series in plan.loads.items():
                on = phases_of.get(name)
                if on is None:
                    share = 1.0
                elif p in on:
                    share = 1.0 / len(set(on))
                else:
                    continue
                flex += float(series[t]) * share if t < len(series) else 0.0
            if flex > 1e-6 and house + flex >= float(limit) - 1e-6:
                binding += 1
                break
    return {"phase_limit_binding_quarters": binding}
