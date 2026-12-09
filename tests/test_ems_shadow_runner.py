"""Shadow runner: plans next to the legacy plan, never sends."""

from __future__ import annotations

import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=10, minutes=7)
RUNNER = Path(ems_runner.__file__)
FORBIDDEN_MODULES = {"dispatch", "alphaess_adapter", "control"}
FORBIDDEN_NAMES = {"_async_dispatch", "_async_send_locked"}


def _fc(v: float) -> ForecastSeries:
    p = (v,) * 400
    return ForecastSeries(T0, T0, 15, p, p, p)


def _coordinator(writes: MagicMock):
    async def run_job(fn, *args):
        return fn(*args)

    cfg = SimpleNamespace(
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
    )
    return SimpleNamespace(
        hass=SimpleNamespace(async_add_executor_job=run_job),
        config=cfg,
        soc_kwh=5.0,
        market_prices=tuple(0.1 + 0.001 * (i % 10) for i in range(400)),
        prices_start=T0,
        load_forecast=_fc(0.2),
        pv_forecast=_fc(0.1),
        tariff_rules=TariffRules(energy_tax=0.1),
        adapter=writes,
        ems_shadow=ems_runner.ShadowRunner(
            loop=PlannerLoop(
                lambda p, s: SimpleNamespace(), 10.0, lambda: 0.0, lambda: True
            )
        ),
    )


def test_twenty_refreshes_never_write_and_expose_outcome():
    writes = MagicMock()
    coord = _coordinator(writes)
    for i in range(20):
        asyncio.run(
            AlphaEmsCoordinator._async_run_shadow(
                coord, NOW + timedelta(minutes=15 * i)
            )
        )
    assert writes.mock_calls == []
    shadow = coord.ems_shadow
    assert shadow.last_outcome is not None
    assert shadow.last_outcome.status == "ok"
    assert shadow.timings.summary()["count"] >= 1


def test_raising_solver_is_swallowed_and_state_untouched():
    coord = _coordinator(MagicMock())
    coord.data = {"legacy": 1}
    before = dict(coord.data)

    def boom(p, s):
        raise RuntimeError("solver exploded")

    coord.ems_shadow = ems_runner.ShadowRunner(
        loop=PlannerLoop(boom, 10.0, lambda: 0.0, lambda: True)
    )
    asyncio.run(AlphaEmsCoordinator._async_run_shadow(coord, NOW))
    assert coord.data == before
    assert coord.ems_shadow.last_outcome.status == "error"
    assert coord.ems_shadow.timings.summary()["errors"] == 1


def test_runner_exception_never_propagates_to_refresh():
    coord = _coordinator(MagicMock())

    async def broken(self, now):
        raise RuntimeError("bridge broke")

    coord.ems_shadow = SimpleNamespace(async_run=lambda c, n: broken(None, n))
    asyncio.run(AlphaEmsCoordinator._async_run_shadow(coord, NOW))


def test_no_inputs_means_no_solve():
    coord = _coordinator(MagicMock())
    coord.soc_kwh = None
    assert asyncio.run(coord.ems_shadow.async_run(coord, NOW)) is None
    assert coord.ems_shadow.last_outcome is None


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
