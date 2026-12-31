"""Performance KPIs over 7, 14 and 30 closed days from finance rows (pure).

Read-only: nothing is stored or written. Only closed days are used (the day
``today`` and later are ignored). Rows are compared on equal assumptions: the
reference day is the newest closed day of the window that carries
``wear_rate_eur_per_dc_kwh``, ``stored_value_rate_eur_kwh`` and
``efficiency_source``; a day whose three values differ from it, or that lacks
one, is excluded and counted in ``excluded_days``. The reserve is not stored in
the row and is not part of the comparison.

A KPI is ``known`` only with at least ``PERFORMANCE_MIN_DAYS`` usable days. A
missing field is never read as zero.

The PV forecast-error KPIs read the champion error trend over the same closed
days; the load bias and WAPE KPIs come from the forecast history with the
shared pooled definition and carry its name. Neither depends on the finance
assumptions.
``forecast_regret_share`` uses the equal-assumption rows. A day without an
actual sum (old shape) or a row without ``missed_forecast_eur`` is not counted.

``settled_holds`` (per window, next to ``kpis``) sums the settled hold decisions
of the stored decision rows: ``count`` and ``total_eur`` (sum of
``settlement_eur``). Only holds with a settlement value count, only days that
carry one are used (never read as 0 EUR), and with fewer than
``PERFORMANCE_MIN_DAYS`` such days the value is ``None`` with a reason. This
block does not depend on the finance assumptions.

``cycles`` (per window, next to ``kpis``) reads the cycle fields of the finance
rows: ``count``, ``total_net_yield_eur`` and ``average_net_yield_eur`` (total
over the count). Days without cycle data are not used; with fewer than
``PERFORMANCE_MIN_DAYS`` such days the value is ``None`` with a reason. A
window with unsettled cycles keeps the count and gives the yield figures
``None`` (``yield_reason``). It does not depend on the finance assumptions.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from ..ev.plan_compare import compare_session, session_actual_cost
from ..forecast.error_trend import PV_CORRECTION_ID, ErrorTrend
from ..forecast.load_metric import (
    LOAD_BIAS_DEFINITION_NAME,
    pooled_bias_pct,
    window_stats,
)
from .correction_overlay import Overlay, overlay_finance_day
from .day_history import BACKFILL_PREFIX, FinanceDay
from .hold_settlement import decode_settlement
from .recurring_faults import recurring_faults

PERFORMANCE_WINDOWS = (7, 14, 30)
PERFORMANCE_MIN_DAYS = 3
ASSUMPTION_FIELDS = ("efficiency_source", "wear_cpy_known")
# Informational only: counted as missing, never compared between days.
INFO_FIELDS = ("wear_rate_eur_per_dc_kwh", "stored_value_rate_eur_kwh")

FINANCE_KPIS = (
    "regret_eur_per_day",
    "net_saving_after_wear_eur",
    "execution_regret_eur_per_day",
    "recurring_cause",
)
FORECAST_KPIS = (
    "load_bias_pct",
    "load_wape_pct",
    "pv_bias_pct",
    "pv_wape_pct",
    "forecast_regret_share",
    "plan_execution_deviation",
)
_CHAMPIONS = (("pv", PV_CORRECTION_ID),)

RecurringFn = Callable[..., dict[str, Any]]

#: KPI name -> (``compare_session`` metric, key of its value). Means of the
#: delta (actual minus planned) over the compared sessions of a window.
EV_SESSION_KPIS = {
    "kwh_delta_mean": ("kwh", "delta"),
    "max_kw_delta_mean": ("max_kw", "delta"),
    "cost_eur_delta_mean": ("cost_eur", "delta"),
    "kwh_per_pct_delta_mean": ("kwh_per_pct", "delta"),
    "kwh_per_pct_delta_pct_mean": ("kwh_per_pct", "delta_pct"),
}


def _kpi(value: Any, n_days: int, reason: str | None) -> dict[str, Any]:
    known = reason is None
    return {
        "value": value if known else None,
        "n_days": n_days,
        "status": "known" if known else "unknown",
        "reason": reason,
    }


def _unknown(reason: str, n_days: int = 0) -> dict[str, Any]:
    return _kpi(None, n_days, reason)


def _comparable(field: str, value: Any) -> Any:
    """The value compared between days: a backfill label counts as its source."""
    if (
        field == "efficiency_source"
        and isinstance(value, str)
        and value.startswith(BACKFILL_PREFIX)
    ):
        return value[len(BACKFILL_PREFIX) :]
    return value


def _is_backfilled(day: FinanceDay) -> bool:
    source = getattr(day, "efficiency_source", None)
    return isinstance(source, str) and source.startswith(BACKFILL_PREFIX)


def _assumptions(day: FinanceDay) -> tuple[Any, ...] | None:
    values = tuple(_comparable(f, getattr(day, f, None)) for f in ASSUMPTION_FIELDS)
    return None if any(v is None for v in values) else values


def _mean(values: list[float], reason_if_short: str) -> dict[str, Any]:
    if len(values) < PERFORMANCE_MIN_DAYS:
        return _unknown(reason_if_short, len(values))
    return _kpi(round(sum(values) / len(values), 4), len(values), None)


def _bias_kpi(days: list[tuple[Any, ...]]) -> dict[str, Any]:
    """Sample-weighted mean of the days' bias (percent)."""
    usable = [(n, bias) for _d, n, _a, bias, _s, _an in days if bias is not None]
    if not usable:
        return _unknown("not_recorded")
    if len(usable) < PERFORMANCE_MIN_DAYS:
        return _unknown("insufficient_days", len(usable))
    total = sum(n for n, _ in usable)
    return _kpi(round(sum(n * b for n, b in usable) / total, 4), len(usable), None)


