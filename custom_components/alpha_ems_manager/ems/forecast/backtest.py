"""Causal backtest of the household base-load forecast on stored closed days.

Pure Python, no Home Assistant import. For each closed day D the three load
sources (legacy, learned, weather) are built from the days strictly before D
only and compared with the realised base load of D. The report holds numbers
and fixed names only: no entity ids, no raw series, no single-quarter
timestamps.

It measures **stored days** (quarter values as the store keeps them), which
are coarser than the live quarters a running forecast sees.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

SLOTS_PER_DAY = 96
BLOCK_SLOTS = 24  # 6 hours
BLOCKS = SLOTS_PER_DAY // BLOCK_SLOTS
WINDOWS = (7, 28)
SOURCES = ("legacy", "learned", "weather")
#: Same threshold as the reliability sensor (``sensor_provider``).
MIN_SCORED_QUARTERS = 96
LEARNED_MAX_DAYS = 28
WEATHER_MIN_DAYS = 7

STATUS_OK = "ok"
STATUS_NO_CLOSED_DAYS = "no_closed_days"
STATUS_FEW_QUARTERS = "fewer_than_96_scored_quarters"
STATUS_NO_TEMPERATURE = "no_temperature_history"
#: Why the weather source scored zero quarters (``zero_reason``).
REASON_NO_DAY_TEMPERATURES = "no_day_temperatures"
REASON_FEW_TEMPERATURE_DAYS = "fewer_than_7_prior_days_with_temperature"
REASON_NO_FIT = "no_usable_temperature_fit"

Slots = Sequence[float]
#: Builds the forecast of one day from the (chronological) prior days.
Builder = Callable[["Sequence[BacktestDay]", "BacktestDay"], "list[float]"]


@dataclass(frozen=True)
class BacktestDay:
    """Realised base kWh per wall-clock quarter slot (NaN = unknown)."""

    day: date
    base: tuple[float, ...]
    temp_c: float | None = None


def _mean_profile(days: Sequence[BacktestDay]) -> list[float]:
    out = []
    for i in range(SLOTS_PER_DAY):
        vals = [d.base[i] for d in days if math.isfinite(d.base[i])]
        out.append(sum(vals) / len(vals) if vals else math.nan)
    return out


def legacy_forecast(prior: Sequence[BacktestDay], target: BacktestDay) -> list[float]:
    """Mean base load per slot of all prior days."""
    return _mean_profile(prior)


def learned_forecast(prior: Sequence[BacktestDay], target: BacktestDay) -> list[float]:
    """Mean per slot of the latest same-day-type prior days (weekday/weekend)."""
    weekend = target.day.weekday() >= 5
    same = [d for d in prior if (d.day.weekday() >= 5) == weekend]
    return _mean_profile(same[-LEARNED_MAX_DAYS:] or prior)


def weather_forecast(prior: Sequence[BacktestDay], target: BacktestDay) -> list[float]:
    """Legacy shape scaled to a day total fitted linearly on the mean temperature.

    All-NaN without a temperature for the target or enough prior days with one.
    """
    nan = [math.nan] * SLOTS_PER_DAY
    if target.temp_c is None:
        return nan
    pts = [
        (d.temp_c, sum(d.base))
        for d in prior
        if d.temp_c is not None and all(math.isfinite(v) for v in d.base)
    ]
    if len(pts) < WEATHER_MIN_DAYS:
        return nan
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    if sxx == 0:
        return nan
    slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    total = my + slope * (target.temp_c - mx)
    shape = _mean_profile(prior)
    shape_sum = sum(v for v in shape if math.isfinite(v))
    if total <= 0 or shape_sum <= 0 or any(not math.isfinite(v) for v in shape):
        return nan
    return [v * total / shape_sum for v in shape]


DEFAULT_BUILDERS: Mapping[str, Builder] = {
    "legacy": legacy_forecast,
    "learned": learned_forecast,
    "weather": weather_forecast,
}


def build_days(
    records: Sequence[object],
    base_of: Callable[[object, int], float | None],
    temps: Mapping[date, float] | None = None,
) -> tuple[list[BacktestDay], int]:
    """Closed days as ``BacktestDay``; returns ``(days, skipped_non_96)``.

    A day whose ``interval_count`` is not 96 (DST) is skipped, as the learned
    base profile does, so it never corrupts a neighbour.
    """
    days: list[BacktestDay] = []
    skipped = 0
    for rec in sorted(records, key=lambda r: r.day):  # type: ignore[attr-defined]
        if rec.interval_count != SLOTS_PER_DAY:  # type: ignore[attr-defined]
            skipped += 1
            continue
        base = []
        for i in range(SLOTS_PER_DAY):
            v = base_of(rec, i)
            base.append(math.nan if v is None else float(v))
        days.append(BacktestDay(rec.day, tuple(base), (temps or {}).get(rec.day)))  # type: ignore[attr-defined]
    return days, skipped


#: Base-load band: needs this many scored days per 6 hour block, else no band.
SPREAD_MIN_DAYS = 14
#: Backtest window (days) for the band.
SPREAD_WINDOW_DAYS = 28
#: Cap on the relative half-width of the band (+-60 %).
SPREAD_CAP = 0.6


def base_error_spread(
    days: Sequence[BacktestDay],
    window: int = SPREAD_WINDOW_DAYS,
    min_days: int = SPREAD_MIN_DAYS,
    cap: float = SPREAD_CAP,
) -> list[tuple[float, float]] | None:
    """Relative error quantiles per 6 hour block of the learned base forecast.

    Per scored day and block: ``actual / forecast - 1`` of the block sums, for
    the last ``window`` days. Returns per block ``(low, high)`` with
    ``-cap <= low <= 0 <= high <= cap`` (the 10 % and 90 % quantiles), or
    ``None`` when any block has fewer than ``min_days`` scored days.
    """
    rel: list[list[float]] = [[] for _ in range(BLOCKS)]
    start = max(1, len(days) - window)
    for idx in range(start, len(days)):
        target = days[idx]
        fc = learned_forecast(days[:idx], target)
        for b in range(BLOCKS):
            sl = slice(b * BLOCK_SLOTS, (b + 1) * BLOCK_SLOTS)
            pairs = [
                (y, f)
                for y, f in zip(target.base[sl], fc[sl], strict=True)
                if math.isfinite(y) and math.isfinite(f)
            ]
            if len(pairs) < BLOCK_SLOTS:
                continue
            total_f = sum(f for _, f in pairs)
            if total_f > 0.0:
                rel[b].append(sum(y for y, _ in pairs) / total_f - 1.0)
    if any(len(r) < min_days for r in rel):
        return None
    out = []
    for r in rel:
        lo, hi = sorted(_quantile(r, q) for q in (0.1, 0.9))
        out.append((min(0.0, max(-cap, lo)), max(0.0, min(cap, hi))))
    return out


def _quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _score_day(
    actual: Slots, forecast: Slots
) -> tuple[float, float, list[float], list[int]]:
    """``(sum_actual, sum_error, abs_error_per_block, count_per_block)``."""
    s_act = s_err = 0.0
    abs_b = [0.0] * BLOCKS
    cnt_b = [0] * BLOCKS
    for i, (y, f) in enumerate(zip(actual, forecast, strict=True)):
        if not (math.isfinite(y) and math.isfinite(f)):
            continue
        s_act += y
        s_err += f - y
        abs_b[i // BLOCK_SLOTS] += abs(f - y)
        cnt_b[i // BLOCK_SLOTS] += 1
    return s_act, s_err, abs_b, cnt_b


def _zero_reason(days: Sequence[BacktestDay]) -> str:
    """First condition that leaves the weather source without a scored quarter."""
    with_temp = sum(1 for d in days if d.temp_c is not None)
    if with_temp == 0:
        return REASON_NO_DAY_TEMPERATURES
    if with_temp <= WEATHER_MIN_DAYS:
        return REASON_FEW_TEMPERATURE_DAYS
    return REASON_NO_FIT


def _aggregate(rows: list[tuple], source: str) -> dict:
    scored = sum(sum(r[3]) for r in rows)
    s_act = sum(r[0] for r in rows)
    s_err = sum(r[1] for r in rows)
    if scored == 0:
        status = (
            STATUS_NO_TEMPERATURE
            if source == "weather" and rows
            else STATUS_FEW_QUARTERS
        )
    elif scored < MIN_SCORED_QUARTERS:
        status = STATUS_FEW_QUARTERS
    else:
        status = STATUS_OK
    block_mae = []
    for b in range(BLOCKS):
        c = sum(r[3][b] for r in rows)
        block_mae.append(round(sum(r[2][b] for r in rows) / c, 4) if c else None)
    return {
        "status": status,
        "scored_quarters": scored,
        "days_scored": sum(1 for r in rows if sum(r[3])),
        "bias_pct": round(100.0 * s_err / s_act, 2) if s_act > 0 else None,
        "mae_kwh": (
            round(sum(r[2][b] for r in rows for b in range(BLOCKS)) / scored, 4)
            if scored
            else None
        ),
        "mae_kwh_by_6h_block": block_mae,
    }


def run_backtest(
    days: Sequence[BacktestDay],
    builders: Mapping[str, Builder] | None = None,
    windows: Sequence[int] = WINDOWS,
) -> dict:
    """Backtest every source over the last ``windows`` closed days.

    Day D is forecast from ``days[:index(D)]`` only. The first day has no
    prior days and is not scored.
    """
    builders = builders or DEFAULT_BUILDERS
    per_source: dict[str, list[tuple[date, tuple]]] = {s: [] for s in builders}
    for idx in range(1, len(days)):
        target = days[idx]
        prior = days[:idx]
        for name, build in builders.items():
            fc = build(prior, target)
            per_source[name].append((target.day, _score_day(target.base, fc)))
    last = days[-1].day if days else None
    out: dict = {}
    for name, scored_days in per_source.items():
        out[name] = {}
        for w in windows:
            rows = [
                row
                for d, row in scored_days
                if last is not None and (last - d).days < w
            ]
            if not rows:
                out[name][f"{w}d"] = {
                    "status": STATUS_NO_CLOSED_DAYS,
                    "scored_quarters": 0,
                    "days_scored": 0,
                    "bias_pct": None,
                    "mae_kwh": None,
                    "mae_kwh_by_6h_block": [None] * BLOCKS,
                }
            else:
                agg = _aggregate(rows, name)
                if agg["status"] == STATUS_NO_TEMPERATURE:
                    agg["zero_reason"] = _zero_reason(days)
                out[name][f"{w}d"] = agg
    return {
        "scope": "stored_days",
        "closed_days": len(days),
        "days_with_temperature": sum(1 for d in days if d.temp_c is not None),
        "min_scored_quarters": MIN_SCORED_QUARTERS,
        "sources": out,
    }
