"""Unconfirmed supplier + market prices: a display-only self-consumption plan."""

from __future__ import annotations

import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.ems_bridge import build_problem_inputs
from custom_components.alpha_ems_manager.price_forecast import PriceForecast
from tests.test_ems_shadow_runner import (
    NOW,
    _coordinator,
    _snapshot,
    _view,
    no_registry_cache,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("no_registry_cache")


def _market_only_view(market: bool = True):
    view = _view()
    forecasts = {}
    for day, fc in view.price_forecasts.items():
        ivs = tuple(
            dataclasses.replace(
                iv,
                import_price_eur_kwh=None,
                export_price_eur_kwh=None,
                market_price_eur_kwh=(0.1 + 0.001 * (iv.index % 7)) if market else None,
            )
            for iv in fc.intervals
        )
        forecasts[day] = dataclasses.replace(fc, intervals=ivs)
    assert all(isinstance(f, PriceForecast) for f in forecasts.values())
    return dataclasses.replace(view, price_forecasts=forecasts)


def test_snapshot_carries_market_prices_and_stays_blocked():
    snap = _snapshot(_market_only_view())
    assert snap.market_prices and snap.prices_start is not None
    assert snap.tariff is ems_runner._UNCONFIRMED_PLACEHOLDER_RULES
    assert snap.import_prices is None and snap.export_prices is None
    assert snap.tariffs_confirmed is False
    assert snap.tariff_global_block is True


def test_no_market_prices_is_unchanged():
    snap = _snapshot(_market_only_view(market=False))
    assert snap.market_prices == () and snap.prices_start is None
    assert snap.tariff is None
    assert build_problem_inputs(snap).reason == ems_bridge.NO_PRICES


def test_all_in_prices_path_is_unchanged():
    snap = _snapshot(_view())
    assert snap.market_prices == () and snap.tariff is None
    assert snap.import_prices


def test_bridge_builds_inputs_and_blocks_arbitrage():
    snap = _snapshot(_market_only_view())
    result = build_problem_inputs(snap)
    assert result.inputs is not None
    inputs = result.inputs
    assert inputs.problem.block_arbitrage is True
    assert inputs.problem.terminal_basis == "none_unconfirmed_tariffs"


def test_run_solves_a_self_consumption_plan_without_grid_charge():
    seen = []

    def solver(problem, limit):
        seen.append(problem)
        return SimpleNamespace(steps=problem.steps)

    coord = _coordinator(solver)
    out = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _market_only_view()))
    assert out is not None and out.status == "ok"
    assert len(seen) == 1
    problem = seen[0]
    # Placeholder rules: import = export = market, never a supplier price.
    assert problem.import_price[0] == pytest.approx(problem.export_price[0])
    assert coord.ems_shadow.last_plan_view is not None


def test_real_solve_has_no_grid_charge_and_no_export_beyond_pv_surplus():
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    # A wide market spread that would invite arbitrage if it were allowed.
    view = _market_only_view()
    view = dataclasses.replace(
        view,
        price_forecasts={
            d: dataclasses.replace(
                f,
                intervals=tuple(
                    dataclasses.replace(
                        iv, market_price_eur_kwh=0.02 if iv.index % 8 < 4 else 0.5
                    )
                    for iv in f.intervals
                ),
            )
            for d, f in view.price_forecasts.items()
        },
    )
    snap = _snapshot(view)
    assert snap.tariff_global_block is True
    problem = build_problem_inputs(snap).inputs.problem
    plan = solve_plan(problem, time_limit_s=30)
    assert plan.steps
    for i, step in enumerate(plan.steps):
        # The LP's block: only PV leaves the house (export <= pv_used <= pv).
        assert step.grid_charge_kwh == pytest.approx(0.0, abs=1e-6)
        assert step.export_kwh <= step.pv_used_kwh + 1e-6
        assert step.export_kwh <= float(problem.pv_kwh[i]) + 1e-6
