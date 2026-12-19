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
