"""Tests for the pure weather forecast item parser."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather import (
    WeatherPoint,
    parse_forecast_items,
)

NOW = datetime(2026, 6, 1, 10, 30, tzinfo=UTC)


def item(dt: str = "2026-06-01T12:00:00+00:00", **kw):
    return {"datetime": dt, "temperature": 15.0, **kw}


def parse(items, kind="hourly", unit="°C", now=NOW):
    return parse_forecast_items(items, kind, now, unit)


def test_parse_empty():
    assert parse([]) == ()


def test_optional_fields_missing():
    (p,) = parse([item()])
    assert isinstance(p, WeatherPoint)
    assert p.temperature_c == 15.0
    assert (p.temperature_low_c, p.humidity_pct, p.cloud_pct, p.precip_mm) == (
        None,
    ) * 4
    assert p.time == datetime(2026, 6, 1, 12, tzinfo=UTC)


def test_optional_out_of_range_becomes_none():
    items = [
        item(
            "2026-06-01T12:00:00+00:00",
            humidity=-1,
            cloud_coverage=101,
            precipitation=-0.1,
        ),
        item(
            "2026-06-01T13:00:00+00:00",
            humidity=101,
            cloud_coverage=-5,
            precipitation=2,
        ),
        item(
            "2026-06-01T14:00:00+00:00", humidity=0, cloud_coverage=100, precipitation=0
        ),
    ]
    a, b, c = parse(items)
    assert (a.humidity_pct, a.cloud_pct, a.precip_mm) == (None, None, None)
    assert (b.humidity_pct, b.cloud_pct, b.precip_mm) == (None, None, 2.0)
    assert (c.humidity_pct, c.cloud_pct, c.precip_mm) == (0.0, 100.0, 0.0)


def test_missing_temperature_skipped():
    items = [
        {"datetime": "2026-06-01T12:00:00+00:00"},
        item("2026-06-01T13:00:00+00:00", temperature=None),
        item("2026-06-01T14:00:00+00:00", temperature=float("nan")),
        item("2026-06-01T15:00:00+00:00", temperature=float("inf")),
        item("2026-06-01T16:00:00+00:00"),
    ]
    assert [p.time.hour for p in parse(items)] == [16]


def test_temperature_out_of_range_skipped():
    items = [
        item("2026-06-01T12:00:00+00:00", temperature=-60),
        item("2026-06-01T13:00:00+00:00", temperature=60),
        item("2026-06-01T14:00:00+00:00", temperature=-60.1),
        item("2026-06-01T15:00:00+00:00", temperature=60.1),
    ]
    assert [p.time.hour for p in parse(items)] == [12, 13]


def test_bool_and_string_not_numbers():
    items = [
        item("2026-06-01T12:00:00+00:00", temperature=True),
        item("2026-06-01T13:00:00+00:00", temperature="12.5"),
        item(
            "2026-06-01T14:00:00+00:00",
            humidity="50",
            cloud_coverage=True,
            precipitation="1",
        ),
    ]
    (p,) = parse(items)
    assert p.time.hour == 14
    assert (p.humidity_pct, p.cloud_pct, p.precip_mm) == (None, None, None)


def test_past_items_dropped():
    items = [item(f"2026-06-01T{h:02d}:00:00+00:00") for h in range(0, 13)]
    assert [p.time.hour for p in parse(items)] == [10, 11, 12]


def test_daily_drop_rule():
    now = datetime(2026, 6, 2, 12, 0, tzinfo=UTC)
    items = [
        item("2026-06-01T12:00:00+00:00"),  # +24h == now: dropped
        item("2026-06-01T12:00:01+00:00"),  # +24h > now: kept
        item("2026-06-01T00:00:00+00:00"),
    ]
    assert [p.time for p in parse(items, "daily", now=now)] == [
        datetime(2026, 6, 1, 12, 0, 1, tzinfo=UTC)
    ]


def test_forecast_type_values():
    items = [item()]
    assert len(parse(items, " Hourly ")) == 1
    assert len(parse(items, "DAILY")) == 1
    for bad in ("twice_daily", "", "weekly"):
        assert parse(items, bad) == ()


def test_fahrenheit_converted():
    (p,) = parse([item(temperature=68, templow=32)], unit="°F")
    assert p.temperature_c == pytest.approx(20.0)
    assert p.temperature_low_c == pytest.approx(0.0)
    assert parse([item(temperature=200)], unit="°F") == ()


def test_unknown_unit_treated_as_celsius():
    (p,) = parse([item(temperature=15, templow=5)], unit="K")
    assert (p.temperature_c, p.temperature_low_c) == (15.0, 5.0)


def test_duplicate_and_naive_times():
    items = [
        item("2026-06-01T14:00:00+00:00", temperature=1),
        item("2026-06-01T12:00:00+00:00", temperature=2),
        item("2026-06-01T14:00:00+00:00", temperature=3),
        item("2026-06-01T13:00:00"),
        item("garbage"),
        {"datetime": 5, "temperature": 1},
        item("2026-06-01T15:00:00+02:00", temperature=4),  # 13:00 UTC
    ]
    out = parse(items)
    assert [(p.time.hour, p.temperature_c) for p in out] == [
        (12, 2.0),
        (13, 4.0),
        (14, 3.0),
    ]
