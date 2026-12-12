"""Convert a stored ``PriceDay`` into the block format the price path consumes.

Pure: this module imports nothing from Home Assistant. The block shape is the
one ``price_forecast._parse_blocks`` reads (ISO ``from``/``till`` with an
offset, ``total_price_eur_kwh`` and ``market_price``). The own source carries a
single wholesale price per quarter, so import, market and (with a zero
adjustment) export all start from that one figure.
"""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import Any

from .types import PriceDay

QUARTER = timedelta(minutes=15)


def price_day_to_blocks(day: PriceDay) -> list[dict[str, Any]]:
    """Return one block per stored quarter, in UTC order.

    A complete spring, normal and autumn market day yields 92, 96 and 100
    blocks, the same count as the Frank path. An incomplete day yields only the
    quarters it holds; the caller decides whether that is usable.
    """
    blocks: list[dict[str, Any]] = []
    for start, price in sorted(day.prices):
        start_utc = start.astimezone(UTC)
        blocks.append(
            {
                "from": start_utc.isoformat(),
                "till": (start_utc + QUARTER).isoformat(),
                "total_price_eur_kwh": price,
                "market_price": price,
            }
        )
    return blocks
