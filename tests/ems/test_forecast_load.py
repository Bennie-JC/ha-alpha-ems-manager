"""Tests for ems/forecast/load.py."""

from __future__ import annotations

import ast
import importlib
import json
import random
import subprocess
import sys
import textwrap
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FORECAST_DIR = ROOT / "custom_components/alpha_ems_manager/ems/forecast"

# Loaded through a stub package: the integration's __init__ needs homeassistant.
_pkg = types.ModuleType("ems_fc")
_pkg.__path__ = [str(FORECAST_DIR)]
sys.modules["ems_fc"] = _pkg
_load = importlib.import_module("ems_fc.load")
_types = importlib.import_module("ems_fc.types")
BiasCorrectedLoadForecaster = _load.BiasCorrectedLoadForecaster
ForecastSeries = _types.ForecastSeries
assert_causal = _types.assert_causal

Q = timedelta(minutes=15)
MONDAY = datetime(2030, 1, 7, 0, 0, tzinfo=UTC)  # a Monday


class FlatBase:
    """Constant base forecast of ``kwh`` per quarter, P10/P90 = +-10 %."""

    def __init__(self, kwh: float = 0.5) -> None:
        self.kwh = kwh

    def forecast(self, history, issued_at, horizon_steps):
        v = self.kwh
        return ForecastSeries(
            issued_at,
            issued_at,
            15,
            (0.9 * v,) * horizon_steps,
            (v,) * horizon_steps,
            (1.1 * v,) * horizon_steps,
        )


def _feed(f, days, true_ratio, base=0.5, noise=0.0, seed=1):
    rng = random.Random(seed)
    for i in range(days * 96):
        ts = MONDAY + i * Q
        actual = base * true_ratio * (1 + rng.uniform(-noise, noise))
        f.record(ts, actual, base)


def test_bias_learned_in_every_bucket() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    _feed(f, 14, 1 / 0.88)
    issued = MONDAY + timedelta(days=14)  # Monday again
    s = f.forecast([], issued, 7 * 96)
    actual = 0.5 / 0.88
    for i, v in enumerate(s.p50):
        # actual per bucket is the same constant; every bucket is covered
        assert v == pytest.approx(actual, rel=0.03), i
    buckets = {
        ((issued + i * Q).hour, (issued + i * Q).weekday() >= 5) for i in range(7 * 96)
    }
    assert len(buckets) == 48


def test_correction_is_one_before_min_samples() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    for k in range(7):  # same bucket, one per day
        f.record(MONDAY + timedelta(days=k * 7), 1.0, 0.5)
    s = f.forecast([], MONDAY + timedelta(days=70), 1)
    assert s.p50 == (0.5,)
    assert s.p10 == pytest.approx((0.45,))
    f.record(MONDAY + timedelta(days=77), 1.0, 0.5)
    s = f.forecast([], MONDAY + timedelta(days=84), 1)
    assert s.p50[0] > 0.5


@pytest.mark.parametrize(("actual", "expected"), [(0.0, 0.5), (5.0, 2.0)])
def test_ratio_clamped(actual: float, expected: float) -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(0.5), min_samples=1)
    for k in range(200):
        f.record(MONDAY + timedelta(days=7 * k), actual, 0.5)
    s = f.forecast([], MONDAY + timedelta(days=7 * 300), 1)
    assert s.p50[0] == pytest.approx(0.5 * expected)


def test_single_outlier_ratio_is_clamped_before_the_ema() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(0.5), min_samples=1)
    f.record(MONDAY, 0.5 * 20, 0.5)  # ratio 20 -> counts as 4.0
    assert f._ratio[0] == pytest.approx(0.9 * 1.0 + 0.1 * 4.0)  # not clamped to 2.0
    assert f._recent[-1] == (0, 4.0)
    f2 = BiasCorrectedLoadForecaster(FlatBase(0.5), min_samples=1)
    f2.record(MONDAY, 0.0, 0.5)  # ratio 0 -> counts as 0.25
    assert f2._ratio[0] == pytest.approx(0.9 + 0.1 * 0.25)


