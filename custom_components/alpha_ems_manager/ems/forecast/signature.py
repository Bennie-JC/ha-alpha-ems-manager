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

import math

SHIFT_SIGMAS = 3.0
SHIFT_COVARIANCE = 100.0
MIN_ROWS_FOR_SHIFT = 10
VARIANCE_FLOOR = 1e-6
VARIANCE_RATE = 0.1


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
