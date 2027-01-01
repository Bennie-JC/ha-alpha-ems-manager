"""Theoretical, achievable and realised return side by side (pure).

Three levels of the same day, all stored per sealed day (``FinanceDay``):

* THEORETICAL: ``hindsight_cost_eur`` (hindsight optimum, perfect prices and
  forecasts).
* ACHIEVABLE: ``planned_net_cost_eur``. It is the regret ``issued`` step: the
  issued plan costed on the actual load and PV, not a plan-time forecast.
* REALISED: ``actual_net_cost_eur``.

Each saving is ``plain_self_consumption_cost_eur`` minus that cost. Nothing is
recomputed here: the module only sums stored figures. A scope sums only the
days where that figure and the baseline are both present; a figure no day can
give is ``None`` (never 0) and the ``reason`` names what is missing.

Next to it each scope holds two separate savings over the same days:
``saving_vs_no_battery_eur`` (the stored ``cash_saving_eur``) and
``saving_vs_plain_self_consumption_eur`` (baseline minus ``actual_net_cost_eur``),
with ``saving_days_used`` and ``saving_days_excluded`` (date and reasons). A
cash level is never subtracted from a return.

Scopes: ``day`` is the newest sealed day, ``last_7_days`` the 7 CALENDAR dates
ending at it (a date without a row is a gap and is not counted) restricted to the
tariff regime of the newest day (days of the other regime are never summed in:
``regime`` names it, ``excluded_other_regime_days`` counts them), ``month`` the
calendar month of that day up to it. ``last_7_days_by_regime`` holds one scope
per regime present in the window; their ``days`` add up to the window's rows.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from ..tariffs.gate import regime_of as default_regime_of
from .correction_overlay import Overlay, overlay_finance_day
from .day_history import FinanceDay
from .self_consumption_saving import savings_vs_self_consumption

SCOPES = ("day", "last_7_days", "month")
WINDOW_DAYS = 7
_LEVELS = (
    ("theoretical", "hindsight_cost_eur"),
    ("achievable", "planned_net_cost_eur"),
    ("realised", "actual_net_cost_eur"),
)
_BASELINE = "plain_self_consumption_cost_eur"

#: Baseline ids of the comparison basis table (docs/ems-ng/FINANCIAL_DEFINITIONS.md).
BASELINE_NO_BATTERY = "no_battery"
BASELINE_PLAIN_SELF_CONSUMPTION = "plain_self_consumption"
#: What ``realised_saving_eur`` of a scope is measured against and includes.
REALISED_SAVING_BASIS: dict[str, Any] = {
    "baseline": BASELINE_PLAIN_SELF_CONSUMPTION,
    "level": "realised_incl_stored_value",
    "wear_included": True,
    "stored_value_included": True,
}


def _paired_savings(days: list[FinanceDay]) -> dict[str, Any]:
    """Both savings over the SAME days; a day lacking either input is listed.

    ``saving_vs_no_battery_eur`` is the stored ``cash_saving_eur`` (a cash level
    on the house-load zero-line). ``saving_vs_plain_self_consumption_eur`` is
    ``plain_self_consumption_cost_eur - actual_net_cost_eur`` (a return). They
    are never mixed: one is not derived from the other.
    """
    no_battery = plain = 0.0
    used: list[str] = []
    excluded: list[dict[str, Any]] = []
    for d in days:
        cash = _num(d.cash_saving_eur)
        base = _num(getattr(d, _BASELINE))
        real = _num(d.actual_net_cost_eur)
        missing = []
        if cash is None:
            missing.append("cash_saving_eur missing")
        if base is None:
            missing.append(f"{_BASELINE} missing")
        if real is None:
            missing.append("actual_net_cost_eur missing")
        if missing or cash is None or base is None or real is None:
            excluded.append({"date": d.date, "reasons": missing})
            continue
        no_battery += cash
        plain += base - real
        used.append(d.date)
    return {
        "saving_vs_no_battery_eur": round(no_battery, 6) if used else None,
        "saving_vs_plain_self_consumption_eur": round(plain, 6) if used else None,
        "saving_days_used": used,
        "saving_days_excluded": excluded,
    }


def _date(day: FinanceDay) -> date | None:
    try:
        return date.fromisoformat(day.date)
    except (TypeError, ValueError):
        return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _empty(reason: str) -> dict[str, Any]:
    block: dict[str, Any] = dict(REALISED_SAVING_BASIS)
    for name, _ in _LEVELS:
        block[f"{name}_cost_eur"] = None
        block[f"{name}_saving_eur"] = None
    block.update(plan_gap_eur=None, days=0, complete_days=0, window=None, reason=reason)
    block.update(_paired_savings([]))
    return block


def _ledger_saving(
    days: list[FinanceDay], ledger_by_date: dict[str, Any]
) -> dict[str, Any]:
    """Plain self-consumption saving of a scope from the sealed ledger days."""
    matched: list[Any] = []
    excluded: list[dict[str, Any]] = []
    for d in days:
        led = ledger_by_date.get(d.date)
        if led is None:
            excluded.append({"date": d.date, "reasons": ["no sealed ledger day"]})
        else:
            matched.append(led)
    res = savings_vs_self_consumption(matched)
    excluded += [{"date": e["date"], "reasons": [e["reason"]]} for e in res["excluded"]]
    return {
        "saving_vs_plain_self_consumption_eur": res["eur"],
        "saving_days_used": res["dates_used"],
        "saving_days_excluded": excluded,
    }


def _scope(
    days: list[FinanceDay], ledger_by_date: dict[str, Any] | None = None
) -> dict[str, Any]:
    if not days:
        return _empty("no sealed finance day in this scope")
    block = _empty("")
    block["days"] = len(days)
    dates = sorted(p for p in map(_date, days) if p is not None)
    block["window"] = (
        f"{dates[0].isoformat()}/{dates[-1].isoformat()}" if dates else None
    )
    block.update(_paired_savings(days))
    if ledger_by_date is not None:
        block["evaluation_saving_eur"] = block["saving_vs_plain_self_consumption_eur"]
        block.update(_ledger_saving(days, ledger_by_date))
    missing: list[str] = []
    for name, attr in _LEVELS:
        costs = savings = 0.0
        have_cost = have_saving = False
        for d in days:
            cost = _num(getattr(d, attr))
            base = _num(getattr(d, _BASELINE))
            if cost is not None:
                costs += cost
                have_cost = True
            if cost is not None and base is not None:
                savings += base - cost
                have_saving = True
        block[f"{name}_cost_eur"] = round(costs, 6) if have_cost else None
        block[f"{name}_saving_eur"] = round(savings, 6) if have_saving else None
        if not have_cost:
            named = sorted(
                {
                    r
                    for d in days
                    if (r := (d.reasons or {}).get(attr)) and r != "no_input"
                }
            )
            tail = f" ({', '.join(named)})" if named else ""
            missing.append(f"{name} cost missing{tail}")
        elif not have_saving:
            missing.append(f"{name} saving needs the baseline")
    gap = 0.0
    have_gap = False
    complete = 0
    for d in days:
        vals = [_num(getattr(d, a)) for _, a in _LEVELS] + [_num(getattr(d, _BASELINE))]
        if all(v is not None for v in vals):
            complete += 1
        plan, real, base = (
            _num(d.planned_net_cost_eur),
            _num(d.actual_net_cost_eur),
            _num(getattr(d, _BASELINE)),
        )
        if plan is not None and real is not None and base is not None:
            gap += real - plan
            have_gap = True
    block["plan_gap_eur"] = round(gap, 6) if have_gap else None
    block["complete_days"] = complete
    if not have_gap:
        missing.append("plan gap needs achievable, realised and baseline on one day")
    block["reason"] = "; ".join(missing) if missing else None
    return block


def _regime(day: FinanceDay, parsed: date, regime_of: Callable[[date], str]) -> str:
    """The stored regime of a sealed day, else the regime of its date."""
    stored = getattr(day, "regime", None)
    if isinstance(stored, str) and stored:
        return stored
    return regime_of(parsed)


#: Public name of the per-day regime lookup, shared with ``six_figures``.
regime_for_day = _regime


def return_levels(
    days: Iterable[FinanceDay],
    reference: date | None = None,
    regime_of: Callable[[date], str] | None = None,
    ledger_days: Iterable[Any] | None = None,
    overlay: Overlay | None = None,
) -> dict[str, Any]:
    """The three levels for ``day``, ``last_7_days`` and ``month``.

    ``reference`` defaults to the newest sealed day; rows after it are ignored.
    ``last_7_days`` covers only the days of the regime of the newest day (it
    names it in ``regime`` and counts the other-regime days of the window in
    ``excluded_other_regime_days``); ``last_7_days_by_regime`` holds one scope
    per regime present in the window. ``regime_of`` defaults to the public
    ``ems.tariffs.gate.regime_of``. With ``ledger_days`` (sealed ledger days) the
    ``saving_vs_plain_self_consumption_eur`` of each scope is
    ``ems.insight.self_consumption_saving.savings_vs_self_consumption`` over the
    ledger days of the scope's dates (``saving_days_used`` / ``saving_days_excluded``
    follow it); the day-row figure stays as ``evaluation_saving_eur``.

    ``overlay`` is the correction overlay: day rows are read through it.
    """
    ledger_by_date: dict[str, Any] | None = None
    if ledger_days is not None:
        ledger_by_date = {
            d.date: d for d in ledger_days if isinstance(getattr(d, "date", None), str)
        }
    if regime_of is None:
        regime_of = default_regime_of
    dated: dict[date, FinanceDay] = {}
    for d in days:
        parsed = _date(d)
        if parsed is not None and (reference is None or parsed <= reference):
            dated[parsed] = overlay_finance_day(d, overlay)
    if not dated:
        out: dict[str, Any] = {
            s: _empty("no sealed finance days stored yet") for s in SCOPES
        }
        out["last_7_days"].update(regime=None, excluded_other_regime_days=0)
        out["last_7_days_by_regime"] = {}
        return out
    newest = max(dated)
    start = newest - timedelta(days=WINDOW_DAYS - 1)
    window = [(k, v) for k, v in sorted(dated.items()) if k >= start]
    by_regime: dict[str, list[FinanceDay]] = {}
    for k, v in window:
        by_regime.setdefault(_regime(v, k, regime_of), []).append(v)
    newest_regime = _regime(dated[newest], newest, regime_of)
    week = _scope(by_regime[newest_regime], ledger_by_date)
    week["regime"] = newest_regime
    week["excluded_other_regime_days"] = len(window) - len(by_regime[newest_regime])
    return {
        "day": _scope([dated[newest]], ledger_by_date),
        "last_7_days": week,
        "last_7_days_by_regime": {
            r: _scope(v, ledger_by_date) for r, v in by_regime.items()
        },
        "month": _scope(
            [
                v
                for k, v in sorted(dated.items())
                if (k.year, k.month) == (newest.year, newest.month)
            ],
            ledger_by_date,
        ),
    }


def _headline(figure: Any, days: Any, window: Any) -> dict[str, Any]:
    num = _num(figure)
    return {
        "value_eur": num,
        "days": days if isinstance(days, int) else 0,
        "window": window,
    }


#: Largest ledger-versus-rows total difference (EUR) still called reconciled.
RECONCILIATION_TOLERANCE_EUR = 0.01


def ledger_rows_reconciliation(
    ledger_days: Iterable[Any] | None, finance_days: Iterable[Any]
) -> dict[str, Any]:
    """Ledger net total against the sum of the sealed finance rows (pure).

    Compares ``total_eur`` of the ledger days with ``net_result_eur`` of the
    rows. ``status`` is ``ok`` or ``mismatch`` (difference above
    ``RECONCILIATION_TOLERANCE_EUR`` or a day only in one source); the days
    only in the ledger or only in the rows are named, with the EUR difference.
    Rows labelled ``ledger_backfill`` are counted in ``backfilled_days``.
    """
    ledger = {
        d.date: _num(getattr(d, "total_eur", None))
        for d in ledger_days or ()
        if isinstance(getattr(d, "date", None), str)
    }
    rows = {
        f.date: f
        for f in finance_days or ()
        if isinstance(getattr(f, "date", None), str)
    }
    row_net = {k: _num(getattr(f, "net_result_eur", None)) for k, f in rows.items()}
    ledger_total = sum(v for v in ledger.values() if v is not None)
    rows_total = sum(v for v in row_net.values() if v is not None)
    diff = ledger_total - rows_total
    only_ledger = sorted(set(ledger) - set(rows))
    only_rows = sorted(set(rows) - set(ledger))
    ok = abs(diff) <= RECONCILIATION_TOLERANCE_EUR and not only_ledger
    return {
        "status": "ok" if ok else "mismatch",
        "tolerance_eur": RECONCILIATION_TOLERANCE_EUR,
        "ledger_days": len(ledger),
        "rows_days": len(rows),
        "ledger_total_eur": ledger_total,
        "rows_total_eur": rows_total,
        "difference_eur": diff,
        "missing_rows_for_days": only_ledger,
        "rows_without_ledger_days": only_rows,
        "backfilled_days": sorted(
            k
            for k, f in rows.items()
            if getattr(f, "data_source", None) == "ledger_backfill"
        ),
    }


def _only_sum(
    figures: dict[str, tuple[float | None, str | None]], keys: list[str]
) -> tuple[float | None, str | None]:
    """Sum of the saving over ``keys``; ``None`` naming dates that lack one."""
    missing = [k for k in keys if figures[k][0] is None]
    if missing:
        return None, f"saving missing on {', '.join(missing)}"
    return math.fsum(figures[k][0] for k in keys), None  # type: ignore[misc]


def _dates_in_window(keys: list[str], window: Any) -> list[str]:
    """Sorted ISO dates of ``keys`` inside a ``first/last`` window; else ``[]``."""
    if not isinstance(window, str) or "/" not in window:
        return []
    first, _, last = window.partition("/")
    try:
        lo, hi = date.fromisoformat(first), date.fromisoformat(last)
    except ValueError:
        return []
    out = []
    for k in keys:
        try:
            if lo <= date.fromisoformat(k) <= hi:
                out.append(k)
        except ValueError:
            continue
    return sorted(out)


_LEDGER_COMPONENTS = (
    "total_eur",
    "self_consumption_total_eur",
    "self_consumption_realized_eur",
    "import_saving_eur",
    "export_gain_eur",
    "wear_eur",
    "soc_adjust_eur",
)
_EVALUATION_COMPONENTS = (
    "plain_self_consumption_cost_eur",
    "actual_net_cost_eur",
    "cost_without_battery_eur",
    "wear_eur",
    "stored_value_eur",
    "price_revaluation_eur",
    "meter_basis_diff_eur",
)


def _components(ledger_day: Any, finance_day: Any) -> dict[str, Any]:
    """Stored components of both paths and three like-for-like diffs (pure)."""
    missing: dict[str, str] = {}

    def _pick(src: Any, side: str, names: tuple[str, ...]) -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        for name in names:
            value = _num(getattr(src, name, None))
            out[name] = value
            if value is None:
                missing[f"{side}.{name}"] = "not_stored"
        return out

    led = _pick(ledger_day, "ledger", _LEDGER_COMPONENTS)
    ev = _pick(finance_day, "evaluation", _EVALUATION_COMPONENTS)

    def _sub(a: float | None, b: float | None) -> float | None:
        return None if a is None or b is None else a - b

    plain = ev["plain_self_consumption_cost_eur"]
    return {
        "ledger": led,
        "evaluation": ev,
        "diff": {
            "wear_eur": _sub(led["wear_eur"], ev["wear_eur"]),
            "stored_value_vs_soc_adjust_eur": _sub(
                led["soc_adjust_eur"], ev["stored_value_eur"]
            ),
            "baseline_total_vs_plain_cost_eur": _sub(
                led["self_consumption_total_eur"],
                None if plain is None else -plain,
            ),
        },
        "missing": missing,
    }


def _bridge(
    *,
    cash: float | None,
    wear: float | None,
    stored: float | None,
    ledger_saving: float | None,
    ledger_wear: float | None,
    ledger_soc_adjust: float | None,
    evaluation_saving: float | None,
    difference: float | None,
    unexplained: float | None,
) -> dict[str, Any]:
    """Informational cash -> ledger -> evaluation bridge of one day (pure)."""
    named = {
        "cash_saving_eur": cash,
        "wear_eur": wear,
        "stored_value_eur": stored,
        "ledger_saving_eur": ledger_saving,
        "evaluation_saving_eur": evaluation_saving,
    }
    reasons = [f"{name} missing" for name, v in named.items() if v is None]
    eval_side = (
        None if cash is None or wear is None or stored is None else cash - wear + stored
    )
    remainder = (
        None
        if eval_side is None or ledger_saving is None
        else ledger_saving - eval_side
    )
    return {
        "informational": True,
        "inputs": {
            **named,
            "ledger_wear_eur": ledger_wear,
            "ledger_soc_adjust_eur": ledger_soc_adjust,
        },
        "steps": {
            "cash_minus_wear_plus_stored_eur": eval_side,
            "cash_to_ledger_remainder_eur": remainder,
            "ledger_to_evaluation_difference_eur": difference,
            "unexplained_eur": unexplained,
        },
        "reasons": reasons,
    }


def savings_reconciliation(
    ledger_days: Iterable[Any] | None,
    finance_days: Iterable[FinanceDay],
    ledger_headline: dict[str, Any] | None = None,
    evaluation_headline: dict[str, Any] | None = None,
    evaluation_windows: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Per date: sensor-path saving next to evaluation-path saving (pure).

    ``ledger_saving_eur`` is the sealed ledger day ``total_eur`` minus
    ``self_consumption_total_eur``; ``evaluation_saving_eur`` is
    ``plain_self_consumption_cost_eur`` minus ``actual_net_cost_eur``. Only stored
    figures are subtracted, nothing is recomputed. A date that lacks a figure has
    ``None`` (never 0) and a ``reason``. ``common_total_*`` sum only the dates
    where both savings exist. Each row also carries the stored term figures of
    both days (stored-value rate, SoC start/end, ``soc_adjust_eur``,
    ``stored_value_eur``, ``load_basis_offset_eur``, ``day_path_gap_eur``; ``None``
    when missing) and the two plain differences of rate and SoC end; no cause is
    claimed. Each row also has ``terms`` (``ledger_soc_adjust_eur``,
    ``load_basis_offset_eur`` and ``baseline_soc_value_eur``, the last being
    ledger ``self_consumption_total_eur`` minus ``self_consumption_realized_eur``;
    each as stored or ``None``), ``explained_eur`` (the "stored-term sum": all
    three terms added, ``None`` when any is missing, never 0)
    and ``unexplained_eur`` (``difference_eur`` minus ``explained_eur``, ``None``
    when either is missing). The baseline SoC value is a HYPOTHESIS for part of
    the remainder, not confirmed on live data and not stated as the cause.
    Each row also has an informational ``bridge`` (stored figures only):
    ``inputs`` (evaluation ``cash_saving_eur``, ``wear_eur``, ``stored_value_eur``;
    ``ledger_saving_eur``; ``evaluation_saving_eur``; the ledger day's own
    ``ledger_wear_eur`` and ``ledger_soc_adjust_eur`` are echoed, not used),
    ``steps`` (``cash_minus_wear_plus_stored_eur`` = cash - wear + stored value,
    ``cash_to_ledger_remainder_eur`` = ledger saving minus that,
    ``ledger_to_evaluation_difference_eur`` and ``unexplained_eur`` of the second
    leg) and ``reasons`` (names of missing terms). A missing input gives ``None``
    (never 0). ``common_total_cash_to_ledger_remainder_eur`` sums only the days
    where every bridge input exists; no bridge figure feeds any other sum.
    ``common_total_explained_eur`` and ``common_total_unexplained_eur`` sum only
    days where all three terms exist. The sum is a
    reading instrument, not a proven cause. ``ledger_headline`` and
    ``evaluation_headline`` (``value``, ``days``, ``window``) are the figures each
    path reports today. ``headline_gap_split`` divides the headline gap into
    ``common_days_difference_eur``, ``ledger_only_eur`` and ``evaluation_only_eur``
    plus a ``headline_gap_residual_eur`` (``None`` unless every part is a number;
    non-zero when a headline covers other days than the rows). ``windows`` lists,
    per ``ledger``, ``last_7_days`` and ``month``, the window and the dates it
    covers (evaluation dates by window bounds). Both are a reading instrument and
    name no cause. Each row also has ``components``: ``ledger`` (7 stored day
    fields) and ``evaluation`` (7 stored finance fields), copied verbatim, a
    missing or non-numeric one is ``None`` and named in ``components.missing``
    (reason ``not_stored``); ``components.diff`` holds ledger minus evaluation for
    ``wear_eur``, ``stored_value_vs_soc_adjust_eur`` and
    ``baseline_total_vs_plain_cost_eur`` (``None`` when a side is missing).
    """
    ledger_days_list = list(ledger_days or ())
    finance_list = list(finance_days or ())
    ledger: dict[str, tuple[float | None, str | None]] = {}
    ledger_src: dict[str, Any] = {}
    for d in ledger_days_list:
        key = getattr(d, "date", None)
        if not isinstance(key, str):
            continue
        ledger_src[key] = d
        total = _num(getattr(d, "total_eur", None))
        plain = _num(getattr(d, "self_consumption_total_eur", None))
        if total is None:
            ledger[key] = (None, "total_eur missing")
        elif plain is None:
            ledger[key] = (None, "self_consumption_total_eur missing")
        else:
            ledger[key] = (total - plain, None)
    evaluation: dict[str, tuple[float | None, str | None]] = {}
    evaluation_src: dict[str, Any] = {}
    for f in finance_list:
        key = getattr(f, "date", None)
        if not isinstance(key, str):
            continue
        evaluation_src[key] = f
        base = _num(getattr(f, _BASELINE, None))
        real = _num(getattr(f, "actual_net_cost_eur", None))
        if base is None:
            evaluation[key] = (None, f"{_BASELINE} missing")
        elif real is None:
            evaluation[key] = (None, "actual_net_cost_eur missing")
        else:
            evaluation[key] = (base - real, None)
    rows: list[dict[str, Any]] = []
    total_ledger = total_eval = 0.0
    counted: list[str] = []
    total_explained = total_unexplained = 0.0
    explained_days = 0
    total_bridge_remainder = 0.0
    bridge_days = 0
    for key in sorted(set(ledger) & set(evaluation)):
        led, led_reason = ledger[key]
        ev, ev_reason = evaluation[key]
        reasons = [r for r in (led_reason, ev_reason) if r]
        diff = None if led is None or ev is None else led - ev
        if diff is not None:
            total_ledger += led  # type: ignore[operator]
            total_eval += ev  # type: ignore[operator]
            counted.append(key)
        ld, fd = ledger_src.get(key), evaluation_src.get(key)

        def _l(name: str, _d: Any = ld) -> float | None:
            return _num(getattr(_d, name, None))

        def _f(name: str, _d: Any = fd) -> float | None:
            return _num(getattr(_d, name, None))

        led_rate = _l("stored_value_rate_eur_kwh")
        ev_rate = _f("stored_value_rate_eur_kwh")
        led_soc_end = _l("soc_end_kwh")
        soc_adjust = _l("soc_adjust_eur")
        offset = _f("load_basis_offset_eur")
        plain_total = _l("self_consumption_total_eur")
        realized = _l("self_consumption_realized_eur")
        baseline_soc_value = (
            None if plain_total is None or realized is None else plain_total - realized
        )
        explained = (
            None
            if soc_adjust is None or offset is None or baseline_soc_value is None
            else soc_adjust + offset + baseline_soc_value
        )
        unexplained = None if diff is None or explained is None else diff - explained
        if explained is not None and unexplained is not None:
            total_explained += explained
            total_unexplained += unexplained
            explained_days += 1
        bridge = _bridge(
            cash=_f("cash_saving_eur"),
            wear=_f("wear_eur"),
            stored=_f("stored_value_eur"),
            ledger_saving=led,
            ledger_wear=_l("wear_eur"),
            ledger_soc_adjust=soc_adjust,
            evaluation_saving=ev,
            difference=diff,
            unexplained=unexplained,
        )
        bridge_remainder = bridge["steps"]["cash_to_ledger_remainder_eur"]
        if bridge_remainder is not None and not bridge["reasons"]:
            total_bridge_remainder += bridge_remainder
            bridge_days += 1
        ev_soc_end = _f("soc_end_kwh")
        rows.append(
            {
                "date": key,
                "ledger_saving_eur": led,
                "evaluation_saving_eur": ev,
                "difference_eur": diff,
                "reason": "; ".join(reasons) or None,
                "ledger_stored_value_rate_eur_kwh": led_rate,
                "ledger_soc_start_kwh": _l("soc_start_kwh"),
                "ledger_soc_end_kwh": led_soc_end,
                "ledger_soc_adjust_eur": _l("soc_adjust_eur"),
                "evaluation_stored_value_rate_eur_kwh": ev_rate,
                "evaluation_soc_start_kwh": _f("soc_start_kwh"),
                "evaluation_soc_end_kwh": ev_soc_end,
                "evaluation_stored_value_eur": _f("stored_value_eur"),
                "stored_value_rate_diff_eur_kwh": (
                    None if led_rate is None or ev_rate is None else led_rate - ev_rate
                ),
                "soc_end_diff_kwh": (
                    None
                    if led_soc_end is None or ev_soc_end is None
                    else led_soc_end - ev_soc_end
                ),
                "load_basis_offset_eur": _f("load_basis_offset_eur"),
                "day_path_gap_eur": _f("day_path_gap_eur"),
                "terms": {
                    "ledger_soc_adjust_eur": soc_adjust,
                    "load_basis_offset_eur": offset,
                    "baseline_soc_value_eur": baseline_soc_value,
                },
                "explained_eur": explained,
                "unexplained_eur": unexplained,
                "components": _components(ld, fd),
                "bridge": bridge,
            }
        )
    ledger_headline = ledger_headline or {}
    evaluation_headline = evaluation_headline or {}
    only_in_ledger = sorted(set(ledger) - set(evaluation))
    only_in_evaluation = sorted(set(evaluation) - set(ledger))
    ledger_only, ledger_only_reason = _only_sum(ledger, only_in_ledger)
    eval_only, eval_only_reason = _only_sum(evaluation, only_in_evaluation)
    common_diff = total_ledger - total_eval if counted else None
    led_value = _num(ledger_headline.get("value"))
    ev_value = _num(evaluation_headline.get("value"))
    gap = (
        led_value - ev_value if led_value is not None and ev_value is not None else None
    )
    parts = (gap, common_diff, ledger_only, eval_only)
    residual = (
        None
        if any(p is None for p in parts)
        else gap - common_diff - ledger_only + eval_only  # type: ignore[operator]
    )
    reasons_split = [
        r
        for r in (
            None if gap is not None else "a headline value is missing",
            None if common_diff is not None else "no date with both savings",
            ledger_only_reason,
            eval_only_reason,
        )
        if r
    ]
    windows_in = evaluation_windows or {}
    window_block = {
        "ledger": {
            "window": ledger_headline.get("window"),
            "dates": _dates_in_window(
                [
                    k
                    for k, d in ledger_src.items()
                    if _num(getattr(d, "self_consumption_total_eur", None)) is not None
                ],
                ledger_headline.get("window"),
            ),
        },
    }
    for name in ("last_7_days", "month"):
        win = windows_in.get(name)
        window_block[name] = {
            "window": win,
            "dates": _dates_in_window(list(evaluation_src), win),
        }
    return {
        "rows": rows,
        "only_in_ledger": only_in_ledger,
        "only_in_evaluation": only_in_evaluation,
        "headline_gap_split": {
            "common_days_difference_eur": common_diff,
            "ledger_only_eur": ledger_only,
            "evaluation_only_eur": eval_only,
            "headline_gap_eur": gap,
            "headline_gap_residual_eur": residual,
            "reason": "; ".join(reasons_split) or None,
        },
        "windows": window_block,
        "common_days": len(counted),
        "common_total_ledger_eur": total_ledger if counted else None,
        "common_total_evaluation_eur": total_eval if counted else None,
        "common_total_difference_eur": total_ledger - total_eval if counted else None,
        "common_total_explained_eur": total_explained if explained_days else None,
        "common_total_unexplained_eur": (total_unexplained if explained_days else None),
        "common_total_cash_to_ledger_remainder_eur": (
            total_bridge_remainder if bridge_days else None
        ),
        "ledger_headline": _headline(
            ledger_headline.get("value"),
            ledger_headline.get("days"),
            ledger_headline.get("window"),
        ),
        "evaluation_headline": _headline(
            evaluation_headline.get("value"),
            evaluation_headline.get("days"),
            evaluation_headline.get("window"),
        ),
        "reason": None if rows else "no date present in both sources",
        "ledger_rows": ledger_rows_reconciliation(ledger_days_list, finance_list),
    }
