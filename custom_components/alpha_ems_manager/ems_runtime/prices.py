"""In-memory market-price history that feeds the local price forecaster."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from ..ems.forecast.price import PROFILE_DAYS

#: Market prices older than this (against ``now``) are dropped. One day more
#: than the profile window, so the partial oldest local day stays complete.
HISTORY_RETENTION = timedelta(days=PROFILE_DAYS + 1)


def update_price_history(
    history: dict[datetime, float],
    price_forecasts: Mapping[Any, Any],
    now: datetime,
) -> None:
    """Add every market price of the refresh to ``history`` and prune it.

    Keys are the UTC quarter starts. Intervals without a market price are
    skipped; nothing is fetched.
    """
    for forecast in price_forecasts.values():
        for interval in getattr(forecast, "intervals", ()) or ():
            price = getattr(interval, "market_price_eur_kwh", None)
            if price is not None:
                history[interval.start_utc] = float(price)
    cutoff = now - HISTORY_RETENTION
    for start in [s for s in history if s < cutoff]:
        del history[start]
