"""Tests for the pure Nord Pool day-ahead parser (invented fixtures)."""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.prices.parse_nordpool import (
    parse_nordpool,
)
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)

FIXTURES = Path(__file__).parent / "fixtures"
DAYS = {"92": date(2026, 3, 29), "96": date(2026, 6, 15), "100": date(2026, 10, 25)}


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"nordpool_{name}.json").read_text())


@pytest.mark.parametrize("name", ["92", "96", "100"])
def test_full_days_parse_to_eur_per_kwh(name: str) -> None:
    doc = _load(name)
    result = parse_nordpool(doc, DAYS[name])
    assert result.complete is True
    assert result.reason is None
    assert result.source == "nordpool"
    assert len(result.prices) == int(name)
    assert tuple(q for q, _ in result.prices) == market_day_quarters(DAYS[name])
    for (_, value), row in zip(result.prices, doc["multiAreaEntries"], strict=True):
        assert value == pytest.approx(row["entryPerArea"]["NL"] / 1000.0)


def test_missing_quarter_is_incomplete_with_reason() -> None:
    doc = _load("96")
    del doc["multiAreaEntries"][10]
    result = parse_nordpool(doc, DAYS["96"])
    assert result.complete is False
    assert len(result.prices) == 95
    assert "missing 1 of 96" in result.reason


def test_nan_and_none_prices_rejected() -> None:
    doc = _load("96")
    doc["multiAreaEntries"][0]["entryPerArea"]["NL"] = float("nan")
    doc["multiAreaEntries"][1]["entryPerArea"]["NL"] = None
    result = parse_nordpool(doc, DAYS["96"])
    assert result.complete is False
    assert len(result.prices) == 94
    assert "NaN" in result.reason


def test_duplicate_start_rejected() -> None:
    doc = _load("96")
    doc["multiAreaEntries"].append(copy.deepcopy(doc["multiAreaEntries"][5]))
    result = parse_nordpool(doc, DAYS["96"])
    assert result.complete is False
    assert len(result.prices) == 95
    assert "duplicate" in result.reason


def test_wrong_duration_rejected() -> None:
    doc = _load("96")
    doc["multiAreaEntries"][3]["deliveryEnd"] = doc["multiAreaEntries"][4][
        "deliveryEnd"
    ]
    result = parse_nordpool(doc, DAYS["96"])
    assert result.complete is False
    assert len(result.prices) == 95
    assert "time span" in result.reason


def test_other_days_are_filtered_out() -> None:
    doc = _load("96")
    doc["multiAreaEntries"].extend(_load("100")["multiAreaEntries"])
    result = parse_nordpool(doc, DAYS["96"])
    assert result.complete is True
    assert len(result.prices) == 96


def test_negative_price_preserved() -> None:
    doc = _load("96")
    doc["multiAreaEntries"][0]["entryPerArea"]["NL"] = -12.5
    result = parse_nordpool(doc, DAYS["96"])
    assert result.prices[0] == (
        datetime(2026, 6, 14, 22, 0, tzinfo=UTC),
        pytest.approx(-0.0125),
    )


@pytest.mark.parametrize(
    "doc", [None, [], {}, {"multiAreaEntries": "x"}, {"multiAreaEntries": [None]}]
)
def test_bad_documents_return_error_result(doc) -> None:
    result = parse_nordpool(doc, DAYS["96"])
    assert result.complete is False
    assert result.reason
    assert result.prices == ()


def test_missing_area_gives_incomplete_result() -> None:
    result = parse_nordpool(_load("96"), DAYS["96"], area="XX")
    assert result.complete is False
    assert result.prices == ()
