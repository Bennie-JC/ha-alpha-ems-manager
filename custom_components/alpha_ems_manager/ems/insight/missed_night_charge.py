"""Value of a missed night charge, read from the LP time series (diagnostics only).

Question answered: had the battery charged more in the cheap night quarters, how
much would that really have saved on the later quarters that import from the grid?
It is not ``ems/insight/missed.py`` (value lost against a perfect-foresight plan,
solved daily); this helper only reads the published ``lp_series_rows``.

Definitions (``eta`` is the round-trip efficiency; AC kWh are per kWh delivered to
the house):

* Night quarter: ``local_hour_of(start)`` >= ``night_hours[0]`` or < ``night_hours[1]``.
  Later quarter: a non-night quarter after the first night quarter.
* Charge capacity of a night quarter, AC kWh:
  ``max(0, charge_kw_limit - max(battery_kw, 0)) * step_h``.
* Headroom cap, DC kWh: ``max_soc_kwh - max(soc_kwh over all rows)``, clipped at 0,
  divided by ``eta`` to get AC (a conservative simplification).
* A later quarter with ``import_kw > 0`` absorbs ``import_kw * step_h`` displaced
  kWh (used once) and needs that divided by ``eta`` in AC charge.
* Greedy match: most expensive later quarter first, filled from the cheapest night
  quarter first, bounded by capacity and headroom. ``missed_kwh_ac`` is the matched
  AC energy.
* Value per matched AC kWh: ``eta * later_import_price - night_import_price``; a
  match with a negative value is skipped. ``value_eur`` is the sum.
* ``naive_top_quarter_eur`` (comparison only): ``missed_kwh_ac`` x (mean of the up
  to 4 highest later import prices - lowest night import price), clipped at 0.
* ``basis``: ``no_rows``, ``no_night_rows``, ``no_later_import`` or ``matched``.

The function is pure: no hass, no IO, no time zone lookup (the caller injects
``local_hour_of``), and it never raises on malformed input.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import Any


def _result(
    basis: str,
    kwh: float = 0.0,
    value: float = 0.0,
    matched: int = 0,
    naive: float = 0.0,
) -> dict[str, Any]:
    return {
        "missed_kwh_ac": kwh,
        "value_eur": value,
        "basis": basis,
        "matched_quarters": matched,
        "naive_top_quarter_eur": naive,
    }


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def missed_night_charge_value(
    rows: Iterable[Any] | None,
    *,
    local_hour_of: Callable[[Any], int | None],
    charge_kw_limit: float,
    max_soc_kwh: float,
    eta: float,
    step_h: float = 0.25,
    night_hours: tuple[int, int] = (22, 7),
) -> dict[str, Any]:
    """Return the avoided price difference of charging more at night (see module)."""
    try:
        return _compute(
            rows, local_hour_of, charge_kw_limit, max_soc_kwh, eta, step_h, night_hours
        )
    except Exception:
        return _result("no_rows")


def _compute(rows, local_hour_of, charge_kw_limit, max_soc_kwh, eta, step_h, night):
    limit, max_soc = _num(charge_kw_limit), _num(max_soc_kwh)
    eta, step_h = _num(eta), _num(step_h)
    if (
        limit is None
        or max_soc is None
        or eta is None
        or step_h is None
        or eta <= 0
        or step_h <= 0
        or rows is None
        or isinstance(rows, str | bytes | dict)
    ):
        return _result("no_rows")
    start_h, end_h = night
    parsed: list[tuple[bool, float, float]] = []  # (is_night, import_kw|cap, price)
    max_soc_seen = None
    first_night = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        soc = _num(row.get("soc_kwh"))
        bat = _num(row.get("battery_kw"))
        imp = _num(row.get("import_kw"))
        price = _num(row.get("import_price"))
        hour = local_hour_of(row.get("start"))
        if (
            soc is None
            or bat is None
            or imp is None
            or price is None
            or isinstance(hour, bool)
            or not isinstance(hour, int)
        ):
            continue
        max_soc_seen = soc if max_soc_seen is None else max(max_soc_seen, soc)
        is_night = hour >= start_h or hour < end_h
        if is_night and first_night is None:
            first_night = len(parsed)
        cap = max(0.0, limit - max(bat, 0.0)) * step_h
        parsed.append((is_night, cap if is_night else imp, price))
    if not parsed or max_soc_seen is None:
        return _result("no_rows")
    if first_night is None:
        return _result("no_night_rows")
    night_q = sorted(
        ([cap, price] for i, (n, cap, price) in enumerate(parsed) if n),
        key=lambda q: q[1],
    )
    later = [(imp, price) for n, imp, price in parsed[first_night:] if not n]
    importing = sorted(
        ((imp, price) for imp, price in later if imp > 0), key=lambda q: -q[1]
    )
    if not importing:
        return _result("no_later_import")
    headroom_ac = max(0.0, max_soc - max_soc_seen) / eta
    total_kwh = total_eur = 0.0
    matched = 0
    for imp, later_price in importing:
        need_ac = imp * step_h / eta
        used = False
        for q in night_q:
            if need_ac <= 1e-12 or headroom_ac <= 1e-12:
                break
            if q[0] <= 1e-12:
                continue
            per_kwh = eta * later_price - q[1]
            if per_kwh < 0:
                break  # later night quarters are dearer still
            take = min(need_ac, q[0], headroom_ac)
            q[0] -= take
            need_ac -= take
            headroom_ac -= take
            total_kwh += take
            total_eur += take * per_kwh
            used = True
        if used:
            matched += 1
    top = sorted((p for _, p in later), reverse=True)[:4]
    naive = 0.0
    if top:
        naive = max(0.0, total_kwh * (sum(top) / len(top) - night_q[0][1]))
    return _result("matched", total_kwh, total_eur, matched, naive)
