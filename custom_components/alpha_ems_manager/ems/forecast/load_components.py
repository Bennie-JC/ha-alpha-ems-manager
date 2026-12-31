"""Heating component of the load forecast.

Pure module: no Home Assistant imports. Daily heating energy is
``slope * max(0, HEATING_BALANCE_C - mean_temp_c)`` with ``slope >= 0``, fitted
robustly (Theil-Sen start, outlier days dropped, least-squares refit) on clean
daily base-load rows. It is independent of ``SignatureModel`` and of the stored
``thermal["base"]`` signature.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Collection, Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np

from ...const import FORECAST_WINDOW_WEIGHTS, FORECAST_WINDOWS
from .backtest import SPREAD_CAP
from .load import ERROR_WINDOW, MIN_ERRORS_FOR_BAND
from .types import ForecastSeries
from .weather_load import SLOTS_PER_DAY, weather_load_series

if TYPE_CHECKING:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from ...storage import DayRecord
    from .signature_roles import BaseDay

HEATING_BALANCE_C = 16.0
MIN_CLEAN_DAYS = 14
MIN_HEATING_DAYS = 3
# Days off the Theil-Sen line by more than this many robust sigmas are dropped.
OUTLIER_MAD_K = 3.0
MAD_TO_SIGMA = 1.4826

HEATING_OK = "ok"
HEATING_TOO_FEW_DAYS = "too_few_days"
HEATING_NO_SLOPE = "no_slope"

BOILER_ROLE = "boiler"
BOILER_SLOTS = 96
BOILER_OK = "ok"
BOILER_NO_BOILER = "no_boiler"
BOILER_NO_ROLE = BOILER_NO_BOILER
BOILER_NO_FORECAST = "no_forecast"
BOILER_MODELLED = "modelled"

# Same bounds as the clamp of ``BiasCorrectedLoadForecaster``.
COMPONENT_BIAS_CLAMP = (0.5, 2.0)
# The component bias is a median of per-block ratios over four weeks of
# samples, so one outlier week (a minority of blocks) cannot move it.
COMPONENT_BIAS_BLOCK = SLOTS_PER_DAY
COMPONENT_BIAS_WINDOW = 4 * ERROR_WINDOW
COMPONENTS = ("base", "heating", "boiler")

FALLBACK_NONE = "none"
FALLBACK_NO_TEMPERATURE = "no_temperature"
FALLBACK_NO_HEATING = "no_heating"
FALLBACK_NO_HISTORY = "no_history"


def heating_energy_kwh(slope: float, temp_c: float) -> float:
    """Daily heating energy (kWh) at a mean temperature; zero at or above 16 C."""
    return slope * max(0.0, HEATING_BALANCE_C - temp_c)


def _result(status: str, slope: float, days: int) -> dict[str, Any]:
    return {
        "status": status,
        "slope_kwh_per_k": slope,
        "t_heat": HEATING_BALANCE_C,
        "days": days,
    }


def _ols(pts: Sequence[tuple[float, float]]) -> tuple[float, float] | None:
    """Ordinary least squares ``(intercept, slope)``; ``None`` without spread."""
    n = len(pts)
    mean_x = sum(x for x, _ in pts) / n
    mean_y = sum(y for _, y in pts) / n
    sxx = sum((x - mean_x) ** 2 for x, _ in pts)
    if sxx <= 0.0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in pts) / sxx
    return mean_y - slope * mean_x, slope


def _theil_sen(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Median pairwise slope and the median intercept; ``x`` must have spread."""
    i, j = np.triu_indices(len(x), 1)
    dx = x[j] - x[i]
    keep = dx != 0.0
    slope = float(np.median((y[j] - y[i])[keep] / dx[keep]))
    return float(np.median(y - slope * x)), slope