def test_ordinary_ratios_are_unchanged_by_the_outlier_clamp() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(0.5), min_samples=1)
    f.record(MONDAY, 0.5 * 1.5, 0.5)
    assert f._ratio[0] == pytest.approx(0.9 + 0.1 * 1.5)
    assert f._recent[-1] == (0, 1.5)


def test_drift_reset_still_fires_on_sustained_extreme_step() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    _feed(f, 14, 20.0)  # sustained, far beyond the outlier clamp
    assert f._resets >= 1
    assert f._ratio[0] == pytest.approx(2.0)


def test_small_forecasts_are_ignored() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), min_samples=1)
    f.record(MONDAY, 1.0, 0.04)
    f.record(MONDAY, float("nan"), 0.5)
    assert f.to_state()["count"] == [0] * 48
    assert f.to_state()["errors"] == []


def test_band_coverage_with_noise() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    _feed(f, 14, 1.0, noise=0.2)
    rng = random.Random(99)
    issued = MONDAY + timedelta(days=14)
    s = f.forecast([], issued, 7 * 96)
    inside = 0
    for lo, mid, hi in zip(s.p10, s.p50, s.p90, strict=True):
        assert lo <= mid <= hi
        actual = 0.5 * (1 + rng.uniform(-0.2, 0.2))
        inside += lo <= actual <= hi
    assert 0.70 <= inside / len(s.p50) <= 0.90


def test_band_falls_back_to_scaled_base_before_96_errors() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), min_samples=0)
    for i in range(10):
        f.record(MONDAY + i * Q, 0.5, 0.5)
    s = f.forecast([], MONDAY + timedelta(days=1), 1)
    assert s.p10 == pytest.approx((0.45,))
    assert s.p90 == pytest.approx((0.55,))


def test_causal() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    _feed(f, 3, 1.2)
    hist = [(MONDAY + i * Q, 0.5) for i in range(96)]
    assert_causal(f, hist, MONDAY + timedelta(hours=12), 8)


def test_causal_with_drift_and_holiday() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), is_holiday=lambda d: d.day == 9)
    _feed(f, 2, 1.0)
    _feed(f, 4, 1.4)
    assert f._resets >= 1
    hist = [(MONDAY + i * Q, 0.5) for i in range(96)]
    assert_causal(f, hist, MONDAY + timedelta(hours=12), 8)


NEVER = 1e9
# With the default alpha the per-bucket EMA (4 updates per hour bucket per day)
# absorbs a +30 % step within about a day, so sustained drift needs a slow EMA.
SLOW = 0.02


def _step_series(days_before=14, days_after=6, factor=1.3):
    return [
        0.5 * (1.0 if i < days_before * 96 else factor)
        for i in range((days_before + days_after) * 96)
    ]


def _run(f, series):
    """Return the list of (relative abs error of the corrected forecast, resets)."""
    out = []
    for i, actual in enumerate(series):
        ts = MONDAY + i * Q
        pred = f.forecast([], ts, 1).p50[0]
        out.append((abs(actual / pred - 1.0), f._resets))
        f.record(ts, actual, 0.5)
    return out


def test_drift_beats_no_detection_after_step() -> None:
    series = _step_series()
    a = _run(BiasCorrectedLoadForecaster(FlatBase(), alpha=SLOW), series)
    b = _run(
        BiasCorrectedLoadForecaster(FlatBase(), alpha=SLOW, drift_threshold=NEVER),
        series,
    )
    fired = next(i for i, (_, r) in enumerate(a) if r > 0)
    assert all(r == 0 for _, r in b)
    window = slice(fired + 1, fired + 1 + 2 * 96)
    mae_a = sum(e for e, _ in a[window]) / 192
    mae_b = sum(e for e, _ in b[window]) / 192
    assert mae_a < mae_b


