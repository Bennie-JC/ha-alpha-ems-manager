"""Pure backtest of old vs new house-load expectation (synthetic data only)."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.energy import backtest as bt
from custom_components.alpha_ems_manager.ems.forecast.multiday import (
    day_type_load_profile,
)

TZ = ZoneInfo("Europe/Amsterdam")
ID = re.compile(r"[a-z_]+\.[a-z0-9_]+")
SID = "sensor.house_total"


def _level(day, wd=1.0, we=3.0):
    return we if day.weekday() >= 5 else wd


def _export(first, days, fn=_level, sid=SID, skip=()):
    rows = []
    t = datetime(first.year, first.month, first.day, tzinfo=TZ).astimezone(UTC)
    end = datetime(first.year, first.month, first.day, tzinfo=TZ) + timedelta(days=days)
    end = datetime(end.year, end.month, end.day, tzinfo=TZ).astimezone(UTC)
    while t < end:
        local = t.astimezone(TZ)
        if t not in skip:
            rows.append({"start": t.isoformat(), "mean": fn(local.date())})
        t += timedelta(hours=1)
    return {sid: rows}


MAP = {"total": SID}


def _walk(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from _walk(v)
    elif isinstance(x, (list, tuple)):
        assert len(x) <= 13
        for v in x:
            yield from _walk(v)
    else:
        yield x


def test_parse_quarters_and_gap_is_none():
    gap = datetime(2026, 1, 10, 5, tzinfo=TZ).astimezone(UTC)
    exp = _export(date(2026, 1, 9), 3, skip={gap})
    days = bt.parse_series(exp, SID, TZ)
    assert len(days[date(2026, 1, 10)]) == 96
    d = days[date(2026, 1, 10)]
    assert d[20:24] == [None] * 4 and d[19] == pytest.approx(0.25 * 3.0)
    assert bt.day_total(d) is None
    assert bt.day_total(days[date(2026, 1, 9)]) == pytest.approx(24.0)


@pytest.mark.parametrize(
    ("day", "q"), [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100)]
)
def test_dst_quarters_in_parse_and_window(day, q):
    days = bt.parse_series(_export(day - timedelta(days=1), 3), SID, TZ)
    assert len(days[day]) == q
    for start in (day, day - timedelta(days=2)):
        assert bt.window_quarters(start, TZ) == 96 * 3 + q
    assert bt.window_quarters(day, TZ) == 96 * 3 + q


def test_sum_rows_use_difference():
    base = datetime(2026, 1, 10, tzinfo=TZ).astimezone(UTC)
    rows = [
        {"start": (base + timedelta(hours=h)).isoformat(), "sum": 10 + 2 * h}
        for h in range(24)
    ]
    d = bt.parse_series({SID: rows}, SID, TZ)[date(2026, 1, 10)]
    assert d[0] is None  # no previous hour: unknown, not zero
    assert d[4] == pytest.approx(0.5)


def test_new_path_equals_production_day_type_profile():
    first = date(2026, 1, 1)
    days = bt.parse_series(
        _export(first, 40, fn=lambda d: _level(d) + d.day % 3 / 10), SID, TZ
    )
    decision = date(2026, 2, 5)
    totals = bt.new_forecast(days, decision, TZ)
    for i, target in enumerate(bt.window_days(decision)):
        prof = day_type_load_profile(
            {d: s for d, s in days.items() if d < decision}, decision, target
        )
        assert totals[i] == pytest.approx(sum(prof))
    assert totals[2] > totals[0] * 2  # Sat vs Thu: weekend level is higher
    assert bt.NEW_SOURCE == "day_type"


def _hourly_shape_export(first, days):
    """Hourly mean that depends on the LOCAL hour of day (non-flat profile)."""
    rows = []
    t = datetime(first.year, first.month, first.day, tzinfo=TZ).astimezone(UTC)
    end = first + timedelta(days=days)
    end = datetime(end.year, end.month, end.day, tzinfo=TZ).astimezone(UTC)
    while t < end:
        rows.append({"start": t.isoformat(), "mean": 1.0 + t.astimezone(TZ).hour / 10})
        t += timedelta(hours=1)
    return {SID: rows}


@pytest.mark.parametrize(
    ("dst_day", "skipped_hour", "repeated_hour"),
    [(date(2026, 3, 29), 2, None), (date(2026, 10, 25), None, 2)],
)
def test_new_path_dst_target_uses_local_wall_clock_slots(
    dst_day, skipped_hour, repeated_hour
):
    days = bt.parse_series(
        _hourly_shape_export(dst_day - timedelta(days=45), 50), SID, TZ
    )
    decision = dst_day - timedelta(days=1)
    totals = bt.new_forecast(days, decision, TZ)
    hours = [h for h in range(24) if h != skipped_hour]
    if repeated_hour is not None:
        hours.append(repeated_hour)  # 02:00-02:59 occurs twice
    expected = sum(1.0 + h / 10 for h in hours)  # kWh/h == kWh per hour slot
    assert len(bt._local_day_quarters(dst_day, TZ)) == 4 * len(hours)
    assert totals[1] == pytest.approx(expected)


def test_causality_garbage_on_or_after_decision():
    days = bt.parse_series(
        _export(date(2026, 1, 1), 50, fn=lambda d: 1 + d.day % 5 / 10), SID, TZ
    )
    decision = date(2026, 2, 10)
    ref = bt.new_forecast({d: s for d, s in days.items() if d < decision}, decision, TZ)
    dirty = {d: ([99.0] * len(s) if d >= decision else s) for d, s in days.items()}
    assert bt.new_forecast(dirty, decision, TZ) == ref


def test_perfect_profile_zero_error_and_shape():
    res = bt.run_backtest(_export(date(2026, 1, 1), 60), MAP, TZ)
    for h in bt.HORIZONS:
        new = res["horizons"][h]["new"]
        assert new["mae_kwh"] == pytest.approx(0.0, abs=1e-9)
        assert new["wmape_pct"] == pytest.approx(0.0, abs=1e-9)
    assert res["horizons"]["day+2"]["old"] == {"applicable": False}
    assert res["horizons"]["today"]["old"] == {"applicable": True, "available": False}
    assert (
        res["new_label"] == "estimate"
        and res["new_source"] == bt.NEW_SOURCE == res["new_path_model"]
    )


def test_old_forecast_compared_and_aggregates_only():
    def old(history, decision, target):
        assert all(d < decision for d in history)
        return [0.125] * 96 if target.weekday() < 5 else None  # 12 kWh vs 24 actual

    res = bt.run_backtest(_export(date(2026, 1, 1), 60), MAP, TZ, old)
    o = res["horizons"]["tomorrow"]["old"]
    assert o["mae_kwh"] == pytest.approx(12.0) and o["mape_pct"] == pytest.approx(50.0)
    assert o["wmape_pct"] == pytest.approx(50.0)
    assert res["horizons"]["day+3"]["old"] == {"applicable": False}
    strings = [x for x in _walk(res) if isinstance(x, str)]
    assert not [s for s in strings if ID.search(s)]
    assert len(json.dumps(res)) < 3000


def test_hidden_small_sample():
    res = bt.run_backtest(_export(date(2026, 1, 1), bt.MIN_HISTORY_DAYS + 3), MAP, TZ)
    h = res["horizons"]["day+3"]["new"]
    assert h.get("hidden") is True and set(h) == {"hidden", "n_days"}


def test_zero_actual_skips_mape_not_crash():
    res = bt.run_backtest(
        _export(date(2026, 1, 1), 60, fn=lambda d: 0.0),
        MAP,
        TZ,
        lambda h, d, t: [0.1] * 96,
    )
    o = res["horizons"]["today"]["old"]
    assert o["mape_pct"] is None and o["wmape_pct"] is None
    assert o["mae_kwh"] == pytest.approx(9.6)


def test_gaps_nan_negative_duplicates_unsorted():
    exp = _export(date(2026, 1, 1), 40)
    rows = exp[SID]
    rows[10]["mean"] = float("nan")
    rows[20]["mean"] = -5.0
    rows.append(dict(rows[30], mean=99.0))  # conflicting duplicate
    rows.append({"start": "garbage", "mean": 1})
    rows.append("junk")
    rows.reverse()
    res = bt.run_backtest(exp, MAP, TZ)
    assert res["horizons"]["today"]["new"]["n_days"] >= bt.MIN_DAYS


def test_all_none_day_is_excluded():
    gone = {datetime(2026, 1, 20, h, tzinfo=TZ).astimezone(UTC) for h in range(24)}
    res = bt.run_backtest(_export(date(2026, 1, 1), 50, skip=gone), MAP, TZ)
    assert res["horizons"]["today"]["new"]["mae_kwh"] == pytest.approx(0.0, abs=1e-9)


def test_ev_role_uses_base_load():
    exp = _export(date(2026, 1, 1), 50)
    exp["ev_stat"] = _export(date(2026, 1, 1), 50, fn=lambda d: 0.4)[SID]
    res = bt.run_backtest(exp, {"total": SID, "ev": "ev_stat"}, TZ)
    assert res["horizons"]["today"]["new"]["n_days"] > 0


def test_errors_are_clear_and_leak_no_entity_ids():
    cases = [
        ({}, MAP),
        (_export(date(2026, 1, 1), 5), {}),
        (_export(date(2026, 1, 1), 5), {"ev": SID}),
        (_export(date(2026, 1, 1), 5), {"total": SID, "foo": SID}),
        (_export(date(2026, 1, 1), 5), {"total": "sensor.other_thing"}),
        (_export(date(2026, 1, 1), 5), {"total": SID, "ev": "sensor.other_thing"}),
    ]
    for exp, mp in cases:
        with pytest.raises(ValueError, match=r".+") as err:
            bt.run_backtest(exp, mp, TZ)
        assert not ID.search(str(err.value))