def fit_heating(days: Sequence[BaseDay]) -> dict[str, Any]:
    """Fit ``base_kwh = a + slope * HDD`` with ``slope >= 0`` on the clean days.

    Robust: a Theil-Sen line first, then days further than ``OUTLIER_MAD_K``
    robust sigmas from it are dropped and the rest is refitted by least
    squares, so an outlier week (a minority of the days) cannot move the slope.
    """
    pts: list[tuple[float, float]] = []
    for d in days:
        temp = d.row.mean_temp_c
        kwh = d.base_kwh
        if kwh is None or not math.isfinite(kwh):
            continue
        if temp is None or not math.isfinite(temp):
            continue
        pts.append((max(0.0, HEATING_BALANCE_C - temp), float(kwh)))
    n = len(pts)
    if n < MIN_CLEAN_DAYS:
        return _result(HEATING_TOO_FEW_DAYS, 0.0, n)
    if sum(1 for hdd, _ in pts if hdd > 0.0) < MIN_HEATING_DAYS:
        return _result(HEATING_NO_SLOPE, 0.0, n)
    if _ols(pts) is None:
        return _result(HEATING_NO_SLOPE, 0.0, n)
    x = np.array([p[0] for p in pts])
    y = np.array([p[1] for p in pts])
    intercept, slope = _theil_sen(x, y)
    res = y - intercept - slope * x
    med = float(np.median(res))
    limit = max(
        OUTLIER_MAD_K * MAD_TO_SIGMA * float(np.median(np.abs(res - med))), 1e-9
    )
    kept = [p for p, r in zip(pts, res, strict=True) if abs(r - med) <= limit]
    refit = _ols(kept) if len(kept) >= MIN_CLEAN_DAYS else None
    if refit is not None:
        slope = refit[1]
    if not math.isfinite(slope) or slope <= 0.0:
        return _result(HEATING_NO_SLOPE, 0.0, n)
    return _result(HEATING_OK, slope, n)


HEATING_PATTERN_KERNEL = (0.25, 0.5, 0.25)


def learn_heating_pattern(
    cold_days: Sequence[Sequence[float | None]], base_profile: np.ndarray
) -> np.ndarray | None:
    """Normalised 96-slot hour-of-day pattern of the heating load, or ``None``.

    ``cold_days`` holds, per clean heating day (mean temperature below the
    balance point), the measured base kWh per quarter slot (``None`` = gap).
    Per day the residual above ``base_profile`` (floored at 0, unfilled profile
    slots count as 0) is normalised to sum 1; days with a gap or without any
    residual are skipped. The mean over days is smoothed with a circular
    3-slot kernel, floored at 0 and renormalised to sum 1. Fewer than
    ``MIN_CLEAN_DAYS`` usable days, or an all-zero result, gives ``None`` (the
    caller then spreads flat).
    """
    profile = np.nan_to_num(np.asarray(base_profile, dtype=float), nan=0.0)
    shapes: list[np.ndarray] = []
    for day in cold_days:
        if len(day) != SLOTS_PER_DAY or any(
            v is None or not math.isfinite(v) for v in day
        ):
            continue
        residual = np.maximum(np.asarray(day, dtype=float) - profile, 0.0)
        total = float(residual.sum())
        if total > 0.0:
            shapes.append(residual / total)
    if len(shapes) < MIN_CLEAN_DAYS:
        return None
    mean = np.mean(shapes, axis=0)
    smooth = sum(
        w * np.roll(mean, k)
        for w, k in zip(HEATING_PATTERN_KERNEL, (1, 0, -1), strict=True)
    )
    smooth = np.maximum(np.nan_to_num(smooth, nan=0.0), 0.0)
    total = float(smooth.sum())
    if not math.isfinite(total) or total <= 0.0:
        return None
    return smooth / total


class _Const:
    """Signature stand-in: base profile as is (``default``) or zero-width shape."""

    def __init__(self, status: str, slope: float = 0.0) -> None:
        self.status = status
        self._slope = slope

    def predict(self, temp_c: float) -> float:
        return heating_energy_kwh(self._slope, temp_c)


