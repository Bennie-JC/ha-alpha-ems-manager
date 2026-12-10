"""Tests for ``ems/forecast/signature_features.daily_rows``."""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.forecast.signature_features import (
    DailyRow,
    daily_rows,
)

AMS = ZoneInfo("Europe/Amsterdam")
MODULE = (
    Path(__file__).resolve().parents[3]
    / "custom_components"
    / "alpha_ems_manager"
    / "ems"
    / "forecast"
    / "signature_features.py"
)


def _bounds(day: date) -> tuple[datetime, datetime]:
    s = datetime.combine(day, time(0), tzinfo=AMS).astimezone(UTC)
    e = datetime.combine(day + timedelta(days=1), time(0), tzinfo=AMS).astimezone(UTC)
    return s, e


def _quarters(day: date, value: float = 0.1) -> list[tuple[datetime, float | None]]:
    s, e = _bounds(day)
    return [
        (s + k * timedelta(minutes=15), value)
        for k in range((e - s) // timedelta(minutes=15))
    ]


def _obs(day: date, temp: float = 10.0) -> list[tuple[datetime, float | None]]:
    s, e = _bounds(day)
    return [
        (s + k * timedelta(hours=1), temp) for k in range((e - s) // timedelta(hours=1))
    ]


def _now(day: date) -> datetime:
    return datetime.combine(day, time(12), tzinfo=AMS)


D1 = date(2026, 3, 10)
D2 = date(2026, 3, 11)


def test_energy_sum_and_sorted():
    q = _quarters(D2, 0.2) + _quarters(D1, 0.1)
    o = _obs(D1) + _obs(D2)
    rows = daily_rows(q, o, _now(date(2026, 3, 12)), AMS)
    assert [r.day for r in rows] == [D1, D2]
    assert rows[0].energy_kwh == pytest.approx(9.6)
    assert rows[1].energy_kwh == pytest.approx(19.2)
    assert isinstance(rows[0], DailyRow)


def test_incomplete_day_excluded():
    q = _quarters(D1)
    del q[10]
    assert daily_rows(q, _obs(D1), _now(D2), AMS) == ()
    q = _quarters(D1)
    q[10] = (q[10][0], None)
    assert daily_rows(q, _obs(D1), _now(D2), AMS) == ()


def test_temperature_gap_excludes_day():
    o = _obs(D1)
    assert len(daily_rows(_quarters(D1), o[:20], _now(D2), AMS)) == 1
    assert daily_rows(_quarters(D1), o[:19], _now(D2), AMS) == ()
    # None and duplicates do not count.
    o20 = [*o[:19], (o[19][0], None), o[0], o[1]]
    assert daily_rows(_quarters(D1), o20, _now(D2), AMS) == ()


def test_today_excluded():
    q = _quarters(D1) + _quarters(D2)
    o = _obs(D1) + _obs(D2)
    rows = daily_rows(q, o, _now(D2), AMS)
    assert [r.day for r in rows] == [D1]
    assert daily_rows(q, o, _now(D1), AMS) == ()


@pytest.mark.parametrize(
    ("day", "n_quarters"), [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100)]
)
def test_dst_day_rows(day, n_quarters):
    q = _quarters(day, 0.5)
    assert len(q) == n_quarters
    rows = daily_rows(q, _obs(day), _now(day + timedelta(days=1)), AMS)
    assert len(rows) == 1
    assert rows[0].energy_kwh == pytest.approx(0.5 * n_quarters)
    # A missing quarter on the DST day excludes it.
    assert daily_rows(q[:-1], _obs(day), _now(day + timedelta(days=1)), AMS) == ()


def test_duplicate_and_foreign_quarters_ignored():
    q = _quarters(D1)
    extra = [(q[0][0], 9.0), (q[5][0] + timedelta(minutes=1), 5.0)]
    extra += [(datetime(2020, 1, 1, tzinfo=UTC), 7.0)]
    rows = daily_rows(q + extra, _obs(D1), _now(D2), AMS)
    assert len(rows) == 1
    assert rows[0].energy_kwh == pytest.approx(9.6)


def test_hdd_cdd_values():
    cold = daily_rows(_quarters(D1), _obs(D1, 5.0), _now(D2), AMS)[0]
    assert cold.mean_temp_c == pytest.approx(5.0)
    assert (cold.hdd, cold.cdd) == (pytest.approx(10.0), 0.0)
    hot = daily_rows(_quarters(D1), _obs(D1, 26.0), _now(D2), AMS)[0]
    assert (hot.hdd, hot.cdd) == (0.0, pytest.approx(4.0))


def test_hdd_cdd_threshold_override():
    row = daily_rows(
        _quarters(D1), _obs(D1, 18.0), _now(D2), AMS, t_heat_c=20.0, t_cool_c=17.0
    )[0]
    assert row.hdd == pytest.approx(2.0)
    assert row.cdd == pytest.approx(1.0)


def test_empty_input():
    assert daily_rows([], _obs(D1), _now(D2), AMS) == ()
    assert daily_rows(_quarters(D1), [], _now(D2), AMS) == ()


def test_naive_inputs_raise():
    naive = datetime(2026, 3, 10, 0, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        daily_rows(_quarters(D1), _obs(D1), naive, AMS)
    with pytest.raises(ValueError, match="timezone-aware"):
        daily_rows([(naive, 1.0)], _obs(D1), _now(D2), AMS)
    with pytest.raises(ValueError, match="timezone-aware"):
        daily_rows(_quarters(D1), [(naive, 1.0)], _now(D2), AMS)


def test_features_module_is_pure():
    for node in ast.walk(ast.parse(MODULE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] if node.level == 0 else []
        else:
            continue
        for name in names:
            assert name.split(".")[0] not in {"homeassistant", "custom_components"}
