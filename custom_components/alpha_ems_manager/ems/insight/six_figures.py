"""Six separated finance figures per day, month and year (pure, read-only).

Everything is derived from the stored ``FinanceDay`` rows; nothing is
recomputed from the plan and nothing feeds back into it. Each figure is
``{value, unit: "EUR", basis, reason}``. A figure is summed only over days
where all its inputs are present; when no day can give it the value is
``None`` (never 0) and ``reason`` names the missing input of that figure only.

===================== =============================================== ========
figure                formula (``FinanceDay`` fields)                 basis
===================== =============================================== ========
bill_saving_eur       ``cash_saving_eur``                             cash
wear_cost_eur         ``wear_eur``                                    cost
net_return_eur        ``cash_saving_eur - wear_eur``                  cash-wear
solar_benefit_eur     ``cost_no_solar_no_battery_eur -                cash
                      cost_without_battery_eur``
battery_benefit_eur   ``net_result_eur`` (cash saving - wear +        net return
                      stored value)
ems_extra_eur         ``plain_self_consumption_cost_eur -             net return
                      actual_net_cost_eur``
===================== =============================================== ========

Signs: a positive figure is a gain, except ``wear_cost_eur`` (a cost, positive
number). ``stored_value_eur`` is reported next to the figures, never inside
``net_return_eur``. Figure 4 is on the cash basis, figure 6 on the net-return
basis (both costs there are the negative of a net return), so they are not
comparable with each other. A month or year holding days of two tariff regimes
is reported per regime, never as one mixed sum.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from .day_history import FinanceDay
from .return_levels import regime_for_day

UNIT = "EUR"

#: name -> (input fields, combine, basis text)
_FIGURES: dict[str, tuple[tuple[str, ...], Callable[..., float], str]] = {
    "bill_saving_eur": (
        ("cash_saving_eur",),
        lambda c: c,
        "cash_saving_eur: import saving plus export gain, metered, without "
        "wear or stored value",
    ),
    "wear_cost_eur": (
        ("wear_eur",),
        lambda w: w,
        "wear_eur: battery wear booked for the day (a cost, positive number)",
    ),
    "net_return_eur": (
        ("cash_saving_eur", "wear_eur"),
        lambda c, w: c - w,
        "cash_saving_eur - wear_eur; the stored-value change is reported "
        "separately in stored_value_eur, never inside this figure",
    ),
    "solar_benefit_eur": (
        ("cost_no_solar_no_battery_eur", "cost_without_battery_eur"),
        lambda a, b: a - b,
        "cost_no_solar_no_battery_eur - cost_without_battery_eur (cash on the "
        "AC load, cash basis)",
    ),
    "battery_benefit_eur": (
        ("net_result_eur",),
        lambda n: n,
        "net_result_eur: cash_saving_eur - wear_eur + stored_value_eur (net of "
        "wear, includes the stored-energy change)",
    ),
    "ems_extra_eur": (
        ("plain_self_consumption_cost_eur", "actual_net_cost_eur"),
        lambda p, a: p - a,
        "plain_self_consumption_cost_eur - actual_net_cost_eur (net-return "
        "basis: both are the negative of a net return)",
    ),
}
_STORED_BASIS = (
    "stored_value_eur: value of the stored-energy change, reported "
    "separately from net_return_eur"
)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _figure(days: Sequence[FinanceDay], fields: tuple[str, ...], fn, basis: str):
    total = 0.0
    used = 0
    for d in days:
        vals = [_num(getattr(d, f, None)) for f in fields]
        if any(v is None for v in vals):
            continue
        total += fn(*vals)
        used += 1
    if not used:
        return {
            "value": None,
            "unit": UNIT,
            "basis": basis,
            "reason": "missing input: " + ", ".join(fields),
            "days_used": 0,
        }
    return {
        "value": round(total, 6),
        "unit": UNIT,
        "basis": basis,
        "reason": None,
        "days_used": used,
    }


def _block(days: Sequence[FinanceDay]) -> dict[str, Any]:
    block: dict[str, Any] = {"days": len(days)}
    for name, (fields, fn, basis) in _FIGURES.items():
        block[name] = _figure(days, fields, fn, basis)
    block["stored_value_eur"] = _figure(
        days, ("stored_value_eur",), lambda s: s, _STORED_BASIS
    )
    return block


def _scope(
    days: list[tuple[date, FinanceDay]], regime_of: Callable[[date], str]
) -> dict[str, Any]:
    by_regime: dict[str, list[FinanceDay]] = {}
    for parsed, day in days:
        by_regime.setdefault(regime_for_day(day, parsed, regime_of), []).append(day)
    return {
        "from": min(p for p, _ in days).isoformat(),
        "to": max(p for p, _ in days).isoformat(),
        "by_regime": {r: _block(v) for r, v in sorted(by_regime.items())},
    }


def six_figures(
    days: Sequence[FinanceDay],
    regime_of: Callable[[date], str] | None = None,
) -> dict[str, Any]:
    """Return ``{day, month, year}`` scopes, each with one block per regime.

    ``day`` is the newest dated day; ``month`` and ``year`` are the calendar
    month and year of that day (up to it). Without any dated day every scope
    is ``None`` with a ``reason``.
    """
    if regime_of is None:
        from ...ems_runtime.missed import regime_of as default_regime_of

        regime_of = default_regime_of
    dated: list[tuple[date, FinanceDay]] = []
    for d in days:
        try:
            dated.append((date.fromisoformat(d.date), d))
        except (TypeError, ValueError):
            continue
    if not dated:
        empty = {"value": None, "reason": "no dated sealed day"}
        return {"day": empty, "month": empty, "year": empty, "unit": UNIT}
    newest = max(p for p, _ in dated)
    return {
        "unit": UNIT,
        "day": _scope([x for x in dated if x[0] == newest], regime_of),
        "month": _scope(
            [
                x
                for x in dated
                if (x[0].year, x[0].month) == (newest.year, newest.month)
            ],
            regime_of,
        ),
        "year": _scope([x for x in dated if x[0].year == newest.year], regime_of),
    }
