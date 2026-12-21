"""Pure per-device energy demand learner. No Home Assistant imports.

Summarises per-quarter ``LoadFlow`` series (from ``ems.energy.load_flow``) into
a daily energy demand per device role, its share of the house load and a
confidence, each per role from that role's first sampled quarter. Only complete
quarters count: a gap or NaN in the total or in any component that has already
started drops that quarter for the role, never a zero fill. Quarters before a
component's first sample are ignored, so a newly mapped device does not lower
the confidence of the others.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ..energy.load_flow import LoadFlow

QUARTERS_PER_DAY = 96
#: Complete days of evidence required before any value is reported.
MIN_DAYS = 7.0
#: Complete days at which the evidence term of the confidence saturates.
FULL_CONFIDENCE_DAYS = 28.0


@dataclass(frozen=True)
class DeviceDemand:
    """Learned demand of one device role; ``None`` values mean "not learned"."""

    kwh_per_day: float | None
    share_of_house_load: float | None
    confidence: float


def _valid(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def learn_device_demand(
    flows: Sequence[LoadFlow],
    roles: Mapping[str, str],
    min_days: float = MIN_DAYS,
) -> dict[str, DeviceDemand]:
    """Return ``{role: DeviceDemand}`` for every role that has a component.

    ``roles`` maps a component name of the flows to its device role; components
    without a role stay in the house load (they lower the confidence, they are
    not reported). Several components of one role are summed. Every role is
    judged on its own window, which starts at its first sampled quarter (the
    first finite sample of any of its components). Within that window a quarter
    counts when the total and every component that has already started are
    finite. Below ``min_days`` of such quarters every value is ``None`` and the
    confidence 0. Shares never sum above 1 of the house load.
    """
    names = sorted(_components(flows))
    first: dict[str, int | None] = dict.fromkeys(names)
    rows: list[tuple[float | None, dict[str, float | None]]] = []
    for flow in flows:
        for i in range(len(flow.total)):
            values = {
                n: (flow.components[n][i] if n in flow.components else None)
                for n in names
            }
            for n, v in values.items():
                if first[n] is None and _valid(v):
                    first[n] = len(rows)
            rows.append((flow.total[i], values))
    role_names = sorted({r for c in names if (r := roles.get(c))})
    role_first = {
        r: min(f for c in names if roles.get(c) == r and (f := first[c]) is not None)
        for r in role_names
        if any(roles.get(c) == r and first[c] is not None for c in names)
    }
    empty = DeviceDemand(None, None, 0.0)
    out = dict.fromkeys(role_names, empty)
    sums: dict[str, float] = {}
    totals: dict[str, float] = {}
    days_of: dict[str, float] = {}
    confidence: dict[str, float] = {}
    for role, start in role_first.items():
        started = [(c, f) for c in names if (f := first[c]) is not None]
        role_sum = total_kwh = unassigned_kwh = 0.0
        complete = 0
        for ordinal in range(start, len(rows)):
            total, values = rows[ordinal]
            if not _valid(total):
                continue
            if not all(_valid(values[c]) for c, f in started if ordinal >= f):
                continue
            complete += 1
            total_kwh += max(float(total), 0.0)  # type: ignore[arg-type]
            for c, f in started:
                if ordinal < f:
                    continue
                value = max(float(values[c]), 0.0)  # type: ignore[arg-type]
                if roles.get(c) == role:
                    role_sum += value
                elif not roles.get(c):
                    unassigned_kwh += value
        days = complete / QUARTERS_PER_DAY
        if days < min_days or days <= 0 or total_kwh <= 0:
            continue
        seen = len(rows) - start
        attributed = max(0.0, 1.0 - unassigned_kwh / total_kwh)
        evidence = min(1.0, days / FULL_CONFIDENCE_DAYS)
        confidence[role] = round(complete / seen * evidence * attributed, 4)
        sums[role], totals[role], days_of[role] = role_sum, total_kwh, days
    shares = {r: sums[r] / totals[r] for r in sums}
    scale = min(1.0, 1.0 / sum(shares.values())) if any(shares.values()) else 1.0
    for r in sums:
        out[r] = DeviceDemand(sums[r] / days_of[r], shares[r] * scale, confidence[r])
    return out


def _components(flows: Sequence[LoadFlow]) -> set[str]:
    return {name for flow in flows for name in flow.components}
