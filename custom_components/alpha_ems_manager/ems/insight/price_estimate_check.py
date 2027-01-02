"""Estimated market price versus the later published price, per local day.

Diagnostics only. ``check_price_estimates`` reads the plan-input archive (per
quarter: ``market_price`` and ``price_estimated``) and the realised quarter
rows (``grid_net_kwh``: positive is import, negative export, None missing).
Per quarter the earliest archive record that flagged it estimated gives the
estimate and the latest record that flagged it published (0) and is newer than
that estimate gives the published price. Quarters without a later published
price are excluded from the bias and counted, never treated as published.
Import kWh counts only ``grid_net_kwh > 0`` on quarters ever flagged estimated;
realised grid use, never a sum of planned battery kWh. Pure, no IO, never
raises on odd input; the result is JSON-safe.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from .plan_inputs import row_value

MAX_DAYS = 14
_DECIMALS = 6


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), _DECIMALS) if values else None


def _record_quarters(record: Any) -> list[tuple[datetime, float | None, Any]]:
    """``(quarter_start_utc, market_price, flag)`` per row of one record."""
    if not isinstance(record, Mapping):
        return []
    start = _parse(record.get("start"))
    step_h = _num(record.get("step_h"))
    rows = record.get("rows")
    cols = record.get("columns")
    if (
        start is None
        or step_h is None
        or step_h <= 0
        or not isinstance(rows, Sequence)
        or not isinstance(cols, (list, tuple))
        or "price_estimated" not in cols
        or "market_price" not in cols
    ):
        return []
    out = []
    for i, row in enumerate(rows):
        if not isinstance(row, (list, tuple)):
            continue
        at = (start + timedelta(hours=step_h * i)).astimezone(UTC)
        out.append(
            (
                at,
                _num(row_value(record, row, "market_price")),
                row_value(record, row, "price_estimated"),
            )
        )
    return out


def check_price_estimates(
    records: Sequence[Any],
    quarter_rows: Sequence[Any],
    now: datetime,
    tz: tzinfo = UTC,
    max_days: int = MAX_DAYS,
) -> dict[str, Any]:
    """Per local day: estimate versus later published price and import kWh.

    Keys: ``days`` (rows returned, at most ``max_days``), ``mean_bias_eur_kwh``
    (estimate minus published over all compared quarters), ``estimated_quarters``,
    ``grid_import_kwh_on_estimated``, ``reason`` and ``rows``. Unknown figures
    are None with a ``reason``.
    """
    result: dict[str, Any] = {
        "days": 0,
        "mean_bias_eur_kwh": None,
        "estimated_quarters": 0,
        "grid_import_kwh_on_estimated": None,
        "reason": None,
        "rows": [],
    }
    try:
        return _check(result, records, quarter_rows, now, tz, max_days)
    except Exception:
        result["reason"] = "not_computed"
        return result


def _check(
    result: dict[str, Any],
    records: Sequence[Any],
    quarter_rows: Sequence[Any],
    now: datetime,
    tz: tzinfo,
    max_days: int,
) -> dict[str, Any]:
    now_utc = now.astimezone(UTC)
    # quarter -> (record time, price) of the earliest estimated / latest published.
    est: dict[datetime, tuple[datetime, float | None]] = {}
    pub: dict[datetime, tuple[datetime, float]] = {}
    seen_v1 = False
    usable = 0
    for record in records or ():
        quarters = _record_quarters(record)
        if not quarters:
            if isinstance(record, Mapping) and record.get("columns") is None:
                seen_v1 = True
            continue
        usable += 1
        made = _parse(record.get("t")) or _parse(record.get("start"))
        if made is None:
            continue
        for at, price, flag in quarters:
            if at >= now_utc:
                continue
            if flag == 1:
                if at not in est or made < est[at][0]:
                    est[at] = (made, price)
            elif (
                flag == 0 and price is not None and (at not in pub or made > pub[at][0])
            ):
                pub[at] = (made, price)
    if not usable:
        result["reason"] = "plan_input_v1" if seen_v1 else "no_plan_input_record"
        return result
    if not est:
        result["reason"] = "no_estimated_quarters"
        return result

    net: dict[datetime, Any] = {}
    for row in quarter_rows or ():
        if isinstance(row, Mapping):
            at = _parse(row.get("quarter_start"))
            if at is not None:
                net[at.astimezone(UTC)] = row.get("grid_net_kwh")

    days: dict[str, dict[str, Any]] = {}
    for at in sorted(est):
        made, est_price = est[at]
        day = days.setdefault(
            at.astimezone(tz).date().isoformat(),
            {
                "date": at.astimezone(tz).date().isoformat(),
                "estimated_quarters": 0,
                "compared_quarters": 0,
                "unpublished_quarters": 0,
                "diffs": [],
                "est": [],
                "pub": [],
                "import": 0.0,
                "missing_net": 0,
            },
        )
        day["estimated_quarters"] += 1
        published = pub.get(at)
        if est_price is None or published is None or published[0] <= made:
            day["unpublished_quarters"] += 1
        else:
            day["compared_quarters"] += 1
            day["est"].append(est_price)
            day["pub"].append(published[1])
            day["diffs"].append(est_price - published[1])
        value = _num(net.get(at)) if at in net else None
        if value is None:
            day["missing_net"] += 1
        elif value > 0:
            day["import"] += value

    kept = sorted(days)[-max(0, int(max_days)) :]
    rows = []
    all_diffs: list[float] = []
    total_import = 0.0
    total_estimated = 0
    for key in kept:
        d = days[key]
        all_diffs.extend(d["diffs"])
        total_import += d["import"]
        total_estimated += d["estimated_quarters"]
        bias = _mean(d["diffs"])
        rows.append(
            {
                "date": d["date"],
                "estimated_quarters": d["estimated_quarters"],
                "compared_quarters": d["compared_quarters"],
                "unpublished_quarters": d["unpublished_quarters"],
                "mean_estimated_eur_kwh": _mean(d["est"]),
                "mean_published_eur_kwh": _mean(d["pub"]),
                "mean_bias_eur_kwh": bias,
                "grid_import_kwh_on_estimated": round(d["import"], 4),
                "missing_net": d["missing_net"],
                "reason": None if bias is not None else "no_later_published_price",
            }
        )
    result.update(
        days=len(rows),
        mean_bias_eur_kwh=_mean(all_diffs),
        estimated_quarters=total_estimated,
        grid_import_kwh_on_estimated=round(total_import, 4) if rows else None,
        reason=None if all_diffs else "no_later_published_price",
        rows=rows,
    )
    return result
