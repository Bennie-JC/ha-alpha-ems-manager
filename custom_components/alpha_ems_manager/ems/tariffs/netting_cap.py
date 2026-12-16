"""Net-metering export cap (pure, no Home Assistant).

Per calendar year, exported energy is rewarded at the import price up to the
year's imported volume; the rest is rewarded at the feed-in price. Counters
are per calendar year (see :func:`year_key`), so a new year starts at 0.
"""

from __future__ import annotations

from datetime import datetime, tzinfo


def year_key(start_utc: datetime, tz: tzinfo) -> int:
    """Return the local calendar year of a (timezone-aware) quarter start."""
    return start_utc.astimezone(tz).year


def settlement_year_key(
    start_utc: datetime, tz: tzinfo, period_start: tuple[int, int] = (1, 1)
) -> int:
    """Return the local year in which the slot's settlement period started.

    That is the year of the latest settlement start (month, day) at or before
    the slot's local date. With ``(1, 1)`` it equals :func:`year_key`.
    """
    local = start_utc.astimezone(tz)
    if (local.month, local.day) >= tuple(period_start):
        return local.year
    return local.year - 1


def split_export(
    ytd_import_kwh: float,
    ytd_export_kwh: float,
    quarter_export_kwh: float,
) -> tuple[float, float]:
    """Split a quarter's export into (at_import_price_kwh, at_feed_in_kwh).

    ``ytd_*`` are the year-to-date volumes before this quarter. The headroom
    is ``max(0, ytd_import - ytd_export)``; export within it is credited at
    the import price, the remainder at the feed-in price.
    """
    export = max(0.0, quarter_export_kwh)
    headroom = max(0.0, ytd_import_kwh - ytd_export_kwh)
    at_import = min(export, headroom)
    return at_import, export - at_import
