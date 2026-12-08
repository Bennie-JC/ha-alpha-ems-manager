"""Temperature and COP model for heat-pump and aircon load (numpy only).

``ThermalModel`` fits ``load_kwh = a + b*HDD + c*CDD`` per local
quarter-of-day group, where ``HDD = max(0, t_heat - T)`` and
``CDD = max(0, T - t_cool)``. Groups follow the wall clock in the given
time zone, so 92/100-quarter DST days map by wall-clock time.

Scope: the uncertainty of the temperature forecast itself (growing with
lead time) is out of scope. P10/P90 only reflect the residual spread of
the fit; the caller passes temperature scenarios or widens the band.

The COP curves are linear in the outdoor temperature with caller supplied
``CopParams`` (asset configuration), clipped to [COP_MIN, COP_MAX].
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

import numpy as np

from .types import STEP_MINUTES, ForecastSeries

QUARTERS_PER_DAY = 96
MIN_GROUP_SAMPLES = 14
RIDGE = 1e-6
COP_MIN = 1.5
COP_MAX = 6.0


@dataclass(frozen=True)
class CopParams:
    """Linear COP curve ``c0 + c1 * T`` (T in degrees Celsius)."""

    c0: float
    c1: float


# Documented generic defaults; real values come from asset configuration.
DEFAULT_COP_HEATING = CopParams(c0=2.5, c1=0.08)
DEFAULT_COP_COOLING = CopParams(c0=6.0, c1=-0.08)


def _clip_cop(value: float) -> float:
    return float(min(COP_MAX, max(COP_MIN, value)))


def cop_heating(temp_c: float, params: CopParams = DEFAULT_COP_HEATING) -> float:
    """Heating COP, non-decreasing in T; requires ``c1 >= 0``."""
    if params.c1 < 0:
        raise ValueError("heating COP requires c1 >= 0")
    return _clip_cop(params.c0 + params.c1 * temp_c)


def cop_cooling(temp_c: float, params: CopParams = DEFAULT_COP_COOLING) -> float:
    """Cooling COP, non-increasing in T; requires ``c1 <= 0``."""
    if params.c1 > 0:
        raise ValueError("cooling COP requires c1 <= 0")
    return _clip_cop(params.c0 + params.c1 * temp_c)


def _require_aware(name: str, value: datetime) -> None:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(f"{name} must be timezone-aware")


def _quarter_index(ts: datetime, tz: tzinfo) -> int:
    local = ts.astimezone(tz)
    return local.hour * 4 + local.minute // 15


class ThermalModel:
    """Per quarter-of-day regression of load on heating and cooling degrees."""

    def __init__(self, t_heat: float = 18.0, t_cool: float = 24.0) -> None:
        self.t_heat = float(t_heat)
        self.t_cool = float(t_cool)
        self._as_of: datetime | None = None
        # quarter -> (a, b, c, q10, q90); residual quantiles are offsets.
        self._groups: dict[int, tuple[float, float, float, float, float]] = {}
        self._fallback: tuple[float, float, float, float, float] | None = None

    def _features(self, temp_c: float) -> tuple[float, float]:
        return max(0.0, self.t_heat - temp_c), max(0.0, temp_c - self.t_cool)

    def _solve(
        self, rows: Sequence[tuple[float, float]]
    ) -> tuple[float, float, float, float, float]:
        load = np.array([r[1] for r in rows], dtype=float)
        if len(rows) < MIN_GROUP_SAMPLES:
            mean = float(load.mean())
            res = load - mean
            a, b, c = mean, 0.0, 0.0
        else:
            x = np.array([[1.0, *self._features(r[0])] for r in rows])
            reg = np.sqrt(RIDGE) * np.eye(3)
            xa = np.vstack([x, reg])
            ya = np.concatenate([load, np.zeros(3)])
            coef, *_ = np.linalg.lstsq(xa, ya, rcond=None)
            a, b, c = (float(v) for v in coef)
            res = load - x @ coef
        q10 = min(0.0, float(np.quantile(res, 0.1)))
        q90 = max(0.0, float(np.quantile(res, 0.9)))
        return a, b, c, q10, q90

    def fit(
        self,
        samples: Sequence[tuple[datetime, float, float]],
        as_of: datetime,
        tz: tzinfo,
    ) -> ThermalModel:
        """Fit on samples strictly before ``as_of`` (causal)."""
        _require_aware("as_of", as_of)
        used = [s for s in samples if s[0] < as_of]
        if not used:
            raise ValueError("no samples before as_of")
        by_group: dict[int, list[tuple[float, float]]] = {}
        for ts, temp, load in used:
            _require_aware("sample timestamp", ts)
            by_group.setdefault(_quarter_index(ts, tz), []).append(
                (float(temp), float(load))
            )
        self._groups = {q: self._solve(rows) for q, rows in by_group.items()}
        mean = float(np.mean([s[2] for s in used]))
        self._fallback = (mean, 0.0, 0.0, 0.0, 0.0)
        self._as_of = as_of
        return self

    def predict(
        self, temps: Sequence[tuple[datetime, float]], tz: tzinfo
    ) -> ForecastSeries:
        """Forecast one value per input timestamp (start = first timestamp)."""
        if self._as_of is None or self._fallback is None:
            raise ValueError("model is not fitted")
        if not temps:
            raise ValueError("temps must not be empty")
        p10: list[float] = []
        p50: list[float] = []
        p90: list[float] = []
        for ts, temp in temps:
            _require_aware("temperature timestamp", ts)
            a, b, c, q10, q90 = self._groups.get(_quarter_index(ts, tz), self._fallback)
            hdd, cdd = self._features(float(temp))
            mid = max(0.0, a + b * hdd + c * cdd)
            p10.append(max(0.0, mid + q10))
            p50.append(mid)
            p90.append(mid + q90)
        return ForecastSeries(
            issued_at=self._as_of,
            start=temps[0][0],
            step_minutes=STEP_MINUTES,
            p10=tuple(p10),
            p50=tuple(p50),
            p90=tuple(p90),
        )

    def to_state(self) -> dict[str, Any]:
        """JSON-friendly state."""
        return {
            "t_heat": self.t_heat,
            "t_cool": self.t_cool,
            "as_of": self._as_of.isoformat() if self._as_of else None,
            "groups": {str(q): list(v) for q, v in self._groups.items()},
            "fallback": list(self._fallback) if self._fallback else None,
        }

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> ThermalModel:
        model = cls(state["t_heat"], state["t_cool"])
        if state["as_of"] is not None:
            model._as_of = datetime.fromisoformat(state["as_of"])
        model._groups = {
            int(q): tuple(float(x) for x in v)  # type: ignore[misc]
            for q, v in state["groups"].items()
        }
        fb = state["fallback"]
        model._fallback = tuple(float(x) for x in fb) if fb else None  # type: ignore[assignment]
        return model
