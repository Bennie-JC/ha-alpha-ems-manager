"""Self-tests of the synthetic load generator (synthetic data only)."""

import numpy as np

from tests.ems.forecast.synth_load import QUARTERS_PER_DAY, make_flat, make_series

DAYS = 120


def _daily(load):
    return load.reshape(-1, QUARTERS_PER_DAY).sum(axis=1)


def test_same_seed_is_identical_and_other_seed_differs():
    a = make_series(DAYS, 1)
    b = make_series(DAYS, 1)
    c = make_series(DAYS, 2)
    for x, y in zip(a, b, strict=True):
        assert np.array_equal(x, y)
    assert not np.array_equal(a[0], c[0])


def test_shapes_and_both_heating_and_non_heating_days():
    load, daily_t, quarter_t = make_series(DAYS, 3)
    assert load.shape == quarter_t.shape == (DAYS * QUARTERS_PER_DAY,)
    assert daily_t.shape == (DAYS,)
    assert (daily_t < 16).any() and (daily_t > 16).any()


def test_fitted_slope_matches_requested_slope():
    for seed in (1, 2, 3):
        load, daily_t, _ = make_series(DAYS, seed, heat_slope_kwh_per_k=0.9)
        hdd = np.maximum(0.0, 16.0 - daily_t)
        # Remove the weekly pattern before fitting.
        weekday = np.arange(DAYS) % 7
        design = np.column_stack([hdd] + [(weekday == k) * 1.0 for k in range(7)])
        slope = np.linalg.lstsq(design, _daily(load), rcond=None)[0][0]
        assert abs(slope - 0.9) / 0.9 < 0.05


def test_flat_variant_has_no_temperature_dependence():
    for seed in (1, 2, 3):
        load, daily_t, _ = make_flat(DAYS, seed)
        corr = np.corrcoef(_daily(load), daily_t)[0, 1]
        assert abs(corr) < 0.1


def test_boiler_adds_energy():
    plain = make_series(DAYS, 4)[0]
    boiled = make_series(DAYS, 4, boiler_kwh=2.0)[0]
    assert abs((_daily(boiled) - _daily(plain)).mean() - 2.0) < 0.2


def test_outlier_week_changes_exactly_seven_days():
    start = 20
    plain = _daily(make_series(DAYS, 5)[0])
    outl = _daily(make_series(DAYS, 5, outlier_week=start)[0])
    changed = np.flatnonzero(~np.isclose(plain, outl))
    assert list(changed) == list(range(start, start + 7))