def _wape_kpi(days: list[tuple[Any, ...]]) -> dict[str, Any]:
    """100 x sum(abs error) / sum(actual) over days whose samples all had an actual."""
    if any(0 < an < n for _d, n, _a, _b, _s, an in days):
        return _unknown("mixed_actuals")
    full = [(a, s) for _d, n, a, _b, s, an in days if an == n]
    if not full:
        return _unknown("not_recorded")
    if len(full) < PERFORMANCE_MIN_DAYS:
        return _unknown("insufficient_days", len(full))
    actual = sum(s for _, s in full)
    if actual <= 0:
        return _unknown("zero_actual", len(full))
    return _kpi(round(100.0 * sum(a for a, _ in full) / actual, 4), len(full), None)


def _load_kpis(
    history_days: Mapping[date, Mapping[str, Any]] | None, first: date, last: date
) -> dict[str, dict[str, Any]]:
    """Load bias and WAPE from the forecast history, with the shared definition."""
    rows: list[Mapping[str, Any]] = []
    try:
        rows = [
            history_days[d]
            for d in sorted(history_days or {})
            if first <= d <= last and history_days[d]
        ]
    except Exception:
        rows = []
    bias: dict[str, Any]
    wape: dict[str, Any]
    if not rows:
        bias, wape = _unknown("not_recorded"), _unknown("not_recorded")
    else:
        n, wape_percent = window_stats(rows)  # type: ignore[arg-type]
        if n == 0:
            bias, wape = _unknown("not_recorded"), _unknown("not_recorded")
        elif n < PERFORMANCE_MIN_DAYS:
            bias = _unknown("insufficient_days", n)
            wape = _unknown("insufficient_days", n)
        else:
            pooled = pooled_bias_pct(rows)  # type: ignore[arg-type]
            bias = (
                _unknown("zero_actual", n)
                if pooled is None
                else _kpi(round(pooled, 2), n, None)
            )
            wape = (
                _unknown("zero_actual", n)
                if wape_percent is None
                else _kpi(round(wape_percent, 2), n, None)
            )
    bias["definition"] = LOAD_BIAS_DEFINITION_NAME
    wape["definition"] = LOAD_BIAS_DEFINITION_NAME
    return {"load_bias_pct": bias, "load_wape_pct": wape}


