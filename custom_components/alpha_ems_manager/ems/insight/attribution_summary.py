"""Per-day attribution summary and recurring categories (pure).

``day_summary`` compacts one stored ``attribution`` section (see
``regret_attribution.py``) into category euros, the unknown share and the
number of quarters per category. ``recurring_categories`` mirrors
``recurring_faults``: the window is the last ``RECURRING_WINDOW_DAYS`` calendar
dates ending at the newest day (or the reference date), later days are
ignored, and a category with a positive amount on at least
``RECURRING_MIN_DAYS`` days is ``flagged``.

Only ``forecast_load``, ``forecast_pv``, ``price``, ``non_executable`` and
``execution`` can be flagged: the planner or the operator can act on them.
``non_executable`` stays unflagged while its value is not computed
(``no_signal``). ``unknown`` and ``model`` are reported but never flagged:
there is nothing the system can act on. A day without a computed attribution
is UNKNOWN (``days_unknown``), never 0 EUR; so is a day whose ``unknown`` share
is above 50% of its regret.

``annualised_eur`` is an EXTRAPOLATION of the window mean (mean EUR per day
with the category times 365), not a measured yearly figure.

No I/O, no Home Assistant imports. Never raises.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from .recurring_faults import DAYS_PER_YEAR, RECURRING_MIN_DAYS, RECURRING_WINDOW_DAYS
from .regret_attribution import (
    CAT_EXECUTION,
    CAT_FORECAST_LOAD,
    CAT_FORECAST_PV,
    CAT_NON_EXECUTABLE,
    CAT_PRICE,
    CAT_UNKNOWN,
    CATEGORIES,
    REASON_NO_LADDER,
    SPLIT_COMPUTED,
)

FLAGGABLE_CATEGORIES = (
    CAT_FORECAST_LOAD,
    CAT_FORECAST_PV,
    CAT_PRICE,
    CAT_NON_EXECUTABLE,
    CAT_EXECUTION,
)
#: A day is unknown when ``unknown`` is above this share of its regret.
UNKNOWN_SHARE_LIMIT = 0.5
STATUS_COMPUTED = "computed"
STATUS_UNAVAILABLE = "unavailable"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _value(cat: Any) -> float | None:
    """The euros of one stored category, ``None`` when not computed."""
    return _num(cat.get("value")) if isinstance(cat, Mapping) else None


def day_summary(section: Any, day: str | None = None) -> dict[str, Any]:
    """Compact summary of one ``attribution`` section.

    ``categories`` holds euros per category (``None`` = not computed, never 0),
    ``quarters`` the number of quarters with a non-zero amount per category.
    """
    out: dict[str, Any] = {
        "date": day,
        "status": STATUS_UNAVAILABLE,
        "reason": REASON_NO_LADDER,
        "regret_eur": None,
        "categories": dict.fromkeys(CATEGORIES),
        "quarters": dict.fromkeys(CATEGORIES, 0),
        "unknown_share": None,
    }
    if not isinstance(section, Mapping):
        return out
    reason = section.get("reason")
    out["reason"] = None if reason is None else str(reason)
    cats = section.get("categories")
    if section.get("split") != SPLIT_COMPUTED or not isinstance(cats, Mapping):
        if out["reason"] is None:
            out["reason"] = REASON_NO_LADDER
        return out
    values = {c: _value(cats.get(c)) for c in CATEGORIES}
    total = round(sum(v for v in values.values() if v is not None), 6)
    out.update(status=STATUS_COMPUTED, categories=values, regret_eur=total)
    if total > 0 and values[CAT_UNKNOWN] is not None:
        out["unknown_share"] = round(values[CAT_UNKNOWN] / total, 6)
    quarters = section.get("quarters")
    if isinstance(quarters, Mapping):
        for row in quarters.values():
            if not isinstance(row, Mapping):
                continue
            for cat in CATEGORIES:
                v = _num(row.get(cat))
                if v is not None and v != 0:
                    out["quarters"][cat] += 1
    return out


def _block(reason: str | None, **extra: Any) -> dict[str, Any]:
    block: dict[str, Any] = {
        "window_days": RECURRING_WINDOW_DAYS,
        "min_days": RECURRING_MIN_DAYS,
        "days_in_window": 0,
        "days_unknown": 0,
        "categories": [],
        "reason": reason,
    }
    block.update(extra)
    return block


def _date(summary: Any) -> date | None:
    try:
        return date.fromisoformat(str(summary.get("date")))
    except (AttributeError, TypeError, ValueError):
        return None


def _is_unknown(summary: Mapping[str, Any]) -> bool:
    if summary.get("status") != STATUS_COMPUTED:
        return True
    share = _num(summary.get("unknown_share"))
    return share is not None and share > UNKNOWN_SHARE_LIMIT


def recurring_categories(
    day_summaries: Iterable[Mapping[str, Any]], reference_date: date | None = None
) -> dict[str, Any]:
    """Per flaggable category: days with it, total, mean, annualised and flag.

    ``reference_date`` defaults to the newest day; later days are ignored.
    """
    dated: dict[date, Mapping[str, Any]] = {}
    for s in day_summaries:
        parsed = _date(s)
        if parsed is not None and (reference_date is None or parsed <= reference_date):
            dated[parsed] = s
    if not dated:
        return _block("no attribution days stored yet")
    start = max(dated) - timedelta(days=RECURRING_WINDOW_DAYS - 1)
    window = [v for k, v in sorted(dated.items()) if k >= start]
    categories: list[dict[str, Any]] = []
    for code in FLAGGABLE_CATEGORIES:
        values = []
        for s in window:
            cats = s.get("categories")
            v = _num(cats.get(code)) if isinstance(cats, Mapping) else None
            if v is not None and v > 0 and s.get("status") == STATUS_COMPUTED:
                values.append(v)
        if not values:
            continue
        mean = sum(values) / len(values)
        categories.append(
            {
                "category": code,
                "days_with_category": len(values),
                "total_eur": round(sum(values), 2),
                "mean_eur_per_day": round(mean, 2),
                "annualised_eur": round(mean * DAYS_PER_YEAR, 2),
                "flagged": len(values) >= RECURRING_MIN_DAYS,
            }
        )
    return _block(
        None if categories else "no attribution category in the window",
        days_in_window=len(window),
        days_unknown=sum(1 for s in window if _is_unknown(s)),
        categories=categories,
    )
