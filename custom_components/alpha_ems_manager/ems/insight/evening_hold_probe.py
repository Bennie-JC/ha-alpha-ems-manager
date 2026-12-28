"""Shadow probe: why does the evening hold stay above the reserve?

No Home Assistant import and no I/O. After a real LP run the same problem is
solved again in four variants and only numbers are recorded; nothing here is
ever applied to the plan:

* ``envelope_off``: the SoC-dependent charge-ceiling envelope of the battery off;
* ``hold_threshold_zero``: ``hold_threshold_eur_kwh`` 0;
* ``terminal_constant``: the terminal value replaced by a constant slope at the
  first-segment slope of the real terminal value;
* ``combined``: all three together.

The variants are built with ``dataclasses.replace`` only. A variant that fails
to solve is recorded as ``None``; the others stay intact.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ..optimizer.model import Problem, _recovery_open
from ..optimizer.result import PlanResult
from ..optimizer.terminal import TerminalValue

_LOGGER = logging.getLogger(__name__)

SolveFn = Callable[[Problem], PlanResult]

#: Variant names in record order.
VARIANTS = ("envelope_off", "hold_threshold_zero", "terminal_constant", "combined")

#: A battery flow at or below this (AC kWh per step) counts as no flow.
_FLOW_EPS_KWH = 1e-3


def _terminal_slope(problem: Problem) -> float | None:
    terminal = problem.terminal
    if terminal is None or not terminal.slopes_eur_kwh:
        return None
    return float(terminal.slopes_eur_kwh[0])


def envelope_already_off(problem: Problem) -> bool:
    """True when the baseline has no charge-ceiling envelope to switch off."""
    return _recovery_open(problem) or not problem.battery.charge_ceiling_envelope()


def build_variants(problem: Problem) -> dict[str, Problem]:
    """The four probe problems (only ``dataclasses.replace``, no model change)."""
    no_envelope = replace(
        problem, battery=replace(problem.battery, charge_ceiling_bands=())
    )
    no_hold = replace(problem, hold_threshold_eur_kwh=0.0)
    slope = _terminal_slope(problem)
    if slope is None:
        flat = problem
    else:
        flat = replace(
            problem,
            terminal=TerminalValue.constant(problem.battery.usable_kwh, slope),
        )
    combined = replace(
        flat,
        battery=no_envelope.battery,
        hold_threshold_eur_kwh=0.0,
    )
    return {
        "envelope_off": no_envelope,
        "hold_threshold_zero": no_hold,
        "terminal_constant": flat,
        "combined": combined,
    }


def evening_hold_kwh(plan: PlanResult, reserve_kwh: float) -> float:
    """Largest SoC above the reserve held after the last discharge row.

    Walks the rows after the last discharge row and stops at the first charge
    row (the night recharge ends the hold). Without a discharge row, or without
    a hold above the reserve, the value is 0.0.
    """
    steps = plan.steps
    last = -1
    for i, step in enumerate(steps):
        if float(step.discharge_ac_kwh) > _FLOW_EPS_KWH:
            last = i
    if last < 0:
        return 0.0
    best = 0.0
    for step in steps[last + 1 :]:
        if float(step.charge_ac_kwh) > _FLOW_EPS_KWH:
            break
        best = max(best, float(step.soc_kwh) - reserve_kwh)
    return round(best, 4)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _summary(plan: PlanResult, reserve_kwh: float) -> dict[str, float | None]:
    return {
        "plan_cost_eur": _finite(plan.objective_eur),
        "evening_hold_kwh": evening_hold_kwh(plan, reserve_kwh),
        "end_soc_kwh": _finite(plan.end_soc_kwh),
    }


def probe(problem: Problem, baseline: PlanResult, solve: SolveFn) -> dict[str, Any]:
    """Solve the four variants and return the numbers-only record."""
    b = problem.battery
    reserve = float(b.capacity_kwh) * float(b.min_soc_frac)
    base = _summary(baseline, reserve)
    base_cost = base["plan_cost_eur"]
    variants: dict[str, Any] = {}
    for name, variant in build_variants(problem).items():
        try:
            plan = solve(variant)
            entry = _summary(plan, reserve)
        except Exception:  # one failing variant never touches the others
            _LOGGER.debug("Evening hold probe variant %s failed", name, exc_info=True)
            variants[name] = None
            continue
        cost = entry["plan_cost_eur"]
        entry["cost_difference_eur"] = (
            cost - base_cost if cost is not None and base_cost is not None else None
        )
        variants[name] = entry
    return {
        "solves": len(VARIANTS),
        "envelope_already_off": envelope_already_off(problem),
        "terminal_slope_available": _terminal_slope(problem) is not None,
        "baseline": base,
        "variants": variants,
    }