class ComponentBias:
    """Windowed multiplicative bias per load component (base, heating, boiler).

    The last ``COMPONENT_BIAS_WINDOW`` samples of a component are cut, from the
    newest back, into blocks of ``COMPONENT_BIAS_BLOCK`` samples (an older
    partial block is ignored). The correction is the median over the blocks of
    ``sum(actual) / sum(forecast)``, clamped to ``COMPONENT_BIAS_CLAMP`` and
    neutral (1.0) below ``MIN_ERRORS_FOR_BAND`` samples. The median keeps an
    outlier week from steering the forecast once it is a minority of the
    window. Forecasts are the raw (uncorrected) component values. Pure, in memory.
    """

    def __init__(self) -> None:
        self._samples: dict[str, deque[tuple[float, float]]] = {
            c: deque(maxlen=COMPONENT_BIAS_WINDOW) for c in COMPONENTS
        }

    def to_dict(self) -> dict[str, list[list[float]]]:
        """JSON-safe snapshot: per component the samples as ``[actual, forecast]``."""
        return {c: [[a, f] for a, f in buf] for c, buf in self._samples.items()}

    @classmethod
    def from_dict(cls, raw: Any) -> ComponentBias:
        """Restore a snapshot; corrupt input gives a neutral bias, never raises.

        Each row is validated with the same rules as ``record`` and each
        component is cut to the newest ``COMPONENT_BIAS_WINDOW`` samples.
        """
        bias = cls()
        if not isinstance(raw, dict):
            return bias
        for component in COMPONENTS:
            rows = raw.get(component)
            if not isinstance(rows, (list, tuple)):
                continue
            for row in rows[-COMPONENT_BIAS_WINDOW:]:
                try:
                    actual, forecast = row
                    if isinstance(actual, bool) or isinstance(forecast, bool):
                        raise TypeError
                    actual, forecast = float(actual), float(forecast)
                except (TypeError, ValueError):
                    continue
                bias.record(component, actual, forecast)
        return bias

    def record(self, component: str, actual: float | None, forecast: float) -> None:
        """Add one quarter; skip unknown components and unusable values."""
        buf = self._samples.get(component)
        if buf is None or actual is None:
            return
        if not (math.isfinite(actual) and math.isfinite(forecast)):
            return
        if actual < 0.0 or forecast <= 0.0:
            return
        buf.append((float(actual), float(forecast)))

    def correction(self, component: str) -> float:
        buf = self._samples.get(component)
        if not buf or len(buf) < MIN_ERRORS_FOR_BAND:
            return 1.0
        samples = list(buf)
        ratios = []
        for end in range(len(samples), COMPONENT_BIAS_BLOCK - 1, -COMPONENT_BIAS_BLOCK):
            block = samples[end - COMPONENT_BIAS_BLOCK : end]
            total_f = sum(f for _, f in block)
            if total_f > 0.0:
                ratios.append(sum(a for a, _ in block) / total_f)
        if not ratios:
            return 1.0
        ratio = float(np.median(ratios))
        low, high = COMPONENT_BIAS_CLAMP
        return min(max(ratio, low), high)

    def record_quarter(
        self,
        actual: float,
        components: tuple[float, float, float],
        boiler_actual: float | None,
    ) -> None:
        """Teach one quarter from the base-load actual and its issued parts.

        Boiler: its own sub-meter. Base: only when no heating was forecast.
        Heating: the remainder after the corrected base, floored at 0.
        """
        base_fc, heating_fc, boiler_fc = components
        self.record("boiler", boiler_actual, boiler_fc)
        if heating_fc <= 0.0:
            self.record("base", actual, base_fc)
        else:
            rest = max(0.0, actual - base_fc * self.correction("base"))
            self.record("heating", rest, heating_fc)


