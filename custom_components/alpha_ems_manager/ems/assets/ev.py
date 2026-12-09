"""EV charge model: departure step, target energy and min/max charge power.

Pure standard-library code (no Home Assistant, no solver imports). The model
implements the ``LoadModule`` protocol with one continuous charge-power
variable per step. The semi-continuous minimum power is only relaxed here
(bounds ``0..max``): the LP may plan a step between 0 and ``power_min_kw``.
``violates_minimum`` reports those steps so the execution layer can clamp or
skip them. Unreachable demand is capped at the reachable energy and reported
through ``infeasible_reason``, so the LP itself is never infeasible.

Example (synthetic values)::

    EvCharger(
        steps=48,
        plugged_in=True,
        departure_step=20,
        required_kwh=20.0,
        power_min_kw=1.4,
        power_max_kw=7.0,
    )
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from .load import LoadRow, LoadSpec, _finite

_TOL = 1e-9


@dataclass(frozen=True)
class EvCharger:
    """Charge model of one EV over ``steps`` planning steps."""

    steps: int
    plugged_in: bool
    departure_step: int
    required_kwh: float
    power_min_kw: float
    power_max_kw: float
    efficiency: float = 1.0
    step_hours: float = 0.25
    name: str = "ev"
    spec: LoadSpec = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.plugged_in, bool):
            raise ValueError(f"plugged_in must be a bool, got {self.plugged_in!r}")
        if isinstance(self.departure_step, bool) or not isinstance(
            self.departure_step, int
        ):
            raise ValueError(
                f"departure_step must be an integer, got {self.departure_step!r}"
            )
        if self.departure_step < 0:
            raise ValueError(
                f"departure_step must be >= 0, got {self.departure_step!r}"
            )
        _finite("required_kwh", self.required_kwh)
        _finite("efficiency", self.efficiency)
        if self.required_kwh < 0:
            raise ValueError(f"required_kwh must be >= 0, got {self.required_kwh!r}")
        if not 0 < self.efficiency <= 1:
            raise ValueError(f"efficiency must be in (0, 1], got {self.efficiency!r}")
        allowed = tuple(self._charging_allowed(t) for t in range(self._n()))
        object.__setattr__(
            self,
            "spec",
            LoadSpec(
                self.name,
                self.steps,
                power_min_kw=self.power_min_kw,
                power_max_kw=self.power_max_kw,
                allowed=allowed,
                step_hours=self.step_hours,
            ),
        )

    def _n(self) -> int:
        return self.steps if isinstance(self.steps, int) else 0

    def _charging_allowed(self, step: int) -> bool:
        return self.plugged_in and step < self.departure_step

    @property
    def reachable_kwh(self) -> float:
        """Energy delivered to the car at full power in every allowed step."""
        count = sum(1 for t in range(self.steps) if self._charging_allowed(t))
        return count * self.power_max_kw * self.step_hours * self.efficiency

    @property
    def target_kwh(self) -> float:
        """Required energy capped at what is physically reachable."""
        return min(self.required_kwh, self.reachable_kwh)

    @property
    def infeasible_reason(self) -> str | None:
        """Why the demand cannot be met in full, or None when it can."""
        if self.required_kwh <= self.reachable_kwh + _TOL:
            return None
        if not self.plugged_in:
            return "not plugged in"
        return (
            f"required {self.required_kwh:g} kWh exceeds reachable "
            f"{self.reachable_kwh:g} kWh before departure"
        )

    def variables(self, n: int) -> list[str]:
        return [f"{self.name}_kw_{t}" for t in range(n)]

    def bounds(self, n: int) -> list[tuple[float, float]]:
        return [
            (0.0, self.power_max_kw if self._charging_allowed(t) else 0.0)
            for t in range(n)
        ]

    def rows(self, n: int, offset: int) -> list[LoadRow]:
        """One energy-by-departure row over the steps before departure."""
        target = self.target_kwh
        if target <= 0:
            return []
        cols = tuple(offset + t for t in range(n) if self._charging_allowed(t))
        coeff = self.step_hours * self.efficiency
        return [LoadRow(cols, (coeff,) * len(cols), target, math.inf)]

    def contribution_kwh(self, solution: Sequence[float]) -> list[float]:
        """Per-step grid energy drawn (kWh), before charge losses."""
        return [p * self.step_hours for p in solution]

    def violates_minimum(self, solution: Sequence[float]) -> list[int]:
        """Steps where the relaxed plan runs below the charger minimum."""
        return [
            t for t, p in enumerate(solution) if _TOL < p < self.power_min_kw - _TOL
        ]
