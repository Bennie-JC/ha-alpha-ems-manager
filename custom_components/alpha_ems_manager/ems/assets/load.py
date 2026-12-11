"""Generic flexible-load interface: a spec with hard limits and an LP module protocol.

Pure standard-library code (no Home Assistant, no solver imports). A load
declares its decision variables, hard bounds, linking rows and per-step energy
contribution; the optimizer owns the LP and the solver and joins every load
into the one shared problem.

Example (synthetic values)::

    LoadSpec("boiler", steps=4, power_min_kw=0.0, power_max_kw=5.0)
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


def _finite(name: str, value: float) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError(f"{name} must be a finite number, got {value!r}")


@dataclass(frozen=True)
class LoadSpec:
    """Hard limits of one flexible load over ``steps`` planning steps.

    ``allowed[t]`` False forces zero power in step ``t``. The optional energy
    window bounds the total energy over the horizon (kWh).
    """

    name: str
    steps: int
    power_min_kw: float = 0.0
    power_max_kw: float = 0.0
    allowed: tuple[bool, ...] | None = None
    energy_min_kwh: float = 0.0
    energy_max_kwh: float | None = None
    step_hours: float = 0.25

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError(f"name must be a non-empty string, got {self.name!r}")
        if (
            isinstance(self.steps, bool)
            or not isinstance(self.steps, int)
            or self.steps < 1
        ):
            raise ValueError(f"steps must be an integer >= 1, got {self.steps!r}")
        _finite("power_min_kw", self.power_min_kw)
        _finite("power_max_kw", self.power_max_kw)
        _finite("energy_min_kwh", self.energy_min_kwh)
        _finite("step_hours", self.step_hours)
        if self.power_min_kw < 0:
            raise ValueError(f"power_min_kw must be >= 0, got {self.power_min_kw!r}")
        if self.power_max_kw < 0:
            raise ValueError(f"power_max_kw must be >= 0, got {self.power_max_kw!r}")
        if self.power_min_kw > self.power_max_kw:
            raise ValueError(
                f"power_min_kw ({self.power_min_kw}) must be <= "
                f"power_max_kw ({self.power_max_kw})"
            )
        if self.step_hours <= 0:
            raise ValueError(f"step_hours must be > 0, got {self.step_hours!r}")
        if self.energy_min_kwh < 0:
            raise ValueError(
                f"energy_min_kwh must be >= 0, got {self.energy_min_kwh!r}"
            )
        if self.energy_max_kwh is not None:
            _finite("energy_max_kwh", self.energy_max_kwh)
            if self.energy_max_kwh < self.energy_min_kwh:
                raise ValueError(
                    f"energy_min_kwh ({self.energy_min_kwh}) must be <= "
                    f"energy_max_kwh ({self.energy_max_kwh})"
                )
        if self.allowed is not None:
            mask = tuple(self.allowed)
            if len(mask) != self.steps:
                raise ValueError(
                    f"allowed must have {self.steps} entries, got {len(mask)}"
                )
            if not all(isinstance(v, bool) for v in mask):
                raise ValueError("allowed must contain only booleans")
            object.__setattr__(self, "allowed", mask)

    def allowed_at(self, step: int) -> bool:
        """Whether the load may run in ``step`` (True without a mask)."""
        return True if self.allowed is None else self.allowed[step]

    def power_bounds_kw(self) -> list[tuple[float, float]]:
        """Per-step (lower, upper) power bounds; a masked step is (0, 0)."""
        return [
            (self.power_min_kw, self.power_max_kw) if self.allowed_at(t) else (0.0, 0.0)
            for t in range(self.steps)
        ]

    def is_feasible(self) -> bool:
        """Whether some schedule meets every hard limit.

        Energy at the lowest power must not exceed the window top, and the
        highest allowed power must reach the window bottom.
        """
        bounds = self.power_bounds_kw()
        lo = sum(b[0] for b in bounds) * self.step_hours
        hi = sum(b[1] for b in bounds) * self.step_hours
        if hi < self.energy_min_kwh - 1e-9:
            return False
        return self.energy_max_kwh is None or lo <= self.energy_max_kwh + 1e-9


@dataclass(frozen=True)
class LoadRow:
    """One linear row ``lower <= sum(coeffs[c] * x[c]) <= upper``.

    ``columns`` are absolute LP column indices (already shifted by the offset).
    """

    columns: tuple[int, ...]
    coeffs: tuple[float, ...]
    lower: float
    upper: float


@runtime_checkable
class LoadModule(Protocol):
    """What the optimizer needs from a flexible load; it never solves itself."""

    spec: LoadSpec

    def variables(self, n: int) -> list[str]:
        """Names of the load's decision variables for ``n`` steps."""
        ...

    def bounds(self, n: int) -> list[tuple[float, float]]:
        """(lower, upper) per variable, aligned with ``variables(n)``."""
        ...

    def rows(self, n: int, offset: int) -> list[LoadRow]:
        """Linking rows; the load's first variable sits at column ``offset``."""
        ...

    def contribution_kwh(self, solution: Sequence[float]) -> list[float]:
        """Per-step energy (kWh) the load draws, from its variable values."""
        ...
