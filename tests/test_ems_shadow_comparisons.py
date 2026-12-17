"""The DP-versus-LP comparison is gone: the runner keeps and publishes none (#638)."""

from __future__ import annotations

import asyncio
import dataclasses
from types import SimpleNamespace

from custom_components.alpha_ems_manager import diagnostics, ems_runner

from .test_ems_shadow_runner import NOW, _coordinator, _view


def _lp_solver(problem, limit):
    steps = tuple(
        SimpleNamespace(
            step=t,
            import_kwh=0.1,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=0.0,
            soc_kwh=5.0,
            stored_energy_value_eur_kwh=0.05,
        )
        for t in range(problem.steps)
    )
    return SimpleNamespace(
        steps=steps,
        end_soc_kwh=5.0,
        breakdown=SimpleNamespace(total_eur=1.0),
        status="optimal",
    )


def test_the_refresh_view_carries_no_dp_outcome():
    names = {field.name for field in dataclasses.fields(ems_runner.RefreshView)}
    assert "economic" not in names


def test_the_runner_keeps_no_comparison_ring_and_no_skip_reason():
    runner = ems_runner.ShadowRunner()
    assert not hasattr(runner, "comparisons")
    assert not hasattr(runner, "last_comparison_skip")


def test_a_run_publishes_no_comparison():
    coord = _coordinator(_lp_solver)
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    report = diagnostics._insight_report(coord)
    assert report["comparison"]["realised_cost_eur"] is None
    assert report["comparison"]["reason"] == "no_closed_day"
    assert "comparisons" not in (coord.ems_shadow.diagnostics() or {})
