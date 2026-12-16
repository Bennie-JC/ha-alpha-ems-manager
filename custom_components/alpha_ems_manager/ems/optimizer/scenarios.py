"""Scenario generator and the robust inputs derived from it.

Scenarios are quarter-hour paths of load, PV and market price drawn from the
P10/P50/P90 bands of the forecasts with an AR(1) correlation over the lead
time. They feed ``terminal_from_scenarios`` (see ``terminal_inputs``) and an
informational night reserve (``robust_reserve_kwh``).

``export_uncertainty_margin`` turns the load and PV bands into a capped
per-quarter EUR/kWh margin for battery export only.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta, tzinfo

from ..assets.battery import BatterySpec
from ..forecast.types import ForecastSeries
from ..tariffs.model import TariffRules, quarter_prices

_Z90 = 1.2815515655446004  # standard-normal 90% quantile
_RHO = 0.9
_NIGHT_START = time(18, 0)
_NIGHT_END = time(7, 0)


@dataclass(frozen=True)
class Scenario:
    """One joint path; quarter ``i`` starts at ``start + i * step_minutes``."""

    index: int
    start: datetime
    step_minutes: int
    load_kwh: tuple[float, ...]
    pv_kwh: tuple[float, ...]
    market_price_eur_kwh: tuple[float, ...]


@dataclass(frozen=True)
class TerminalInputs:
    """The data arguments of ``terminal_from_scenarios`` (battery is separate)."""

    later_import_eur_kwh: tuple[float, ...]
    later_export_eur_kwh: tuple[float, ...]
    expected_load_kwh: float
    expected_surplus_kwh: float


def _check_inputs(
    load: ForecastSeries, pv: ForecastSeries, prices: ForecastSeries
) -> None:
    for name, s in (("load", load), ("pv", pv), ("prices", prices)):
        if s.start.tzinfo is None or s.start.utcoffset() is None:
            raise ValueError(f"{name}.start must be timezone-aware")
        if not len(s.p10) == len(s.p50) == len(s.p90):
            raise ValueError(f"{name} bands must have equal length")
        for lo, mid, hi in zip(s.p10, s.p50, s.p90, strict=True):
            if not (lo <= mid <= hi):
                raise ValueError(f"{name} bands must satisfy p10 <= p50 <= p90")
    for name, s in (("pv", pv), ("prices", prices)):
        if s.start != load.start:
            raise ValueError(f"{name} start differs from load start")
        if s.step_minutes != load.step_minutes:
            raise ValueError(f"{name} step_minutes differs from load")
        if len(s.p50) != len(load.p50):
            raise ValueError(f"{name} length differs from load")


def _path(series: ForecastSeries, rng: random.Random, p50_only: bool) -> list[float]:
    if p50_only:
        return list(series.p50)
    n = len(series.p50)
    z = rng.gauss(0.0, 1.0)
    innovation = math.sqrt(1.0 - _RHO * _RHO)
    out: list[float] = []
    for t in range(n):
        if t:
            z = _RHO * z + innovation * rng.gauss(0.0, 1.0)
        mid = series.p50[t]
        side = series.p90[t] - mid if z >= 0 else mid - series.p10[t]
        out.append(mid + z / _Z90 * side)
    return out


def generate_scenarios(
    load: ForecastSeries,
    pv: ForecastSeries,
    prices: ForecastSeries,
    n: int = 12,
    seed: int = 0,
) -> list[Scenario]:
    """Draw ``n`` joint scenarios; scenario 0 is the P50 path."""
    if n < 1:
        raise ValueError("n must be >= 1")
    _check_inputs(load, pv, prices)
    out: list[Scenario] = []
    for index in range(n):
        paths = []
        for signal, series in enumerate((load, pv, prices)):
            rng = random.Random(seed + 1000 * signal + index)
            paths.append(_path(series, rng, index == 0))
        out.append(
            Scenario(
                index=index,
                start=load.start,
                step_minutes=load.step_minutes,
                load_kwh=tuple(max(0.0, v) for v in paths[0]),
                pv_kwh=tuple(max(0.0, v) for v in paths[1]),
                market_price_eur_kwh=tuple(paths[2]),
            )
        )
    return out


def expected_load_surplus(
    scenarios: Sequence[Scenario], tail_start: int
) -> tuple[float, float]:
    """Mean over the scenarios of the net load and the PV surplus from ``tail_start``.

    Per quarter the net load is ``max(0, load - pv)`` and the surplus
    ``max(0, pv - load)``; both are summed over the tail, then averaged.
    """
    load_sum = surplus_sum = 0.0
    for s in scenarios:
        for ld, p in zip(s.load_kwh[tail_start:], s.pv_kwh[tail_start:], strict=True):
            load_sum += max(0.0, ld - p)
            surplus_sum += max(0.0, p - ld)
    m = len(scenarios)
    return load_sum / m, surplus_sum / m


def terminal_inputs(
    scenarios: Sequence[Scenario], tail_start: int, rules: TariffRules
) -> TerminalInputs:
    """Expected prices, load and surplus of the quarters from ``tail_start`` on."""
    if not scenarios:
        raise ValueError("scenarios must not be empty")
    length = len(scenarios[0].market_price_eur_kwh)
    if not 0 <= tail_start < length:
        raise ValueError("tail_start must be within [0, length)")
    m = len(scenarios)
    imp = [0.0] * (length - tail_start)
    exp = [0.0] * (length - tail_start)
    for s in scenarios:
        if len(s.market_price_eur_kwh) != length:
            raise ValueError("scenarios must have equal length")
        i_p, e_p = quarter_prices(s.market_price_eur_kwh[tail_start:], rules)
        for k, (a, b) in enumerate(zip(i_p, e_p, strict=True)):
            imp[k] += a
            exp[k] += b
    expected_load, expected_surplus = expected_load_surplus(scenarios, tail_start)
    return TerminalInputs(
        later_import_eur_kwh=tuple(v / m for v in imp),
        later_export_eur_kwh=tuple(v / m for v in exp),
        expected_load_kwh=expected_load,
        expected_surplus_kwh=expected_surplus,
    )


def _night_window(as_of: datetime, tz: tzinfo) -> tuple[datetime, datetime]:
    local = as_of.astimezone(tz)
    end_day = (
        local.date() if local.time() < _NIGHT_END else local.date() + timedelta(days=1)
    )
    end = datetime.combine(end_day, _NIGHT_END, tzinfo=tz)
    begin = datetime.combine(end_day - timedelta(days=1), _NIGHT_START, tzinfo=tz)
    return begin, end


def robust_reserve_kwh(
    scenarios: Sequence[Scenario],
    battery: BatterySpec,
    as_of: datetime,
    tz: tzinfo,
    quantile: float = 0.9,
) -> float:
    """DC energy that covers the net night load in ``quantile`` of scenarios.

    Informational: the LP uses the terminal value, not this number.
    """
    if not scenarios:
        raise ValueError("scenarios must not be empty")
    if not 0.0 <= quantile <= 1.0:
        raise ValueError("quantile must be within [0, 1]")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    begin, end = _night_window(as_of, tz)
    eta_discharge = battery.nominal_efficiencies()[1]
    needs: list[float] = []
    for s in scenarios:
        step = timedelta(minutes=s.step_minutes)
        total = 0.0
        for i, (ld, p) in enumerate(zip(s.load_kwh, s.pv_kwh, strict=True)):
            t = s.start + i * step
            if begin <= t < end:
                total += max(0.0, ld - p)
        needs.append(total / eta_discharge)
    needs.sort()
    pos = quantile * (len(needs) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(needs) - 1)
    value = needs[lo] + (pos - lo) * (needs[hi] - needs[lo])
    return min(max(value, 0.0), battery.usable_kwh)


def export_uncertainty_margin(
    load: ForecastSeries | None,
    pv: ForecastSeries | None,
    import_price_eur_kwh: Sequence[float],
    cap_eur_per_kwh: float,
) -> tuple[float, ...]:
    """Per-quarter export risk margin (EUR per exported battery kWh), capped.

    Modelling choice (a convention, not a price estimate): exporting battery
    energy is regretted when load turns out higher or PV lower than the P50
    plan, because the missing energy is bought back at the import price. Per
    quarter the energy at risk is ``(P90 load - P50 load) + (P50 PV - P10 PV)``
    and its share of the quarter's energy flow is
    ``risk / (risk + P50 load + P50 PV)`` (in [0, 1)). The margin is that
    share times the import price, never above ``cap_eur_per_kwh``.

    Returns zeros when a series is missing, malformed or does not cover the
    prices, or when the cap is 0 or unusable. It is applied only as part of the
    export margin (``margins.effective_export_margin``, a max, never a sum);
    the buy side, hurdle and reserve are never touched.
    """
    n = len(import_price_eur_kwh)
    zeros = (0.0,) * n
    try:
        cap = float(cap_eur_per_kwh)
    except (TypeError, ValueError):
        return zeros
    if load is None or pv is None or not math.isfinite(cap) or cap <= 0 or n == 0:
        return zeros
    if len(load.p50) < n or len(pv.p50) < n:
        return zeros
    out: list[float] = []
    for t in range(n):
        try:
            risk = max(0.0, load.p90[t] - load.p50[t]) + max(0.0, pv.p50[t] - pv.p10[t])
            flow = max(0.0, load.p50[t]) + max(0.0, pv.p50[t])
            price = max(0.0, float(import_price_eur_kwh[t]))
        except (TypeError, ValueError, IndexError):
            return zeros
        share = risk / (risk + flow) if risk + flow > 0 else 0.0
        margin = share * price
        out.append(min(cap, margin) if math.isfinite(margin) else 0.0)
    return tuple(out)