def compose_load(
    base_profile: np.ndarray,
    heating_slope: float,
    boiler_profile: Sequence[float] | None,
    temps_c: np.ndarray,
    sigma: np.ndarray,
    now: datetime,
    start: datetime,
    tz: ZoneInfo,
    sigma_table: Sequence[tuple[float, float]] | None = None,
    bias: ComponentBias | None = None,
    heating_pattern: np.ndarray | None = None,
    base_spread: Sequence[tuple[float, float]] | None = None,
) -> tuple[ForecastSeries, tuple[tuple[float, float, float], ...]]:
    """House load = base profile + heating + boiler, per quarter from ``start``.

    ``base_profile`` is the 96-slot mean base kWh (NaN = unfilled) on the
    non-heating, non-boiler basis: ``ems_runner._base_profile`` removes the
    heating inside the training days (when the heating fit is ``ok``) so it
    is not added a second time here. Heating is ``heating_energy_kwh`` per local
    day, spread over that day's quarters by the existing
    ``weather_load_series`` (not a second spreading routine): with the learned
    ``heating_pattern`` (96 slots, see ``learn_heating_pattern``) or, when it
    is ``None`` or all zero, flat (a heating load such as a heat pump keeps
    running at night, where the base profile is low). The day sum is the same
    either way. The base
    part keeps the base-profile shape.
    ``boiler_profile`` is kWh per quarter (``None`` = no boiler part). The
    P10/P90 band comes from ``sigma`` (or ``sigma_table``) on the heating part
    and, with ``base_spread`` (per 6 hour local block the relative ``(low,
    high)`` backtest error, see ``backtest.base_error_spread``), also on the
    base part: ``p50 * (1 + low)`` and ``p50 * (1 + high)``. Without a usable
    ``base_spread`` the base is the same in all three, as is the boiler. P50
    never depends on the spread. Returns the series and per
    quarter the raw ``(base, heating, boiler)`` kWh; the series is their sum with
    each part multiplied by its ``bias`` correction (none = 1.0).
    """
    steps = len(temps_c)
    weights = np.ones(SLOTS_PER_DAY)
    if heating_pattern is not None:
        pattern = np.asarray(heating_pattern, dtype=float)
        if pattern.shape != (SLOTS_PER_DAY,):
            raise ValueError("heating_pattern must have one value per slot")
        if (
            np.all(np.isfinite(pattern))
            and np.all(pattern >= 0.0)
            and float(pattern.sum()) > 0.0
        ):
            weights = pattern
    if boiler_profile is not None and len(boiler_profile) != steps:
        raise ValueError("boiler_profile must have one value per quarter")
    base, _ = weather_load_series(
        _Const("default"), base_profile, temps_c, sigma, now, start, tz
    )
    heat, _ = weather_load_series(
        _Const("ok", max(0.0, heating_slope)),
        base_profile,
        temps_c,
        sigma,
        now,
        start,
        tz,
        sigma_table=sigma_table,
        weights=weights,
    )
    boiler = [0.0] * steps if boiler_profile is None else list(boiler_profile)
    lows, highs = _base_band_factors(base_spread, start, steps, tz)
    kb, kh, ko = (1.0, 1.0, 1.0)
    if bias is not None:
        kb, kh, ko = (bias.correction(c) for c in COMPONENTS)
    series = replace(
        base,
        p10=tuple(
            kb * b * lo + kh * h + ko * o
            for b, h, o, lo in zip(base.p50, heat.p10, boiler, lows, strict=True)
        ),
        p50=tuple(
            kb * b + kh * h + ko * o
            for b, h, o in zip(base.p50, heat.p50, boiler, strict=True)
        ),
        p90=tuple(
            kb * b * hi + kh * h + ko * o
            for b, h, o, hi in zip(base.p50, heat.p90, boiler, highs, strict=True)
        ),
    )
    components = tuple(
        (float(b), float(h), float(o))
        for b, h, o in zip(base.p50, heat.p50, boiler, strict=True)
    )
    return series, components


