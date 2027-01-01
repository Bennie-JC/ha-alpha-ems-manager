"""Six separated finance figures per day, month and year (pure, read-only).

Everything is derived from the stored ``FinanceDay`` rows; nothing is
recomputed from the plan and nothing feeds back into it. Each figure is
``{value, unit: "EUR", basis, reason}``. A figure is summed only over days
where all its inputs are present; when no day can give it the value is
``None`` (never 0) and ``reason`` names the missing input of that figure only.
Every left-out day gets one code of ``SIX_GAP_REASONS`` (counted in
``gap_reasons``); ``missing_first`` / ``missing_last`` are the first and last
left-out day. ``net_result_eur`` is rebuilt read-only from its three stored
parts when absent (``reconstructed_days``); no other value is ever invented.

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

Two informational figures are added next to the six:

* ``feed_in_revenue_eur``: ``export_revenue_eur``, the metered export revenue
  of the sealed day (``None`` with a reason on rows sealed without it).
* ``battery_loss_eur``: ``conversion_loss_eur + battery_standby_eur +
  wear_eur``, each component ``None``-aware (a missing component sets
  ``partial``, it is never a silent 0). ``basis`` is ``informational``.
  ``conversion_loss_eur`` and ``battery_standby_eur`` are INSIDE
  ``cash_saving_eur`` (already in the realised grid flows); ``wear_eur`` is
  OUTSIDE it and is subtracted. Net return = bill saving - wear (+ stored).
  The loss figure overlaps bill saving and must never be subtracted from it
  again: it does not change ``net_return_eur``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from .correction_overlay import Overlay, overlay_finance_day
from .day_history import REASON_RECONSTRUCTED, FinanceDay, reconstruct_net_result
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
_FIGURES["feed_in_revenue_eur"] = (
    ("export_revenue_eur",),
    lambda r: r,
    "export_revenue_eur: metered export revenue of the sealed day (informational, "
    "already inside cash_saving_eur)",
)
LOSS_BASIS = "informational"
#: component field -> position relative to ``cash_saving_eur``
LOSS_COMPONENTS: dict[str, str] = {
    "conversion_loss_eur": "inside_cash",
    "battery_standby_eur": "inside_cash",
    "wear_eur": "outside_cash",
}
_STORED_BASIS = (
    "stored_value_eur: value of the stored-energy change, reported "
    "separately from net_return_eur"
)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


#: Closed set of reasons a day is left out of a figure (one per left-out day).
#: ``source_missing``: the row says the source sensor was not there;
#: ``measurement_gap``: the source existed but the day has a hole (statistics
#: gap, counter reset, price gap, inconsistent residual);
#: ``field_not_recorded``: the row carries no reason, i.e. it was sealed before
#: the field was written (or the field was withdrawn by a correction).
SIX_GAP_REASONS: tuple[str, ...] = (
    "field_not_recorded",
    "measurement_gap",
    "source_missing",
)
#: Stored ``reasons[field]`` text -> gap code; anything else is not recorded.
_GAP_OF_STORED_REASON: dict[str, str] = {
    "no_sensor": "source_missing",
    "statistics_gap": "measurement_gap",
    "counter_reset": "measurement_gap",
    "price_gap": "measurement_gap",
    "residual_inconsistent": "measurement_gap",
}


assert set(_GAP_OF_STORED_REASON.values()) <= set(SIX_GAP_REASONS)


def field_gap_counts(days: Sequence[FinanceDay]) -> dict[str, dict[str, int]]:
    """Per figure and input field: how many of ``days`` miss that field.

    Read-only diagnostic view over the same rows ``_figure`` reads (fields read
    through ``_num``). Used to explain a low ``days_used`` per input.
    """
    return {
        name: {
            f: sum(1 for d in days if _num(getattr(d, f, None)) is None) for f in fields
        }
        for name, (fields, _fn, _basis) in _FIGURES.items()
    }


def gap_reason(day: FinanceDay, missing_fields: Sequence[str]) -> str:
    """The closed gap code of a left-out day (first missing field decides)."""
    stored = (getattr(day, "reasons", None) or {}).get(missing_fields[0])
    return _GAP_OF_STORED_REASON.get(stored, "field_not_recorded")


def _figure(days: Sequence[FinanceDay], fields: tuple[str, ...], fn, basis: str):
    total = 0.0
    used = 0
    reconstructed = 0
    left_out: list[str] = []
    gap_counts: dict[str, int] = dict.fromkeys(SIX_GAP_REASONS, 0)
    for d in days:
        vals = [_num(getattr(d, f, None)) for f in fields]
        if any(v is None for v in vals):
            missing = [f for f, v in zip(fields, vals, strict=True) if v is None]
            gap_counts[gap_reason(d, missing)] += 1
            if isinstance(d.date, str):
                left_out.append(d.date)
            continue
        total += fn(*vals)
        used += 1
        if any(
            (getattr(d, "reasons", None) or {}).get(f) == REASON_RECONSTRUCTED
            for f in fields
        ):
            reconstructed += 1
    gaps = {
        "missing_first": min(left_out) if left_out else None,
        "missing_last": max(left_out) if left_out else None,
        "gap_reasons": gap_counts,
        "reconstructed_days": reconstructed,
    }
    if not used:
        return {
            "value": None,
            "unit": UNIT,
            "basis": basis,
            "reason": "missing input: " + ", ".join(fields),
            "days_used": 0,
            **gaps,
        }
    return {
        "value": round(total, 6),
        "unit": UNIT,
        "basis": basis,
        "reason": None,
        "days_used": used,
        **gaps,
    }


def battery_loss_figure(days: Sequence[FinanceDay]) -> dict[str, Any]:
    """Informational loss: conversion + standby + wear, with its components.

    Each component is summed over the days that have it; ``partial`` is true when
    any day lacks any component. Never subtracted from ``cash_saving_eur``.
    """
    totals: dict[str, float] = {}
    used: dict[str, int] = dict.fromkeys(LOSS_COMPONENTS, 0)
    partial = False
    for d in days:
        for f in LOSS_COMPONENTS:
            v = _num(getattr(d, f, None))
            if v is None:
                partial = True
                continue
            totals[f] = totals.get(f, 0.0) + v
            used[f] += 1
    components = {
        f: {
            "value": round(totals[f], 6) if f in totals else None,
            "position": pos,
            "days_used": used[f],
        }
        for f, pos in LOSS_COMPONENTS.items()
    }
    basis = (
        "informational: conversion_loss_eur + battery_standby_eur + wear_eur; "
        "conversion and standby are inside cash_saving_eur, wear is outside it; "
        "not a deduction from net return"
    )
    out: dict[str, Any] = {
        "unit": UNIT,
        "basis": LOSS_BASIS,
        "basis_text": basis,
        "components": components,
        "partial": partial,
    }
    if not totals:
        out.update(
            value=None,
            reason="missing input: " + ", ".join(LOSS_COMPONENTS),
            days_used=0,
        )
        return out
    out.update(
        value=round(sum(totals.values()), 6),
        reason=None,
        days_used=max(used.values()),
    )
    return out


def _block(days: Sequence[FinanceDay]) -> dict[str, Any]:
    block: dict[str, Any] = {"days": len(days)}
    for name, (fields, fn, basis) in _FIGURES.items():
        block[name] = _figure(days, fields, fn, basis)
    block["battery_loss_eur"] = battery_loss_figure(days)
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


def _empty(reason: str) -> dict[str, Any]:
    return {"value": None, "reason": reason}


def _prev_month(d: date) -> tuple[int, int]:
    return (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)


def six_figures(
    days: Sequence[FinanceDay],
    regime_of: Callable[[date], str],
    today: date | None = None,
    overlay: Overlay | None = None,
) -> dict[str, Any]:
    """Return the scopes, each with one block per regime.

    Every period follows ``today`` (the caller's local date): ``day``, ``month``
    and ``year`` are today's day, calendar month and year; ``yesterday`` is the
    real previous calendar day, ``last_month`` and ``last_year`` the real
    previous calendar month and year; ``lifetime`` is every dated day. A scope
    without any sealed day is ``None`` with a ``reason`` (never 0). Without
    ``today`` (legacy callers) the newest sealed day stands in for it.
    ``regime_of`` is required: the
    caller passes ``ems_runtime.missed.regime_of`` (insight modules import
    nothing outside the insight package).

    ``overlay`` is the correction overlay: the dashboard figures read each day
    through it (a withdrawn field never counts); raw rows are untouched.
    """
    dated: list[tuple[date, FinanceDay]] = []
    for d in days:
        try:
            dated.append(
                (
                    date.fromisoformat(d.date),
                    overlay_finance_day(reconstruct_net_result(d), overlay),
                )
            )
        except (TypeError, ValueError):
            continue
    names = (
        "day",
        "month",
        "year",
        "yesterday",
        "last_month",
        "last_year",
        "lifetime",
    )
    if not dated:
        empty = _empty("no dated sealed day")
        return {**dict.fromkeys(names, empty), "unit": UNIT}
    newest = today if today is not None else max(p for p, _ in dated)
    previous = date.fromordinal(newest.toordinal() - 1)
    last_month = _prev_month(newest)
    periods: dict[str, tuple[Callable[[date], bool], str]] = {
        "day": (lambda p: p == newest, "no sealed day yet"),
        "month": (
            lambda p: (p.year, p.month) == (newest.year, newest.month),
            "no sealed day this month",
        ),
        "year": (lambda p: p.year == newest.year, "no sealed day this year"),
        "yesterday": (lambda p: p == previous, "no sealed day yesterday"),
        "last_month": (
            lambda p: (p.year, p.month) == last_month,
            "no sealed day last month",
        ),
        "last_year": (lambda p: p.year == newest.year - 1, "no sealed day last year"),
        "lifetime": (lambda p: True, "no sealed day"),
    }
    out: dict[str, Any] = {"unit": UNIT}
    for name in names:
        match, reason = periods[name]
        picked = [x for x in dated if match(x[0])]
        out[name] = _scope(picked, regime_of) if picked else _empty(reason)
    return out
