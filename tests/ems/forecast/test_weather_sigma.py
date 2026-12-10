"""Tests for ``ems.forecast.weather_sigma``."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather_sigma import (
    DEFAULT_SIGMA_TABLE,
    sigma_k,
    temperature_series,
)

T0 = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


def test_sigma_grows_with_lead():
    leads = [0.0, 1.0, 3.0, 6.0, 12.0, 48.0, 96.0, 200.0]
    sigmas = [sigma_k(x) for x in leads]
    assert sigmas == sorted(sigmas)
    assert sigma_k(3.0) == 1.0
    assert sigma_k(96.0) == 3.0
    assert sigma_k(500.0) == 3.0
    assert sigma_k(51.0) == pytest.approx(2.0)


def test_percentiles_ordered():
    leads = [0.0, 3.0, 12.0, 100.0]
    s = temperature_series([5.0, -2.0, 10.0, 0.0], leads, T0, T0)
    assert s.step_minutes == 15
    for lo, mid, hi in zip(s.p10, s.p50, s.p90, strict=True):
        assert lo <= mid <= hi
    assert s.p90[0] - s.p50[0] == pytest.approx(1.2816)
    assert s.p50[3] - s.p10[3] == pytest.approx(1.2816 * 3.0)


def test_sigma_override():
    table = ((0.0, 2.0), (10.0, 4.0))
    assert sigma_k(5.0, table) == pytest.approx(3.0)
    s = temperature_series([1.0], [0.0], T0, T0, table)
    assert s.p90[0] == pytest.approx(1.0 + 1.2816 * 2.0)
    with pytest.raises(ValueError, match="strictly increase"):
        sigma_k(1.0, ((5.0, 1.0), (0.0, 2.0)))
    with pytest.raises(ValueError, match="must not decrease"):
        temperature_series([1.0], [0.0], T0, T0, ((0.0, 3.0), (5.0, 1.0)))
    with pytest.raises(ValueError, match="strictly increase"):
        sigma_k(1.0, ((0.0, 1.0), (0.0, 2.0)))


def test_none_rejected():
    with pytest.raises(ValueError, match="None"):
        temperature_series([1.0, None], [0.0, 1.0], T0, T0)


def test_length_mismatch():
    with pytest.raises(ValueError, match="equal length"):
        temperature_series([1.0, 2.0], [0.0], T0, T0)


def test_negative_lead_rejected():
    with pytest.raises(ValueError, match="negative"):
        temperature_series([1.0], [-0.5], T0, T0)


def test_table_edge_cases():
    with pytest.raises(ValueError, match="empty"):
        sigma_k(1.0, ())
    with pytest.raises(ValueError, match="empty"):
        temperature_series([1.0], [0.0], T0, T0, ())
    one = ((12.0, 2.5),)
    assert sigma_k(0.0, one) == sigma_k(100.0, one) == 2.5
    assert DEFAULT_SIGMA_TABLE[0][0] == 0.0
