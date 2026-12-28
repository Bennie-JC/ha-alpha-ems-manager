"""Pure shadow detection of planner flaps: a charge that hops to another quarter.

A flap is a quarter that charged from the grid in the previous published plan
and no longer does, while a charge of about the same energy appears in a quarter
that did not charge before, at a lower price. It only reports; nothing in the
plan, the LP or the writes depends on it. No I/O, no clock, no Home Assistant
import.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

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
