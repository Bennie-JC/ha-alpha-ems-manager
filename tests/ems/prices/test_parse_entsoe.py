"""Tests for the pure ENTSO-E A44 parser (invented fixtures)."""

from __future__ import annotations

from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.prices.parse_entsoe import parse_entsoe
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)

FIXTURES = Path(__file__).parent / "fixtures"
DAYS = {"92": date(2026, 3, 29), "96": date(2026, 6, 15), "100": date(2026, 10, 25)}


def _load(name: str) -> str:
    return (FIXTURES / f"entsoe_{name}.xml").read_text()


@pytest.mark.parametrize("name", ["92", "96", "100"])
def test_pt15m_full_days_parse(name: str) -> None:
    result = parse_entsoe(_load(name), DAYS[name])
    assert result.complete is True
    assert result.reason is None
    assert result.source == "entsoe"
    assert tuple(q for q, _ in result.prices) == market_day_quarters(DAYS[name])
    assert result.prices[0][1] == pytest.approx(50.5 / 1000.0)
    assert result.prices[1][1] == pytest.approx(51.0 / 1000.0)


@pytest.mark.parametrize("name", ["92", "96", "100"])
def test_pt60m_expands_to_four_quarters(name: str) -> None:
    result = parse_entsoe(_load(f"hourly_{name}"), DAYS[name])
    assert result.complete is True
    quarters = market_day_quarters(DAYS[name])
    assert tuple(q for q, _ in result.prices) == quarters
    for hour in range(len(quarters) // 4):
        values = [v for _, v in result.prices[hour * 4 : hour * 4 + 4]]
        assert values == [pytest.approx((50 + (hour + 1) * 0.5) / 1000.0)] * 4


def test_autumn_repeated_hour_has_distinct_utc_starts() -> None:
    result = parse_entsoe(_load("hourly_100"), DAYS["100"])
    starts = [q for q, _ in result.prices]
    assert len(set(starts)) == 100
    assert all(b - a == timedelta(minutes=15) for a, b in pairwise(starts))


def test_omitted_positions_are_forward_filled() -> None:
    result = parse_entsoe(_load("gap"), DAYS["96"])
    assert result.complete is True
    # positions 11 and 12 are omitted and repeat position 10
    assert result.prices[10][1] == result.prices[9][1]
    assert result.prices[11][1] == result.prices[9][1]
    assert result.prices[12][1] != result.prices[9][1]


def test_gap_at_start_is_incomplete() -> None:
    result = parse_entsoe(_load("gap_start"), DAYS["96"])
    assert result.complete is False
    assert "position 1" in result.reason
    assert "missing" in result.reason
    assert result.prices[0][0] == market_day_quarters(DAYS["96"])[2]


def test_acknowledgement_is_rejected_with_reason() -> None:
    result = parse_entsoe(_load("ack"), DAYS["96"])
    assert result.complete is False
    assert result.prices == ()
    assert "No matching data" in result.reason


def test_dtd_document_is_rejected() -> None:
    result = parse_entsoe(_load("dtd"), DAYS["96"])
    assert result.complete is False
    assert result.prices == ()
    assert "DTD" in result.reason


@pytest.mark.parametrize("bad", ["", "not xml", "<a><b></a>", b"\xff\xfe", "<x/>"])
def test_garbage_does_not_raise(bad: str | bytes) -> None:
    result = parse_entsoe(bad, DAYS["96"])
    assert result.complete is False
    assert result.prices == ()


def test_other_day_gives_empty_incomplete() -> None:
    result = parse_entsoe(_load("96"), date(2026, 6, 20))
    assert result.complete is False
    assert result.prices == ()


def test_bad_point_and_resolution_rejected() -> None:
    doc = _load("96").replace("<position>5</position>", "<position>x</position>")
    result = parse_entsoe(doc, DAYS["96"])
    assert result.complete is False
    assert "invalid position" in result.reason
    doc = _load("96").replace("PT15M", "PT30M")
    result = parse_entsoe(doc, DAYS["96"])
    assert result.complete is False
    assert result.prices == ()
