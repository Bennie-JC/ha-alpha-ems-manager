"""Shadow planner variants: re-solve the live problem, record numbers only.

No Home Assistant import and no I/O. After a successful live plan the runner
calls :func:`run_variants`; every registered variant builds a changed copy of
the live ``Problem`` (``dataclasses.replace`` only), the copy is solved once and
only numbers are recorded. Nothing here is ever applied to the plan, and nothing
here imports a register writer, the backup reserve, the execution layer or the
coordinator.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from ...shadow_value import PRICING_BASIS, shadow_value_estimate
from ..optimizer import margins
from ..optimizer.model import Problem
from ..optimizer.result import PlanResult
from .plan_residual import NIGHT_END_HOUR, NIGHT_START_HOUR

_LOGGER = logging.getLogger(__name__)

SolveFn = Callable[[Problem], PlanResult]

#: Net battery kWh per quarter that differs by more than this counts as differing.
NET_TOLERANCE_KWH = 1e-3
#: At most this many differing quarters are listed per variant.
MAX_LISTED_QUARTERS = 96


@dataclass(frozen=True)
class VariantContext:
    """Option values a variant builder may need (raw, unscaled)."""

    minimum_trade_gain_eur: float = 0.0
    grid_charge_margin_eur_per_kwh: float = 0.0
    season: str | None = None
    season_factor: float = 1.0
    # The 192-step problem the bridge builds next to a longer live one (or None).
    fallback_problem: Problem | None = None
    # Local clock hour of each step index, precomputed by the runner (empty: unknown).
    local_hours: tuple[int, ...] = ()


@dataclass(frozen=True)
class VariantSkip:
    """A builder returns this when the variant does not apply to the problem."""

    reason: str


Builder = Callable[[Problem, VariantContext], "Problem | VariantSkip"]
Extras = Callable[[Problem, VariantContext, PlanResult, PlanResult], dict[str, Any]]


def _self_check(problem: Problem, ctx: VariantContext) -> Problem:
    """No-op variant: the live problem unchanged (used in tests)."""
    return problem


#: Minimum trade gain of variant ``margin_0_02`` (EUR per kWh of usable capacity).
MARGIN_VARIANT_GAIN_EUR_PER_KWH = 0.02
#: A charge quarter counts above this AC kWh.
CHARGE_TOLERANCE_KWH = 1e-3


def _live_scaled_margin(ctx: VariantContext) -> float:
    # Same expression the live bridge uses (raw margin times the season factor).
    return ctx.grid_charge_margin_eur_per_kwh * ctx.season_factor


def _margin_0_02(problem: Problem, ctx: VariantContext) -> Problem:
    """Hurdle from a minimum trade gain of 0.02 EUR/kWh, not the live per-run gain."""
    battery = problem.battery
    usable = battery.usable_kwh
    hurdle = margins.effective_hurdle(
        MARGIN_VARIANT_GAIN_EUR_PER_KWH * usable,
        usable,
        _live_scaled_margin(ctx),
        battery.wear_eur_per_dc_kwh,
        battery.bands[0].eta_charge,
    )
    return replace(problem, hurdle_eur_kwh=hurdle)


def _margin_0_02_extras(
    problem: Problem, ctx: VariantContext, baseline: PlanResult, plan: PlanResult
) -> dict[str, Any]:
    battery = problem.battery
    usable = battery.usable_kwh
    gained = lost = 0
    for live, var in zip(baseline.steps, plan.steps, strict=False):
        was = float(live.charge_ac_kwh) > CHARGE_TOLERANCE_KWH
        now = float(var.charge_ac_kwh) > CHARGE_TOLERANCE_KWH
        gained += now and not was
        lost += was and not now
    return {
        "min_trade_gain_per_kwh": MARGIN_VARIANT_GAIN_EUR_PER_KWH,
        "min_trade_gain_per_run_eur": MARGIN_VARIANT_GAIN_EUR_PER_KWH * usable,
        "live_min_trade_gain_per_run_eur": ctx.minimum_trade_gain_eur,
        "binding_margin": margins.explain(
            MARGIN_VARIANT_GAIN_EUR_PER_KWH * usable,
            usable,
            _live_scaled_margin(ctx),
            battery.wear_eur_per_dc_kwh,
            battery.bands[0].eta_charge,
            0.0,
            0.0,
        ),
        "charge_quarters_gained": gained,
        "charge_quarters_lost": lost,
    }


#: Experiment values of the seasonal shadow variants: an additive grid-charge
#: margin (EUR per kWh) per season. Not installation data; never read from or
#: written to the live parameters (the live ``SEASON_MARGIN_FACTOR`` is only read).
SHADOW_SEASON_MARGIN_EUR_PER_KWH: dict[str, float] = {"winter": 0.04, "summer": 0.01}


def _season_total_margin(ctx: VariantContext, season: str) -> float:
    """Live scaled margin plus the additive table value of ``season``."""
    return _live_scaled_margin(ctx) + SHADOW_SEASON_MARGIN_EUR_PER_KWH[season]


def _season_builder(season: str) -> Builder:
    def build(problem: Problem, ctx: VariantContext) -> Problem:
        battery = problem.battery
        usable = battery.usable_kwh
        hurdle = margins.effective_hurdle(
            ctx.minimum_trade_gain_eur,
            usable,
            _season_total_margin(ctx, season),
            battery.wear_eur_per_dc_kwh,
            battery.bands[0].eta_charge,
        )
        return replace(problem, hurdle_eur_kwh=hurdle)

    return build


def _season_extras(season: str) -> Extras:
    def extras(
        problem: Problem, ctx: VariantContext, baseline: PlanResult, plan: PlanResult
    ) -> dict[str, Any]:
        battery = problem.battery
        usable = battery.usable_kwh
        return {
            "season": ctx.season,
            "variant_season": season,
            "is_live_season": ctx.season == season,
            "additive_margin_eur_per_kwh": SHADOW_SEASON_MARGIN_EUR_PER_KWH[season],
            "applied_margin_eur_per_kwh": _season_total_margin(ctx, season),
            "binding_margin": margins.explain(
                ctx.minimum_trade_gain_eur,
                usable,
                _season_total_margin(ctx, season),
                battery.wear_eur_per_dc_kwh,
                battery.bands[0].eta_charge,
                0.0,
                0.0,
            ),
        }

    return extras


#: Quarters of 48 h; equals ``ems_bridge.MAX_STEPS`` (the bridge fallback length).
HORIZON_48H_STEPS = 192
#: Euro basis of a comparison between plans of different length.
EURO_BASIS_DIFFERENT_HORIZON = "not_comparable_different_horizon"
#: Optional per-step ``Problem`` fields the runner may set after the bridge.
_OPTIONAL_STEP_FIELDS = (
    "block_arbitrage_steps",
    "pv_only_charge",
    "phase_limit_kw",
    "phase_base_kw",
    "discharge_house_only_steps",
    "no_hold_steps",
    "all_in_import_price",
    "exclusive_relax_steps",
    "emergency_floor_frac",
    "recovery_floor_frac",
)


def _horizon_48h(problem: Problem, ctx: VariantContext) -> Problem | VariantSkip:
    """The bridge's 192-step fallback problem, unchanged (no truncation here)."""
    fallback = ctx.fallback_problem
    if fallback is None or problem.steps <= HORIZON_48H_STEPS:
        return VariantSkip("live_horizon_not_longer")
    return fallback