def _forecast_error_kpis(
    trend: ErrorTrend | None,
    first: date,
    last: date,
    history_days: Mapping[date, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = dict(_load_kpis(history_days, first, last))
    for quantity, fid in _CHAMPIONS:
        days: list[tuple[Any, ...]] = []
        if trend is not None:
            try:
                days = [
                    t for t in trend.day_errors(quantity, fid) if first <= t[0] <= last
                ]
            except Exception:
                days = []
        out[f"{quantity}_bias_pct"] = _bias_kpi(days)
        out[f"{quantity}_wape_pct"] = _wape_kpi(days)
    return out


def _regret_share(days: list[FinanceDay]) -> dict[str, Any]:
    pairs = [
        (d.missed_forecast_eur, d.missed_eur)
        for d in days
        if d.missed_forecast_eur is not None and d.missed_eur is not None
    ]
    if not pairs:
        return _unknown("not_recorded")
    if len(pairs) < PERFORMANCE_MIN_DAYS:
        return _unknown("insufficient_days", len(pairs))
    total = sum(m for _, m in pairs)
    if total == 0:
        return _unknown("zero_regret", len(pairs))
    return _kpi(round(sum(f for f, _ in pairs) / total, 4), len(pairs), None)


def _settled_holds(
    hold_days: dict[date, list[float]], first: date, last: date
) -> dict[str, Any]:
    """Count and total settled value of the holds on days within the window."""
    values = [v for d, vs in hold_days.items() if first <= d <= last for v in vs]
    n_days = sum(1 for d, vs in hold_days.items() if first <= d <= last and vs)
    if n_days == 0:
        return _unknown("not_recorded")
    if n_days < PERFORMANCE_MIN_DAYS:
        return _unknown("insufficient_days", n_days)
    return _kpi(
        {"count": len(values), "total_eur": round(sum(values), 4)}, n_days, None
    )


def _hold_days(decision_rows: Iterable[Mapping[str, Any]]) -> dict[date, list[float]]:
    """Per day the settlement values of the settled holds (unsettled ones skipped)."""
    out: dict[date, list[float]] = {}
    for row in decision_rows:
        try:
            day = date.fromisoformat(row["date"])
            holds = row.get("holds")
            if not isinstance(holds, (list, tuple)):
                continue
            values = []
            for raw in holds:
                settled = decode_settlement(raw)
                if settled is not None and settled.settlement_eur is not None:
                    values.append(settled.settlement_eur)
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
        if values:
            out[day] = values
    return out


def hold_counts(row: Mapping[str, Any]) -> tuple[list[float], int] | None:
    """Settlement values and the unknown count of one decision row's holds.

    A hold without a settlement value (unsettled, with a reason) is counted as
    unknown, never as 0 EUR. ``None`` for an unreadable row or without holds.
    """
    try:
        day_holds = row.get("holds")
        if not isinstance(day_holds, (list, tuple)) or not day_holds:
            return None
        date.fromisoformat(row["date"])
        values: list[float] = []
        unknown = 0
        for raw in day_holds:
            settled = decode_settlement(raw)
            if settled is not None and settled.settlement_eur is not None:
                values.append(settled.settlement_eur)
            else:
                unknown += 1
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    return values, unknown


def _hold_kpi(
    decision_rows: Iterable[Mapping[str, Any]], first: date, last: date
) -> dict[str, Any]:
    """Mean settlement, holds counted and holds unknown within the window."""
    values: list[float] = []
    unknown = 0
    n_days = 0
    for row in decision_rows:
        counts = hold_counts(row)
        if counts is None or not first <= date.fromisoformat(row["date"]) <= last:
            continue
        n_days += 1
        values.extend(counts[0])
        unknown += counts[1]
    if n_days == 0:
        return _unknown("no_reference_day")
    if not values:
        return _unknown("all_holds_unsettled", n_days)
    return _kpi(
        {
            "mean_eur": round(sum(values) / len(values), 4),
            "holds": len(values),
            "unknown": unknown,
        },
        n_days,
        None,
    )


def _cycle_kpi(rows: dict[date, FinanceDay], first: date, last: date) -> dict[str, Any]:
    """Settled charge cycles in the window: count, total and average net yield.

    Only days that carry cycle data (``cycle_count`` is not ``None``) are used;
    a day without it is never read as zero cycles. A day whose cycles are not
    all settled makes the yield figures unknown (``yield_reason``), the count
    stays known.
    """
    days = [
        d
        for day, d in rows.items()
        if first <= day <= last and d.cycle_count is not None
    ]
    if not days:
        return _unknown("not_recorded")
    if len(days) < PERFORMANCE_MIN_DAYS:
        return _unknown("insufficient_days", len(days))
    count = sum(int(d.cycle_count or 0) for d in days)
    unsettled = any(
        (d.cycle_count or 0) > 0 and d.cycle_net_yield_eur is None for d in days
    )
    total: float | None = None
    average: float | None = None
    reason: str | None = None
    if unsettled:
        reason = "cycles_unsettled"
    else:
        total = round(sum(d.cycle_net_yield_eur or 0.0 for d in days), 4)
        if count:
            average = round(total / count, 4)
        else:
            reason = "no_cycles"
    return _kpi(
        {
            "count": count,
            "total_net_yield_eur": total,
            "average_net_yield_eur": average,
            "yield_reason": reason,
        },
        len(days),
        None,
    )


def _window(
    rows: dict[date, FinanceDay],
    today: date,
    size: int,
    recurring_fn: RecurringFn,
    trend: ErrorTrend | None = None,
    hold_days: dict[date, list[float]] | None = None,
    decision_rows: Iterable[Mapping[str, Any]] = (),
    history_days: Mapping[date, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    block = _finance_window(rows, today, size, recurring_fn, trend, history_days)
    last = today - timedelta(days=1)
    first = today - timedelta(days=size)
    block["settled_holds"] = _settled_holds(hold_days or {}, first, last)
    block["hold_settlement"] = _hold_kpi(decision_rows, first, last)
    block["cycles"] = _cycle_kpi(rows, first, last)
    return block


RESTATED_KPI = "net_saving_after_wear_eur_current"


def _restated_net_kpi(in_window: dict[date, FinanceDay]) -> dict[str, Any]:
    """Net saving after wear restated on the newest day's assumptions (estimate).

    The reference tuple and wear rate are those of the newest day with a
    complete tuple. A day with another ``wear_cpy_known`` but the same
    ``efficiency_source`` is restated linearly in the wear rate:
    ``net + wear - wear * ref_rate / day_rate``. A day with another
    ``efficiency_source`` booked different flows and stays excluded. Stored
    values are never altered; pure and read-only.
    """
    ref_day = next(
        (
            in_window[d]
            for d in sorted(in_window, reverse=True)
            if _assumptions(in_window[d]) is not None
        ),
        None,
    )
    if ref_day is None:
        return _unknown("no_reference_day") | {"estimate": True}
    reference = _assumptions(ref_day) or ()
    ref_rate = ref_day.wear_rate_eur_per_dc_kwh
    info: dict[str, Any] = {
        "estimate": True,
        "tuple": dict(zip(ASSUMPTION_FIELDS, reference, strict=True)),
        "wear_rate_eur_per_dc_kwh": ref_rate,
        "restated_days": 0,
        "excluded": [],
    }
    if not isinstance(ref_rate, (int, float)) or ref_rate <= 0:
        return _unknown("no_reference_wear_rate") | info
    values: list[float] = []
    excluded: dict[str, int] = {}
    restated = 0

    def skip(reason: str) -> None:
        excluded[reason] = excluded.get(reason, 0) + 1

    for d in sorted(in_window):
        r = in_window[d]
        tup = _assumptions(r)
        if tup is None:
            field = next(
                f
                for f in ASSUMPTION_FIELDS
                if _comparable(f, getattr(r, f, None)) is None
            )
            skip(f"missing_{field}")
            continue
        net, wear = r.net_result_eur, r.wear_eur
        if net is None or wear is None:
            skip("missing_net_result_eur" if net is None else "missing_wear_eur")
            continue
        if tup == reference:
            values.append(net)
            continue
        if tup[0] != reference[0]:
            skip("efficiency_source_not_restatable")
            continue
        rate = r.wear_rate_eur_per_dc_kwh
        if not isinstance(rate, (int, float)) or rate <= 0:
            skip("missing_wear_rate_eur_per_dc_kwh")
            continue
        values.append(net + wear - wear * ref_rate / rate)
        restated += 1
    info["restated_days"] = restated
    info["excluded"] = [[k, excluded[k]] for k in sorted(excluded)]
    if len(values) < PERFORMANCE_MIN_DAYS:
        return _unknown("insufficient_days_with_value", len(values)) | info
    return _kpi(round(sum(values), 4), len(values), None) | info


def _exclusion_diagnostics(
    in_window: dict[date, FinanceDay],
    reference: tuple[Any, ...] | None,
    kept_days: Iterable[FinanceDay],
) -> dict[str, Any]:
    """Diagnostics only: why in-window days do not reach the reference tuple."""
    missing = {
        f: sum(1 for r in in_window.values() if getattr(r, f, None) is None)
        for f in INFO_FIELDS + ASSUMPTION_FIELDS
    }
    kept = 0
    backfilled = 0
    for r in kept_days:
        kept += 1
        backfilled += _is_backfilled(r)
    mismatch = 0
    differs = dict.fromkeys(ASSUMPTION_FIELDS, 0)
    if reference is not None:
        for r in in_window.values():
            tup = _assumptions(r)
            if tup is not None and tup != reference:
                mismatch += 1
                for f, a, b in zip(ASSUMPTION_FIELDS, tup, reference, strict=True):
                    differs[f] += a != b
    detail: str | None = None
    if kept < PERFORMANCE_MIN_DAYS:
        if reference is not None:
            top = max(ASSUMPTION_FIELDS, key=lambda f: differs[f])
            detail = f"assumption_tuple_mismatch:{top}"
        else:
            top = max(ASSUMPTION_FIELDS, key=lambda f: missing[f])
            if missing[top] > 0:
                detail = f"missing_assumption:{top}"
    return {
        "exclusion_causes": {
            **{f"missing_{f}": missing[f] for f in INFO_FIELDS + ASSUMPTION_FIELDS},
            "tuple_mismatch_days": mismatch,
            "backfilled_days": backfilled,
            "days_short_of_min": max(0, PERFORMANCE_MIN_DAYS - kept),
        },
        "reason_detail": detail,
    }


def _finance_window(
    rows: dict[date, FinanceDay],
    today: date,
    size: int,
    recurring_fn: RecurringFn,
    trend: ErrorTrend | None = None,
    history_days: Mapping[date, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    last = today - timedelta(days=1)
    first = today - timedelta(days=size)
    in_window = {d: r for d, r in rows.items() if first <= d <= last}
    reference = next(
        (
            _assumptions(in_window[d])
            for d in sorted(in_window, reverse=True)
            if _assumptions(in_window[d]) is not None
        ),
        None,
    )
    kept = {d: r for d, r in in_window.items() if _assumptions(r) == reference}
    if reference is None:
        kept = {}
    block: dict[str, Any] = {
        "days_requested": size,
        "days_with_data": len(kept),
        "excluded_days": len(in_window) - len(kept),
    }
    block["backfilled_days"] = sum(1 for r in kept.values() if _is_backfilled(r))
    block.update(_exclusion_diagnostics(in_window, reference, kept.values()))
    restated = _restated_net_kpi(in_window)
    fc = _forecast_error_kpis(trend, first, last, history_days)
    fc["plan_execution_deviation"] = _unknown("not_recorded_per_day")
    if len(kept) < PERFORMANCE_MIN_DAYS:
        reason = "no_rows_in_window" if not in_window else "insufficient_days"
        if in_window and reference is None:
            reason = "no_reference_day"
        fc["forecast_regret_share"] = _unknown(reason, len(kept))
        block["kpis"] = {k: _unknown(reason, len(kept)) for k in FINANCE_KPIS} | {
            k: fc[k] for k in FORECAST_KPIS
        }
        block["kpis"][RESTATED_KPI] = restated
        return block
    days = [kept[d] for d in sorted(kept)]
    missed = [d.missed_eur for d in days if d.missed_eur is not None]
    execution = [
        d.missed_execution_eur for d in days if d.missed_execution_eur is not None
    ]
    net = [
        d.net_result_eur
        for d in days
        if d.net_result_eur is not None and d.wear_eur is not None
    ]
    kpis: dict[str, Any] = {
        "regret_eur_per_day": _mean(missed, "insufficient_days_with_value"),
        "execution_regret_eur_per_day": _mean(
            execution, "insufficient_days_with_value"
        ),
    }
    if len(net) < PERFORMANCE_MIN_DAYS:
        kpis["net_saving_after_wear_eur"] = _unknown(
            "insufficient_days_with_value", len(net)
        )
    else:
        # net_result_eur is already booked after wear; wear_eur must be known.
        kpis["net_saving_after_wear_eur"] = _kpi(round(sum(net), 4), len(net), None)
    rec = recurring_fn(days, last, window_days=size)
    used = int(rec.get("days_in_window") or 0) - int(rec.get("days_unknown") or 0)
    if used < PERFORMANCE_MIN_DAYS:
        kpis["recurring_cause"] = _unknown("insufficient_days_with_value", max(used, 0))
    else:
        flagged = [c["cause"] for c in rec.get("causes", []) if c.get("flagged")]
        kpis["recurring_cause"] = _kpi(flagged, used, None)
    fc["forecast_regret_share"] = _regret_share(days)
    block["kpis"] = {k: kpis[k] for k in FINANCE_KPIS} | {
        k: fc[k] for k in FORECAST_KPIS
    }
    block["kpis"][RESTATED_KPI] = restated
    return block


def _local_date(value: Any, tz: tzinfo | None) -> date | None:
    """Local calendar date of ``value`` in ``tz`` (the module stays HA-free)."""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is not None and tz is not None:
        value = value.astimezone(tz)
    return value.date()


def ev_session_kpis(
    sessions: Iterable[Any] | None,
    today: date,
    size: int,
    prices: Mapping[datetime, float] | None,
    tz: tzinfo | None = None,
) -> dict[str, Any]:
    """Planned-versus-actual means of the EV sessions that started in a window.

    A session belongs to the window by the local date of ``session.start``
    within the closed days ``today - size .. today - 1``. A KPI is the mean of
    the delta over the sessions where it is known; with fewer than
    ``PERFORMANCE_MIN_DAYS`` such sessions it is ``unknown`` (``n_days`` counts
    the compared sessions). Pure and read-only; never raises.
    """
    first = today - timedelta(days=size)
    last = today - timedelta(days=1)
    in_window: list[Any] = []
    for session in sessions or ():
        day = _local_date(getattr(session, "start", None), tz)
        if day is not None and first <= day <= last:
            in_window.append(session)
    with_plan = [s for s in in_window if getattr(s, "plan", None)]
    values: dict[str, list[float]] = {name: [] for name in EV_SESSION_KPIS}
    for session in with_plan:
        try:
            cost, basis = session_actual_cost(session, prices)
            cmp = compare_session(session, actual_cost_eur=cost, cost_basis=basis)
        except Exception:
            continue
        for name, (metric, key) in EV_SESSION_KPIS.items():
            value = cmp.get(metric, {}).get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values[name].append(float(value))
    if not in_window:
        reason = "no_sessions_in_window"
    elif not with_plan:
        reason = "no_plan_in_window"
    else:
        reason = "insufficient_sessions"
    kpis: dict[str, Any] = {}
    for name, found in values.items():
        if len(found) < PERFORMANCE_MIN_DAYS:
            kpis[name] = _unknown(reason, len(found))
        else:
            kpis[name] = _kpi(round(sum(found) / len(found), 4), len(found), None)
    return {"sessions": len(in_window), "with_plan": len(with_plan), "kpis": kpis}


def build_performance_windows(
    finance_days: Iterable[FinanceDay],
    today: date,
    recurring_fn: RecurringFn = recurring_faults,
    trend: ErrorTrend | None = None,
    decision_rows: Iterable[Mapping[str, Any]] = (),
    ev_sessions: Iterable[Any] | None = None,
    prices: Mapping[datetime, float] | None = None,
    tz: tzinfo | None = None,
    history_days: Mapping[date, Mapping[str, Any]] | None = None,
    overlay: Overlay | None = None,
) -> dict[str, Any]:
    """Per window 7/14/30: coverage, exclusions, the ten KPIs and settled holds.

    ``ev_sessions`` and ``prices`` feed the sibling ``ev_sessions`` block of
    each window (see ``ev_session_kpis``); it is never part of ``kpis``.
    ``tz`` is the local zone that dates a session start (the caller passes the
    Home Assistant zone); without it the start's own date is used.

    ``decision_rows`` are the stored decision rows (dicts with ``date`` and
    ``holds``); without them ``settled_holds`` is ``unknown``.

    ``trend`` is the champion error trend (read-only); without it the PV
    forecast-error KPIs are ``unknown`` with reason ``not_recorded``.
    ``history_days`` are the forecast-history summaries by day; the load KPIs
    use them with the shared definition (``LOAD_BIAS_DEFINITION_NAME``), and
    without them they are ``unknown`` with ``not_recorded``.

    ``overlay`` is the correction overlay: each day is read through it (a
    withdrawn field is unavailable and never counts); raw rows are untouched.
    """
    rows: dict[date, FinanceDay] = {}
    for d in finance_days:
        try:
            rows[date.fromisoformat(d.date)] = overlay_finance_day(d, overlay)
        except (TypeError, ValueError, AttributeError):
            continue
    decision_rows = list(decision_rows or ())
    hold_days = _hold_days(decision_rows)
    sessions = list(ev_sessions or ())
    out: dict[str, Any] = {}
    for size in PERFORMANCE_WINDOWS:
        block = _window(
            rows,
            today,
            size,
            recurring_fn,
            trend,
            hold_days,
            decision_rows,
            history_days,
        )
        block["ev_sessions"] = ev_session_kpis(sessions, today, size, prices, tz)
        out[str(size)] = block
    return out
