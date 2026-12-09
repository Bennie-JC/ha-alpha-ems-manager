"""Boiler (heat-pump) as an inflexible forecast load. Forecast only, no steering.

``BoilerForecastLoad`` reuses the fixed-demand code of ``HouseLoad``: a per-step
electrical kW series enters the energy balance and adds no LP columns. Nothing
here, or anywhere else in ``ems/``, writes to the boiler: the control path is
not confirmed. ``boiler_control_confirmed`` is a reserved option with no effect.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .house import HouseLoad
from .load import _finite


def thermal_to_electrical_kw(thermal_kw: Sequence[float], cop: float) -> list[float]:
    """Turn a thermal-demand series (kW) into electrical kW with a fixed COP."""
    _finite("cop", cop)
    if cop <= 0:
        raise ValueError(f"cop must be > 0, got {cop!r}")
    out = []
    for i, v in enumerate(thermal_kw):
        _finite(f"thermal_kw[{i}]", v)
        out.append(float(v) / cop)
    return out


@dataclass(frozen=True)
class BoilerForecastLoad(HouseLoad):
    """Inflexible boiler load: electrical kW per planning step (P50 only)."""

    @property
    def series_kw(self) -> tuple[float, ...]:
        return self.p50_kw

    @classmethod
    def from_thermal(
        cls, thermal_kw: Sequence[float], cop: float
    ) -> BoilerForecastLoad:
        return cls(tuple(thermal_to_electrical_kw(thermal_kw, cop)))


def with_boiler(
    house: HouseLoad, boiler: BoilerForecastLoad | None, enabled: bool
) -> HouseLoad:
    """Return the house load, plus the boiler only when the flag is on.

    With the flag off (or no boiler) the very same ``house`` object comes back,
    so the plan equals the plan without a boiler. P10/P90 shift by the boiler's
    P50 when the house load carries them.
    """
    if not enabled or boiler is None:
        return house
    if boiler.steps != house.steps:
        raise ValueError(
            f"boiler series length {boiler.steps} != house load {house.steps}"
        )

    def add(base: tuple[float, ...] | None) -> tuple[float, ...] | None:
        if base is None:
            return None
        return tuple(x + y for x, y in zip(base, boiler.p50_kw, strict=True))

    return HouseLoad(add(house.p50_kw), add(house.p10_kw), add(house.p90_kw))