def _horizon_48h_extras(
    problem: Problem, ctx: VariantContext, baseline: PlanResult, plan: PlanResult
) -> dict[str, Any]:
    fallback = ctx.fallback_problem
    cut = min(HORIZON_48H_STEPS, len(baseline.steps)) - 1
    return {
        "steps_live": problem.steps,
        "steps_variant": len(plan.steps),
        "end_soc_live_kwh": float(baseline.steps[cut].soc_kwh) if cut >= 0 else None,
        "end_soc_variant_kwh": float(plan.end_soc_kwh),
        # Optional fields set on the live problem but not on the fallback.
        "fallback_differs": [
            name
            for name in _OPTIONAL_STEP_FIELDS
            if fallback is not None
            and getattr(problem, name) is not None
            and getattr(fallback, name) is None
        ],
    }


def _single_count(problem: Problem, ctx: VariantContext) -> Problem | VariantSkip:
    """Count the profit threshold once: ``Problem.grid_margin_single_count``."""
    if problem.grid_margin_single_count:
        return VariantSkip("already_on")
    return replace(problem, grid_margin_single_count=True)


def _night_charge_kwh_ac(plan: PlanResult, hours: tuple[int, ...]) -> float:
    """AC charge over the steps whose local hour is in the night window."""
    return sum(
        float(step.charge_ac_kwh)
        for step, hour in zip(plan.steps, hours, strict=False)
        if hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR
    )


