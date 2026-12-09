"""Shadow runner: plans next to the legacy plan, never sends."""

from __future__ import annotations

import ast
import asyncio
import dataclasses
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
    SourceConfig,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop
from custom_components.alpha_ems_manager.forecast import DayForecast
from custom_components.alpha_ems_manager.price_forecast import (
    PriceForecast,
    PriceInterval,
)
from custom_components.alpha_ems_manager.pv_forecast import PvForecast
from custom_components.alpha_ems_manager.storage import interval_start_utc

TZ = ZoneInfo("Europe/Amsterdam")
TODAY = date(2027, 1, 5)
TOMORROW = TODAY + timedelta(days=1)
NOW = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
RUNNER = Path(ems_runner.__file__)
FORBIDDEN_MODULES = {"dispatch", "alphaess_adapter", "control"}
FORBIDDEN_NAMES = {"_async_dispatch", "_async_send_locked"}
CONFIG_FIELDS = {
    "battery_capacity_kwh": 10.0,
    "battery_min_soc_percent": 10.0,
    "battery_max_charge_kw": 5.0,
    "battery_max_discharge_kw": 5.0,
    "battery_round_trip_efficiency_percent": 90.0,
}


def _view(prices_days: int = 2, pv_available: bool = True) -> ems_runner.RefreshView:
    count = 96
    load = [0.2] * count
    day_load = DayForecast(
        day=TODAY,
        day_type="weekday",
        interval_count=count,
        intervals=list(load),
        source_days=10,
    )
    tomorrow_load = DayForecast(
        day=TOMORROW,
        day_type="weekday",
        interval_count=count,
        intervals=list(load),
        source_days=10,
    )

    def pv(day: date) -> PvForecast:
        return PvForecast(
            target_day=day,
            tz_key="Europe/Amsterdam",
            interval_count=count,
            intervals=(0.1,) * count,
            available=pv_available,
        )

    forecasts = {}
    for day in (TODAY, TOMORROW)[:prices_days]:
        ivs = []
        for i in range(count):
            start = interval_start_utc(day, i, TZ)
            ivs.append(
                PriceInterval(
                    index=i,
                    start_utc=start,
                    end_utc=start + timedelta(minutes=15),
                    source_resolution_minutes=15,
                    source_day=day,
                    market_price_eur_kwh=0.1,
                    import_price_eur_kwh=0.3 + 0.001 * (i % 10),
                    export_price_eur_kwh=0.05,
                )
            )
        forecasts[day] = PriceForecast(
            tz_key="Europe/Amsterdam",
            intervals=tuple(ivs),
            target_day=day,
            expected_intervals=count,
            today_available=True,
        )
    plan = SimpleNamespace(state=SimpleNamespace(energy_kwh=5.0))
    return ems_runner.RefreshView(
        plan=plan,
        today=TODAY,
        tomorrow=TOMORROW,
        tz=TZ,
        today_interval_count=count,
        baseline_today=day_load,
        forecast_tomorrow=tomorrow_load,
        pv_forecasts={TODAY: pv(TODAY), TOMORROW: pv(TOMORROW)},
        price_forecasts=forecasts,
    )


def _coordinator(solver=None, writes: MagicMock | None = None):
    """A real ``AlphaEmsCoordinator`` instance without running its __init__."""

    async def run_job(fn, *args):
        return fn(*args)

    coord = AlphaEmsCoordinator.__new__(AlphaEmsCoordinator)
    coord.hass = SimpleNamespace(async_add_executor_job=run_job)
    coord.config = SimpleNamespace(**CONFIG_FIELDS)
    coord.writes = writes
    solve = solver or (lambda p, s: SimpleNamespace(steps=p.steps))
    coord.ems_shadow = ems_runner.ShadowRunner(
        loop=PlannerLoop(solve, 10.0, lambda: 0.0, lambda: True)
    )
    return coord


def test_config_names_the_runner_reads_exist_on_the_real_config():
    fields = {f.name for f in dataclasses.fields(SourceConfig)}
    assert set(CONFIG_FIELDS) <= fields


