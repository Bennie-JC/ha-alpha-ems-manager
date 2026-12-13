"""Pure offline backtest: old vs new house-load expectation per horizon.

No Home Assistant import and no I/O. Input is a recorder long-term-statistics
export (``recorder/statistics_during_period`` shape: per statistic id a list of
hourly rows with ``start``, ``mean`` and/or ``sum``) plus a mapping
``role -> statistic id`` (roles ``total``, optional ``ev`` and ``pv``).

Rows become per-local-day quarter series (kWh per quarter). Hourly statistics
carry no quarter resolution, so each hour value is spread evenly over its four
quarters; daily totals are unaffected. A missing hour stays ``None``, never a
zero fill. Quarter counts per day follow the local calendar (92/96/100).
``sum`` rows are cumulative (hourly kWh is the difference with the previous
hour); ``mean`` rows are read as kW over one hour. With an ``ev`` role the
backtest runs on the base load (total minus EV, clamped at 0). ``pv`` is parsed
but not used for the comparison.

NEW path: without an LP plan the new expectation is approximated. For each
decision day D a stand-in ``PlanResult`` (time axis only) and a day-type base
profile (workday/weekend mean per quarter index over the last ``LOOKBACK_DAYS``
days strictly before D) go through ``build_expectation``. It is therefore an
``estimate`` of the live chain. Swap point: ``day_type_profile`` (a later
day-type model for day +2/+3 can replace it).

OLD path: an injected callable ``old_forecast(history_days, D, target)`` that
returns kWh per quarter of ``target`` or ``None``. It only covers today and
tomorrow; day +2/+3 are reported as not applicable.

Causality: every builder only sees days strictly before D. The result holds
aggregates only (no per-day series).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from ..optimizer.result import ObjectiveBreakdown, PlanResult, StepPlan
from .expectation import build_expectation

QUARTER = timedelta(minutes=15)
HOUR_S = 3600
MIN_DAYS = 5  # a horizon with fewer valid days is hidden
LOOKBACK_DAYS = 28
MIN_PROFILE_DAYS = 3  # valid days per quarter index needed for a profile value
MIN_HISTORY_DAYS = 7  # prior days with data needed before D is a decision day
HORIZONS = ("today", "tomorrow", "day+2", "day+3")
OLD_HORIZONS = ("today", "tomorrow")
ROLES = ("total", "ev", "pv")
NEW_SOURCE = "day_type_profile_stand_in"

DaySeries = dict[date, list[float | None]]
OldForecast = Callable[[dict[date, list[float | None]], date, date], Any]


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if math.isfinite(v) else None


def _hour_key(start: Any) -> int | None:
    """Epoch hour (UTC) of a row start, or None when unparsable."""
    try:
        if isinstance(start, datetime):
            dt = start if start.tzinfo else start.replace(tzinfo=UTC)
            ts = dt.timestamp()
        elif isinstance(start, str):
            dt = datetime.fromisoformat(start)
            ts = (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).timestamp()
        elif isinstance(start, (int, float)) and not isinstance(start, bool):
            ts = float(start)
            if ts > 1e11:  # milliseconds
                ts /= 1000.0
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    if not math.isfinite(ts):
        return None
    return int(ts // HOUR_S)


def _hourly_kwh(rows: Any) -> dict[int, float | None]:
    """Epoch hour -> kWh. Duplicates that disagree, bad or negative values -> None."""
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        return {}
    cleaned: dict[int, tuple[float | None, float | None]] = {}
    clash: set[int] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        key = _hour_key(row.get("start"))
        if key is None:
            continue
        pair = (_finite(row.get("sum")), _finite(row.get("mean")))
        if key in cleaned and cleaned[key] != pair:
            clash.add(key)
        cleaned.setdefault(key, pair)
    out: dict[int, float | None] = {}
    for key, (cum, mean) in cleaned.items():
        value: float | None = None
        prev = cleaned.get(key - 1)
        if cum is not None and prev is not None and prev[0] is not None:
            value = cum - prev[0]
        elif mean is not None:
            value = mean  # kW over one hour == kWh
        if key in clash or value is None or value < 0:
            value = None
        out[key] = value
    return out


def _local_day_quarters(day: date, tz: tzinfo) -> list[datetime]:
    """UTC start instants of every quarter of the local day (92/96/100)."""
    cur = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(UTC)
    end = datetime(day.year, day.month, day.day, tzinfo=tz) + timedelta(days=1)
    end_utc = datetime(end.year, end.month, end.day, tzinfo=tz).astimezone(UTC)
    out: list[datetime] = []
    while cur < end_utc:
        out.append(cur)
        cur += QUARTER
    return out


def parse_series(export: Mapping[str, Any], statistic_id: str, tz: tzinfo) -> DaySeries:
    """Per-local-day quarter series (kWh per quarter) for one statistic."""
    hourly = _hourly_kwh(export.get(statistic_id))
    if not hourly:
        return {}
    first = datetime.fromtimestamp(min(hourly) * HOUR_S, UTC).astimezone(tz).date()
    last = datetime.fromtimestamp(max(hourly) * HOUR_S, UTC).astimezone(tz).date()
    days: DaySeries = {}
    day = first
    while day <= last:
        series: list[float | None] = []
        for q in _local_day_quarters(day, tz):
            v = hourly.get(int(q.timestamp() // HOUR_S))
            series.append(None if v is None else v / 4.0)
        days[day] = series
        day += timedelta(days=1)
    return days


def parse_statistics(
    export: Mapping[str, Any], mapping: Mapping[str, str], tz: tzinfo
) -> dict[str, DaySeries]:
    """Parse the export into ``role -> per-day quarter series``.

    Raises ValueError for an empty export, a missing ``total`` role, an unknown
    role, or a mapped role without rows.
    """
    if not isinstance(export, Mapping) or not export:
        raise ValueError("statistics export is empty")
    if not isinstance(mapping, Mapping) or "total" not in mapping:
        raise ValueError("mapping needs a 'total' role")
    unknown = sorted(str(r) for r in mapping if r not in ROLES)
    if unknown:
        raise ValueError(f"unknown role(s) in mapping: {len(unknown)}")
    out: dict[str, DaySeries] = {}
    for role, sid in mapping.items():
        series = parse_series(export, sid, tz) if isinstance(sid, str) else {}
        if not series:
            raise ValueError(f"no statistics rows for role {role!r}")
        out[role] = series
    return out


def base_days(roles: Mapping[str, DaySeries]) -> DaySeries:
    """Total minus EV per quarter (clamped at 0); a gap in either side is None."""
    total, ev = roles["total"], roles.get("ev")
    if ev is None:
        return {d: list(s) for d, s in total.items()}
    out: DaySeries = {}
    for day, series in total.items():
        evs = ev.get(day)
        if evs is None or len(evs) != len(series):
            out[day] = [None] * len(series)
            continue
        out[day] = [
            None if t is None or e is None else max(t - e, 0.0)
            for t, e in zip(series, evs, strict=True)
        ]
    return out


def day_total(series: Sequence[float | None] | None) -> float | None:
    """Daily kWh, or None when any quarter is missing."""
    if series is None or not series or any(v is None for v in series):
        return None
    return float(sum(series))  # type: ignore[arg-type]


def _is_weekend(day: date) -> bool:
    return day.weekday() >= 5  # same two buckets as storage.day_type_of


def window_days(decision: date) -> list[date]:
    return [decision + timedelta(days=i) for i in range(4)]


def window_quarters(decision: date, tz: tzinfo) -> int:
    """Quarters in the four local days D..D+3 (DST-correct)."""
    return sum(len(_local_day_quarters(d, tz)) for d in window_days(decision))


def stand_in_plan(decision: date, tz: tzinfo) -> PlanResult:
    """Time-axis-only plan over D..D+3: zero energy, no loads (total == base)."""
    n = window_quarters(decision, tz)
    steps = tuple(
        StepPlan(i, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0) for i in range(n)
    )
    return PlanResult(
        "stand_in",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads={},
    )


def day_type_profile(
    history: Mapping[date, Sequence[float | None]],
    decision: date,
    target: date,
    quarters: int,
) -> list[float | None]:
    """Per-quarter mean of the same day type over the lookback before D.

    Only days strictly before ``decision`` and within ``LOOKBACK_DAYS`` count.
    Quarter ``i`` is the same index on every day; indices a (DST-shorter) day
    does not have are skipped. Fewer than ``MIN_PROFILE_DAYS`` values -> None.
    """
    weekend = _is_weekend(target)
    lo = decision - timedelta(days=LOOKBACK_DAYS)
    picked = [
        s
        for d, s in history.items()
        if lo <= d < decision and _is_weekend(d) == weekend
    ]
    out: list[float | None] = []
    for i in range(quarters):
        vals = [s[i] for s in picked if i < len(s) and s[i] is not None]
        out.append(
            sum(vals) / len(vals) if len(vals) >= MIN_PROFILE_DAYS else None  # type: ignore[arg-type]
        )
    return out


def new_forecast(
    history: Mapping[date, Sequence[float | None]], decision: date, tz: tzinfo
) -> list[float | None]:
    """NEW-path daily totals for D..D+3 using only days before ``decision``."""
    past = {d: s for d, s in history.items() if d < decision}
    plan = stand_in_plan(decision, tz)
    base: list[float | None] = []
    for day in window_days(decision):
        base.extend(
            day_type_profile(past, decision, day, len(_local_day_quarters(day, tz)))
        )
    start = datetime(decision.year, decision.month, decision.day, tzinfo=tz)
    exp = build_expectation(plan, base, 0.0, start, tz, plan_start=start)
    days = [exp.today, exp.tomorrow, *exp.horizon]
    out: list[float | None] = []
    for i, day in enumerate(window_days(decision)):
        d = days[i] if i < len(days) else None
        if d is None or d.day != day or any(v is None for v in d.flow.base):
            out.append(None)  # a gap in the profile: no figure, no partial sum
        else:
            out.append(d.total_kwh)
    return out


def _old_total(
    old_forecast: OldForecast, history: DaySeries, decision: date, target: date
) -> float | None:
    try:
        res = old_forecast(dict(history), decision, target)
    except Exception:  # an old-path failure means "no value"
        return None
    if res is None:
        return None
    try:
        vals = [_finite(v) for v in res]
    except TypeError:
        return None
    if not vals or any(v is None or v < 0 for v in vals):
        return None
    return float(sum(vals))  # type: ignore[arg-type]


def _aggregate(pairs: Sequence[tuple[float, float]]) -> dict[str, Any]:
    n = len(pairs)
    if n < MIN_DAYS:
        return {"hidden": True, "n_days": n}
    errs = [abs(f - a) for a, f in pairs]
    pct = [abs(f - a) / a * 100.0 for a, f in pairs if a > 0]
    total_actual = sum(a for a, _ in pairs)
    return {
        "n_days": n,
        "mae_kwh": sum(errs) / n,
        "mape_pct": sum(pct) / len(pct) if pct else None,
        "wmape_pct": sum(errs) / total_actual * 100.0 if total_actual > 0 else None,
    }


def run_backtest(
    export: Mapping[str, Any],
    mapping: Mapping[str, str],
    tz: tzinfo,
    old_forecast: OldForecast | None = None,
) -> dict[str, Any]:
    """Replay old vs new expectation over every decision day; aggregates only."""
    roles = parse_statistics(export, mapping, tz)
    days = base_days(roles)
    ordered = sorted(d for d, s in days.items() if any(v is not None for v in s))
    actual = {d: day_total(days[d]) for d in ordered}
    pairs: dict[str, dict[str, list[tuple[date, float, float]]]] = {
        h: {"old": [], "new": []} for h in HORIZONS
    }
    for decision in ordered:
        prior = [d for d in ordered if d < decision]
        if len(prior) < MIN_HISTORY_DAYS:
            continue
        history = {d: days[d] for d in prior}
        news = new_forecast(history, decision, tz)
        for i, (h, target) in enumerate(
            zip(HORIZONS, window_days(decision), strict=True)
        ):
            act = actual.get(target)
            if act is None:
                continue
            fc = news[i]
            if fc is not None and math.isfinite(fc):
                pairs[h]["new"].append((target, act, fc))
            if old_forecast is not None and h in OLD_HORIZONS:
                old = _old_total(old_forecast, history, decision, target)
                if old is not None:
                    pairs[h]["old"].append((target, act, old))
    horizons: dict[str, Any] = {}
    for h in HORIZONS:
        new_pairs, old_pairs = pairs[h]["new"], pairs[h]["old"]
        if h not in OLD_HORIZONS:
            old_res: dict[str, Any] = {"applicable": False}
        elif old_forecast is None:
            old_res = {"applicable": True, "available": False}
        else:
            # Compare on the same days: only days where both paths have a value.
            common = {t for t, _, _ in old_pairs} & {t for t, _, _ in new_pairs}
            if common:
                old_pairs = [p for p in old_pairs if p[0] in common]
                new_pairs = [p for p in new_pairs if p[0] in common]
            old_res = {
                "applicable": True,
                **_aggregate([(a, f) for _, a, f in old_pairs]),
            }
        horizons[h] = {
            "old": old_res,
            "new": _aggregate([(a, f) for _, a, f in new_pairs]),
        }
    return {
        "new_source": NEW_SOURCE,
        "new_label": "estimate",
        "min_days": MIN_DAYS,
        "horizons": horizons,
    }
