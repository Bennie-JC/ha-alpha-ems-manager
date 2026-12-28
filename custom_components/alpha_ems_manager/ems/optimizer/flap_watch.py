"""Pure shadow detection of planner flaps: a charge that hops to another quarter.

A flap is a quarter that charged from the grid in the previous published plan
and no longer does, while a charge of about the same energy appears in a quarter
that did not charge before, at a lower price. It only reports; nothing in the
plan, the LP or the writes depends on it. No I/O, no clock, no Home Assistant
import.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from .result import StepPlan

#: Grid charge below this (kWh) does not count as charging.
CHARGE_TOL_KWH = 1e-6
#: The moved energy may differ from the dropped energy by this share ...
ENERGY_REL_TOL = 0.10
#: ... or by this many kWh, whichever is larger.
ENERGY_ABS_TOL_KWH = 0.05
#: Newest records kept.
MAX_FLAPS = 64


def detect_flaps(
    previous_kwh: Mapping[datetime, float],
    current_kwh: Mapping[datetime, float],
    price: Mapping[datetime, float],
    detected_at: datetime,
) -> list[dict[str, Any]]:
    """Return the flaps between the previous and the new grid-charge quarters.

    ``previous_kwh`` holds the grid-charge energy per quarter start of the
    previous plan, ``current_kwh`` the same for every quarter of the new plan
    (zeros included, so a quarter that is not in the new plan at all, such as
    one already past, is never counted as dropped). ``price`` is the import
    price (EUR/kWh) per quarter start. Each dropped quarter pairs with at most
    one appeared quarter (closest energy, then earliest) and only when the new
    quarter is cheaper (positive advantage).
    """
    dropped = sorted(
        s
        for s, kwh in previous_kwh.items()
        if kwh > CHARGE_TOL_KWH
        and s in current_kwh
        and current_kwh[s] <= CHARGE_TOL_KWH
    )
    appeared = sorted(
        s
        for s, kwh in current_kwh.items()
        if kwh > CHARGE_TOL_KWH and previous_kwh.get(s, 0.0) <= CHARGE_TOL_KWH
    )
    out: list[dict[str, Any]] = []
    used: set[datetime] = set()
    for src in dropped:
        moved = previous_kwh[src]
        tol = max(ENERGY_ABS_TOL_KWH, ENERGY_REL_TOL * moved)
        best: datetime | None = None
        for dst in appeared:
            if dst in used or abs(current_kwh[dst] - moved) > tol:
                continue
            if best is None or abs(current_kwh[dst] - moved) < abs(
                current_kwh[best] - moved
            ):
                best = dst
        if best is None:
            continue
        p_from, p_to = price.get(src), price.get(best)
        if p_from is None or p_to is None:
            continue
        if not (math.isfinite(p_from) and math.isfinite(p_to)):
            continue
        advantage = p_from - p_to
        if advantage <= 0:
            continue
        used.add(best)
        out.append(
            {
                "quarter_from": src.isoformat(),
                "quarter_to": best.isoformat(),
                "price_from": round(p_from, 5),
                "price_to": round(p_to, 5),
                "advantage_eur_kwh": round(advantage, 5),
                "energy_kwh": round(moved, 4),
                "detected_at": detected_at.isoformat(),
            }
        )
    return out


def merge_flaps(
    existing: list[dict[str, Any]], new: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Append ``new`` records not yet listed (same from/to quarter), keep the newest."""
    keys = {(e["quarter_from"], e["quarter_to"]) for e in existing}
    merged = list(existing)
    for rec in new:
        key = (rec["quarter_from"], rec["quarter_to"])
        if key not in keys:
            keys.add(key)
            merged.append(rec)
    return merged[-MAX_FLAPS:]


@dataclass(frozen=True)
class KeepLimits:
    """Plan limits a swap must respect (all energies in kWh per quarter)."""

    step_h: float
    #: Largest AC charge one quarter may carry (charge limit and control cap).
    max_charge_kwh: float
    #: Smallest AC charge worth a command; a swap below it is not applied.
    min_charge_kwh: float
    soc_max_kwh: float
    #: SoC floor (kWh) per plan step: the write floor or the raised reserve.
    floor_kwh: Callable[[int], float]
    #: DC energy stored by an AC charge of the given size in one quarter.
    stored_kwh: Callable[[float], float]
    #: Grid import limit per quarter; ``None`` means unlimited.
    max_import_kwh: float | None = None
    #: Quarters that hold no battery command but self-consume with a load
    #: deficit (a swap away from them would change the house supply).
    deficit_steps: frozenset[int] = frozenset()