def _single_count_extras(
    problem: Problem, ctx: VariantContext, baseline: PlanResult, plan: PlanResult
) -> dict[str, Any]:
    known = bool(ctx.local_hours)
    return {
        "night_charge_kwh_ac_live": (
            _night_charge_kwh_ac(baseline, ctx.local_hours) if known else None
        ),
        "night_charge_kwh_ac_variant": (
            _night_charge_kwh_ac(plan, ctx.local_hours) if known else None
        ),
    }


#: Variant name -> builder.
VARIANTS: dict[str, Builder] = {
    "margin_0_02": _margin_0_02,
    "season_margin_winter": _season_builder("winter"),
    "season_margin_summer": _season_builder("summer"),
    "horizon_48h": _horizon_48h,
    "grid_margin_single_count": _single_count,
}

#: Variant name -> extra numbers for its record (never affects the plan).
VARIANT_EXTRAS: dict[str, Extras] = {
    "margin_0_02": _margin_0_02_extras,
    "season_margin_winter": _season_extras("winter"),
    "season_margin_summer": _season_extras("summer"),
    "horizon_48h": _horizon_48h_extras,
    "grid_margin_single_count": _single_count_extras,
}

#: Registered only by tests.
SELF_CHECK_VARIANT = ("self_check", _self_check)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _net_kwh(plan: PlanResult) -> list[float]:
    return [float(s.charge_ac_kwh) - float(s.discharge_ac_kwh) for s in plan.steps]


def differing_quarters(
    live: PlanResult, variant: PlanResult, limit: int | None = None
) -> tuple[int, list[list[float]]]:
    """Count and list (step, live_net_kwh, variant_net_kwh) beyond the tolerance.

    With ``limit`` only the first ``limit`` quarters of both plans are compared
    and a length difference beyond them does not count.
    """
    a, b = _net_kwh(live), _net_kwh(variant)
    if limit is not None:
        a, b = a[:limit], b[:limit]
    count = 0
    listed: list[list[float]] = []
    for step, (x, y) in enumerate(zip(a, b, strict=False)):
        if abs(x - y) > NET_TOLERANCE_KWH:
            count += 1
            if len(listed) < MAX_LISTED_QUARTERS:
                listed.append([step, round(x, 4), round(y, 4)])
    if limit is None:
        count += abs(len(a) - len(b))
    return count, listed


def _record(
    problem: Problem,
    baseline: PlanResult,
    plan: PlanResult,
    solve_s: float,
    extras: dict[str, Any] | None = None,
) -> dict[str, Any]:
    same_length = len(baseline.steps) == len(plan.steps)
    # Plans of different length have different objectives and end SoC times:
    # no euro figure, only the quarters they share.
    euro = (
        shadow_value_estimate(
            shadow_objective_eur=plan.objective_eur,
            live_objective_eur=baseline.objective_eur,
            shadow_end_soc_kwh=plan.end_soc_kwh,
            live_end_soc_kwh=baseline.end_soc_kwh,
            export_prices=problem.export_price,
        )
        if same_length
        else None
    )
    shared = None if same_length else min(len(baseline.steps), len(plan.steps))
    count, listed = differing_quarters(baseline, plan, shared)
    return {
        "status": "ok",
        "solve_s": round(solve_s, 4),
        "euro": euro,
        **({} if same_length else {"euro_basis": EURO_BASIS_DIFFERENT_HORIZON}),
        "quarters_differing": count,
        "differing_quarters": listed,
        **(extras or {}),
    }


