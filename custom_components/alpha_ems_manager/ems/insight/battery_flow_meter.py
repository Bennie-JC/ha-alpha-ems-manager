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
from typing import NamedTuple

from ...quarter import QuarterAccumulator, QuarterResult, sanitize_load_w

#: How long closed quarters are kept in memory.
RETENTION = timedelta(hours=48)
#: Hours in one quarter: quarter kW is quarter kWh divided by this.
_QUARTER_H = 0.25
#: ``measured_source`` of a value taken from the meter's integrated quarter.
SOURCE_INTEGRATED = "integrated"
#: ``measured_source`` of a value taken from the battery energy counters.
SOURCE_COUNTER = "counter"
REASON_NO_METER = "no_meter"
REASON_NO_SAMPLES = "no_samples"
REASON_LOW_COVERAGE = "low_coverage"


def floor_battery_power_noise(power_w: float | None, floor_w: float) -> float | None:
    """Return 0.0 for a reading within ``floor_w`` watts, else unchanged.

    The floor is a parameter because this module is pure and imports no
    integration constants; the coordinator passes ``BATTERY_POWER_NOISE_FLOOR_W``.
    """
    if power_w is None:
        return None
    return 0.0 if abs(power_w) <= floor_w else power_w


@dataclass(frozen=True)
class MeasuredQuarter:
    """One closed quarter of measured battery flow."""

    charge_kwh: float
    discharge_kwh: float
    #: Fraction of the quarter covered by valid samples, 0.0..1.0.
    coverage: float


class BatteryFlowMeter:
    """Integrates battery charge and discharge power per quarter."""

    def __init__(self, tz: tzinfo, source_entity_id: str | None = None) -> None:
        """Initialise the meter labelling quarters in timezone ``tz``.

        ``source_entity_id`` names the sensor that feeds the meter; it is only
        reported by ``source()``.
        """
        self._source_entity_id = source_entity_id
        self.last_sample_w: float | None = None
        self.last_sample_at: datetime | None = None
        self._charge = QuarterAccumulator(tz, sanitizer=sanitize_load_w)
        self._discharge = QuarterAccumulator(tz, sanitizer=sanitize_load_w)
        self._closed: dict[datetime, MeasuredQuarter] = {}

    def add_sample(
        self, moment: datetime, power_w_charge_positive: float | None
    ) -> None:
        """Feed one reading; positive power charges, negative discharges."""
        power = power_w_charge_positive
        if isinstance(power, int | float) and not isinstance(power, bool):
            # The value the meter received (already noise-floored by the feeder).
            self.last_sample_w = float(power)
            self.last_sample_at = moment
        charge_w = None if power is None else max(0.0, power)
        discharge_w = None if power is None else max(0.0, -power)
        charged = {r.start_utc: r for r in self._charge.add_sample(moment, charge_w)}
        discharged = {
            r.start_utc: r for r in self._discharge.add_sample(moment, discharge_w)
        }
        for start in sorted(charged.keys() | discharged.keys()):
            self._closed[start] = _merge(charged.get(start), discharged.get(start))
        self._prune(moment)

    def source(self) -> tuple[str | None, float | None, datetime | None]:
        """Return ``(entity_id, last_value_w, last_value_at)``; None when unknown.

        The last sample is the last one the meter received, which can be later
        than the end of the quarter being resolved.
        """
        return (self._source_entity_id, self.last_sample_w, self.last_sample_at)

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


class QuarterMeasurement(NamedTuple):
    """Resolved battery values of one quarter; charge positive.

    On a ``reason`` the power and energy fields are ``None``.
    """

    kw: float | None
    kwh: float | None
    source: str | None
    reason: str | None
    coverage: float | None
    #: Mean absolute battery power: charge plus discharge over the quarter.
    abs_kw: float | None = None
    #: Why a configured counter delta was not used (``counter_reset`` or
    #: ``counter_missing``); None when it was used or no counters are configured.
    counter_reason: str | None = None


def resolve_quarter_measurement(
    meter_quarter: MeasuredQuarter | None,
    min_coverage: float,
    counter_delta: tuple[float, float] | str | None = None,
) -> QuarterMeasurement:
    """Turn the meter's closed quarter into the quarter's battery values.

    ``kwh`` is charge minus discharge energy and ``kw`` is ``kwh / 0.25``. A
    missing quarter gives reason ``no_samples``; a coverage below
    ``min_coverage`` (a gap beyond ``MAX_SAMPLE_GAP_SECONDS`` lowers it) gives
    ``low_coverage``. Never an instant sample, never a held value.

    ``counter_delta`` is ``(charge_kwh, discharge_kwh)`` from the battery energy
    counters, preferred when valid (source ``counter``). A reason string
    (``counter_reset``, ``counter_missing``) falls back to the integrated value
    and is kept in ``counter_reason``; ``None`` means no counters configured.
    """
    if isinstance(counter_delta, tuple):
        charge, discharge = counter_delta
        kwh = charge - discharge
        coverage = None if meter_quarter is None else float(meter_quarter.coverage)
        return QuarterMeasurement(
            kwh / _QUARTER_H,
            kwh,
            SOURCE_COUNTER,
            None,
            coverage,
            (charge + discharge) / _QUARTER_H,
        )
    fallback = counter_delta if isinstance(counter_delta, str) else None
    return _integrated(meter_quarter, min_coverage)._replace(counter_reason=fallback)


def _integrated(
    meter_quarter: MeasuredQuarter | None, min_coverage: float
) -> QuarterMeasurement:
    if meter_quarter is None:
        return QuarterMeasurement(None, None, None, REASON_NO_SAMPLES, None)
    coverage = float(meter_quarter.coverage)
    if coverage < min_coverage:
        return QuarterMeasurement(None, None, None, REASON_LOW_COVERAGE, coverage)
    kwh = meter_quarter.charge_kwh - meter_quarter.discharge_kwh
    throughput = meter_quarter.charge_kwh + meter_quarter.discharge_kwh
    return QuarterMeasurement(
        kwh / _QUARTER_H,
        kwh,
        SOURCE_INTEGRATED,
        None,
        coverage,
        throughput / _QUARTER_H,
    )


def no_meter_measurement() -> QuarterMeasurement:
    """The values of a quarter for an installation without a flow meter."""
    return QuarterMeasurement(None, None, None, REASON_NO_METER, None)