def test_no_drift_on_stable_noisy_data() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    _feed(f, 14, 1.0, noise=0.05)
    assert f._resets == 0


def test_no_drift_below_two_windows() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    for i in range(191):
        f.record(MONDAY + i * Q, 0.5 * 1.5, 0.5)
    assert len(f._errors) == 191
    assert f._resets == 0
    f.record(MONDAY + 191 * Q, 0.5 * 1.5, 0.5)
    assert f._resets == 1


def test_drift_keeps_counts_and_seeds_ratios_from_recent_window() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=SLOW)
    series = _step_series()
    for i, actual in enumerate(series):
        before = list(f._count)
        f.record(MONDAY + i * Q, actual, 0.5)
        if f._resets:
            break
    assert f._resets == 1
    assert f._errors == type(f._errors)()
    assert f._count == [
        c + (1 if j == (MONDAY + i * Q).hour else 0) for j, c in enumerate(before)
    ]
    hour = (MONDAY + i * Q).hour
    assert f._ratio[hour] == pytest.approx(1.3, abs=0.02)
    assert f._ratio[hour] != 1.0


def test_drift_fires_with_default_alpha_when_clamp_blocks_correction() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
    _feed(f, 14, 3.0)  # 3x is beyond the 2.0 clamp: error stays at 0.5
    assert f._resets >= 1


def test_old_state_without_resets_loads() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=SLOW)
    _feed(f, 3, 1.2)
    state = f.to_state()
    assert state["resets"] == 0
    del state["resets"]
    g = BiasCorrectedLoadForecaster.from_state(state, FlatBase())
    assert g._resets == 0
    assert g._ratio == f._ratio


def test_resets_round_trip() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=SLOW)
    for i, actual in enumerate(_step_series()):
        f.record(MONDAY + i * Q, actual, 0.5)
    assert f._resets >= 1
    g = BiasCorrectedLoadForecaster.from_state(f.to_state(), FlatBase())
    assert g._resets == f._resets


def test_bucket_unchanged_without_holiday_and_holiday_uses_weekend() -> None:
    bucket = _load._bucket
    wed = MONDAY + timedelta(days=2, hours=5)
    for i in range(14 * 24):
        ts = MONDAY + timedelta(hours=i)
        assert bucket(ts) == ts.hour + (24 if ts.weekday() >= 5 else 0)
    assert bucket(wed) == 5
    assert bucket(wed, lambda d: True) == 29
    f = BiasCorrectedLoadForecaster(FlatBase(), is_holiday=lambda d: True)
    f.record(wed, 0.5 * 1.5, 0.5)
    assert f._count[29] == 1 and f._count[5] == 0


def test_state_round_trip() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=SLOW)
    _feed(f, 5, 1.3, noise=0.1)
    state = json.loads(json.dumps(f.to_state()))
    g = BiasCorrectedLoadForecaster.from_state(state, FlatBase())
    assert g.to_state() == f.to_state()
    t = MONDAY + timedelta(days=5)
    assert g.forecast([], t, 96) == f.forecast([], t, 96)


def test_bad_state_and_args() -> None:
    with pytest.raises(ValueError, match="buckets"):
        BiasCorrectedLoadForecaster.from_state(
            {"ratio": [1.0], "count": [0], "errors": []}, FlatBase()
        )
    with pytest.raises(ValueError, match="alpha"):
        BiasCorrectedLoadForecaster(FlatBase(), alpha=0)


