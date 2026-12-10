"""Online energy signature: recursive least squares in plain Python.

Model: ``energy = a + b*HDD + c*CDD`` with ``HDD = max(t_heat - T, 0)`` and
``CDD = max(T - t_cool, 0)``. The three coefficients are updated row by row
with a forgetting factor, so the signature follows slow changes of the
installation. ``b`` and ``c`` are clamped to be non-negative after every
update. A level shift is detected from the innovation (a row whose error is
far outside the recent residual spread) and the covariance is then re-opened
(covariance resetting), so the model re-adapts quickly while ``forgetting``
stays the rate for steady data. No numpy and no Home Assistant imports: the
module is pure.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from datetime import date
from typing import Any

SHIFT_SIGMAS = 3.0
SHIFT_COVARIANCE = 100.0
MIN_ROWS_FOR_SHIFT = 10
VARIANCE_FLOOR = 1e-6
VARIANCE_RATE = 0.1

MAX_ROWS = 120
MIN_CLEAN_DAYS = 21
MIN_SPREAD_K = 6.0
MIN_DISTANCE_K = 2.0
STATE_VERSION = 1
FEATURE_NAMES = ("cloud", "humidity")
FEATURE_HOLDOUT_FRACTION = 0.2
FEATURE_MIN_GAIN = 0.05
"""Minimum relative holdout gain for an optional feature term.

