"""Shadow-mode soak: 7 simulated days of quarter cycles on synthetic data.

Proves the shadow runner stays harmless over time: no write reaches the
adapter, no exception or logged ERROR, bounded memory and state, and a solve
time within budget. Two short segments then feed the runner's outcomes to the
pure fallback chain. Synthetic data only; the clock is simulated.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import tracemalloc
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution.steering import Steering
from custom_components.alpha_ems_manager.ems.optimizer.model import SolveTimeout
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
from custom_components.alpha_ems_manager.ems.planner.fallback import (
    FallbackChain,
    FallbackReason,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop
from custom_components.alpha_ems_manager.forecast import DayForecast
from custom_components.alpha_ems_manager.price_forecast import (
    PriceForecast,
    PriceInterval,
)
from custom_components.alpha_ems_manager.pv_forecast import PvForecast
from custom_components.alpha_ems_manager.storage import interval_start_utc

pytestmark = pytest.mark.slow

TZ = ZoneInfo("Europe/Amsterdam")
START = datetime(2027, 1, 4, 0, 0, tzinfo=TZ)
QUARTERS = 96
SOAK_CYCLES = 7 * QUARTERS
SEGMENT_CYCLES = QUARTERS
WARM_UP = QUARTERS
MEMORY_BUDGET_BYTES = 20 * 1024 * 1024
STATE_CAP_BYTES = 8 * 1024
P95_BUDGET_MS = 2000.0
CONFIG = SimpleNamespace(
    battery_capacity_kwh=10.0,
    battery_min_soc_percent=10.0,
    battery_max_charge_kw=5.0,
    battery_max_discharge_kw=5.0,
    battery_round_trip_efficiency_percent=90.0,
)


def _price_day(day: date) -> PriceForecast:
    ivs = []
    for i in range(QUARTERS):
        start = interval_start_utc(day, i, TZ)
        wave = math.sin(2 * math.pi * (i - 20) / QUARTERS)
        ivs.append(
            PriceInterval(
                index=i,
                start_utc=start,
                end_utc=start + timedelta(minutes=15),
                source_resolution_minutes=15,
                source_day=day,
                market_price_eur_kwh=0.1,
                import_price_eur_kwh=round(0.30 + 0.12 * wave + 0.002 * day.day, 4),
                export_price_eur_kwh=round(0.06 + 0.03 * wave, 4),
            )
        )
    return PriceForecast(
        tz_key="Europe/Amsterdam",
        intervals=tuple(ivs),
        target_day=day,
        expected_intervals=QUARTERS,
        today_available=True,
    )


def _load_day(day: date) -> DayForecast:
    values = [
        0.15 + 0.1 * (1 if 28 <= i <= 40 or 68 <= i <= 84 else 0)
        for i in range(QUARTERS)
    ]
    return DayForecast(
        day=day,
        day_type="weekday",
        interval_count=QUARTERS,
        intervals=values,
        source_days=10,
    )


def _pv_day(day: date) -> PvForecast:
    values = tuple(
        round(
            max(0.0, 0.6 * math.sin(math.pi * (i - 32) / 32)) if 32 <= i <= 64 else 0.0,
            4,
        )
        for i in range(QUARTERS)
    )
    return PvForecast(
        target_day=day,
        tz_key="Europe/Amsterdam",
        interval_count=QUARTERS,
        intervals=values,
        available=True,
    )


def _view(now: datetime, soc: float) -> ems_runner.RefreshView:
    today = now.date()
    tomorrow = today + timedelta(days=1)
    return ems_runner.RefreshView(
        plan=SimpleNamespace(state=SimpleNamespace(energy_kwh=soc)),
        today=today,
        tomorrow=tomorrow,
        tz=TZ,
        today_interval_count=QUARTERS,
        baseline_today=_load_day(today),
        forecast_tomorrow=_load_day(tomorrow),
        pv_forecasts={today: _pv_day(today), tomorrow: _pv_day(tomorrow)},
        price_forecasts={today: _price_day(today), tomorrow: _price_day(tomorrow)},
    )


def _rig(runner: ems_runner.ShadowRunner | None = None):
    """A real coordinator whose adapter service call and write paths are spied."""

    async def run_job(fn, *args):
        return fn(*args)

    service_call = MagicMock()
    coord = AlphaEmsCoordinator.__new__(AlphaEmsCoordinator)
    coord.hass = SimpleNamespace(
        async_add_executor_job=run_job,
        services=SimpleNamespace(async_call=service_call),
        config=SimpleNamespace(path=lambda *parts: "/nonexistent/" + "/".join(parts)),
    )
    # entry_id None primes the bundled registry only (no .storage cache read).
    # A real entry carries data and options; the planner merges both (#3593).
    coord.entry = SimpleNamespace(entry_id=None, data={}, options={})
    coord.config = CONFIG
    coord.ems_shadow = runner or ems_runner.ShadowRunner()
    return coord, service_call


def _write_spies():
    names = ("_async_dispatch", "_async_send_locked")
    return {
        name: patch.object(AlphaEmsCoordinator, name, MagicMock())
        for name in names
        if hasattr(AlphaEmsCoordinator, name)
    }


def _state_size(shadow: ems_runner.ShadowRunner) -> int:
    out = shadow.last_outcome
    state = {
        "summary": shadow.timings.summary(),
        "reason": shadow.last_reason,
        "outcome": None
        if out is None
        else {"status": out.status, "ms": out.solve_ms, "trigger": out.trigger},
    }
    return len(json.dumps(state))


def _cycles(coord, count: int, first: int = 0):
    """Run ``count`` quarter cycles; yield the outcome of each."""
    for n in range(first, first + count):
        now = START + timedelta(minutes=15 * n)
        soc = 3.0 + 4.0 * (0.5 + 0.5 * math.sin(n / 11))
        yield asyncio.run(coord._async_run_shadow(now, _view(now, soc)))


def _run(coord, count: int, first: int = 0) -> list:
    seen = []
    for _ in _cycles(coord, count, first):
        out = coord.ems_shadow.last_outcome
        if out is not None and (not seen or seen[-1] is not out):
            seen.append(out)
    return seen


class _FailureCounter(logging.Handler):
    """Count planner failures without keeping the records.

    A DEBUG record with ``exc_info`` keeps its traceback, and the traceback keeps
    every frame local alive (view, plan, price forecasts). Held by caplog for the
    whole soak that is measured as growth although the product retains nothing,
    so the shadow logger is counted here and kept away from caplog.
    """

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.failures = 0

    def emit(self, record: logging.LogRecord) -> None:
        if record.exc_info and "shadow planner failed" in record.getMessage():
            self.failures += 1


def test_seven_day_shadow_soak_is_harmless_and_bounded(caplog):
    coord, service_call = _rig()
    spies = _write_spies()
    mocks = [p.start() for p in spies.values()]
    counter = _FailureCounter()
    shadow_log = logging.getLogger(
        "custom_components.alpha_ems_manager.ems_runtime.shadow"
    )
    old_level, old_propagate = shadow_log.level, shadow_log.propagate
    shadow_log.setLevel(logging.DEBUG)
    shadow_log.propagate = False
    shadow_log.addHandler(counter)
    # Only ERROR records are kept; the stale rig logs a DEBUG traceback per cycle.
    caplog.set_level(logging.ERROR)
    try:
        _run(coord, WARM_UP)
        tracemalloc.start()
        before = tracemalloc.take_snapshot()
        peak_state = _state_size(coord.ems_shadow)
        for n in range(WARM_UP, SOAK_CYCLES):
            now = START + timedelta(minutes=15 * n)
            soc = 3.0 + 4.0 * (0.5 + 0.5 * math.sin(n / 11))
            asyncio.run(coord._async_run_shadow(now, _view(now, soc)))
            peak_state = max(peak_state, _state_size(coord.ems_shadow))
        after = tracemalloc.take_snapshot()
        tracemalloc.stop()
    finally:
        for p in spies.values():
            p.stop()
        shadow_log.removeHandler(counter)
        shadow_log.setLevel(old_level)
        shadow_log.propagate = old_propagate
    growth = sum(s.size_diff for s in after.compare_to(before, "filename"))

    assert service_call.call_count == 0
    assert all(m.call_count == 0 for m in mocks)
    # _async_run_shadow swallows errors at DEBUG, so surface them explicitly.
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert counter.failures == 0
    assert growth < MEMORY_BUDGET_BYTES
    assert peak_state < STATE_CAP_BYTES
    summary = coord.ems_shadow.timings.summary()
    assert summary["count"] >= 1
    assert summary["errors"] == 0 and summary["timeouts"] == 0
    assert summary["p95_ms"] < P95_BUDGET_MS


def test_segment_a_no_solver_falls_back_to_dp(caplog):
    runner = ems_runner.ShadowRunner(
        loop=PlannerLoop(
            lambda p, s: solve_plan(p, time_limit_s=s),
            10.0,
            highspy_available=lambda: False,
        )
    )
    coord, service_call = _rig(runner)
    spies = _write_spies()
    mocks = [p.start() for p in spies.values()]
    try:
        seen = _run(coord, SEGMENT_CYCLES)
    finally:
        for p in spies.values():
            p.stop()
    assert service_call.call_count == 0
    assert all(m.call_count == 0 for m in mocks)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert seen and all(o.plan is None for o in seen)
    assert seen[0].status == "no_solver"
    choice = FallbackChain().update(Steering.EMS_LP, seen[0])
    assert choice.source == "alphaess_own"
    assert choice.reason is FallbackReason.NO_SOLVER


def test_segment_b_timeout_falls_back_to_alphaess_own(caplog):
    coord, service_call = _rig()
    spies = _write_spies()
    mocks = [p.start() for p in spies.values()]

    def timed_out(problem, time_limit_s):
        raise SolveTimeout("synthetic time limit")

    try:
        coord.ems_shadow = ems_runner.ShadowRunner(loop=PlannerLoop(timed_out, 10.0))
        seen = _run(coord, SEGMENT_CYCLES)
    finally:
        for p in spies.values():
            p.stop()
    assert service_call.call_count == 0
    assert all(m.call_count == 0 for m in mocks)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert seen and all(o.plan is None for o in seen)
    assert seen[0].status == "timeout"
    assert coord.ems_shadow.timings.summary()["timeouts"] >= 1
    choice = FallbackChain().update(Steering.EMS_LP, seen[0])
    assert choice.source == "alphaess_own"
    assert choice.reason is FallbackReason.LP_TIMEOUT
