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


def _eur(row: Mapping[str, Any], key: str) -> float:
    try:
        return float(row.get(key) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def period_costs(
    view: Any,
    rows: Sequence[Mapping[str, Any]],
    tz: tzinfo,
    now: datetime,
    *,
    wear_eur_per_dc_kwh: float = 0.0,
    eta_discharge: float = 1.0,
) -> dict[str, dict[str, float]]:
    """EUR per period over the same rows and periods as ``period_totals``.

    ``import_eur`` is import kWh x the row's all-in import price (a cost),
    ``export_eur`` is minus export kWh x the row's export price (a revenue, so
    negative), ``energy_eur`` their sum (the energy bill). ``wear_eur`` is
    ``wear_eur_per_dc_kwh * discharge_kWh / eta_discharge`` summed over the
    period's rows, the formula of the planner's ledger; it is kept out of
    ``energy_eur``. The terminal value of the plan is a single end-of-horizon
    number and is not a per-row quantity. Same signs as ``ObjectiveBreakdown``:
    horizon ``import_eur + export_eur + wear_eur`` is ``plan_net_cost_eur``.
    """
    eta = eta_discharge if eta_discharge > 0 else 1.0
    out = {
        p: dict.fromkeys(("import_eur", "export_eur", "energy_eur", "wear_eur"), 0.0)
        for p in (*PERIODS, *EXTRA_PERIODS)
    }
    local_now = now.astimezone(tz)
    today = local_now.date()
    tomorrow = today + timedelta(days=1)
    fallback_h = float(getattr(view, "step_h", 0.25) or 0.25)
    starts = [_start(r) for r in rows]
    for k, row in enumerate(rows):
        start = starts[k]
        if start is None:
            continue
        hours = _step_hours(starts, k, fallback_h)
        imp = _eur(row, "import_kw") * hours * _eur(row, "import_price")
        exp = -_eur(row, "export_kw") * hours * _eur(row, "export_price")
        discharge = max(-_eur(row, "battery_kw"), 0.0) * hours
        wear = wear_eur_per_dc_kwh * discharge / eta
        local = start.astimezone(tz)
        names = ["horizon"]
        if local.date() == tomorrow:
            names.append("tomorrow")
        elif local.date() == today and start + timedelta(hours=hours) > now:
            names.append("rest_of_today")
        elif local.date() > tomorrow:
            names.append("after_tomorrow")
        for name in names:
            bucket = out[name]
            bucket["import_eur"] += imp
            bucket["export_eur"] += exp
            bucket["energy_eur"] += imp + exp
            bucket["wear_eur"] += wear
    return out