A term is enabled only if the holdout mean absolute error (MAE) of the
predicted daily energy with the term is at most ``(1 - FEATURE_MIN_GAIN)``
times the holdout MAE without it. Both models are fitted on the same
earlier days; the holdout is the last 20 % of usable days in time order.
"""
_KNOWN_KEYS = ("version", "t_heat", "t_cool", "rows", "extra", "features")


class SignatureRls:
    """3-parameter RLS fit of ``a + b*HDD + c*CDD`` with forgetting."""

    def __init__(
        self,
        t_heat_c: float = 15.0,
        t_cool_c: float = 22.0,
        forgetting: float = 0.98,
        ridge: float = 1e-6,
    ) -> None:
        self._t_heat = float(t_heat_c)
        self._t_cool = float(t_cool_c)
        self._lambda = float(forgetting)
        # The ridge term is the prior precision: P0 = I / ridge (large).
        prior = 1.0 / max(float(ridge), 1e-12)
        self._theta = [0.0, 0.0, 0.0]
        self._rows = 0
        self._err_var = 0.0
        self._p = [[prior if i == j else 0.0 for j in range(3)] for i in range(3)]

    def _features(self, temp_c: float) -> list[float]:
        return [
            1.0,
            max(self._t_heat - temp_c, 0.0),
            max(temp_c - self._t_cool, 0.0),
        ]

    def update(self, temp_c: float | None, energy_kwh: float | None) -> bool:
        """Feed one row; return whether it was used."""
        if temp_c is None or energy_kwh is None:
            return False
        if not (math.isfinite(temp_c) and math.isfinite(energy_kwh)):
            return False
        x = self._features(float(temp_c))
        err = float(energy_kwh) - sum(self._theta[i] * x[i] for i in range(3))
        lam = self._lambda
        p = self._p
        if self._rows >= MIN_ROWS_FOR_SHIFT and err * err > SHIFT_SIGMAS**2 * max(
            self._err_var, VARIANCE_FLOOR
        ):
            # Covariance resetting: re-open the estimate for a fast re-fit.
            p = [
                [p[i][j] + (SHIFT_COVARIANCE if i == j else 0.0) for j in range(3)]
                for i in range(3)
            ]
        self._err_var += VARIANCE_RATE * (err * err - self._err_var)
        self._rows += 1
        px = [sum(p[i][j] * x[j] for j in range(3)) for i in range(3)]
        denom = lam + sum(x[i] * px[i] for i in range(3))
        if denom <= 0.0:
            return False
        gain = [v / denom for v in px]
        self._theta = [self._theta[i] + gain[i] * err for i in range(3)]
        xp = [sum(x[i] * p[i][j] for i in range(3)) for j in range(3)]
        new_p = [
            [(p[i][j] - gain[i] * xp[j]) / lam for j in range(3)] for i in range(3)
        ]
        # Keep P symmetric against rounding drift.
        self._p = [
            [(new_p[i][j] + new_p[j][i]) / 2.0 for j in range(3)] for i in range(3)
        ]
        self._theta[1] = max(self._theta[1], 0.0)
        self._theta[2] = max(self._theta[2], 0.0)
        return True

    def predict(self, temp_c: float) -> float:
        """Predicted energy for the given temperature."""
        a, b, c = self.coefficients
        x = self._features(float(temp_c))
        return a + b * x[1] + c * x[2]

    @property
    def coefficients(self) -> tuple[float, float, float]:
        """``(a, b, c)`` with ``b >= 0`` and ``c >= 0``."""
        a, b, c = self._theta
        return (a, max(b, 0.0), max(c, 0.0))


def _is_clean(temp_c: Any, energy_kwh: Any) -> bool:
    """A clean day: both numbers, finite, and energy >= 0."""
    for v in (temp_c, energy_kwh):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
        if not math.isfinite(v):
            return False
    return energy_kwh >= 0


def _solve_ols(rows: list[list[float]], ys: list[float]) -> list[float]:
    """Least squares by normal equations with a tiny ridge (plain Python)."""
    n = len(rows[0])
    a = [[0.0] * n + [0.0] for _ in range(n)]
    for x, y in zip(rows, ys, strict=True):
        for i in range(n):
            for j in range(n):
                a[i][j] += x[i] * x[j]
            a[i][n] += x[i] * y
    for i in range(n):
        a[i][i] += 1e-9
    for i in range(n):
        piv = max(range(i, n), key=lambda r: abs(a[r][i]))
        a[i], a[piv] = a[piv], a[i]
        if abs(a[i][i]) < 1e-12:
            continue
        for r in range(n):
            if r != i:
                f = a[r][i] / a[i][i]
                for c in range(i, n + 1):
                    a[r][c] -= f * a[i][c]
    return [a[i][n] / a[i][i] if abs(a[i][i]) >= 1e-12 else 0.0 for i in range(n)]


def evaluate_feature(
    days: list[tuple[float, float, float]], t_heat: float, t_cool: float
) -> dict[str, Any]:
    """Holdout test of one extra term on ``(temp, feature, energy)`` days.

    ``days`` must be in time order. The last 20 % (at least one day) is the
    holdout; both models are fitted on the earlier days only.
    """
    usable = len(days)
    report: dict[str, Any] = {"status": "disabled_no_data", "usable_days": usable}
    if usable < MIN_CLEAN_DAYS:
        return report
    hold = max(1, math.ceil(usable * FEATURE_HOLDOUT_FRACTION))
    train, test = days[:-hold], days[-hold:]

    def base(t: float) -> list[float]:
        return [1.0, max(t_heat - t, 0.0), max(t - t_cool, 0.0)]

    def mae(with_term: bool) -> float:
        def row(d: tuple[float, float, float]) -> list[float]:
            return base(d[0]) + ([d[1]] if with_term else [])

        coef = _solve_ols([row(d) for d in train], [d[2] for d in train])
        return sum(
            abs(sum(c * x for c, x in zip(coef, row(d), strict=True)) - d[2])
            for d in test
        ) / len(test)

    mae_base, mae_with = mae(False), mae(True)
    report.update(
        holdout_days=hold,
        mae_without=round(mae_base, 6),
        mae_with=round(mae_with, 6),
    )
    gain = mae_base > 0 and mae_with <= (1.0 - FEATURE_MIN_GAIN) * mae_base
    report["status"] = "enabled" if gain else "disabled_no_gain"
    return report


class SignatureModel:
    """Evidence-gated energy signature with a bounded row history.

    Owns up to ``MAX_ROWS`` daily rows and re-fits a fresh ``SignatureRls``
    from them on every change. Slopes are only used when the data supports
    them (see ``status``). ``t_heat``/``t_cool`` are the balance temperatures.
    """

    def __init__(self, t_heat: float = 15.0, t_cool: float = 22.0) -> None:
        self.t_heat = float(t_heat)
        self.t_cool = float(t_cool)
        self.extra: dict[str, Any] = {}
        self._rows: dict[date, tuple[float, float]] = {}
        self._fit = SignatureRls(self.t_heat, self.t_cool)
        self._feature_values: dict[date, dict[str, float]] = {}
        self.features: dict[str, dict[str, Any]] = self._feature_report()

    @property
    def rows(self) -> list[tuple[date, float, float]]:
        """Stored rows sorted by day."""
        return [(d, t, e) for d, (t, e) in sorted(self._rows.items())]

    def update(
        self,
        day: date,
        temp_c: float | None,
        energy_kwh: float | None,
        *,
        features: Mapping[str, float | None] | None = None,
    ) -> None:
        """Store one clean day (replacing the same day); drop unclean input.

        ``features`` optionally carries that day's ``cloud`` and ``humidity``
        values; a missing or non-finite value excludes the day for that term
        only. The per-feature status is reported in ``features`` and in
        ``to_dict``; it never changes ``predict``.
        """
        if not _is_clean(temp_c, energy_kwh):
            return
        self._rows[day] = (float(temp_c), float(energy_kwh))  # type: ignore[arg-type]
        clean: dict[str, float] = {}
        for name in FEATURE_NAMES:
            v = features.get(name) if features is not None else None
            if _is_clean(v, 0.0):
                clean[name] = float(v)  # type: ignore[arg-type]
        self._feature_values[day] = clean
        for old in sorted(self._rows)[: max(len(self._rows) - MAX_ROWS, 0)]:
            del self._rows[old]
            self._feature_values.pop(old, None)
        self._refit()
        self.features = self._feature_report()

    def _feature_report(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for name in FEATURE_NAMES:
            days = [
                (t, self._feature_values[d][name], e)
                for d, (t, e) in sorted(self._rows.items())
                if name in self._feature_values.get(d, {})
            ]
            out[name] = evaluate_feature(days, self.t_heat, self.t_cool)
        return out

    def _refit(self) -> None:
        fit = SignatureRls(self.t_heat, self.t_cool)
        for _day, (temp, energy) in sorted(self._rows.items()):
            fit.update(temp, energy)
        self._fit = fit

    def _evidence(self) -> tuple[bool, bool, float]:
        temps = [t for t, _ in self._rows.values()]
        if not temps:
            return False, False, 0.0
        heat = any(t < self.t_heat - MIN_DISTANCE_K for t in temps)
        cool = any(t > self.t_cool + MIN_DISTANCE_K for t in temps)
        return heat, cool, max(temps) - min(temps)

    @property
    def status(self) -> str:
        """``default``, ``partial`` or ``learned`` (from the stored rows)."""
        if len(self._rows) < MIN_CLEAN_DAYS:
            return "default"
        heat, cool, spread = self._evidence()
        if spread >= MIN_SPREAD_K and (heat or cool):
            return "learned"
        return "partial"

    def predict(self, temp_c: float) -> float:
        """Predicted daily energy; slopes without evidence are zeroed."""
        if not self._rows:
            return 0.0
        if self.status == "default":
            return sum(e for _, e in self._rows.values()) / len(self._rows)
        heat, cool, spread = self._evidence()
        a, b, c = self._fit.coefficients
        if spread < MIN_SPREAD_K:
            heat = cool = False
        temp = float(temp_c)
        return (
            a
            + (b * max(self.t_heat - temp, 0.0) if heat else 0.0)
            + (c * max(temp - self.t_cool, 0.0) if cool else 0.0)
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialise; unknown keys are re-emitted at top level and in ``extra``."""
        out: dict[str, Any] = copy.deepcopy(self.extra)
        out.update(
            {
                "version": STATE_VERSION,
                "t_heat": round(self.t_heat, 6),
                "t_cool": round(self.t_cool, 6),
                "rows": [
                    [d.isoformat(), round(t, 6), round(e, 6)] for d, t, e in self.rows
                ],
                "extra": copy.deepcopy(self.extra),
                "features": copy.deepcopy(self.features),
            }
        )
        return out

    @classmethod
    def from_dict(cls, state: Mapping[str, Any]) -> SignatureModel:
        """Rebuild by re-fitting the stored rows; corrupt input gives a default."""
        try:
            return cls._from_dict(state)
        except (TypeError, ValueError, KeyError, OverflowError):
            return cls()

    @classmethod
    def _from_dict(cls, state: Mapping[str, Any]) -> SignatureModel:
        if not isinstance(state, Mapping):
            raise TypeError("state must be a mapping")
        version = state.get("version")
        if isinstance(version, bool) or version != STATE_VERSION:
            raise ValueError("unsupported version")
        raw_rows = state.get("rows")
        if not isinstance(raw_rows, list):
            raise TypeError("rows must be a list")
        t_heat = state.get("t_heat", 15.0)
        t_cool = state.get("t_cool", 22.0)
        if not _is_clean(t_heat, 0.0) or not _is_clean(t_cool, 0.0):
            raise ValueError("bad balance temperatures")
        model = cls(t_heat, t_cool)
        for row in raw_rows:
            if not isinstance(row, (list, tuple)) or len(row) != 3:
                raise ValueError("bad row")
            day = date.fromisoformat(row[0])
            model.update(day, row[1], row[2])
        stored = state.get("features")
        if isinstance(stored, Mapping):
            model.features = {
                n: copy.deepcopy(dict(stored[n]))
                for n in FEATURE_NAMES
                if isinstance(stored.get(n), Mapping)
            } or model.features
        model.extra = {
            k: copy.deepcopy(v) for k, v in state.items() if k not in _KNOWN_KEYS
        }
        return model
