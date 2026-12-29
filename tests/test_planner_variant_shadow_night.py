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
    if cfg.get("planner_variant_shadow"):
        # the registered variant really ran (AC-4) and still changed nothing live
        assert (
            runner.planner_variant_shadow["variants"]["margin_0_02"]["status"] == "ok"
        )
        for name in ("season_margin_winter", "season_margin_summer"):
            assert runner.planner_variant_shadow["variants"][name]["status"] == "ok"
