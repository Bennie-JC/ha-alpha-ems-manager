"""Intraday load correction: later bands follow today's realised deviation (#3250)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.forecast import error_trend as et
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    BiasCorrectionState,
    apply_intraday_factors,
    intraday_factors,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems_runner import _bias_scaled

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2027, 1, 10)
MIDNIGHT = datetime(2027, 1, 10, tzinfo=TZ)
FC = 0.25  # synthetic flat forecast kWh per quarter


def _t(hour, minute=0):
    return datetime(2027, 1, 10, hour, minute, tzinfo=TZ)


def _quarters(spec):
    """spec: {(start_hour, end_hour): ratio} -> (actual, forecast) per quarter."""
    out = {}
    for (lo, hi), ratio in spec.items():
        t = _t(lo)
        while t < _t(hi) if hi < 24 else t.date() == DAY:
            out[t.astimezone(UTC)] = (FC * ratio, FC)
            t += timedelta(minutes=15)
    return out


def _series():
    start = MIDNIGHT.astimezone(UTC)
    n = 96
    return ForecastSeries(start, start, 15, (FC * 0.5,) * n, (FC,) * n, (FC * 1.5,) * n)


def _band_values(series, lo, hi):
    start = MIDNIGHT.astimezone(UTC)
    return {
        round(v, 6)
        for i, v in enumerate(series.p50)
        if lo <= (start + timedelta(minutes=15 * i)).astimezone(TZ).hour < hi
    }


DAY_SPEC = {(6, 12): 1.48, (12, 18): 0.82}


def test_morning_plus_48_afternoon_minus_18_moves_evening_down_within_bound():
    q = _quarters(DAY_SPEC)
    factors = intraday_factors(q, DAY, _t(19), TZ)
    weight = 24 / (24 + et.INTRADAY_SHRINK_QUARTERS)
    assert factors[0] == pytest.approx(1 + et.INTRADAY_MAX_DEVIATION)  # capped
    assert factors[1] == pytest.approx(1 - weight * 0.18)
    out = apply_intraday_factors(_series(), q, DAY, _t(19), TZ)
    (evening,) = _band_values(out, 18, 24)
    assert evening == pytest.approx(FC * factors[1])
    assert evening < FC
    assert evening >= FC * (1 - et.INTRADAY_MAX_DEVIATION)
    # p10/p90 scale with it
    assert out.p10[76] == pytest.approx(FC * 0.5 * factors[1])
    assert out.p90[76] == pytest.approx(FC * 1.5 * factors[1])


def test_afternoon_follows_the_morning_while_evening_follows_the_afternoon():
    q = _quarters(DAY_SPEC)
    out = apply_intraday_factors(_series(), q, DAY, _t(12, 30), TZ)
    assert _band_values(out, 6, 12) == {FC}  # the source band itself
    (afternoon,) = _band_values(out, 12, 18)  # the running band follows the morning
    assert afternoon == pytest.approx(FC * 1.15)
    (evening,) = _band_values(out, 18, 24)
    assert evening == pytest.approx(FC * intraday_factors(q, DAY, _t(12, 30), TZ)[0])
    assert evening > FC


def test_never_applies_to_source_or_earlier_band_or_other_day():
    q = _quarters(DAY_SPEC)
    out = apply_intraday_factors(_series(), q, DAY, _t(19), TZ)
    assert _band_values(out, 0, 12) == {FC}  # source band and before
    assert _band_values(out, 12, 18) != {FC}  # afternoon follows the morning
    # nothing finished yet at 11:00: no band is a source, no change at all
    series = _series()
    assert apply_intraday_factors(series, q, DAY, _t(11), TZ) is series
    # a series of tomorrow is never scaled
    tomorrow = ForecastSeries(
        _t(0).astimezone(UTC) + timedelta(days=1),
        _t(0).astimezone(UTC),
        15,
        (FC,),
        (FC,),
        (FC,),
    )
    assert apply_intraday_factors(tomorrow, q, DAY, _t(19), TZ) is tomorrow


def test_thin_evidence_gives_factor_one():
    n = et.INTRADAY_MIN_EVIDENCE_QUARTERS
    q = {
        (_t(6) + timedelta(minutes=15 * i)).astimezone(UTC): (FC * 1.48, FC)
        for i in range(n - 1)
    }
    assert intraday_factors(q, DAY, _t(13), TZ) == {}
    series = _series()
    assert apply_intraday_factors(series, q, DAY, _t(13), TZ) is series
    q[(_t(6) + timedelta(minutes=15 * (n - 1))).astimezone(UTC)] = (FC * 1.48, FC)
    assert 0 in intraday_factors(q, DAY, _t(13), TZ)


def test_small_deviation_is_shrunk_and_nan_or_zero_forecast_ignored():
    q = _quarters({(6, 12): 1.10})
    q[_t(5).astimezone(UTC)] = (float("nan"), FC)
    q[_t(5, 15).astimezone(UTC)] = (1.0, 0.0)
    f = intraday_factors(q, DAY, _t(13), TZ)[0]
    assert f == pytest.approx(1 + 24 / 40 * 0.10)


# --- runner path -----------------------------------------------------------


class _Store:
    def get(self, key):
        return None


def _coord(quarters):
    return SimpleNamespace(runtime_store=_Store(), _ems_intraday_load=quarters)


def _runner(coord, now):
    return _bias_scaled(
        coord,
        "load",
        (_series(), "learned"),
        "learned",
        SimpleNamespace(today=DAY, tz=TZ),
        now,
    )


def test_runner_path_plan_series_carries_the_intraday_correction():
    q = _quarters(DAY_SPEC)
    series, source = _runner(_coord(q), _t(19))
    assert source == "learned"
    (evening,) = _band_values(series, 18, 24)
    assert evening < FC
    assert _band_values(series, 0, 12) == {FC}


def test_runner_path_stacks_on_the_daily_factor():
    coord = _coord(_quarters(DAY_SPEC))
    coord.bias_correction = BiasCorrectionState.from_dict(
        {
            "v": 1,
            "load": {
                "factor": 0.9,
                "last_day": "2027-01-09",
                "evidence_days": 6,
                "evidence_day": "2027-01-09",
            },
        }
    )
    series, _ = _runner(coord, _t(19))
    f = intraday_factors(_quarters(DAY_SPEC), DAY, _t(19), TZ)[1]
    (evening,) = _band_values(series, 18, 24)
    assert evening == pytest.approx(FC * 0.9 * f)
    (morning,) = _band_values(series, 6, 12)
    assert morning == pytest.approx(FC * 0.9)


def test_runner_path_pv_is_never_intraday_scaled():
    out, _ = _bias_scaled(
        _coord(_quarters(DAY_SPEC)),
        "pv",
        (_series(), "corrected"),
        "corrected",
        SimpleNamespace(today=DAY, tz=TZ),
        _t(19),
    )
    assert _band_values(out, 0, 24) == {FC}


def test_runner_path_without_quarters_is_unchanged():
    series, _ = _runner(_coord({}), _t(19))
    assert _band_values(series, 0, 24) == {FC}


def test_remember_intraday_prefers_champion_and_drops_old_days():
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        _remember_intraday,
    )

    coord = SimpleNamespace()
    old = _t(10).astimezone(UTC) - timedelta(days=1)
    new = _t(10).astimezone(UTC)
    _remember_intraday(coord, old, 0.3, 0.2, TZ)
    coord._ems_issued_champion = {new: 0.28}
    _remember_intraday(coord, new, 0.3, 0.2, TZ)
    assert coord._ems_intraday_load == {new: (0.3, 0.28)}
