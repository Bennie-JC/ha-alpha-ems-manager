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
    """Charge model of one EV over ``steps`` planning steps.

    Legacy mode (``soft_target_kwh is None``): one hard row, ``required_kwh``
    capped at the reachable energy.

    Soft mode (``soft_target_kwh`` set): a hard minimum ``min_kwh`` plus a soft
    target ``soft_target_kwh``. One extra column ``<name>_short`` (kWh of
    delivered energy missing against the soft target) is priced at
    ``shortfall_cost_eur_per_kwh`` through ``costs``. All energies are kWh
    delivered to the car; the shortfall price is per delivered kWh, so the LP
    charges a step only while its import price / ``efficiency`` stays below the
    shortfall price. Both targets are capped at ``reachable_kwh``.

    Contract: ``reachable_kwh`` knows only charger power and time to departure,
    not a grid import limit. The caller that owns the import limit (P-527) must
    cap ``min_kwh`` and ``soft_target_kwh`` at the energy the limit allows
    before building this model; otherwise the hard minimum can make the LP
    infeasible.
    """

    steps: int
    plugged_in: bool
    departure_step: int
    required_kwh: float
    power_min_kw: float
    power_max_kw: float
    efficiency: float = 1.0
    step_hours: float = 0.25
    name: str = "ev"
    min_kwh: float = 0.0
    soft_target_kwh: float | None = None
    shortfall_cost_eur_per_kwh: float = 0.0
    #: Optional per-step charger window (``True`` = charging allowed); ``None``
    #: means every step before departure is allowed.
    window_mask: tuple[bool, ...] | None = None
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
        _finite("min_kwh", self.min_kwh)
        _finite("shortfall_cost_eur_per_kwh", self.shortfall_cost_eur_per_kwh)
        if self.min_kwh < 0:
            raise ValueError(f"min_kwh must be >= 0, got {self.min_kwh!r}")
        if self.shortfall_cost_eur_per_kwh < 0:
            raise ValueError(
                "shortfall_cost_eur_per_kwh must be >= 0, "
                f"got {self.shortfall_cost_eur_per_kwh!r}"
            )
        if self.soft_target_kwh is None:
            if self.min_kwh > 0:
                raise ValueError("min_kwh requires soft_target_kwh")
        else:
            _finite("soft_target_kwh", self.soft_target_kwh)
            if self.soft_target_kwh < 0:
                raise ValueError(
                    f"soft_target_kwh must be >= 0, got {self.soft_target_kwh!r}"
                )
            if self.min_kwh > self.soft_target_kwh:
                raise ValueError(
                    f"min_kwh {self.min_kwh!r} must be <= soft_target_kwh "
                    f"{self.soft_target_kwh!r}"
                )
            if self.shortfall_cost_eur_per_kwh <= 0:
                raise ValueError(
                    "shortfall_cost_eur_per_kwh must be > 0 with a soft target"
                )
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
        if not (self.plugged_in and step < self.departure_step):
            return False
        mask = self.window_mask
        return mask is None or (step < len(mask) and mask[step])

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

    @property
    def _soft(self) -> bool:
        return self.soft_target_kwh is not None

    def _min_capped(self) -> float:
        return min(self.min_kwh, self.reachable_kwh)

    def _soft_capped(self) -> float:
        return min(self.soft_target_kwh or 0.0, self.reachable_kwh)

    def variables(self, n: int) -> list[str]:
        cols = [f"{self.name}_kw_{t}" for t in range(n)]
        return [*cols, f"{self.name}_short"] if self._soft else cols

    def bounds(self, n: int) -> list[tuple[float, float]]:
        out = [
            (0.0, self.power_max_kw if self._charging_allowed(t) else 0.0)
            for t in range(n)
        ]
        if self._soft:
            out.append((0.0, max(0.0, self._soft_capped() - self._min_capped())))
        return out

    def rows(self, n: int, offset: int) -> list[LoadRow]:
        """Energy rows over the steps before departure.

        Legacy: one hard row. Soft: a hard minimum row and a linking row
        ``delivered + shortfall >= soft target``.
        """
        cols = tuple(offset + t for t in range(n) if self._charging_allowed(t))
        coeff = self.step_hours * self.efficiency
        coeffs = (coeff,) * len(cols)
        if not self._soft:
            target = self.target_kwh
            if target <= 0:
                return []
            return [LoadRow(cols, coeffs, target, math.inf)]
        rows: list[LoadRow] = []
        if self._min_capped() > 0:
            rows.append(LoadRow(cols, coeffs, self._min_capped(), math.inf))
        if self._soft_capped() > 0:
            rows.append(
                LoadRow(
                    (*cols, offset + n),
                    (*coeffs, 1.0),
                    self._soft_capped(),
                    math.inf,
                )
            )
        return rows

    def costs(self, n: int) -> list[float]:
        """EUR per unit column: only the shortfall column is priced."""
        if not self._soft:
            return [0.0] * n
        return [0.0] * n + [self.shortfall_cost_eur_per_kwh]

    def contribution_kwh(self, solution: Sequence[float]) -> list[float]:
        """Per-step grid energy drawn (kWh), before charge losses.

        Only the first ``n`` entries are power columns; the shortfall column
        (when present) contributes no energy.
        """
        n = self._n()
        return [p * self.step_hours for p in list(solution)[:n]]

    def violates_minimum(self, solution: Sequence[float]) -> list[int]:
        """Steps where the relaxed plan runs below the charger minimum."""
        return [
            t
            for t, p in enumerate(list(solution)[: self._n()])
            if _TOL < p < self.power_min_kw - _TOL
        ]
