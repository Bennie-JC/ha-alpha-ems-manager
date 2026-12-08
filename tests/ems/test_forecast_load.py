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


def test_state_round_trip() -> None:
    f = BiasCorrectedLoadForecaster(FlatBase())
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
