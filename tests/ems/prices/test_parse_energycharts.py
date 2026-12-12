"""Tests for the pure Energy-Charts parser (invented fixtures)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.prices import parse_energycharts as mod
from custom_components.alpha_ems_manager.ems.prices.parse_energycharts import (
    ATTRIBUTION,
    parse_energycharts,
)
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"energycharts_{name}.json").read_text())


@pytest.mark.parametrize(
    ("name", "day", "count"),
    [
        ("multiday_mar", date(2026, 3, 29), 92),
        ("multiday_jun", date(2026, 6, 15), 96),
        ("multiday_oct", date(2026, 10, 25), 100),
    ],
)
def test_multiday_window_yields_only_requested_day(name, day, count) -> None:
    doc = _load(name)
    result = parse_energycharts(doc, day)
    assert result.complete is True
    assert result.reason is None
    assert result.source == "energycharts"
    assert len(result.prices) == count
    quarters = market_day_quarters(day)
    assert tuple(q for q, _ in result.prices) == quarters
    by_second = dict(zip(doc["unix_seconds"], doc["price"], strict=True))
    for start, value in result.prices:
        assert value == pytest.approx(by_second[int(start.timestamp())] / 1000.0)


def test_null_price_is_incomplete() -> None:
    doc = _load("multiday_jun")
    idx = doc["unix_seconds"].index(
        int(market_day_quarters(date(2026, 6, 15))[4].timestamp())
    )
    doc["price"][idx] = None
    result = parse_energycharts(doc, date(2026, 6, 15))
    assert result.complete is False
    assert len(result.prices) == 95
    assert "null" in result.reason


def test_missing_point_is_incomplete() -> None:
    doc = _load("multiday_jun")
    idx = doc["unix_seconds"].index(
        int(market_day_quarters(date(2026, 6, 15))[4].timestamp())
    )
    del doc["unix_seconds"][idx]
    del doc["price"][idx]
    result = parse_energycharts(doc, date(2026, 6, 15))
    assert result.complete is False
    assert "missing 1 of 96" in result.reason


def test_negative_price_preserved() -> None:
    doc = _load("multiday_jun")
    first = int(market_day_quarters(date(2026, 6, 15))[0].timestamp())
    doc["price"][doc["unix_seconds"].index(first)] = -25.0
    result = parse_energycharts(doc, date(2026, 6, 15))
    assert result.prices[0][1] == pytest.approx(-0.025)


def test_duplicate_and_nan_rejected() -> None:
    doc = _load("multiday_jun")
    doc["unix_seconds"].append(doc["unix_seconds"][100])
    doc["price"].append(1.0)
    doc["price"][110] = float("nan")
    result = parse_energycharts(doc, date(2026, 6, 15))
    assert result.complete is False
    assert "duplicate" in result.reason
    assert "NaN" in result.reason


def test_off_grid_timestamp_rejected() -> None:
    doc = _load("multiday_jun")
    doc["unix_seconds"][100] += 60
    result = parse_energycharts(doc, date(2026, 6, 15))
    assert result.complete is False
    assert "timestamp" in result.reason


@pytest.mark.parametrize(
    "doc",
    [None, {}, {"unix_seconds": [1], "price": []}, {"unix_seconds": 1, "price": 1}],
)
def test_bad_documents_return_error_result(doc) -> None:
    result = parse_energycharts(doc, date(2026, 6, 15))
    assert result.complete is False
    assert result.prices == ()
    assert result.reason


def test_attribution_exposed() -> None:
    assert ATTRIBUTION is mod.ATTRIBUTION
    assert "CC BY 4.0" in ATTRIBUTION
