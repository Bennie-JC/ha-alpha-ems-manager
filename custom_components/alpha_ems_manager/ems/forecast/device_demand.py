"""Pure per-device energy demand learner. No Home Assistant imports.

Summarises per-quarter ``LoadFlow`` series (from ``ems.energy.load_flow``) into
a daily energy demand per device role, its share of the house load and a
confidence. Only complete quarters count: a gap or NaN in the total, base,
residual or any component drops that quarter entirely, never a zero fill.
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
    not reported). Several components of one role are summed. Quarters with any
    missing or non-finite sample are ignored. Below ``min_days`` of complete
    quarters every value is ``None`` and the confidence 0. Shares never sum
    above 1 of the house load.
    """
    role_names = sorted({r for c in _components(flows) if (r := roles.get(c))})
    sums = dict.fromkeys(role_names, 0.0)
    total_kwh = unassigned_kwh = 0.0
    complete = seen = 0
    for flow in flows:
        for i in range(len(flow.total)):
            seen += 1
            series = [flow.total[i], flow.base[i], flow.residual[i]]
            series += [s[i] for s in flow.components.values()]
            if not all(_valid(v) for v in series):
                continue
            complete += 1
            total_kwh += max(float(flow.total[i]), 0.0)  # type: ignore[arg-type]
            for name, comp in flow.components.items():
                value = max(float(comp[i]), 0.0)  # type: ignore[arg-type]
                role = roles.get(name)
                if role:
                    sums[role] += value
                else:
                    unassigned_kwh += value
    days = complete / QUARTERS_PER_DAY
    if days < min_days or days <= 0 or total_kwh <= 0:
        return {r: DeviceDemand(None, None, 0.0) for r in role_names}
    coverage = complete / seen
    evidence = min(1.0, days / FULL_CONFIDENCE_DAYS)
    attributed = max(0.0, 1.0 - unassigned_kwh / total_kwh)
    confidence = round(coverage * evidence * attributed, 4)
    scale = min(1.0, total_kwh / sum(sums.values())) if any(sums.values()) else 1.0
    return {
        r: DeviceDemand(sums[r] / days, sums[r] * scale / total_kwh, confidence)
        for r in role_names
    }


def _components(flows: Sequence[LoadFlow]) -> set[str]:
    return {name for flow in flows for name in flow.components}
