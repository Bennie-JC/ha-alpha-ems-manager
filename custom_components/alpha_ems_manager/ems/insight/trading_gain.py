"""Gain of the LP plan over plain self-consumption, net of wear and losses.

The figure is ``lp_advantage_eur`` of the self-consumption comparison: both
strategies are valued with the optimizer's own model (efficiency bands, wear
per kWh discharged, terminal value of the end energy), so the figure is net of
wear and conversion losses. Active grid trading (grid charging, export
arbitrage) is the only thing the baseline lacks, so a plan that trades must
pay for itself here.

Solver tolerance makes tiny positive or negative gains. ``TRADING_GAIN_EPSILON_EUR``
is the explicit noise band: a figure within it counts as "about zero".
"""

from __future__ import annotations

import math

from ..optimizer.model import Problem, RawSolution
from .self_consumption_compare import lp_result, simulate_self_consumption

#: Gains with an absolute value up to this are solver noise, not a gain.
TRADING_GAIN_EPSILON_EUR = 0.01


def trading_gain_vs_self_consumption_eur(
    problem: Problem, solution: RawSolution, soc_value_eur_kwh: float = 0.0
) -> float | None:
    """Return ``lp net - self-consumption net`` in EUR, or ``None`` if unknown.

    ``None`` (never 0.0) when the plan does not belong to the problem, is not
    optimal or the figure is not a finite number.
    """
    try:
        if solution.status != "Optimal" or len(solution.import_kwh) != problem.steps:
            return None
        lp = lp_result(problem, solution, soc_value_eur_kwh)
        flex_kwh = [0.0] * problem.steps
        for arr in solution.load_kw.values():
            if len(arr) != problem.steps:
                return None
            for t in range(problem.steps):
                flex_kwh[t] += float(arr[t]) * problem.step_h
        sc = simulate_self_consumption(problem, soc_value_eur_kwh, flex_kwh)
    except (ValueError, TypeError, ArithmeticError):
        return None
    gain = lp.net_eur - sc.net_eur
    return gain if math.isfinite(gain) else None
