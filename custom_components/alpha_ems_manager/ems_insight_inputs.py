"""Pure inputs of the per-day insight replays (missed value, curtailment).

No Home Assistant import: everything takes plain values. A closed day that has
too many gap quarters (a ``None`` flow or SoC, a missing import or export
price) yields ``None`` so the caller skips it; a gap quarter is left out of the
evaluated steps, never zero-filled, and the import price is never used for the
export side.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any

from .ems.assets.battery import BatterySpec
from .ems.assets.pv import InverterSpec
from .ems.insight.accounting import StepFlow, throughput_from_soc_step
from .ems.insight.comparison import StrategyRun
from .ems.insight.missed import StepActual
from .ems.optimizer.model import Problem, clamp_exports
from .ems.optimizer.terminal import TerminalValue
from .storage import DayRecord, interval_start_utc

#: Price captures are kept for this many local days.
PRICE_CAPTURE_DAYS = 3
#: Fewest covered quarters of a day for a (partial) hindsight evaluation.
MIN_HINDSIGHT_COVERAGE_QUARTERS = 90
STEP_H = 0.25
_EPS_KWH = 1e-6
_FLOOR_SLOPE_EUR_KWH = 10.0

DayPrices = dict[datetime, tuple[float, float]]


def capture_day_prices(
    store: dict[date, DayPrices], price_forecasts: Mapping[Any, Any], tz: Any
) -> None:
    """Remember ``(import, export)`` per quarter start, by local day, in place.

    Only intervals with both prices are kept; the store is capped to the newest
    ``PRICE_CAPTURE_DAYS`` days.
    """
    for forecast in price_forecasts.values():
        for interval in getattr(forecast, "intervals", ()) or ():
            imp = getattr(interval, "import_price_eur_kwh", None)
            exp = getattr(interval, "export_price_eur_kwh", None)
            if imp is None or exp is None:
                continue
            day = interval.start_utc.astimezone(tz).date()
            store.setdefault(day, {})[interval.start_utc] = (float(imp), float(exp))
    for day in sorted(store)[:-PRICE_CAPTURE_DAYS]:
        del store[day]


@dataclass(frozen=True)
class DayInputs:
    run: StrategyRun
    actuals: list[StepActual]
    #: Quarters of the day that carry complete inputs (the evaluated steps).
    coverage_quarters: int = 0


def _quarter_values(
    record: DayRecord,
    prices: Mapping[datetime, tuple[float, float]],
    tz: Any,
    index: int,
) -> tuple[float, float, float, float, float, tuple[float, float]] | None:
    """Complete values of one quarter, ``None`` when any is missing."""
    load = record.total_load_at(index)
    pv = record.pv_at(index)
    imp = record.grid_import_at(index)
    exp = record.grid_export_at(index)
    soc_pct = record.soc_at(index)
    price = prices.get(interval_start_utc(record.day, index, tz))
    if None in (load, pv, imp, exp, soc_pct) or price is None or None in price:
        return None
    return load, pv, imp, exp, soc_pct, price


def count_covered_quarters(
    record: DayRecord,
    prices: Mapping[datetime, tuple[float, float]],
    tz: Any,
) -> int:
    """Quarters of the day that carry complete inputs (the skip rule of the build)."""
    return sum(
        _quarter_values(record, prices, tz, index) is not None
        for index in range(max(record.interval_count, 0))
    )


def build_day_inputs(
    record: DayRecord,
    prices: Mapping[datetime, tuple[float, float]],
    capacity_kwh: float,
    prev_soc_percent: float | None,
    tz: Any,
    min_coverage_quarters: int = 96,
) -> DayInputs | None:
    """Realised run and actuals of a closed day.

    A quarter with a missing value is left out and the SoC is carried across it.
    ``None`` when fewer than ``min_coverage_quarters`` quarters (at most the
    day's own quarter count) are covered; the default 96 accepts no gap.
    """
    if capacity_kwh <= 0 or record.interval_count <= 0:
        return None
    flows: list[StepFlow] = []
    actuals: list[StepActual] = []
    soc_start: float | None = None
    prev_kwh: float | None = None
    if prev_soc_percent is not None:
        prev_kwh = prev_soc_percent / 100.0 * capacity_kwh
        soc_start = prev_kwh
    for index in range(record.interval_count):
        values = _quarter_values(record, prices, tz, index)
        if values is None:
            continue
        load, pv, imp, exp, soc_pct, price = values
        soc_end = soc_pct / 100.0 * capacity_kwh
        if prev_kwh is None:
            prev_kwh = soc_start = soc_end
        start = interval_start_utc(record.day, index, tz)
        flows.append(
            StepFlow(
                start=start,
                dt_h=STEP_H,
                load_kwh=load,
                pv_kwh=pv,
                grid_import_kwh=imp,
                grid_export_kwh=exp,
                throughput_dc_kwh=throughput_from_soc_step(prev_kwh, soc_end),
                soc_end_kwh=soc_end,
                discharge_dc_kwh=max(prev_kwh - soc_end, 0.0),
            )
        )
        actuals.append(StepActual(start, load, pv, price[0], price[1]))
        prev_kwh = soc_end
    if not flows or len(flows) < min(min_coverage_quarters, record.interval_count):
        return None
    assert soc_start is not None
    run = StrategyRun("realised", flows, soc_start, "measured")
    return DayInputs(run, actuals, len(flows))


def build_missed_problem(
    actuals: Sequence[StepActual],
    soc0: float,
    min_end: float,
    allow_curtail: bool = False,
    *,
    battery: BatterySpec,
    inverter: InverterSpec,
    max_export_kw: float | None,
) -> Problem:
    """The replay problem; its terminal value enforces the end-SoC floor."""
    floor_kwh = battery.capacity_kwh * battery.min_soc_frac
    ceil_kwh = battery.capacity_kwh * battery.max_soc_frac
    usable = battery.usable_kwh
    above_floor = min(max(min_end - floor_kwh, _EPS_KWH), usable - _EPS_KWH)
    imports = [a.import_price for a in actuals]
    exports, _ = clamp_exports(imports, [a.export_price for a in actuals])
    # block_arbitrage stays False: historical comparison, never dispatched.
    return Problem(
        steps=len(actuals),
        step_h=STEP_H,
        import_price=imports,
        export_price=exports,
        load_kwh=[a.load_kwh for a in actuals],
        pv_kwh=[a.pv_kwh for a in actuals],
        battery=battery,
        inverter=replace(inverter, curtail_supported=allow_curtail),
        # Intentionally clamped to the floor: this replays history, it is not the
        # live start (the live Problem starts from the measured SoC).
        soc0_kwh=min(max(soc0, floor_kwh), ceil_kwh),
        max_export_kw=max_export_kw,
        terminal=TerminalValue(
            usable_kwh=usable,
            breakpoints_kwh=(above_floor,),
            slopes_eur_kwh=(_FLOOR_SLOPE_EUR_KWH, 0.0),
        ),
    )
