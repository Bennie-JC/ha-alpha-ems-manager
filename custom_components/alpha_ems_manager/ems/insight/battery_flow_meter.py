"""Per-quarter battery charge and discharge, measured from every power sample.

Pure module, no Home Assistant imports. The coordinator feeds it the canonical
battery power (positive while charging) from every ``_sample`` call, so a short
charge or discharge between two refreshes is still integrated. Charge and
discharge are integrated separately and never netted: a quarter that charged
and then discharged reports both.

Integration is the held (left Riemann) value of ``QuarterAccumulator``, the same
rule as every other accumulator. A gap beyond ``MAX_SAMPLE_GAP_SECONDS`` lowers
``coverage`` and never invents energy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo

from ...quarter import QuarterAccumulator, QuarterResult, sanitize_load_w

#: How long closed quarters are kept in memory.
RETENTION = timedelta(hours=48)


@dataclass(frozen=True)
class MeasuredQuarter:
    """One closed quarter of measured battery flow."""

    charge_kwh: float
    discharge_kwh: float
    #: Fraction of the quarter covered by valid samples, 0.0..1.0.
    coverage: float


class BatteryFlowMeter:
    """Integrates battery charge and discharge power per quarter."""

    def __init__(self, tz: tzinfo) -> None:
        """Initialise the meter labelling quarters in timezone ``tz``."""
        self._charge = QuarterAccumulator(tz, sanitizer=sanitize_load_w)
        self._discharge = QuarterAccumulator(tz, sanitizer=sanitize_load_w)
        self._closed: dict[datetime, MeasuredQuarter] = {}

    def add_sample(
        self, moment: datetime, power_w_charge_positive: float | None
    ) -> None:
        """Feed one reading; positive power charges, negative discharges."""
        power = power_w_charge_positive
        charge_w = None if power is None else max(0.0, power)
        discharge_w = None if power is None else max(0.0, -power)
        charged = {r.start_utc: r for r in self._charge.add_sample(moment, charge_w)}
        discharged = {
            r.start_utc: r for r in self._discharge.add_sample(moment, discharge_w)
        }
        for start in sorted(charged.keys() | discharged.keys()):
            self._closed[start] = _merge(charged.get(start), discharged.get(start))
        self._prune(moment)

    def closed_quarter(self, start_utc: datetime) -> MeasuredQuarter | None:
        """Return the closed quarter starting at ``start_utc``, if kept."""
        return self._closed.get(start_utc)

    def _prune(self, moment: datetime) -> None:
        cutoff = moment.astimezone(UTC) - RETENTION
        for start in [s for s in self._closed if s < cutoff]:
            del self._closed[start]


def _merge(
    charge: QuarterResult | None, discharge: QuarterResult | None
) -> MeasuredQuarter:
    coverages = [r.coverage for r in (charge, discharge) if r is not None]
    return MeasuredQuarter(
        charge_kwh=0.0 if charge is None else max(0.0, charge.energy_kwh),
        discharge_kwh=0.0 if discharge is None else max(0.0, discharge.energy_kwh),
        coverage=min(coverages) if coverages else 0.0,
    )