_SOC_TOL_KWH = 1e-6


def _swap(
    steps: Sequence[StepPlan], x: int, y: int, kwh: float, lim: KeepLimits
) -> list[StepPlan] | None:
    """Move ``kwh`` of grid charge from step ``y`` to step ``x``; ``None`` if unsafe."""
    sx, sy = steps[x], steps[y]
    if (
        sx.charge_ac_kwh > CHARGE_TOL_KWH
        or sx.discharge_ac_kwh > CHARGE_TOL_KWH
        or sx.export_kwh > CHARGE_TOL_KWH
        or "natural_hold" in sx.binding
        or y in lim.deficit_steps
    ):
        return None
    if (
        sy.charge_ac_kwh - kwh < -CHARGE_TOL_KWH
        or sy.import_kwh - kwh < -CHARGE_TOL_KWH
    ):
        return None
    if not (lim.min_charge_kwh - 1e-9 <= kwh <= lim.max_charge_kwh + 1e-9):
        return None
    if (
        lim.max_import_kwh is not None
        and sx.import_kwh + kwh > lim.max_import_kwh + 1e-9
    ):
        return None
    stored = lim.stored_kwh(kwh)
    if not math.isfinite(stored) or stored <= 0:
        return None
    out = list(steps)
    out[x] = replace(
        sx, charge_ac_kwh=sx.charge_ac_kwh + kwh, import_kwh=sx.import_kwh + kwh
    )
    out[y] = replace(
        sy,
        charge_ac_kwh=max(0.0, sy.charge_ac_kwh - kwh),
        import_kwh=max(0.0, sy.import_kwh - kwh),
    )
    # Earlier charge raises the SoC from x up to (not including) y; a later
    # charge lowers it from y up to x. Nothing outside that span moves.
    lo, hi, delta = (x, y, stored) if x < y else (y, x, -stored)
    for i in range(lo, hi):
        soc = steps[i].soc_kwh + delta
        if soc > lim.soc_max_kwh + _SOC_TOL_KWH:
            return None
        if delta < 0 and soc < lim.floor_kwh(steps[i].step) - _SOC_TOL_KWH:
            return None
        out[i] = replace(out[i], soc_kwh=soc)
    return out


def apply_keep_charging(
    steps: Sequence[StepPlan],
    anchor: datetime,
    step: timedelta,
    previous_kwh: Mapping[datetime, float],
    price: Mapping[datetime, float],
    threshold: float,
    lim: KeepLimits,
) -> tuple[tuple[StepPlan, ...], list[dict[str, Any]]]:
    """Keep a quarter that charged before when moving its energy gains too little.

    For every flap (see ``detect_flaps``) whose price advantage is below
    ``threshold`` the grid charge of the new quarter goes back to the quarter
    that charged before. Total charged energy is unchanged and no other quarter
    changes its charge. A swap that breaks a limit is skipped and that flap keeps
    the plan as it was. Returns the (possibly unchanged) steps and the applied
    flap records. ``threshold <= 0`` is off: the steps come back untouched.
    """
    steps = tuple(steps)
    if not (threshold > 0 and math.isfinite(threshold)):
        return steps, []
    index = {anchor + st.step * step: i for i, st in enumerate(steps)}
    current = {
        anchor + st.step * step: max(0.0, st.charge_ac_kwh - st.pv_used_kwh)
        for st in steps
    }
    flaps = detect_flaps(previous_kwh, current, price, anchor)
    work: Sequence[StepPlan] = steps
    applied: list[dict[str, Any]] = []
    for rec in flaps:
        if rec["advantage_eur_kwh"] >= threshold:
            continue
        x = index.get(datetime.fromisoformat(rec["quarter_from"]))
        y = index.get(datetime.fromisoformat(rec["quarter_to"]))
        if x is None or y is None or x == y:
            continue
        grid_kwh = max(0.0, work[y].charge_ac_kwh - work[y].pv_used_kwh)
        moved = _swap(work, x, y, grid_kwh, lim)
        if moved is not None:
            work = moved
            applied.append(rec)
    return tuple(work), applied
