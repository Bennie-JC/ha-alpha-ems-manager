"""Tests for forecast scoring."""

from __future__ import annotations

import random
from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.forecast.score import score
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _series(p10, p50, p90) -> ForecastSeries:
    return ForecastSeries(T0, T0, 15, tuple(p10), tuple(p50), tuple(p90))


def test_perfect_forecast() -> None:
    y = [1.0, 2.0, 3.0, 0.5]
    s = score(_series(y, y, y), y)
    assert s.mae_kwh == 0
    assert s.bias_pct == 0
    assert s.pinball_p10 == s.pinball_p50 == s.pinball_p90 == 0
    assert s.coverage_p10_p90 == 1
    assert s.n == 4


def test_known_bias() -> None:
    rng = random.Random(1)
    y = [rng.uniform(0.5, 2.0) for _ in range(500)]
    f = [v * 1.1 for v in y]
    s = score(_series(f, f, f), y)
    assert s.bias_pct == pytest.approx(10.0, abs=0.1)


def test_pinball_values() -> None:
    # y=2, f=1: under-forecast; y=0, f=1: over-forecast.
    s = score(_series([1, 1], [1, 1], [1, 1]), [2.0, 0.0])
    assert s.pinball_p10 == pytest.approx((0.1 * 1 + 0.9 * 1) / 2)
    assert s.pinball_p50 == pytest.approx(0.5)
    assert s.pinball_p90 == pytest.approx((0.9 * 1 + 0.1 * 1) / 2)
    assert s.mae_kwh == 1


def test_coverage_of_true_quantiles() -> None:
    rng = random.Random(42)
    n = 2000
    # Reference quantiles of N(0, 1) noise estimated from a large seeded sample.
    ref = sorted(rng.gauss(0, 1) for _ in range(200_000))
    lo, hi = ref[20_000], ref[180_000]
    y = [rng.gauss(0, 1) for _ in range(n)]
    s = score(_series([lo] * n, [0.0] * n, [hi] * n), y)
    assert s.coverage_p10_p90 == pytest.approx(0.8, abs=0.03)
    assert s.n == n


def test_length_mismatch() -> None:
    with pytest.raises(ValueError, match="equal length"):
        score(_series([1], [1], [1]), [1.0, 2.0])


def test_nan_actual_skipped() -> None:
    y = [1.0, float("nan"), 3.0]
    f = [1.0, 5.0, 3.0]
    s = score(_series(f, f, f), y)
    assert s.n == 2
    assert s.mae_kwh == 0


def test_zero_actual_total_gives_no_bias() -> None:
    s = score(_series([0, 0], [0, 0], [1, 1]), [0.0, 0.0])
    assert s.bias_pct is None


def test_all_nan_raises() -> None:
    with pytest.raises(ValueError, match="no valid"):
        score(_series([1], [1], [1]), [float("nan")])


def test_actual_kwh_is_sum_of_valid_actual_steps() -> None:
    nan = float("nan")
    s = score(_series([0, 0, 0], [1, 1, 1], [2, 2, 2]), [0.5, nan, 1.25])
    assert s.n == 2 and s.actual_kwh == pytest.approx(1.75)
