"""Night comparison for the shadow planner variants (option ``planner_variant_shadow``).

Mode: shadow. The same synthetic night problem gives identical battery
charge/discharge/hold rows and the same reserve with the option absent,
default (off) and ON. Synthetic data only.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight.variant_shadow import VARIANTS
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated

from .ems.lp_scenario_helpers import make_problem

N = 16


def _night():
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.1,
        max_soc_frac=0.9,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, 0.95, 0.95),),
    )
    imp = [0.10] * 8 + [0.30] * 8
    exp = [0.05] * 8 + [0.25] * 8
    return make_problem(imp, exp, [0.1] * N, [0.0] * N, bat, 5.0)


def _rows(plan):
    return [(s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps]


async def _plan(monkeypatch, cfg):
    problem = _night()
    # the registered margin_0_02 stays in VARIANTS next to the self check
    assert "margin_0_02" in VARIANTS
    monkeypatch.setitem(VARIANTS, "self_check", lambda p, c: p)
    plan = solve_joint_gated(problem, time_limit_s=10.0)
    outcome = PlannerOutcome(plan, "ok", 1.0, "price")
    runner = ems_runner.ShadowRunner()

    async def job(fn, *args):
        return fn(*args)

    coord = SimpleNamespace(
        config=SimpleNamespace(**cfg),
        hass=SimpleNamespace(async_add_executor_job=job),
    )
    await runner._async_planner_variant_shadow(
        coord, SimpleNamespace(problem=problem, fallback_problem=None), outcome
    )
    return problem, outcome, runner


@pytest.mark.parametrize(
    "cfg",
    [{}, {"planner_variant_shadow": False}, {"planner_variant_shadow": True}],
    ids=["absent", "default_off", "on"],
)
async def test_night_rows_and_reserve_identical(monkeypatch, cfg) -> None:
    problem, outcome, runner = await _plan(monkeypatch, cfg)
    reference = solve_joint_gated(_night(), time_limit_s=10.0)
    assert _rows(outcome.plan) == _rows(reference)
    assert min(s.soc_kwh for s in outcome.plan.steps) == min(
        s.soc_kwh for s in reference.steps
    )
    assert problem == _night()
    assert problem.battery.capacity_kwh * problem.battery.min_soc_frac == 1.0
    assert (runner.planner_variant_shadow is not None) == bool(
        cfg.get("planner_variant_shadow")
    )
    # the daily roll-up exists only with the option on (AC-3/AC-5)
    assert bool(runner.planner_variant_daily) == bool(cfg.get("planner_variant_shadow"))
    if cfg.get("planner_variant_shadow"):
        # the registered variant really ran (AC-4) and still changed nothing live
        assert (
            runner.planner_variant_shadow["variants"]["margin_0_02"]["status"] == "ok"
        )
        single = runner.planner_variant_shadow["variants"]["grid_margin_single_count"]
        assert single["status"] == "ok"
        assert "euro" in single and "quarters_differing" in single
        assert single["night_charge_kwh_ac_live"] is None  # no local hours in context
        assert single["night_charge_kwh_ac_variant"] is None
        daily = next(iter(runner.planner_variant_daily.values()))
        day_single = daily["variants"]["grid_margin_single_count"]
        for key in (
            "euro_last",
            "night_charge_kwh_ac_live_last",
            "night_charge_kwh_ac_variant_last",
        ):
            assert key in day_single  # night figures are null without local hours
        for name in ("season_margin_winter", "season_margin_summer"):
            assert runner.planner_variant_shadow["variants"][name]["status"] == "ok"


@pytest.mark.parametrize("enabled", [False, True], ids=["off", "on"])
async def test_extended_horizon_night_rows_and_reserve_identical(
    monkeypatch, enabled
) -> None:
    """Live 384-step plan with the bridge's 192-step fallback (horizon_48h)."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager import ems_bridge as b
    from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    n = 384
    flat = (0.1,) * n
    series = ForecastSeries(t0, t0, 15, flat, flat, flat)
    snap = b.BridgeSnapshot(
        now=t0,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=t0,
        import_prices=tuple(0.10 if (i // 48) % 2 == 0 else 0.35 for i in range(n)),
        export_prices=(0.05,) * n,
        load_forecast=series,
        pv_forecast=series,
        horizon_steps=b.MAX_STEPS_EXTENDED,
    )
    inputs = b.build_problem_inputs(snap).inputs
    assert inputs is not None and inputs.problem.steps == 384
    assert inputs.fallback_problem is not None
    plan = solve_joint_gated(inputs.problem, time_limit_s=30.0)
    reference = solve_joint_gated(inputs.problem, time_limit_s=30.0)
    outcome = PlannerOutcome(plan, "ok", 1.0, "price")
    runner = ems_runner.ShadowRunner()

    async def job(fn, *args):
        return fn(*args)

    coord = SimpleNamespace(
        config=SimpleNamespace(planner_variant_shadow=enabled),
        hass=SimpleNamespace(async_add_executor_job=job),
    )
    await runner._async_planner_variant_shadow(coord, inputs, outcome)
    assert _rows(outcome.plan) == _rows(reference)
    assert min(s.soc_kwh for s in outcome.plan.steps) == min(
        s.soc_kwh for s in reference.steps
    )
    if enabled:
        entry = runner.planner_variant_shadow["variants"]["horizon_48h"]
        assert entry["status"] == "ok"
        assert (entry["steps_live"], entry["steps_variant"]) == (384, 192)
        assert entry["euro"] is None
    else:
        assert runner.planner_variant_shadow is None
