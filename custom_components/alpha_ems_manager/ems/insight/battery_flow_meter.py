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

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, tzinfo
from typing import NamedTuple

from ...quarter import (
    QuarterAccumulator,
    QuarterResult,
    floor_to_quarter_utc,
    sanitize_load_w,
)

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
#: ``over_limit_reason`` codes: why the over-limit evidence fields are ``None``.
OVER_LIMIT_NO_LIMITS = "no_limits"
OVER_LIMIT_NO_RAW_METER = "no_raw_meter"
OVER_LIMIT_LOW_COVERAGE = "raw_coverage_low"

#: ``(discharge_w, charge_w)`` physical power limits, or ``None`` when unknown.
LimitsW = tuple[float, float] | None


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
    #: Evidence only, ``None`` while the meter has no limits: samples above the
    #: discharge or charge limit received in this quarter, the energy those
    #: samples contribute (same integration rule as the main series) and the
    #: largest absolute sample in watts.
    over_limit_samples: int | None = None
    over_limit_discharge_kwh: float | None = None
    over_limit_charge_kwh: float | None = None
    peak_w: float | None = None


class BatteryFlowMeter:
    """Integrates battery charge and discharge power per quarter."""

    def __init__(
        self,
        tz: tzinfo,
        source_entity_id: str | None = None,
        limits_w: LimitsW | Callable[[], LimitsW] = None,
    ) -> None:
        """Initialise the meter labelling quarters in timezone ``tz``.

        ``source_entity_id`` names the sensor that feeds the meter; it is only
        reported by ``source()``. ``limits_w`` is ``(discharge_w, charge_w)``,
        or a callable returning it (read per sample, so a limit that becomes
        known later is picked up); with limits the meter also records the
        over-limit evidence of ``MeasuredQuarter``. Evidence only: the main
        charge and discharge series never depend on it.
        """
        self._tz = tz
        self._limits_w = limits_w
        self._over_charge = QuarterAccumulator(tz, sanitizer=sanitize_load_w)
        self._over_discharge = QuarterAccumulator(tz, sanitizer=sanitize_load_w)
        #: Per open quarter start: [samples over a limit, peak absolute watts].
        self._stats: dict[datetime, list[float]] = {}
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
        over_c, over_d, with_limits = self._feed_over_limit(moment, power)
        for start in sorted(charged.keys() | discharged.keys()):
            quarter = _merge(charged.get(start), discharged.get(start))
            if with_limits:
                stats = self._stats.pop(start, [0, 0.0])
                quarter = replace(
                    quarter,
                    over_limit_samples=int(stats[0]),
                    over_limit_discharge_kwh=_energy(over_d.get(start)),
                    over_limit_charge_kwh=_energy(over_c.get(start)),
                    peak_w=stats[1],
                )
            self._closed[start] = quarter
        self._prune(moment)

    def limits(self) -> LimitsW:
        """The current ``(discharge_w, charge_w)`` limits, or ``None``."""
        value = self._limits_w
        return value() if callable(value) else value

    def _feed_over_limit(
        self, moment: datetime, power: float | None
    ) -> tuple[dict[datetime, QuarterResult], dict[datetime, QuarterResult], bool]:
        """Feed the over-limit accumulators; empty results without limits."""
        limits = self.limits()
        if limits is None:
            self._stats.clear()
            return {}, {}, False
        limit_d, limit_c = limits
        charge_w = None if power is None else max(0.0, power)
        discharge_w = None if power is None else max(0.0, -power)
        over_c = None if charge_w is None else (charge_w if charge_w > limit_c else 0.0)
        over_d = (
            None
            if discharge_w is None
            else (discharge_w if discharge_w > limit_d else 0.0)
        )
        if (
            power is not None
            and (over_c or over_d)
            and sanitize_load_w(abs(power)) is not None
        ):
            key = floor_to_quarter_utc(moment, self._tz)
            stats = self._stats.setdefault(key, [0, 0.0])
            stats[0] += 1
            stats[1] = max(stats[1], abs(float(power)))
        return (
            {r.start_utc: r for r in self._over_charge.add_sample(moment, over_c)},
            {r.start_utc: r for r in self._over_discharge.add_sample(moment, over_d)},
            True,
        )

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


def _energy(result: QuarterResult | None) -> float:
    return 0.0 if result is None else max(0.0, result.energy_kwh)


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