def test_module_is_pure_and_imports_without_homeassistant() -> None:
    tree = ast.parse((FORECAST_DIR / "load.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] != "homeassistant" for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            assert (node.module or "").split(".")[0] not in (
                "homeassistant",
                "custom_components",
            )
    code = textwrap.dedent(
        f"""
        import sys, types, importlib.util
        sys.modules["homeassistant"] = None
        pkg = types.ModuleType("fc")
        pkg.__path__ = [{str(FORECAST_DIR)!r}]
        sys.modules["fc"] = pkg
        import fc.load
        assert not [k for k in sys.modules if k.startswith("homeassistant.")]
        """
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _weeks(f, weeks, factors):
    """Feed whole weeks; actual = base * factors[weekday]."""
    for i in range(weeks * 7 * 96):
        ts = MONDAY + i * Q
        f.record(ts, 0.5 * factors[ts.weekday()], 0.5)


def test_day_of_week_gets_own_correction_once_learned() -> None:
    factors = (0.7, 0.9, 1.0, 1.1, 1.4, 1.6, 0.8)
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=0.3)
    _weeks(f, 10, factors)
    for d in range(7):
        ts = MONDAY + timedelta(weeks=10, days=d, hours=12)
        assert f.correction_for(ts) == pytest.approx(factors[d], rel=0.01), d
    sat, sun = MONDAY + timedelta(days=5, hours=3), MONDAY + timedelta(days=6, hours=3)
    assert f.correction_for(sat) != f.correction_for(sun)


def test_day_of_week_falls_back_to_bucket_before_min_samples() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=0.3)
    _weeks(f, 1, (0.7, 0.9, 1.0, 1.1, 1.4, 1.6, 0.8))  # 4 < min_samples 8 per dow
    ts = MONDAY + timedelta(weeks=1, days=5, hours=12)
    assert f.correction_for(ts) == f._correction(_load._bucket(ts))
    assert all(c < 8 for c in f._dow_count)


def test_holiday_ignores_day_of_week_table() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=0.3, is_holiday=lambda d: True)
    _weeks(f, 10, (1.0,) * 7)
    assert sum(f._dow_count) == 0


def test_dow_state_round_trip_and_old_state_loads() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(), alpha=0.3)
    _weeks(f, 10, (0.7, 0.9, 1.0, 1.1, 1.4, 1.6, 0.8))
    state = json.loads(json.dumps(f.to_state()))
    g = BiasCorrectedLoadForecaster.from_state(state, FlatBase())
    assert g._dow_ratio == f._dow_ratio and g._dow_count == f._dow_count
    t = MONDAY + timedelta(weeks=10)
    assert g.forecast([], t, 7 * 96) == f.forecast([], t, 7 * 96)
    del state["dow_ratio"], state["dow_count"]
    h = BiasCorrectedLoadForecaster.from_state(state, FlatBase())
    assert h._dow_count == [0] * 168 and h._ratio == f._ratio
    with pytest.raises(ValueError, match="day-of-week"):
        BiasCorrectedLoadForecaster.from_state(
            {**state, "dow_ratio": [1.0], "dow_count": [0]}, FlatBase()
        )


def test_bucket_stats_counts_clamp_edges_and_immature_buckets() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase(1.0), min_samples=8)
    assert f.bucket_stats() == {
        "buckets": 48 + 168,
        "at_clamp_low": 0,
        "at_clamp_high": 0,
        "immature": 48 + 168,
    }
    for i in range(60):  # Monday 00:00 bucket driven to the high clamp
        f.record(MONDAY + timedelta(days=7 * i), 5.0, 1.0)
    for i in range(60):  # Tuesday 06:00 driven to the low clamp
        f.record(MONDAY + timedelta(days=1, hours=6) + timedelta(days=7 * i), 0.01, 1.0)
    for i in range(3):  # Wednesday noon: under min_samples
        f.record(MONDAY + timedelta(days=2, hours=12) + timedelta(days=7 * i), 1.0, 1.0)
    before = (list(f._ratio), list(f._count))
    stats = f.bucket_stats()
    assert stats["at_clamp_high"] >= 1
    assert stats["at_clamp_low"] >= 1
    assert 0 < stats["immature"] < stats["buckets"]
    assert (list(f._ratio), list(f._count)) == before
