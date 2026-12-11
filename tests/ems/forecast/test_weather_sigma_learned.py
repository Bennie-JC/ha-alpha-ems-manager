"""Tests for ``sigma_table_from_learned`` (invented values only)."""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.alpha_ems_manager.ems.forecast.weather_errors import BUCKETS
from custom_components.alpha_ems_manager.ems.forecast.weather_sigma import (
    DEFAULT_SIGMA_TABLE,
    Z_P90,
    sigma_k,
    sigma_table_from_learned,
    temperature_series,
)

T0 = datetime(2027, 1, 5, tzinfo=UTC)


def _entry(sigma: float, n: int = 100) -> dict:
    return {"n": n, "bias_k": 0.0, "sigma_k": sigma}


def _table(sigmas: dict[str, float]) -> dict:
    return {k: _entry(v) for k, v in sigmas.items()}


def test_learned_sigma_used():
    table = sigma_table_from_learned(
        _table({"0": 1.5, "6": 2.0, "12": 2.5, "24": 3.0, "48": 3.5, "96": 4.0})
    )
    assert table == tuple(
        (mid, s)
        for (_, mid), s in zip(BUCKETS, (1.5, 2.0, 2.5, 3.0, 3.5, 4.0), strict=True)
    )
    assert sigma_k(3.0, table) == 1.5
    assert sigma_k(120.0, table) == 4.0
    assert sigma_k(3.0, table) != sigma_k(3.0)


def test_empty_bucket_default():
    # Bucket "12" is below the pair minimum; "24" is absent.
    raw = _table({"0": 0.8, "6": 1.0, "48": 4.0, "96": 5.0})
    raw["12"] = _entry(0.1, n=5)
    table = dict(sigma_table_from_learned(raw))
    assert table[18.0] == sigma_k(18.0)
    assert table[36.0] == sigma_k(36.0)
    assert table[3.0] == 0.8


def test_sigma_floor_half_kelvin():
    table = dict(sigma_table_from_learned(_table({"0": 0.1, "6": 0.2})))
    assert table[3.0] == 0.5 and table[9.0] == 0.5


def test_learned_table_is_monotone():
    table = sigma_table_from_learned(
        _table({"0": 3.0, "6": 1.0, "12": 2.0, "24": 4.0, "48": 2.5, "96": 5.0})
    )
    sigmas = [s for _, s in table]
    assert sigmas == sorted(sigmas) and sigmas[1] == 3.0
    sigma_k(10.0, table)  # accepted, no ValueError


def test_no_learned_table_returns_none():
    assert sigma_table_from_learned(None) is None
    assert sigma_table_from_learned({}) is None
    assert sigma_table_from_learned("junk") is None
    assert sigma_table_from_learned({"0": _entry(2.0, n=3)}) is None
    assert sigma_table_from_learned({"0": {"n": 100, "sigma_k": "x"}}) is None
    assert DEFAULT_SIGMA_TABLE  # defaults stay untouched


def test_bands_ordered_with_learned_sigma():
    table = sigma_table_from_learned(_table({"0": 0.2, "6": 3.0, "96": 6.0}))
    leads = [0.0, 3.0, 9.0, 40.0, 120.0]
    series = temperature_series([1.0, 2.0, -3.0, 4.0, 5.0], leads, T0, T0, table)
    for lo, mid, hi in zip(series.p10, series.p50, series.p90, strict=True):
        assert lo <= mid <= hi
    assert series.p90[0] - series.p50[0] == Z_P90 * 0.5
