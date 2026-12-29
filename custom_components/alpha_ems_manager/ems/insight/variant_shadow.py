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
from dataclasses import dataclass
from typing import Any

from ...shadow_value import PRICING_BASIS, shadow_value_estimate
from ..optimizer.model import Problem
from ..optimizer.result import PlanResult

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


@dataclass(frozen=True)
class VariantSkip:
    """A builder returns this when the variant does not apply to the problem."""

    reason: str


Builder = Callable[[Problem, VariantContext], "Problem | VariantSkip"]


def _self_check(problem: Problem, ctx: VariantContext) -> Problem:
    """No-op variant: the live problem unchanged (used in tests)."""
    return problem


#: Variant name -> builder. Empty in production until a variant is registered.
VARIANTS: dict[str, Builder] = {}

#: Registered only by tests.
SELF_CHECK_VARIANT = ("self_check", _self_check)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _net_kwh(plan: PlanResult) -> list[float]:
    return [float(s.charge_ac_kwh) - float(s.discharge_ac_kwh) for s in plan.steps]


def differing_quarters(
    live: PlanResult, variant: PlanResult
) -> tuple[int, list[list[float]]]:
    """Count and list (step, live_net_kwh, variant_net_kwh) beyond the tolerance."""
    a, b = _net_kwh(live), _net_kwh(variant)
    count = 0
    listed: list[list[float]] = []
    for step, (x, y) in enumerate(zip(a, b, strict=False)):
        if abs(x - y) > NET_TOLERANCE_KWH:
            count += 1
            if len(listed) < MAX_LISTED_QUARTERS:
                listed.append([step, round(x, 4), round(y, 4)])
    count += abs(len(a) - len(b))
    return count, listed


def _record(
    problem: Problem, baseline: PlanResult, plan: PlanResult, solve_s: float
) -> dict[str, Any]:
    euro = shadow_value_estimate(
        shadow_objective_eur=plan.objective_eur,
        live_objective_eur=baseline.objective_eur,
        shadow_end_soc_kwh=plan.end_soc_kwh,
        live_end_soc_kwh=baseline.end_soc_kwh,
        export_prices=problem.export_price,
    )
    count, listed = differing_quarters(baseline, plan)
    return {
        "status": "ok",
        "solve_s": round(solve_s, 4),
        "euro": euro,
        "quarters_differing": count,
        "differing_quarters": listed,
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
            out[name] = _record(
                problem, baseline_plan, plan, time.monotonic() - started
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
