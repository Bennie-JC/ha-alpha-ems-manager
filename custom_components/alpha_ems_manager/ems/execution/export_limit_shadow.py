"""Pure shadow decision: would an export limit apply in a quarter?

No Home Assistant import and no write: this only produces evidence (a verdict
and a reason) for a later owner decision. Nothing here touches an inverter
register.

Limit only when exporting has a negative net value (supplier export costs
included) AND the battery cannot absorb the surplus. Any unknown (``None``)
input gives no limit with :data:`REASON_UNKNOWN_INPUT`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

REASON_LIMIT = "negative_export_value_battery_full"
REASON_EXPORT_PROFITABLE = "export_value_not_negative"
REASON_BATTERY_ABSORBS = "battery_can_absorb"
REASON_NO_SURPLUS = "no_surplus"
REASON_UNKNOWN_INPUT = "unknown_input"


@dataclass(frozen=True)
class ExportLimitDecision:
    """Shadow verdict: whether a limit would apply, and why."""

    would_limit: bool
    reason: str


def export_limit_decision(
    net_export_value_eur_kwh: float | None,
    surplus_kw: float | None,
    battery_can_absorb: bool | None,
) -> ExportLimitDecision:
    """Return whether an export limit would apply in this quarter."""
    if (
        net_export_value_eur_kwh is None
        or surplus_kw is None
        or battery_can_absorb is None
    ):
        return ExportLimitDecision(False, REASON_UNKNOWN_INPUT)
    if battery_can_absorb:
        return ExportLimitDecision(False, REASON_BATTERY_ABSORBS)
    if net_export_value_eur_kwh >= 0:
        return ExportLimitDecision(False, REASON_EXPORT_PROFITABLE)
    if surplus_kw <= 0:
        return ExportLimitDecision(False, REASON_NO_SURPLUS)
    return ExportLimitDecision(True, REASON_LIMIT)


class ExportLimitShadowTally:
    """Current shadow decision plus the counters of one day (evidence only).

    One record per quarter start: evaluating the same quarter again (a re-plan)
    replaces its record instead of adding to it. A quarter of another day resets
    the counters. No Home Assistant import and no write.
    """

    def __init__(self) -> None:
        self.decision: ExportLimitDecision | None = None
        self.day: str | None = None
        self._quarters: dict[datetime, tuple[float, float]] = {}

    def record(
        self,
        start: datetime,
        decision: ExportLimitDecision,
        kwh: float,
        eur: float,
    ) -> None:
        """Record the verdict of the quarter starting at ``start``."""
        day = start.date().isoformat()
        if day != self.day:
            self.day = day
            self._quarters = {}
        self.decision = decision
        if decision.would_limit:
            self._quarters[start] = (kwh, eur)
        else:
            self._quarters.pop(start, None)

    def as_dict(self) -> dict[str, object]:
        """JSON-safe snapshot; ``None``/0 before the first record."""
        return {
            "would_apply": None if self.decision is None else self.decision.would_limit,
            "reason": None if self.decision is None else self.decision.reason,
            "day": self.day,
            "quarters": len(self._quarters),
            "kwh": round(sum(k for k, _ in self._quarters.values()), 6),
            "eur": round(sum(e for _, e in self._quarters.values()), 6),
        }
