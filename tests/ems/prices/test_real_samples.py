"""Parser tests on real public API responses (market data, no owner data).

Fixtures (saved unmodified apart from whitespace):

- ``nordpool_real_96.json``: GET
  https://dataportal-api.nordpoolgroup.com/api/DayAheadPrices with
  ``date=<day>&market=DayAhead&deliveryArea=NL&currency=EUR``.
- ``energycharts_real_1day_96.json``: GET
  https://api.energy-charts.info/price with ``bzn=NL&start=<day>&end=<day>``.
- ``energycharts_real_2day_192.json``: the same endpoint with
  ``start=<day>&end=<day+1>`` (two consecutive market days).

All of it is public market data. Energy-Charts data is attributed to
Fraunhofer ISE and licensed under CC BY 4.0 (see
``parse_energycharts.ATTRIBUTION``). The day under test is always derived from
the fixture itself.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.prices.parse_energycharts import (
    parse_energycharts,
)
from custom_components.alpha_ems_manager.ems.prices.parse_nordpool import (
    parse_nordpool,
)
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)

FIXTURES = Path(__file__).parent / "fixtures"
AMS = ZoneInfo("Europe/Amsterdam")


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _ec_day(doc: dict, index: int = 0) -> date:
    return (
        datetime.fromtimestamp(doc["unix_seconds"][index], UTC).astimezone(AMS).date()
    )


def _assert_day(result, day: date, raw_mwh: list[float]) -> None:
    assert result.complete is True
    assert result.reason is None
    assert len(result.prices) == 96
    starts = [start for start, _ in result.prices]
    midnight = datetime.combine(day, datetime.min.time(), AMS).astimezone(UTC)
    assert starts[0] == midnight
    assert starts == list(market_day_quarters(day))
    assert all(b - a == timedelta(minutes=15) for a, b in pairwise(starts))
    for i in (0, 48, 95):
        assert result.prices[i][1] == pytest.approx(raw_mwh[i] / 1000)


def test_nordpool_real_sample() -> None:
    doc = _load("nordpool_real_96.json")
    day = date.fromisoformat(doc["deliveryDateCET"])
    entries = doc["multiAreaEntries"]
    assert doc["currency"] == "EUR"
    assert len(entries) == 96
    raw = [e["entryPerArea"]["NL"] for e in entries]
    result = parse_nordpool(doc, day)
    assert result.source == "nordpool"
    _assert_day(result, day, raw)


def test_energycharts_real_one_day_sample() -> None:
    doc = _load("energycharts_real_1day_96.json")
    assert doc["unit"] == "EUR / MWh"
    assert len(doc["price"]) == 96
    day = _ec_day(doc)
    result = parse_energycharts(doc, day)
    assert result.source == "energycharts"
    _assert_day(result, day, doc["price"])


def test_energycharts_real_two_day_sample_per_day() -> None:
    doc = _load("energycharts_real_2day_192.json")
    assert len(doc["price"]) == 192
    first = _ec_day(doc, 0)
    second = _ec_day(doc, 96)
    assert second == first + timedelta(days=1)
    _assert_day(parse_energycharts(doc, first), first, doc["price"][:96])
    _assert_day(parse_energycharts(doc, second), second, doc["price"][96:])


@pytest.mark.parametrize("offset", [-1, 2])
def test_energycharts_real_two_day_sample_outside_range_is_incomplete(
    offset: int,
) -> None:
    doc = _load("energycharts_real_2day_192.json")
    outside = _ec_day(doc, 0) + timedelta(days=offset)
    result = parse_energycharts(doc, outside)
    assert result.complete is False
    assert result.reason
    assert "missing" in result.reason
