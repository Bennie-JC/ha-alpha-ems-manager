"""MAE of the day-of-week fallback load forecast against the 48-bucket one."""

from __future__ import annotations

import importlib
import math
import random
import sys
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORECAST_DIR = ROOT / "custom_components/alpha_ems_manager/ems/forecast"

_pkg = types.ModuleType("ems_fc_mae")
_pkg.__path__ = [str(FORECAST_DIR)]
sys.modules["ems_fc_mae"] = _pkg
_load = importlib.import_module("ems_fc_mae.load")
_types = importlib.import_module("ems_fc_mae.types")
BiasCorrectedLoadForecaster = _load.BiasCorrectedLoadForecaster
ForecastSeries = _types.ForecastSeries

Q = timedelta(minutes=15)
MONDAY = datetime(2030, 1, 7, 0, 0, tzinfo=UTC)
BASE_KWH = 0.5
# Mon..Sun: clearly different days, so weekday and weekend buckets blur them.
DOW_FACTOR = (0.7, 0.9, 1.0, 1.1, 1.4, 1.6, 0.8)
TRAIN_DAYS = 14 * 7
EVAL_DAYS = 4 * 7


class _Flat:
    def forecast(self, history, issued_at, horizon_steps):
        v = BASE_KWH
        return ForecastSeries(
            issued_at,
            issued_at,
            15,
            (0.9 * v,) * horizon_steps,
            (v,) * horizon_steps,
            (1.1 * v,) * horizon_steps,
        )


def _actual(rng: random.Random, ts: datetime) -> float:
    shape = 0.8 + 0.4 * math.sin(math.pi * ts.hour / 12)
    return BASE_KWH * DOW_FACTOR[ts.weekday()] * shape * (1 + rng.uniform(-0.05, 0.05))


def _walk_forward(dow: bool, seed: int = 7) -> tuple[float, float]:
    """(MAE, |mean bias| / mean actual) over the evaluation weeks."""
    f = BiasCorrectedLoadForecaster(_Flat())
    if not dow:
        f._effective = lambda ts: f._correction(_load._bucket(ts))  # old behaviour
        # the old forecaster ignores the day-of-week table entirely
    rng = random.Random(seed)
    abs_err = signed = total = 0.0
    n = 0
    for day in range(TRAIN_DAYS + EVAL_DAYS):
        start = MONDAY + timedelta(days=day)
        series = f.forecast([], start, 96)
        for i in range(96):
            ts = start + i * Q
            actual = _actual(rng, ts)
            if day >= TRAIN_DAYS:
                abs_err += abs(series.p50[i] - actual)
                signed += series.p50[i] - actual
                total += actual
                n += 1
            f.record(ts, actual, BASE_KWH)
    return abs_err / n, abs(signed / n) / (total / n)


def test_day_of_week_split_lowers_mae_by_at_least_ten_percent() -> None:
    old_mae, _ = _walk_forward(dow=False)
    new_mae, _ = _walk_forward(dow=True)
    assert new_mae <= 0.9 * old_mae, (old_mae, new_mae)


def test_bias_stays_small_and_not_worse() -> None:
    _, old_bias = _walk_forward(dow=False)
    _, new_bias = _walk_forward(dow=True)
    assert new_bias <= 0.05
    assert new_bias <= old_bias + 0.01
