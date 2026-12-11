"""Tests for the learned bias in ``merge_weather`` (invented values only)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.forecast.weather import QuarterWeather
from custom_components.alpha_ems_manager.ems.forecast.weather_merge import (
    merge_weather,
)
from custom_components.alpha_ems_manager.ems.forecast.weather_sigma import (
    temperature_series,
)

NOW = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
STEP = timedelta(minutes=15)
N = 7 * 96


def _series(temp: float | None, valid: int | None = None) -> list[QuarterWeather]:
    count = N if valid is None else valid
    return [
        QuarterWeather(NOW + i * STEP, temp if i < count else None, None, None, None)
        for i in range(N)
    ]


def _table(biases: dict[str, float]) -> dict:
    return {k: {"n": 100, "bias_k": v, "sigma_k": 1.0} for k, v in biases.items()}


def test_bias_correction_lowers_mae():
    truth = 10.0
    # The forecast runs warm: +1 K short range, +2 K long range.
    hourly = _series(truth + 1.0, 24 * 4)
    daily = _series(truth + 2.0)
    table = _table({"0": 1.0, "6": 1.0, "12": 1.0, "24": 2.0, "48": 2.0, "96": 2.0})
    # A zero-bias table is treated as no table; the raw run is the baseline.
    raw = merge_weather(hourly, daily, NOW, crossfade_quarters=0)
    fixed = merge_weather(hourly, daily, NOW, crossfade_quarters=0, bias_table=table)

    def mae(series):
        return sum(abs(q.temperature_c - truth) for q in series) / len(series)

    assert mae(raw) > 1.0
    assert mae(fixed) < 1e-9


def test_no_bias_identity():
    hourly, daily = _series(5.0, 40), _series(8.0)
    base = merge_weather(hourly, daily, NOW)
    assert merge_weather(hourly, daily, NOW, bias_table=None) == base
    assert merge_weather(hourly, daily, NOW, bias_table={}) == base
    assert merge_weather(hourly, daily, NOW, bias_table="junk") == base  # type: ignore[arg-type]
    assert merge_weather(hourly, daily, NOW, bias_table=_table({"0": 0.0})) == base


def test_bias_by_bucket():
    out = merge_weather(
        _series(None),
        _series(20.0),
        NOW,
        bias_table=_table({"0": 0.5, "6": 1.0, "12": 1.5, "24": 2.0, "48": 2.5}),
    )
    # lead in hours -> expected bias (bucket 96+ has no entry: bias 0).
    for lead, bias in ((0, 0.5), (5.75, 0.5), (6, 1.0), (12, 1.5), (30, 2.0)):
        q = out[int(lead * 4)]
        assert q.temperature_c == 20.0 - bias, lead
    assert out[50 * 4].temperature_c == 20.0 - 2.5
    assert out[96 * 4 - 1].temperature_c == 20.0 - 2.5
    assert out[N - 1].temperature_c == 20.0  # bucket 96 has no entry


def test_none_quarters_stay_none_and_corrupt_parts_ignored():
    daily = _series(20.0, 10)
    table = {"0": {"bias_k": float("nan")}, "6": "x", "12": {"bias_k": True}}
    table["24"] = {"bias_k": 1.0}
    out = merge_weather(_series(None), daily, NOW, bias_table=table)
    assert out[10].temperature_c is None and out[10].source == "none"
    assert out[0].temperature_c == 20.0  # corrupt bucket entry counts as 0
    assert merge_weather(_series(None), daily, NOW, bias_table={"0": "x"}) == (
        merge_weather(_series(None), daily, NOW)
    )


def test_bias_keeps_band_order():
    table = _table({"0": 1.0, "6": -2.0, "12": 3.0, "24": 2.0, "48": -3.0, "96": 1.0})
    out = merge_weather(_series(4.0, 30), _series(7.0), NOW, bias_table=table)
    series = temperature_series(
        [q.temperature_c for q in out], [q.lead_h for q in out], NOW, NOW
    )
    assert all(
        a <= b <= c for a, b, c in zip(series.p10, series.p50, series.p90, strict=True)
    )
