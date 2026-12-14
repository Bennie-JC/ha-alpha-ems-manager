"""Battery asset model: SoC window, AC limits, efficiency bands and wear.

Pure standard-library code (no Home Assistant imports).

Power basis: every ``upper_kw`` and both power limits are AC power at the
inverter's battery port. DC energy follows from the efficiencies:

* charged DC kWh   = AC kWh charged   x eta_charge
* delivered AC kWh = DC kWh discharged x eta_discharge

Efficiency may only fall as power rises (concave), so a linear program can
fill the segments in order without binary variables.

Wear is a single cost per DC kWh throughput; it is counted once.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class EfficiencyBand:
    """One power band, ending at ``upper_kw`` (AC kW at the battery port)."""

    upper_kw: float
    eta_charge: float
    eta_discharge: float


@dataclass(frozen=True)
class Segment:
    """One linear LP segment: AC energy capacity and its efficiencies."""

    max_ac_kwh: float
    eta_charge: float
    eta_discharge: float


# Generic example values. These are ASSUMPTIONS, not measurements of any
# real device.
EXAMPLE_BANDS: tuple[EfficiencyBand, ...] = (
    EfficiencyBand(2.0, 0.97, 0.97),
    EfficiencyBand(5.0, 0.94, 0.94),
)


def _finite(name: str, value: float) -> None:
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, got {value!r}")


@dataclass(frozen=True)
class BatterySpec:
    """Battery description. The capacity has no default: it is always resolved.

    The other defaults are a generic, assumed example.
    """

    capacity_kwh: float
    min_soc_frac: float = 0.1
    max_soc_frac: float = 0.95
    max_charge_kw: float = 5.0
    max_discharge_kw: float = 5.0
    bands: tuple[EfficiencyBand, ...] = EXAMPLE_BANDS
    standby_kw: float = 0.0  # DC loss per hour
    wear_eur_per_dc_kwh: float = 0.0

    def __post_init__(self) -> None:
        for name in (
            "capacity_kwh",
            "min_soc_frac",
            "max_soc_frac",
            "max_charge_kw",
            "max_discharge_kw",
            "standby_kw",
            "wear_eur_per_dc_kwh",
        ):
            _finite(name, getattr(self, name))
        if self.capacity_kwh <= 0:
            raise ValueError("capacity_kwh must be > 0")
        if not 0 <= self.min_soc_frac < self.max_soc_frac <= 1:
            raise ValueError("need 0 <= min_soc_frac < max_soc_frac <= 1")
        if self.max_charge_kw <= 0 or self.max_discharge_kw <= 0:
            raise ValueError("power limits must be > 0")
        if self.standby_kw < 0 or self.wear_eur_per_dc_kwh < 0:
            raise ValueError("standby_kw and wear_eur_per_dc_kwh must be >= 0")
        if not self.bands:
            raise ValueError("at least one efficiency band is required")
        prev: EfficiencyBand | None = None
        for band in self.bands:
            _finite("upper_kw", band.upper_kw)
            _finite("eta_charge", band.eta_charge)
            _finite("eta_discharge", band.eta_discharge)
            if band.upper_kw <= 0:
                raise ValueError("upper_kw must be > 0")
            for eta in (band.eta_charge, band.eta_discharge):
                if not 0 < eta <= 1:
                    raise ValueError("eta values must be in (0, 1]")
            if prev is not None:
                if band.upper_kw <= prev.upper_kw:
                    raise ValueError("bands must be strictly increasing in upper_kw")
                if (
                    band.eta_charge > prev.eta_charge
                    or band.eta_discharge > prev.eta_discharge
                ):
                    raise ValueError("eta must be non-increasing (concave) per band")
            prev = band
        if self.bands[-1].upper_kw < max(self.max_charge_kw, self.max_discharge_kw):
            raise ValueError("the last band must cover both power limits")

    @property
    def usable_kwh(self) -> float:
        return self.capacity_kwh * (self.max_soc_frac - self.min_soc_frac)

    def _segments(self, step_h: float, limit_kw: float) -> list[Segment]:
        if step_h <= 0:
            raise ValueError("step_h must be > 0")
        out: list[Segment] = []
        lower = 0.0
        for band in self.bands:
            top = min(band.upper_kw, limit_kw)
            if top > lower:
                out.append(
                    Segment((top - lower) * step_h, band.eta_charge, band.eta_discharge)
                )
            lower = top
            if lower >= limit_kw:
                break
        return out

    def charge_segments(self, step_h: float) -> list[Segment]:
        """Band widths x step_h, cut off at the charge limit."""
        return self._segments(step_h, self.max_charge_kw)

    def discharge_segments(self, step_h: float) -> list[Segment]:
        """Band widths x step_h, cut off at the discharge limit."""
        return self._segments(step_h, self.max_discharge_kw)

    def nominal_efficiencies(self) -> tuple[float, float]:
        """(eta_charge, eta_discharge) of the first band."""
        return self.bands[0].eta_charge, self.bands[0].eta_discharge

    def roundtrip_efficiency_at(self, kw: float) -> float:
        """eta_charge x eta_discharge of the band containing ``kw`` (AC)."""
        _finite("kw", kw)
        if kw <= 0 or kw > max(self.max_charge_kw, self.max_discharge_kw):
            raise ValueError(f"kw out of range: {kw}")
        for band in self.bands:
            if kw <= band.upper_kw:
                return band.eta_charge * band.eta_discharge
        raise ValueError(f"kw out of range: {kw}")  # unreachable: last band covers
