"""Tests for twin.forecast_error (synthetic data only)."""

import numpy as np
import pandas as pd
import pytest
from twin import forecast_error as fe
from twin.private_run import MAX_LIST, check_output

T0 = pd.Timestamp("2030-01-01 00:00")


def frame(lead_h, forecast, actual):
    lead = np.asarray(lead_h, dtype=float)
    issued = pd.Series([T0] * len(lead))
    return pd.DataFrame({
        "issued_at": issued,
        "target_at": issued + pd.to_timedelta(lead, unit="h"),
        "forecast_kwh": forecast,
        "actual_kwh": actual,
    })


def test_constants():
    assert len(fe.LEAD_BINS_H) == 6
    assert fe.MAX_ORIENTATIONS == 3
    assert fe.MIN_BIN_SAMPLES == 20


def test_exact_values_per_bin():
    n = 20
    f1 = frame([1.0] * n, [1.2] * n, [1.0] * n)  # +20 % over-forecast
    f2 = frame([4.0] * n, [0.5, 1.5] * (n // 2), [1.0] * n)  # bias 0, mae 50 %
    both = pd.concat([f1, f2], ignore_index=True)
    rows = fe.aggregate_forecast_error({"x": both})["array_1"]
    assert rows == [
        {"lead_from_h": 0, "lead_to_h": 3, "n": 20, "bias_pct": 20.0, "mae_pct": 20.0},
        {"lead_from_h": 3, "lead_to_h": 6, "n": 20, "bias_pct": 0.0, "mae_pct": 50.0},
    ]


def test_half_open_bins():
    df = frame([3.0] * 20, [1.0] * 20, [1.0] * 20)
    rows = fe.aggregate_forecast_error({"x": df})["array_1"]
    assert [(r["lead_from_h"], r["lead_to_h"]) for r in rows] == [(3, 6)]


def test_thin_bin_hidden_and_custom_min():
    df = frame([1.0] * 19, [1.0] * 19, [1.0] * 19)
    assert fe.aggregate_forecast_error({"x": df}) == {"array_1": []}
    assert len(fe.aggregate_forecast_error({"x": df}, min_samples=19)["array_1"]) == 1


def test_dark_bin_omitted():
    df = frame([1.0] * 30, [0.5] * 30, [0.0] * 30)
    assert fe.aggregate_forecast_error({"x": df})["array_1"] == []


def test_out_of_range_leads_ignored():
    df = frame([-1.0] * 25 + [48.0] * 25, [1.0] * 50, [1.0] * 50)
    assert fe.aggregate_forecast_error({"x": df})["array_1"] == []


def test_four_orientations_refused_without_names():
    df = frame([1.0] * 20, [1.0] * 20, [1.0] * 20)
    with pytest.raises(ValueError) as e:
        fe.aggregate_forecast_error({"secret_a": df, "b": df, "c": df, "d": df})
    assert "secret" not in str(e.value)


def test_labels_sorted_and_anonymous():
    rng = np.random.default_rng(1)
    a = rng.uniform(1, 2, 40)
    good = frame([1.0] * 40, a, a)
    bad = frame([1.0] * 40, a * 2, a)
    out = fe.aggregate_forecast_error({"zzz_south": bad, "aaa_east": good})
    assert list(out) == ["array_1", "array_2"]
    assert out["array_1"][0]["bias_pct"] == 0.0
    assert out["array_2"][0]["bias_pct"] == 100.0
    assert "south" not in str(out) and "east" not in str(out)


def test_missing_columns_refused():
    with pytest.raises(ValueError):
        fe.aggregate_forecast_error({"x": pd.DataFrame({"issued_at": []})})


def test_output_passes_guards_and_shape():
    rng = np.random.default_rng(7)
    leads = rng.uniform(0, 48, 3000)
    a = rng.uniform(0.5, 2, 3000)
    df = frame(leads, a * rng.uniform(0.8, 1.3, 3000), a)
    out = fe.aggregate_forecast_error({"a": df, "b": df, "c": df})
    check_output(out)
    fe.validate_shape(out)
    assert all(len(r) == 6 and len(r) <= MAX_LIST and len(r) <= 12 for r in out.values())


def test_validate_shape_rejects():
    with pytest.raises(ValueError):
        fe.validate_shape({"array_1": [{"n": 1}]})
    with pytest.raises(ValueError):
        fe.validate_shape({"array_1": [{}] * 7})
    with pytest.raises(ValueError):
        fe.validate_shape({f"array_{i}": [] for i in range(4)})


def test_module_has_no_private_imports():
    src = open(fe.__file__).read()
    assert "private_run" not in src and "open(" not in src