def _base_band_factors(
    spread: Sequence[tuple[float, float]] | None,
    start: datetime,
    steps: int,
    tz: ZoneInfo,
) -> tuple[list[float], list[float]]:
    """Per quarter multipliers (low, high) for the base part; 1.0 when unusable."""
    neutral = ([1.0] * steps, [1.0] * steps)
    if spread is None or len(spread) != 4:
        return neutral
    try:
        pairs = [(float(lo), float(hi)) for lo, hi in spread]
    except (TypeError, ValueError):
        return neutral
    cap = SPREAD_CAP
    if not all(math.isfinite(lo) and math.isfinite(hi) for lo, hi in pairs):
        return neutral
    # Ordered and capped: -cap <= low <= 0 <= high <= cap.
    pairs = [(min(0.0, max(-cap, lo)), max(0.0, min(cap, hi))) for lo, hi in pairs]
    lows, highs = [], []
    for i in range(steps):
        local = (start + timedelta(minutes=15 * i)).astimezone(tz)
        lo, hi = pairs[local.hour // 6]
        lows.append(1.0 + lo)
        highs.append(1.0 + hi)
    return lows, highs


def boiler_profile(
    days: Sequence[DayRecord],
    blend_windows: Sequence[int] = FORECAST_WINDOWS,
    modelled: bool = False,
    skip_days: Collection[date] = (),
) -> tuple[list[float], str]:
    """Learned boiler energy per local quarter slot (kWh) and a status.

    The blend of the per-slot role means over ``blend_windows`` with
    ``FORECAST_WINDOW_WEIGHTS`` renormalised over the windows that hold boiler
    data. It is the weather-path counterpart of ``add_back_flexible``: the base
    profile already excludes the boiler, so this is added on top once. Zeros
    with ``BOILER_MODELLED`` when the boiler is an LP asset (never added twice)
    and with ``BOILER_NO_ROLE`` when there is no boiler history. Days in
    ``skip_days`` (legionella run days) are left out before the windows are cut.
    """
    from ...ems_history import role_quarter_means

    zeros = [0.0] * BOILER_SLOTS
    if modelled:
        return zeros, BOILER_MODELLED
    ordered = sorted((r for r in days if r.day not in skip_days), key=lambda r: r.day)
    blended = [0.0] * BOILER_SLOTS
    total = 0.0
    for window in blend_windows:
        recent = ordered[-window:]
        if not any(
            s is not None for r in recent for s in (r.role_kwh.get(BOILER_ROLE) or ())
        ):
            continue
        weight = FORECAST_WINDOW_WEIGHTS.get(window, 0.0)
        means = role_quarter_means(recent, BOILER_ROLE, window)
        for i, value in enumerate(means):
            blended[i] += weight * value
        total += weight
    if total <= 0.0:
        return zeros, BOILER_NO_ROLE
    return [max(0.0, v / total) for v in blended], BOILER_OK


#: A closed day counts as an airco day above this measured airco energy.
AIRCO_ACTIVE_KWH = 0.5
#: Weekday numbers (``date.weekday()``) that count as weekend.
WEEKEND_FIRST_WEEKDAY = 5
DRIVER_FLAGS = ("airco_active", "absent", "holiday", "weekend", "heating_day")
DRIVER_LABEL = (
    "descriptive split by flag group, not a causal model: a day can sit in "
    "several groups at once"
)


def driver_flags(drivers: Any) -> dict[str, bool | None]:
    """The driver flags of one day's ``load_error_drivers`` (None = unknown)."""
    d = drivers if isinstance(drivers, dict) else {}

    def num(key: str) -> float | None:
        v = d.get(key)
        ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        return float(v) if ok and math.isfinite(v) else None

    airco, temp, weekday = num("airco_kwh"), num("outdoor_mean_c"), num("weekday")
    return {
        "airco_active": None if airco is None else airco > AIRCO_ACTIVE_KWH,
        "absent": d.get("absent") if isinstance(d.get("absent"), bool) else None,
        "holiday": d.get("holiday") if isinstance(d.get("holiday"), bool) else None,
        "weekend": None if weekday is None else weekday >= WEEKEND_FIRST_WEEKDAY,
        "heating_day": None if temp is None else temp < HEATING_BALANCE_C,
    }


def _group(days: list[tuple[float, float]]) -> dict[str, Any]:
    actual = math.fsum(a for _e, a in days)
    out: dict[str, Any] = {"days": len(days), "bias_pct": None, "wape_pct": None}
    if days and actual > 0:
        out["bias_pct"] = round(100.0 * math.fsum(e for e, _a in days) / actual, 2)
        out["wape_pct"] = round(100.0 * math.fsum(abs(e) for e, _a in days) / actual, 2)
    return out


def error_by_driver(rows: Sequence[Any], window: int) -> dict[str, Any]:
    """Load forecast error over the latest ``window`` days, split by driver flag.

    ``rows`` are decision rows (``date`` and ``load_error_drivers``). Per flag:
    bias % (predicted - actual, relative to actual) and WAPE % of the days where
    the flag is true and where it is false, plus an ``unknown`` count; the three
    counts add up to ``days``. Days without ``error_kwh`` or ``actual_kwh`` are
    not scored and counted in ``unscored_days``. Never raises.
    """
    picked = sorted(
        (r for r in rows if isinstance(r, dict) and isinstance(r.get("date"), str)),
        key=lambda r: r["date"],
    )[-max(int(window), 0) :]
    scored = []
    unscored = 0
    for r in picked:
        d = r.get("load_error_drivers")
        err = d.get("error_kwh") if isinstance(d, dict) else None
        act = d.get("actual_kwh") if isinstance(d, dict) else None
        if all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in (err, act)
        ):
            scored.append((float(err), float(act), driver_flags(d)))
        else:
            unscored += 1
    groups: dict[str, Any] = {}
    for flag in DRIVER_FLAGS:
        true_d = [(e, a) for e, a, f in scored if f[flag] is True]
        false_d = [(e, a) for e, a, f in scored if f[flag] is False]
        groups[flag] = {
            "true": _group(true_d),
            "false": _group(false_d),
            "unknown_days": len(scored) - len(true_d) - len(false_d),
        }
    return {
        "window_days": int(window),
        "days": len(scored) + unscored,
        "unscored_days": unscored,
        "all": _group([(e, a) for e, a, _f in scored]),
        "by_driver": groups,
        "airco_active_kwh": AIRCO_ACTIVE_KWH,
        "heating_balance_c": HEATING_BALANCE_C,
        "label": DRIVER_LABEL,
    }
