"""A past day can be priced, and is priced on the basis published for it.

**The defect this closes shipped for four releases.** ``realized_days`` read prices
from ``coordinator.price_forecasts``, which is rebuilt on every refresh and holds
today and tomorrow. Any older day found no prices and was skipped, so the multi-day
ledger silently priced exactly one day -- while its own docstring said it read the
persisted issuances, and the published ``realized_window`` reported
``days_priced: 1`` on every installation.

Nothing caught it because the only test that reached two days reached it by hand,
injecting a yesterday forecast into ``price_forecasts`` -- a state production never
produces. So the fixture proved the arithmetic and not the wiring.

These tests use the real path: a day recorded in the learning store, its prices in the
forecast history and **not** in ``price_forecasts``, which is exactly the state any
day older than tomorrow is in.
"""

from __future__ import annotations

from datetime import date


def _measured_day(day: date):
    """Return one civil day of measured flows, filed the way production files them."""
    from .synthetic import empty_day

    record = empty_day(day)
    stored = 30.0
    for index in range(record.interval_count):
        imported = 0.5 if index < 8 else 0.0
        exported = 0.4 if 20 <= index < 28 else 0.0
        if imported:
            stored += 2.0
        elif exported:
            stored -= 2.0
        record.record_interval(
            index,
            measured_kwh=0.15,
            ev_kwh=None,
            ev_expected=False,
            pv_kwh=0.0,
            grid_import_kwh=imported,
            grid_export_kwh=exported,
            soc_percent=min(100.0, max(0.0, stored)),
        )
    return record


def _issued_at(day: date):
    """Return a fixed issuance instant for a stored day."""
    from datetime import datetime

    from homeassistant.util import dt as dt_util

    return datetime(day.year, day.month, day.day, 14, 0, tzinfo=dt_util.UTC)
