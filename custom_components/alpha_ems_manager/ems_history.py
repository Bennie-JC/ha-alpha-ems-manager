"""Pure helpers that feed realised load into the EMS-NG load learner.

No Home Assistant import: everything here takes plain values so it can be
tested without a running instance.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Any

from .ems.energy.load_flow import quarter_base_kwh
from .ems.forecast.load import BiasCorrectedLoadForecaster
from .ems.forecast.load_components import heating_energy_kwh
from .ems.forecast.pv import BUCKETS, DEFAULT_RHO, ArrayCorrection, PvForecaster
from .ems.forecast.state import LearnedState
from .ems.forecast.types import ForecastSeries, History
from .storage import SLOTS_PER_DAY, DayRecord, day_type_of, interval_start_utc

#: Today plus tomorrow at the widest (a fall-back day has 100 quarters).
ISSUED_CAP = 192
#: Quarters of the LP load buffer (a 100-quarter DST day still fits).
ALIGNMENT_BUFFER_CAP = 200
#: Closed days kept by the load forecast alignment block.
ALIGNMENT_ROWS = 7
#: The one synthetic PV array: the coordinator only has the all-site total.
PV_ARRAY = "total"


#: Roles whose sub-meter energy is taken out of the training basis and added
#: back to the LP load series. ``ev`` is handled by the legacy EV series
#: (``DayRecord.ev``), ``base`` and ``ignore`` are never subtracted.
FLEX_ROLES = ("airco", "boiler", "deferrable")
#: Number of finalised days behind ``role_quarter_means``.
ROLE_MEAN_DAYS = 14
LOAD_BASIS_TOTAL = "total"
LOAD_BASIS_KEY = "load_basis"
#: Day accumulator of the champion-only load trend (see ems_runtime.learned).
LOAD_TREND_DAY_KEY = "load_trend_day"
COMPONENT_BIAS_KEY = "component_bias"


def flex_roles(roles: Mapping[str, str] | Iterable[str]) -> frozenset[str]:
    """The classified flexible roles of a ``{statistic_id: role}`` map (or roles)."""
    values = roles.values() if isinstance(roles, Mapping) else roles
    return frozenset(role for role in values if role in FLEX_ROLES)


def base_quarter_kwh(
    measured_kwh: float | None,
    ev_kwh: float | None,
    ev_expected: bool,
    role_kwh: Mapping[str, float | None] | None,
    flex: Collection[str],
) -> float | None:
    """Base load of one quarter: household minus EV minus the classified roles.

    ``None`` when the household reading is missing, when an expected EV reading
    is missing, or when a classified role has no sample for the quarter: a gap
    is never zero-filled. Without ``flex`` this is the legacy baseline.
    """
    return quarter_base_kwh(measured_kwh, ev_kwh, ev_expected, role_kwh, flex)


def _role_sample(record: DayRecord, role: str, index: int) -> float | None:
    series = record.role_kwh.get(role)
    if series is None or not 0 <= index < len(series):
        return None
    return series[index]


def history_from_days(
    days: Iterable[DayRecord],
    before_day: date,
    tz: Any,
    flex: Collection[str] = (),
) -> History:
    """Return ``(aware start, base kWh)`` samples of finalised days.

    The value is the measured household energy with the flexible (EV) load
    removed and, for the classified roles in ``flex``, their sub-meter energy
    too. Days from ``before_day`` onwards are excluded and ``None`` values are
    skipped, never zero-filled. Sorted ascending by timestamp.
    """
    samples: list[tuple[datetime, float]] = []
    for record in days:
        if record.day >= before_day:
            continue
        for index in range(record.interval_count):
            value = base_quarter_kwh(
                record.measured[index],
                record.ev[index],
                record.ev_expected[index],
                {role: _role_sample(record, role, index) for role in flex},
                flex,
            )
            if value is None:
                continue
            samples.append((interval_start_utc(record.day, index, tz), value))
    samples.sort(key=lambda sample: sample[0])
    return samples


def role_quarter_means(
    days: Iterable[DayRecord],
    role: str,
    window_days: int = ROLE_MEAN_DAYS,
    skip_days: Collection[date] = (),
    day_type: str | None = None,
    holiday_period: bool = False,
) -> list[float]:
    """Mean energy of ``role`` per local slot over the last ``window_days`` days.

    ``None`` samples are ignored; a slot without any sample is 0.0. Days in
    ``skip_days`` are dropped before the window is taken; with ``day_type``
    only days of that type are averaged (the window is still the last
    ``window_days`` days).
    """
    sums = [0.0] * SLOTS_PER_DAY
    counts = [0] * SLOTS_PER_DAY
    kept = [r for r in days if r.day not in skip_days]
    window = sorted(kept, key=lambda r: r.day)[-window_days:]
    if day_type is not None:
        window = [r for r in window if r.day_type_with(holiday_period) == day_type]
    for record in window:
        for index in range(record.interval_count):
            sample = _role_sample(record, role, index)
            if sample is None:
                continue
            slot = record.local_slot(index)
            sums[slot] += sample
            counts[slot] += 1
    return [s / c if c else 0.0 for s, c in zip(sums, counts, strict=True)]


#: Fewest days of one day type behind a typed boiler mean (as the legacy profile).
MIN_TYPED_DAYS = 2
#: Clamp of the airco temperature factor, relative to the flat mean.
AIRCO_FACTOR_MIN = 0.5
AIRCO_FACTOR_MAX = 2.0


def airco_temperature_factor(
    day_kwh: float, slope: float, forecast_c: float, learned_mean_c: float
) -> float:
    """Factor on the airco flat mean for a day at ``forecast_c``.

    The learned mean belongs to days at ``learned_mean_c``; the heating slope
    (kWh per K) gives the shape: the day energy moves by
    ``slope * (deficit(forecast) - deficit(learned))``. Clamped to 0.5-2.0.
    """
    if day_kwh <= 0.0 or not slope > 0.0:
        return 1.0
    delta = heating_energy_kwh(slope, forecast_c) - heating_energy_kwh(
        slope, learned_mean_c
    )
    return min(AIRCO_FACTOR_MAX, max(AIRCO_FACTOR_MIN, (day_kwh + delta) / day_kwh))


def profiled_role_means(
    days: Sequence[DayRecord],
    role: str,
    local_days: Sequence[date],
    slots: Sequence[int],
    *,
    skip_days: Collection[date] = (),
    day_temps: Mapping[date, float] | None = None,
    forecast_temps: Mapping[date, float] | None = None,
    slope: float = 0.0,
    holiday_period: bool = False,
) -> list[float]:
    """Add-back of ``role`` per forecast step (``local_days``/``slots`` aligned).

    Fewer than ``ROLE_MEAN_DAYS`` finalised days: the flat legacy mean.
    Boiler: the mean of the same day type (at least ``MIN_TYPED_DAYS`` such
    days in the window, else flat), legionella days in ``skip_days`` left out.
    Airco: the flat mean scaled per forecast day by the temperature factor
    (needs the heating ``slope``, the forecast and the learned day
    temperatures, else flat). Other roles stay flat.
    """
    flat = role_quarter_means(days, role)
    if len({r.day for r in days}) < ROLE_MEAN_DAYS:
        return [flat[s] for s in slots]
    if role == "boiler":
        kept = [r for r in days if r.day not in skip_days]
        window = sorted(kept, key=lambda r: r.day)[-ROLE_MEAN_DAYS:]
        cache: dict[str, list[float]] = {}
        out = []
        for day, slot in zip(local_days, slots, strict=True):
            kind = day_type_of(day, holiday_period)
            if kind not in cache:
                n = sum(1 for r in window if r.day_type_with(holiday_period) == kind)
                cache[kind] = (
                    role_quarter_means(
                        days,
                        role,
                        skip_days=skip_days,
                        day_type=kind,
                        holiday_period=holiday_period,
                    )
                    if n >= MIN_TYPED_DAYS
                    else flat
                )
            out.append(cache[kind][slot])
        return out
    if role == "airco" and slope > 0.0 and day_temps and forecast_temps:
        window = sorted(days, key=lambda r: r.day)[-ROLE_MEAN_DAYS:]
        temps = [day_temps[r.day] for r in window if r.day in day_temps]
        if not temps:
            return [flat[s] for s in slots]
        learned_c = sum(temps) / len(temps)
        total = sum(flat)
        factors: dict[date, float] = {}
        out = []
        for day, slot in zip(local_days, slots, strict=True):
            if day not in factors:
                t = forecast_temps.get(day)
                factors[day] = (
                    1.0
                    if t is None or not math.isfinite(t)
                    else airco_temperature_factor(total, slope, t, learned_c)
                )
            out.append(flat[slot] * factors[day])
        return out
    return [flat[s] for s in slots]


def add_back_flexible(
    base: Sequence[float],
    role_means: Mapping[str, Sequence[float]],
    modelled: frozenset[str],
) -> list[float]:
    """LP load: the base forecast plus the mean of every flexible role that the
    Problem does not model as an asset (a modelled role is never added twice).

    ``role_means[role]`` is aligned with ``base`` (one value per step).
    """
    out = list(base)
    for role, means in role_means.items():
        if role in modelled:
            continue
        for i in range(len(out)):
            out[i] += means[i]
    return out


def ensure_load_basis(state: LearnedState, basis: str) -> LearnedState:
    """``state`` unchanged when its load basis matches, else a copy that drops
    the learned load bias, the component bias and the open trend-day accumulator
    (its quarters were scored on the old basis) and records the new basis."""
    if state.extra.get(LOAD_BASIS_KEY, LOAD_BASIS_TOTAL) == basis:
        return state
    extra = {
        k: v
        for k, v in state.extra.items()
        if k not in (LOAD_TREND_DAY_KEY, COMPONENT_BIAS_KEY)
    }
    return replace(state, load={}, extra={**extra, LOAD_BASIS_KEY: basis})


def load_basis(flex: Collection[str]) -> str:
    """``total`` without classified flexible roles, else ``base:`` + sorted roles."""
    return "base:" + ",".join(sorted(flex)) if flex else LOAD_BASIS_TOTAL


class FixedSeriesForecaster:
    """A ``Forecaster`` that returns a given series and ignores history."""

    def __init__(self, series: ForecastSeries | None) -> None:
        self._series = series

    def forecast(
        self, history: History, issued_at: datetime, horizon_steps: int
    ) -> ForecastSeries:
        if self._series is None:
            raise ValueError("no series configured")
        return self._series


def remember_issued(store: dict[datetime, float], items: Any) -> None:
    """Add ``(quarter start, value)`` pairs once; keep the newest ``ISSUED_CAP``.

    A value stored earlier is never replaced, so it stays the one issued before
    its quarter.
    """
    for key, value in items:
        store.setdefault(key, float(value))
    while len(store) > ISSUED_CAP:
        del store[min(store)]


def issued_base_by_quarter(view: Any, tz: Any) -> dict[datetime, float]:
    """Return the legacy baseline per quarter start (UTC), today and tomorrow."""
    issued: dict[datetime, float] = {}
    for forecast in (view.baseline_today, view.forecast_tomorrow):
        if forecast is None:
            continue
        for index, value in enumerate(forecast.intervals):
            if value is None:
                continue
            issued[interval_start_utc(forecast.day, index, tz)] = float(value)
    while len(issued) > ISSUED_CAP:
        del issued[min(issued)]
    return issued


def learned_load_series(
    state: dict[str, Any],
    legacy: ForecastSeries,
    history: History,
    now: datetime,
    tz: Any,
    min_samples: int = 8,
) -> ForecastSeries | None:
    """Return the bias-corrected load series, or ``None`` to use the legacy one.

    ``None`` when the learned state is empty, no bucket reached ``min_samples``,
    or the result has the wrong length or a non-finite value. Exceptions of the
    learner propagate; the caller decides how to log them.
    """
    if not state:
        return None
    counts = state.get("count") or []
    if not counts or max(int(c) for c in counts) < min_samples:
        return None
    steps = len(legacy.p50)
    # Buckets are keyed on local time: hand the learner a local-time start.
    base = replace(legacy, start=legacy.start.astimezone(tz))
    forecaster = BiasCorrectedLoadForecaster.from_state(
        state, FixedSeriesForecaster(base), min_samples=min_samples
    )
    series = forecaster.forecast(history, now, steps)
    for values in (series.p10, series.p50, series.p90):
        if len(values) != steps or not all(math.isfinite(v) for v in values):
            return None
    return series


def _pv_day_values(forecast: Any) -> list[float | None] | None:
    if forecast is None or not getattr(forecast, "available", True):
        return None
    return list(getattr(forecast, "intervals", ()) or ())


def issued_pv_by_quarter(view: Any, tz: Any) -> dict[datetime, float]:
    """Return the legacy PV P50 per quarter start (UTC), today and tomorrow."""
    issued: dict[datetime, float] = {}
    for forecast in (
        view.pv_forecasts.get(view.today),
        view.pv_forecasts.get(view.tomorrow),
    ):
        values = _pv_day_values(forecast)
        if values is None:
            continue
        for index, value in enumerate(values):
            if value is None:
                continue
            issued[interval_start_utc(forecast.target_day, index, tz)] = float(value)
    while len(issued) > ISSUED_CAP:
        del issued[min(issued)]
    return issued


def pv_series_with_bands(
    legacy_pv: ForecastSeries, view: Any, now: datetime
) -> ForecastSeries:
    """Return ``legacy_pv`` (the P50) with the Solcast P10/P90 bands attached.

    A band value that is missing, of a day whose band length does not match its
    interval count, or on the wrong side of the P50, collapses to the P50.
    """
    steps = len(legacy_pv.p50)
    p10: list[float] = []
    p90: list[float] = []
    for day in (view.today, view.tomorrow):
        if len(p10) >= steps:
            break
        forecast = view.pv_forecasts.get(day)
        count = getattr(forecast, "interval_count", 0)
        values = _pv_day_values(forecast)
        if values is None or len(values) != count:
            break
        lows = tuple(getattr(forecast, "p10", ()) or ())
        highs = tuple(getattr(forecast, "p90", ()) or ())
        for index in range(count):
            at = len(p10)
            if at >= steps:
                break
            mid = legacy_pv.p50[at]
            low = lows[index] if len(lows) == count else None
            high = highs[index] if len(highs) == count else None
            low = mid if low is None or not math.isfinite(low) else low
            high = mid if high is None or not math.isfinite(high) else high
            p10.append(max(0.0, min(low, mid)))
            p90.append(max(high, mid))
    # Anything the days did not cover keeps the flat P50.
    p10.extend(legacy_pv.p50[len(p10) :])
    p90.extend(legacy_pv.p50[len(p90) :])
    return replace(legacy_pv, p10=tuple(p10), p90=tuple(p90))


class _LocalClock:
    """Hands the correction the local clock its buckets are keyed on."""

    def __init__(self, correction: ArrayCorrection, tz: Any) -> None:
        self._correction = correction
        self._tz = tz

    def factor(self, array: str, ts: datetime) -> float:
        return self._correction.factor(array, ts.astimezone(self._tz))


def corrected_pv_series(
    state: dict[str, Any],
    legacy_pv: ForecastSeries,
    view: Any,
    now: datetime,
    tz: Any,
) -> ForecastSeries | None:
    """Return the learned-corrected PV series, or ``None`` to use the legacy one.

    ``None`` when nothing has been learned yet or the result is malformed.
    Exceptions of the correction propagate; the caller decides how to log them.
    """
    if not state or not state.get("factors"):
        return None
    steps = len(legacy_pv.p50)
    banded = pv_series_with_bands(legacy_pv, view, now)
    clock = _LocalClock(ArrayCorrection.from_dict(state), tz)
    series = PvForecaster.combine(
        {PV_ARRAY: banded},
        clock,  # type: ignore[arg-type]
        DEFAULT_RHO,
    )
    for values in (series.p10, series.p50, series.p90):
        if len(values) != steps or not all(
            math.isfinite(v) and v >= 0.0 for v in values
        ):
            return None
    return series


def teach_pv_quarter_closed(
    state: dict[str, Any], local_ts: datetime, actual_kwh: float, issued_kwh: float
) -> tuple[dict[str, Any], list[tuple[date, list[float], list[float]]]]:
    """Like ``teach_pv_quarter``, also returning the days it closed.

    Each closed day is ``(day, actual, forecast)`` with one value per
    time-of-day bucket (kWh summed over the bucket, in bucket order), the
    only resolution the correction keeps. Pure: no state besides the result.
    """
    correction = ArrayCorrection.from_dict(state) if state else ArrayCorrection()
    today = local_ts.date()
    pending = correction.to_dict()["pending"]
    closed: list[tuple[date, list[float], list[float]]] = []
    for day in sorted(
        {date.fromisoformat(i[2]) for i in pending if i[2] < today.isoformat()}
    ):
        sums = {
            item[1]: (item[3], item[4])
            for item in pending
            if item[0] == PV_ARRAY and date.fromisoformat(item[2]) == day
        }
        buckets = [b for b in BUCKETS if b in sums]
        if buckets:
            closed.append(
                (
                    day,
                    [sums[b][0] for b in buckets],
                    [sums[b][1] for b in buckets],
                )
            )
        correction.close_day(day)
    correction.update(PV_ARRAY, local_ts, actual_kwh, issued_kwh)
    return correction.to_dict(), closed


def teach_pv_quarter(
    state: dict[str, Any], local_ts: datetime, actual_kwh: float, issued_kwh: float
) -> dict[str, Any]:
    """Return the PV correction state after one realised quarter.

    Earlier local days still pending are closed first, so a day is closed when
    the first quarter of a later day arrives (also after a restart).
    """
    return teach_pv_quarter_closed(state, local_ts, actual_kwh, issued_kwh)[0]
