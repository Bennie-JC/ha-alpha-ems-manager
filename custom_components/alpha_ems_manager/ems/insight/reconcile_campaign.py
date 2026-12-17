"""Compare a campaign's realised kWh with the measured battery charge.

Pure helpers, not wired to live data or to the activity log. The caller passes
the ledger samples of the plan source that the campaign used.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .ledger import LedgerSample
from .plan_execution import QuarterTrace

CAMPAIGN_REL_TOL = 0.05
_QUARTER = timedelta(minutes=15)


@dataclass(frozen=True)
class CampaignCheck:
    """Outcome of one realised-versus-measured comparison."""

    ok: bool
    deviation_pct: float | None


def _check_bound(name: str, value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be an aware datetime")
    if value.minute % 15 or value.second or value.microsecond:
        raise ValueError(f"{name} must be on a 15-minute boundary")


def campaign_measured_kwh(
    samples: Iterable[LedgerSample],
    window_start: datetime,
    window_end: datetime,
) -> float | None:
    """Sum ``measured_charge_kwh`` over the quarters in ``[start, end)``.

    Returns ``None`` when a quarter of the window has no sample or a sample
    without a measured value. Raises ``ValueError`` for bounds that are not
    aware quarter-boundary datetimes, for an empty window and for two samples
    in the same quarter.
    """
    _check_bound("window_start", window_start)
    _check_bound("window_end", window_end)
    if window_end <= window_start:
        raise ValueError("window_end must be after window_start")

    by_slot: dict[datetime, float | None] = {}
    for sample in samples:
        if not window_start <= sample.slot_start < window_end:
            continue
        if sample.slot_start in by_slot:
            raise ValueError("more than one sample for the same quarter")
        by_slot[sample.slot_start] = sample.measured_charge_kwh

    total = 0.0
    slot = window_start
    while slot < window_end:
        value = by_slot.get(slot)
        if value is None:
            return None
        total += value
        slot += _QUARTER
    return total


def check_campaign(realised_kwh: float, measured_kwh: float) -> CampaignCheck:
    """Judge whether the realised kWh is within tolerance of the measured kWh."""
    for value in (realised_kwh, measured_kwh):
        if not math.isfinite(value) or value < 0:
            raise ValueError("kWh values must be finite and not negative")
    if measured_kwh == 0:
        if realised_kwh == 0:
            return CampaignCheck(ok=True, deviation_pct=0.0)
        return CampaignCheck(ok=False, deviation_pct=None)
    rel = abs(realised_kwh - measured_kwh) / measured_kwh
    return CampaignCheck(ok=rel <= CAMPAIGN_REL_TOL, deviation_pct=100 * rel)


def trace_samples(traces: Iterable[QuarterTrace]) -> list[LedgerSample]:
    """Adapt plan-execution quarter traces into ledger samples.

    Only ``measured_charge_kwh`` is meaningful: the battery-side energy of the
    quarter (the power sensor's own side, no efficiency conversion), the integral
    of net battery power with charge positive, clamped at zero, or ``None`` when
    unmeasured.
    The planned fields are zero because the caller reads nothing else.
    """
    return [
        LedgerSample(
            source="plan_execution",
            slot_start=trace.slot_start,
            net_eur=0.0,
            import_kwh=0.0,
            export_kwh=0.0,
            charge_kwh=0.0,
            discharge_kwh=0.0,
            measured_charge_kwh=(
                None
                if trace.measured_battery_kwh is None
                else max(0.0, trace.measured_battery_kwh)
            ),
        )
        for trace in traces
    ]
