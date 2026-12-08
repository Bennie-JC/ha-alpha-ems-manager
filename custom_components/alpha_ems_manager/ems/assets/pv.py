"""PV array and inverter specs with a shared AC limit (pure, no HA imports)."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class PvArray:
    """One PV array: a generic label and its peak power."""

    name: str
    kwp: float

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("PV array name must not be empty")
        if not math.isfinite(self.kwp) or self.kwp < 0:
            raise ValueError(f"PV array kWp must be finite and >= 0, got {self.kwp}")


@dataclass(frozen=True)
class InverterSpec:
    """Hybrid inverter: one AC limit shared by PV and battery, plus curtailment."""

    max_ac_kw: float
    curtail_supported: bool
    curtail_min_price_eur_kwh: float = 0.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.max_ac_kw) or self.max_ac_kw <= 0:
            raise ValueError(f"max_ac_kw must be finite and > 0, got {self.max_ac_kw}")
        if not math.isfinite(self.curtail_min_price_eur_kwh):
            raise ValueError("curtail_min_price_eur_kwh must be finite")


@dataclass(frozen=True)
class PvSystem:
    """All PV arrays behind one inverter."""

    arrays: tuple[PvArray, ...]
    inverter: InverterSpec

    def __init__(self, arrays: Iterable[PvArray], inverter: InverterSpec) -> None:
        arrays = tuple(arrays)
        names = [a.name for a in arrays]
        if len(set(names)) != len(names):
            raise ValueError(f"PV array names must be unique, got {names}")
        object.__setattr__(self, "arrays", arrays)
        object.__setattr__(self, "inverter", inverter)

    @property
    def total_kwp(self) -> float:
        return sum(a.kwp for a in self.arrays)
