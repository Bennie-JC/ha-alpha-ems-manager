"""price_day_to_blocks: block counts and shape, with invented prices."""

from __future__ import annotations

from datetime import date
from itertools import pairwise

import pytest

from custom_components.alpha_ems_manager.ems.prices.blocks import price_day_to_blocks
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import (
    PriceDay,
    build_price_day,
)


def _day(day: date) -> PriceDay:
    points = {q: 0.10 + 0.001 * i for i, q in enumerate(market_day_quarters(day))}
    return build_price_day(day, "nordpool", points, [])


@pytest.mark.parametrize(
    ("day", "count"),
    [
        (date(2026, 3, 29), 92),
        (date(2026, 6, 10), 96),
        (date(2026, 10, 25), 100),
    ],
)
def test_block_count_matches_the_market_day(day: date, count: int) -> None:
    blocks = price_day_to_blocks(_day(day))
    assert len(blocks) == count == len(market_day_quarters(day))


def test_blocks_are_contiguous_quarters_with_prices() -> None:
    blocks = price_day_to_blocks(_day(date(2026, 6, 10)))
    assert blocks[0]["total_price_eur_kwh"] == blocks[0]["market_price"] == 0.10
    for first, second in pairwise(blocks):
        assert first["till"] == second["from"]
    assert "+00:00" in blocks[0]["from"]


def test_incomplete_day_yields_only_held_quarters() -> None:
    day = _day(date(2026, 6, 10))
    partial = PriceDay(day.day, day.source, day.prices[:10], False, "short")
    assert len(price_day_to_blocks(partial)) == 10
    assert price_day_to_blocks(PriceDay(day.day, "x", (), False)) == []