def test_real_refresh_view_builds_inputs_and_calls_the_solver():
    seen = []

    def solver(problem, limit):
        seen.append(problem)
        return SimpleNamespace(steps=problem.steps)

    coord = _coordinator(solver)
    out = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    assert out is not None and out.status == "ok"
    assert len(seen) == 1
    problem = seen[0]
    assert problem.steps >= 96
    assert problem.soc0_kwh == 5.0
    # The finished prices of the refresh are used as they are.
    assert problem.import_price[0] == 0.3 + 0.001 * (40 % 10)
    assert problem.export_price[0] == 0.05
    assert coord.ems_shadow.timings.summary()["count"] == 1


def test_twenty_refreshes_never_write_and_expose_outcome():
    writes = MagicMock()
    coord = _coordinator(writes=writes)
    view = _view()
    for i in range(20):
        asyncio.run(coord._async_run_shadow(NOW + timedelta(minutes=15 * i), view))
    assert writes.mock_calls == []
    shadow = coord.ems_shadow
    assert shadow.last_outcome is not None
    assert shadow.last_outcome.status in {"ok", "idle"}
    assert shadow.timings.summary()["count"] >= 1


def test_raising_solver_is_swallowed_and_state_untouched():
    def boom(p, s):
        raise RuntimeError("solver exploded")

    coord = _coordinator(boom)
    coord.data = {"legacy": 1}
    before = dict(coord.data)
    asyncio.run(coord._async_run_shadow(NOW, _view()))
    assert coord.data == before
    assert coord.ems_shadow.last_outcome.status == "error"
    assert coord.ems_shadow.timings.summary()["errors"] == 1


def test_runner_exception_never_propagates_to_refresh():
    coord = _coordinator()

    async def broken(c, n, v):
        raise RuntimeError("bridge broke")

    coord.ems_shadow = SimpleNamespace(async_run=broken)
    asyncio.run(coord._async_run_shadow(NOW, _view()))


def test_missing_inputs_mean_no_solve():
    coord = _coordinator()
    no_prices = _view()
    no_prices = dataclasses.replace(no_prices, price_forecasts={})
    assert asyncio.run(coord.ems_shadow.async_run(coord, NOW, no_prices)) is None
    assert coord.ems_shadow.last_reason == "no_prices"
    no_pv = _view(pv_available=False)
    assert asyncio.run(coord.ems_shadow.async_run(coord, NOW, no_pv)) is None
    assert coord.ems_shadow.last_outcome is None


def test_refresh_hook_is_wired_after_dispatch():
    src = Path(ems_runner.__file__).with_name("coordinator.py").read_text()
    assert "self.ems_shadow = ShadowRunner()" in src
    assert src.index("await self._async_dispatch(control, now)") < src.index(
        "await self._async_run_shadow("
    )


def _forbidden_hits(source: str) -> list[str]:
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            parts = (node.module or "").split(".")
            names = [a.name for a in node.names]
            if (set(parts) | set(names)) & FORBIDDEN_MODULES:
                hits.append(ast.unparse(node))
        elif isinstance(node, ast.Import):
            for a in node.names:
                if set(a.name.split(".")) & FORBIDDEN_MODULES:
                    hits.append(ast.unparse(node))
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            hits.append(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_NAMES:
            hits.append(node.attr)
    return hits


def test_runner_imports_no_send_module():
    assert _forbidden_hits(RUNNER.read_text()) == []


def test_architecture_check_detects_send_imports():
    assert _forbidden_hits("from .dispatch import x")
    assert _forbidden_hits("from . import alphaess_adapter")
    assert _forbidden_hits("import custom_components.x.control")
    assert _forbidden_hits("c._async_send_locked()")


def test_default_runner_solves_the_refresh_view_with_the_real_lp():
    coord = _coordinator()
    coord.ems_shadow = ems_runner.ShadowRunner()
    out = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    assert out is not None and out.status == "ok"
    assert out.plan is not None