def run_variants(
    problem: Problem,
    baseline_plan: PlanResult,
    ctx: VariantContext,
    solve: SolveFn,
    variants: dict[str, Builder] | None = None,
) -> dict[str, Any]:
    """One solve per registered variant; never raises, numbers only."""
    registry = VARIANTS if variants is None else variants
    out: dict[str, Any] = {}
    for name, builder in registry.items():
        started = time.monotonic()
        try:
            built = builder(problem, ctx)
            if isinstance(built, VariantSkip):
                out[name] = {
                    "status": "skipped",
                    "reason": built.reason,
                    "solve_s": 0.0,
                    "euro": None,
                    "quarters_differing": 0,
                    "differing_quarters": [],
                }
                continue
            plan = solve(built)
            extras_fn = VARIANT_EXTRAS.get(name)
            extras = extras_fn(problem, ctx, baseline_plan, plan) if extras_fn else None
            out[name] = _record(
                problem, baseline_plan, plan, time.monotonic() - started, extras
            )
        except Exception:  # one failing variant never touches the others
            _LOGGER.debug("Planner variant %s failed", name, exc_info=True)
            out[name] = {
                "status": "error",
                "solve_s": round(time.monotonic() - started, 4),
                "euro": None,
                "quarters_differing": None,
                "differing_quarters": [],
            }
    return {"pricing_basis": PRICING_BASIS, "variants": out}


#: Local days kept in the in-memory daily roll-up (the oldest are dropped).
MAX_DAILY_DAYS = 14


def _euro_value(value: Any) -> float | None:
    return value if _finite(value) is not None else None


def roll_up(
    day_state: dict[str, Any] | None, record: dict[str, Any] | None, local_day: Any
) -> dict[str, Any]:
    """Add one run record to the per-local-day roll-up; pure, returns a new dict.

    ``day_state`` maps an ISO local day to ``{"pricing_basis", "variants"}``;
    per variant: ``runs``, ``euro_sum`` (only runs with a euro figure),
    ``euro_missing_runs`` (errors, skips, different horizon), ``quarters_differing``,
    ``failures``, ``skipped``, ``solve_s_total`` and ``solve_s_max``, plus the
    latest figures of the day
    (``euro_last``, ``night_charge_kwh_ac_live_last``,
    ``night_charge_kwh_ac_variant_last``; ``None`` until a run had one, a run
    without the figure keeps the earlier value). At most
    :data:`MAX_DAILY_DAYS` days are kept. Numbers only; lost at restart.
    """
    out: dict[str, Any] = {
        day: {**entry, "variants": {k: dict(v) for k, v in entry["variants"].items()}}
        for day, entry in (day_state or {}).items()
    }
    variants = (record or {}).get("variants")
    if isinstance(variants, dict) and variants:
        key = (
            local_day.isoformat() if hasattr(local_day, "isoformat") else str(local_day)
        )
        day = out.setdefault(key, {"pricing_basis": None, "variants": {}})
        day["pricing_basis"] = (record or {}).get("pricing_basis")
        for name, rec in variants.items():
            rec = rec if isinstance(rec, dict) else {}
            acc = day["variants"].setdefault(
                name,
                {
                    "runs": 0,
                    "euro_sum": 0.0,
                    "euro_missing_runs": 0,
                    "quarters_differing": 0,
                    "failures": 0,
                    "skipped": 0,
                    "solve_s_total": 0.0,
                    "solve_s_max": 0.0,
                    "euro_last": None,
                    "night_charge_kwh_ac_live_last": None,
                    "night_charge_kwh_ac_variant_last": None,
                },
            )
            status = rec.get("status")
            acc["runs"] += 1
            euro = _euro_value(rec.get("euro")) if status == "ok" else None
            if euro is None:
                acc["euro_missing_runs"] += 1
            else:
                acc["euro_sum"] = round(acc["euro_sum"] + euro, 6)
                acc["euro_last"] = euro
            for src, dst in (
                ("night_charge_kwh_ac_live", "night_charge_kwh_ac_live_last"),
                ("night_charge_kwh_ac_variant", "night_charge_kwh_ac_variant_last"),
            ):
                figure = _euro_value(rec.get(src))
                if figure is not None:
                    acc[dst] = figure
            acc["failures"] += status == "error"
            acc["skipped"] += status == "skipped"
            quarters = rec.get("quarters_differing")
            if isinstance(quarters, int) and not isinstance(quarters, bool):
                acc["quarters_differing"] += quarters
            solve_s = _finite(rec.get("solve_s")) or 0.0
            acc["solve_s_total"] = round(acc["solve_s_total"] + solve_s, 4)
            acc["solve_s_max"] = max(acc["solve_s_max"], round(solve_s, 4))
    for old in sorted(out)[: max(0, len(out) - MAX_DAILY_DAYS)]:
        del out[old]
    return dict(sorted(out.items()))
