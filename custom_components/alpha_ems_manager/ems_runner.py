"""Shadow runner: plans with the LP next to the legacy plan and never sends.

Read-only by design. It reads the coordinator through the bridge, solves in an
executor job and keeps the last outcome and timings for diagnostics. It has no
import of, and no path to, the dispatch, adapter or control modules.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .ems.forecast.types import ForecastSeries
from .ems.optimizer.result import solve_plan
from .ems.planner.loop import PlannerLoop, PlannerOutcome
from .ems.planner.timing import STATUS_ERROR, STATUS_OK, STATUS_TIMEOUT, SolveTimings
from .ems_bridge import OK, BridgeSnapshot, build_problem_inputs
from .storage import interval_start_utc

_LOGGER = logging.getLogger(__name__)
_STEP = timedelta(minutes=15)


@dataclass(frozen=True)
class RefreshView:
    """What one legacy refresh already computed, handed over read-only."""

    plan: Any
    today: date
    tomorrow: date
    tz: tzinfo
    today_interval_count: int
    baseline_today: Any
    forecast_tomorrow: Any
    pv_forecasts: Mapping[date, Any]
    price_forecasts: Mapping[date, Any]


def _series(
    start: datetime, now: datetime, days: Iterable[list[float | None]]
) -> ForecastSeries | None:
    """Join per-day P50 interval lists into one series starting at ``start``.

    A gap in the past is zero-filled; a gap at or after ``now`` ends the series,
    so the horizon is shortened rather than invented.
    """
    values: list[float] = []
    for day in days:
        for item in day:
            at = start + len(values) * _STEP
            if item is None:
                if at >= now:
                    return _make(start, now, values)
                item = 0.0
            values.append(float(item))
    return _make(start, now, values)


def _make(start: datetime, now: datetime, values: list[float]) -> ForecastSeries | None:
    if not values:
        return None
    v = tuple(values)
    return ForecastSeries(now, start, 15, v, v, v)


def _day_values(forecast: Any) -> list[float | None] | None:
    if forecast is None or not getattr(forecast, "available", True):
        return None
    values = list(getattr(forecast, "intervals", ()) or ())
    return values or None


def snapshot_from_refresh(
    coordinator: Any, now: datetime, view: RefreshView
) -> BridgeSnapshot:
    """Map the refresh's own results to a snapshot; reads only."""
    cfg = coordinator.config
    midnight = interval_start_utc(view.today, 0, view.tz)
    state = getattr(view.plan, "state", None)
    soc = getattr(state, "energy_kwh", None)

    def horizon(per_day: list[tuple[int, Any]]) -> ForecastSeries | None:
        out: list[list[float | None]] = []
        for count, forecast in per_day:
            values = _day_values(forecast)
            if values is None or len(values) != count:
                break
            out.append(values)
        return _series(midnight, now, out)

    tomorrow_count = len(getattr(view.forecast_tomorrow, "intervals", ()) or ())
    load = horizon(
        [
            (view.today_interval_count, view.baseline_today),
            (tomorrow_count, view.forecast_tomorrow),
        ]
    )
    pv = horizon(
        [
            (view.today_interval_count, view.pv_forecasts.get(view.today)),
            (tomorrow_count, view.pv_forecasts.get(view.tomorrow)),
        ]
    )

    by_start: dict[datetime, Any] = {}
    for forecast in view.price_forecasts.values():
        for interval in forecast.intervals:
            by_start[interval.start_utc] = interval
    now_utc = now.astimezone(UTC)
    first = now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % _STEP
    imports: list[float] = []
    exports: list[float] = []
    at = first
    while True:
        interval = by_start.get(at)
        if (
            interval is None
            or interval.import_price_eur_kwh is None
            or interval.export_price_eur_kwh is None
        ):
            break
        imports.append(interval.import_price_eur_kwh)
        exports.append(interval.export_price_eur_kwh)
        at += _STEP

    return BridgeSnapshot(
        now=now,
        soc_kwh=soc,
        battery_capacity_kwh=cfg.battery_capacity_kwh,
        battery_min_soc_percent=cfg.battery_min_soc_percent,
        battery_max_charge_kw=cfg.battery_max_charge_kw,
        battery_max_discharge_kw=cfg.battery_max_discharge_kw,
        battery_round_trip_efficiency_percent=(
            cfg.battery_round_trip_efficiency_percent
        ),
        prices_start=first if imports else None,
        load_forecast=load,
        pv_forecast=pv,
        import_prices=tuple(imports),
        export_prices=tuple(exports),
    )


@dataclass
class ShadowRunner:
    """Holds the planner loop, the last outcome and the solve timings."""

    loop: PlannerLoop = field(
        default_factory=lambda: PlannerLoop(
            lambda p, s: solve_plan(p, time_limit_s=s), 10.0
        )
    )
    timings: SolveTimings = field(default_factory=SolveTimings)
    last_outcome: PlannerOutcome | None = None
    last_reason: str | None = None

    async def async_run(
        self, coordinator: Any, now: datetime, view: RefreshView
    ) -> PlannerOutcome | None:
        """Plan once in shadow; returns the outcome, ``None`` without inputs."""
        result = build_problem_inputs(snapshot_from_refresh(coordinator, now, view))
        self.last_reason = result.reason
        if result.reason != OK or result.inputs is None:
            return None
        outcome = await coordinator.hass.async_add_executor_job(
            self.loop.step, now, result.inputs
        )
        self.last_outcome = outcome
        if outcome.status != "idle":
            status = (
                outcome.status
                if outcome.status in (STATUS_OK, STATUS_TIMEOUT)
                else STATUS_ERROR
            )
            self.timings.record(outcome.solve_ms, status)
        return outcome
