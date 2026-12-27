"""Per-period energy totals over the active LP plan series (display only).

One definition of "rest of today", "tomorrow" and "horizon" for the plan
expectation sensors. The input is the list ``sensor._lp_series`` returns (the
rows ``lp_series_rows`` builds, with the hold/self_consume/financial-cap display
adjustments) plus the ``LpPlanView`` for the modelled-price flags. Nothing here
changes the plan.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, tzinfo
from typing import Any, Final

PERIODS: Final = ("rest_of_today", "tomorrow", "horizon")
#: Rows after tomorrow: ``rest_of_today + tomorrow + after_tomorrow == horizon``.
EXTRA_PERIODS: Final = ("after_tomorrow",)
QUANTITIES: Final = ("pv", "house", "charge", "discharge", "import", "export")


def _start(row: Mapping[str, Any]) -> datetime | None:
    raw = row.get("start")
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo is not None else None


def _step_hours(starts: Sequence[datetime | None], k: int, fallback: float) -> float:
    """Length of row ``k`` in hours: gap to the next start, else to the previous."""
    for a, b in ((k, k + 1), (k - 1, k)):
        if a >= 0 and b < len(starts) and starts[a] and starts[b]:
            hours = (starts[b] - starts[a]).total_seconds() / 3600.0
            if hours > 0:
                return hours
    return fallback


def _zero() -> dict[str, float]:
    return dict.fromkeys(QUANTITIES, 0.0)


def period_totals(
    view: Any, rows: Sequence[Mapping[str, Any]], tz: tzinfo, now: datetime
) -> dict[str, Any]:
    """Return kWh per period and quantity, plus horizon bounds and price origin.

    ``rest_of_today`` holds the rows that end after ``now`` (the quarter that
    contains ``now`` counts) and start on today's local date; ``tomorrow`` the
    rows on the next local date; ``after_tomorrow`` the later rows (the
    48 h horizon runs past tomorrow); ``horizon`` all rows. Charge is
    ``max(battery_kw, 0)``, discharge ``max(-battery_kw, 0)``; kWh is kW times
    the step length read from consecutive ``start`` values.
    """
    totals = {p: _zero() for p in (*PERIODS, *EXTRA_PERIODS)}
    local_now = now.astimezone(tz)
    today = local_now.date()
    tomorrow = today + timedelta(days=1)
    fallback_h = float(getattr(view, "step_h", 0.25) or 0.25)
    starts = [_start(r) for r in rows]
    modelled = tuple(getattr(view, "modelled_price", ()) or ())
    estimated_from: str | None = None
    for k, row in enumerate(rows):
        start = starts[k]
        if start is None:
            continue
        hours = _step_hours(starts, k, fallback_h)
        if estimated_from is None and k < len(modelled) and modelled[k]:
            estimated_from = row.get("start")
        battery = float(row.get("battery_kw") or 0.0)
        kwh = {
            "pv": float(row.get("pv_kw") or 0.0) * hours,
            "house": float(row.get("house_load_kw") or 0.0) * hours,
            "charge": max(battery, 0.0) * hours,
            "discharge": max(-battery, 0.0) * hours,
            "import": float(row.get("import_kw") or 0.0) * hours,
            "export": float(row.get("export_kw") or 0.0) * hours,
        }
        local = start.astimezone(tz)
        names = ["horizon"]
        if local.date() == tomorrow:
            names.append("tomorrow")
        elif local.date() == today and start + timedelta(hours=hours) > now:
            names.append("rest_of_today")
        elif local.date() > tomorrow:
            names.append("after_tomorrow")
        for name in names:
            for quantity, value in kwh.items():
                totals[name][quantity] += value
    first = next((s for s in starts if s is not None), None)
    last_k = max((k for k, s in enumerate(starts) if s is not None), default=None)
    horizon_end = None
    if last_k is not None and starts[last_k] is not None:
        horizon_end = starts[last_k] + timedelta(
            hours=_step_hours(starts, last_k, fallback_h)
        )
    return {
        "periods": totals,
        "horizon_start": None if first is None else first.isoformat(),
        "horizon_end": None if horizon_end is None else horizon_end.isoformat(),
        "prices_estimated_from": estimated_from,
    }
