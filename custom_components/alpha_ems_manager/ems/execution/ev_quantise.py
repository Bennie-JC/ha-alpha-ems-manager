"""Pure quantisation of a planned EV power series below the charger minimum.

The LP relaxes the semi-continuous charger minimum; this runs once on the whole
plan, before the per-quarter ``ev_intent``, and keeps the energy of sub-minimum
steps where it can. Data only, standard library only.

Units: power kW, ``step_hours`` hours per step, energy kWh.
"""

from __future__ import annotations

from math import isfinite


def quantise_ev_plan(
    plan_kw: tuple[float, ...] | list[float],
    min_kw: float,
    max_kw: float,
    departure_step: int,
    step_hours: float,
) -> tuple[tuple[float, ...], float]:
    """Return ``(plan, shortfall_kwh)``.

    A step before ``departure_step`` with ``0 < p < min_kw`` becomes 0 and its
    energy moves to the adjacent step that was already on (``p >= min_kw``) and
    is before the departure step: the earlier one first, then the later one,
    each up to ``max_kw``. Off steps are never turned on. Energy nobody can
    absorb, and any energy at or after ``departure_step``, is the shortfall.
    Steps from ``departure_step`` on are 0 in the result.
    """
    if not (isfinite(min_kw) and isfinite(max_kw)) or min_kw <= 0.0 or max_kw < min_kw:
        raise ValueError("charger limits need 0 < min_kw <= max_kw")
    if not isfinite(step_hours) or step_hours <= 0.0:
        raise ValueError("step_hours must be positive and finite")
    if (
        isinstance(departure_step, bool)
        or not isinstance(departure_step, int)
        or departure_step < 0
    ):
        raise ValueError("departure_step must be a non-negative int")
    values = [float(p) for p in plan_kw]
    if any(not isfinite(p) or p < 0.0 for p in values):
        raise ValueError("plan power must be finite and non-negative")

    out = list(values)
    shortfall_kw = 0.0
    for i in range(departure_step, len(out)):
        shortfall_kw += out[i]
        out[i] = 0.0

    limit = min(departure_step, len(out))
    receivers = [values[i] >= min_kw for i in range(limit)]
    for i in range(limit):
        p = values[i]
        if not 0.0 < p < min_kw:
            continue
        out[i] = 0.0
        remaining = p
        for j in (i - 1, i + 1):
            if remaining <= 0.0 or not 0 <= j < limit or not receivers[j]:
                continue
            moved = min(remaining, max(0.0, max_kw - out[j]))
            out[j] += moved
            remaining -= moved
        shortfall_kw += remaining
    return tuple(out), shortfall_kw * step_hours
