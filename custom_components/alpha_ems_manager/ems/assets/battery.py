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

import logging
import math
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

_LOGGER = logging.getLogger(__name__)

# The envelope never reaches zero at 100 %: the last band keeps this fraction
# of the scalar limit at the top of the SoC range, so the LP stays feasible.
CEILING_TAIL_FLOOR_FRACTION = 0.05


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


def valid_charge_ceiling_bands(
    bands: object, max_charge_kw: float
) -> tuple[tuple[float, float], ...]:
    """The table as ``(band start %, kW)`` tuples, or ``()`` when it is invalid.

    Valid: at least two rows, finite numbers, starts strictly increasing inside
    [0, 100), kW positive, non-increasing in SoC and never above
    ``max_charge_kw``. An invalid table is ignored (debug log), never raised.
    """
    if not bands:
        return ()
    try:
        rows = tuple((float(s), float(k)) for s, k in bands)  # type: ignore[attr-defined]
    except (TypeError, ValueError):
        _LOGGER.debug("Charge ceiling table ignored: not numeric")
        return ()
    ok = len(rows) >= 2 and all(
        math.isfinite(start)
        and math.isfinite(kw)
        and 0.0 <= start < 100.0
        and 0.0 < kw <= max_charge_kw + 1e-9
        for start, kw in rows
    )
    if ok:
        ok = all(
            nxt[0] > cur[0] and nxt[1] <= cur[1] + 1e-9 for cur, nxt in pairwise(rows)
        )
    if not ok:
        _LOGGER.debug("Charge ceiling table ignored: invalid %r", rows)
        return ()
    return rows


def _concave_ceiling_lines(
    rows: tuple[tuple[float, float], ...], max_charge_kw: float
) -> tuple[tuple[float, float], ...]:
    """Lines ``(a_kw, b_kw_per_percent)`` whose minimum is a concave envelope.

    The envelope is at or below the table's step function everywhere above the
    first start (the table is non-increasing, so a value at a band start bounds
    the whole band). A tail point at 100 % keeps it positive; a backward pass
    lowers earlier points where that, or a non-concave table, needs it.
    """
    n = len(rows)
    xs = [r[0] for r in rows]
    ks = [r[1] for r in rows]
    slope = (ks[-1] - ks[-2]) / (xs[-1] - xs[-2])
    floor = CEILING_TAIL_FLOOR_FRACTION * max_charge_kw
    tail = min(ks[-1], max(floor, ks[-1] + slope * (100.0 - xs[-1])))
    xs.append(100.0)
    ys = [*ks, tail]
    for i in range(n - 2, -1, -1):
        m = (ys[i + 2] - ys[i + 1]) / (xs[i + 2] - xs[i + 1])
        ys[i] = min(ks[i], ys[i + 1] - m * (xs[i + 1] - xs[i]))
    lines: list[tuple[float, float]] = []
    for i in range(n):
        b = (ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i])
        line = (ys[i] - b * xs[i], b)
        if not lines or any(
            abs(u - v) > 1e-12 for u, v in zip(line, lines[-1], strict=True)
        ):
            lines.append(line)
    return tuple(lines)


def _valid_row_cap_bands(raw: Any) -> tuple[tuple[float, float], ...]:
    """Sorted ``(start %, kW)`` rows; an invalid table becomes ``()``."""
    try:
        rows = tuple((float(s), float(kw)) for s, kw in raw)
    except (TypeError, ValueError):
        return ()
    if not rows or any(
        not (math.isfinite(s) and math.isfinite(kw)) or kw < 0 or s < 0
        for s, kw in rows
    ):
        return ()
    return tuple(sorted(rows))


def row_cap_kw(
    bands: tuple[tuple[float, float], ...], soc_percent: float
) -> float | None:
    """kW cap of the last band starting at or below ``soc_percent``, else ``None``."""
    cap: float | None = None
    for start, kw in bands:
        if start <= soc_percent + 1e-9:
            cap = kw
    return cap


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
    # Optional SoC-dependent charge ceiling, ``(band start %, kW)``. An invalid
    # table is replaced by () in ``__post_init__``; the scalar limit still holds.
    charge_ceiling_bands: tuple[tuple[float, float], ...] = ()
    # Optional per-row caps ``(band start %, kW)`` per direction, read by the
    # solver against the SoC each quarter is expected to start at (#5232). Unlike
    # the concave charge ceiling they may be non-monotone. Empty: no row cap.
    charge_row_cap_bands: tuple[tuple[float, float], ...] = ()
    discharge_row_cap_bands: tuple[tuple[float, float], ...] = ()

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
        for name in ("charge_row_cap_bands", "discharge_row_cap_bands"):
            object.__setattr__(self, name, _valid_row_cap_bands(getattr(self, name)))
        object.__setattr__(
            self,
            "charge_ceiling_bands",
            valid_charge_ceiling_bands(self.charge_ceiling_bands, self.max_charge_kw),
        )

    def charge_ceiling_envelope(self) -> tuple[tuple[float, float], ...]:
        """Concave envelope lines ``(a_kw, b_kw_per_percent)`` of the table.

        The charge power of a step starting at ``p`` % SoC is bounded by
        ``min(a + b * p)`` over the lines. Empty without a (valid) table.
        """
        if not self.charge_ceiling_bands:
            return ()
        return _concave_ceiling_lines(self.charge_ceiling_bands, self.max_charge_kw)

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
