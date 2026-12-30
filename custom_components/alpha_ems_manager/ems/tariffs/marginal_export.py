"""Marginal export price per quarter under net metering (pure, no HA).

Under netting a quarter's export is valued at the import price while the
remaining own annual import volume (the headroom) lasts and at the feed-in
price above it. Quarters without netting (from 1 January 2027) use their own
feed-in price and no headroom carries over into or past them.

Simplifications (documented on purpose):

* The price of a quarter is piecewise constant: the capacity-weighted mix of
  import price (the part of ``export_capacity_kwh`` within headroom) and
  feed-in price (the rest). It is not the true marginal price per kWh.
* The headroom before quarter ``i`` is
  ``max(0, year_import - year_export + sum(planned_import[:i]))`` minus what
  earlier quarters could consume at their full export capacity (or, with
  ``export_consumption_kwh``, at their planned export). The plan
  itself changes the planned import; by default ``planned_import_kwh`` is all
  zeros, which avoids that circularity.
* With ``partial_year`` true the year totals are the integration's own
  ledger counters, which cover only part of the year. They are not backed by
  the real year balance, so the starting headroom is 0 and every netting
  quarter is valued at its feed-in price (a wrong "room left" costs real
  money, a wrong "no room" only costs upside).
* With ``headroom_kwh`` the resolver's headroom is the start instead; it is
  0 whenever the resolver finds its source unreliable.
* A netting quarter whose feed-in price is unknown (``None``) keeps its import
  price. A non-netting quarter with an unknown feed-in price never does: it
  uses ``fallback_export_prices`` (contract feed-in compensation or market
  plus markup) when finite, else 0.0, capped at the import price.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .netting_cap import split_export


@dataclass(frozen=True)
class MarginalExport:
    """Per-quarter export prices; ``partial_year`` is passed through."""

    prices: tuple[float, ...]
    partial_year: bool


def marginal_export_prices(
    import_prices: Sequence[float],
    feed_in_prices: Sequence[float | None],
    netting_flags: Sequence[bool],
    export_capacity_kwh: Sequence[float],
    year_import_kwh: float,
    year_export_kwh: float,
    planned_import_kwh: Sequence[float] | None = None,
    partial_year: bool = False,
    export_consumption_kwh: Sequence[float] | None = None,
    headroom_kwh: float | None = None,
    fallback_export_prices: Sequence[float | None] | None = None,
) -> MarginalExport:
    """Return the export price the LP should use per quarter.

    ``export_consumption_kwh`` (same length as ``import_prices``, indexed like
    the other sequences) is the planned export per quarter. When given, a
    netting quarter uses up ``min(remaining, export_consumption_kwh[i])`` of
    the headroom instead of its full export capacity. The quarter's price is
    still computed from the full capacity split. ``None`` keeps the
    full-capacity consumption.

    ``headroom_kwh`` (from ``resolve_netting_headroom``) is the starting
    headroom, floored at 0. When given, ``partial_year``, ``year_import_kwh``
    and ``year_export_kwh`` are ignored for the start; ``None`` keeps the
    year-totals behaviour. ``partial_year`` is still passed through.

    ``fallback_export_prices`` (same indexing) values a non-netting quarter
    without a feed-in price; a missing or non-finite entry means 0.0. It never
    changes netting quarters.
    """
    n = len(import_prices)
    planned = planned_import_kwh if planned_import_kwh is not None else [0.0] * n
    if headroom_kwh is not None:
        remaining = max(0.0, headroom_kwh) if headroom_kwh == headroom_kwh else 0.0
    elif partial_year:
        remaining = 0.0
    else:
        remaining = max(0.0, year_import_kwh - year_export_kwh)
    carrying = True
    prices: list[float] = []
    for i in range(n):
        imp = import_prices[i]
        feed = feed_in_prices[i]
        if not netting_flags[i]:
            carrying = False
            remaining = 0.0
            if feed is None:
                fb = fallback_export_prices[i] if fallback_export_prices else None
                feed = (
                    fb
                    if fb is not None and fb == fb and abs(fb) != float("inf")
                    else 0.0
                )
            prices.append(min(feed, imp))
            continue
        if not carrying:
            remaining = 0.0
        cap = max(0.0, export_capacity_kwh[i])
        at_import, at_feed = split_export(remaining, 0.0, cap)
        if feed is None:
            price = imp
        elif cap > 0:
            price = (at_import * imp + at_feed * feed) / cap
        else:
            price = imp if remaining > 0 else feed
        prices.append(min(price, imp))
        if export_consumption_kwh is None:
            used = at_import
        else:
            used = min(remaining, max(0.0, export_consumption_kwh[i]))
        remaining = max(0.0, remaining - used + max(0.0, planned[i]))
    return MarginalExport(tuple(prices), partial_year)
