"""House load: a non-controllable per-step kW forecast, fixed demand in the LP.

Pure standard-library code. Only the P50 series enters the energy balance
(through ``Problem.load_kwh``, see ``load_kwh``); it adds no LP columns. The
optional P10 and P90 series are carried for the scenario generator and are
never used by the LP.

Contract: the forecast is the baseline load WITHOUT the EV (and without other
flexible loads), because those are planned as decision variables. Feeding a
baseline that still contains the EV would count it twice; the EV inputs bridge
checks this.

Negative values (a measurement artefact) are clamped to 0; ``clamped`` is True
when at least one value was clamped.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from .load import LoadRow, _finite


def _series(name: str, values: Sequence[float]) -> tuple[float, ...]:
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{name} must be a sequence of numbers")
    out = tuple(values)
    for i, v in enumerate(out):
        _finite(f"{name}[{i}]", v)
    return tuple(float(v) for v in out)


@dataclass(frozen=True)
class HouseLoad:
    """Inflexible house load forecast in kW per planning step."""

    p50_kw: tuple[float, ...]
    p10_kw: tuple[float, ...] | None = None
    p90_kw: tuple[float, ...] | None = None
    clamped: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        series = {"p50_kw": _series("p50_kw", self.p50_kw)}
        if not series["p50_kw"]:
            raise ValueError("p50_kw must not be empty")
        for name in ("p10_kw", "p90_kw"):
            raw = getattr(self, name)
            if raw is not None:
                series[name] = _series(name, raw)
                if len(series[name]) != len(series["p50_kw"]):
                    raise ValueError(
                        f"{name} must have the length of p50_kw "
                        f"({len(series[name])} != {len(series['p50_kw'])})"
                    )
        clamped = any(v < 0 for s in series.values() for v in s)
        clean = {k: tuple(max(0.0, v) for v in s) for k, s in series.items()}
        p50 = clean["p50_kw"]
        p10, p90 = clean.get("p10_kw"), clean.get("p90_kw")
        if p10 is not None and any(lo > mid for lo, mid in zip(p10, p50, strict=True)):
            raise ValueError("p10_kw must be <= p50_kw in every step")
        if p90 is not None and any(mid > hi for mid, hi in zip(p50, p90, strict=True)):
            raise ValueError("p50_kw must be <= p90_kw in every step")
        if (
            p10 is not None
            and p90 is not None
            and any(lo > hi for lo, hi in zip(p10, p90, strict=True))
        ):
            raise ValueError("p10_kw must be <= p90_kw in every step")
        object.__setattr__(self, "p50_kw", p50)
        object.__setattr__(self, "p10_kw", p10)
        object.__setattr__(self, "p90_kw", p90)
        object.__setattr__(self, "clamped", clamped)

    @property
    def steps(self) -> int:
        return len(self.p50_kw)

    def power_bounds_kw(self) -> list[tuple[float, float]]:
        """Per-step (lower, upper) power: both equal the P50 value."""
        return [(p, p) for p in self.p50_kw]

    def load_kwh(self, step_hours: float) -> list[float]:
        """P50 energy per step (kWh): the value for ``Problem.load_kwh``."""
        _finite("step_hours", step_hours)
        if step_hours <= 0:
            raise ValueError(f"step_hours must be > 0, got {step_hours!r}")
        return [p * step_hours for p in self.p50_kw]

    # Fixed-demand part of the LoadModule protocol: no decision variables.
    def variables(self, n: int) -> list[str]:
        return []

    def bounds(self, n: int) -> list[tuple[float, float]]:
        return []

    def rows(self, n: int, offset: int) -> list[LoadRow]:
        return []
