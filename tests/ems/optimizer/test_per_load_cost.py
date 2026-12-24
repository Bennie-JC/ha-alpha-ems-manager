"""Per-load LP cost allocation in ``ObjectiveBreakdown`` (invented data)."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
    shadow_joint_block,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    ObjectiveBreakdown,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer import model as model_mod
from tests.ems.test_joint_flexible_loads import N, _boiler, _ev, _problem


@pytest.fixture(scope="module")
def plan():
    return solve_plan(_problem([_ev(), _boiler()], pv_kwh=[0.0] * N))


def test_no_loads_gives_empty_allocation_and_unchanged_total():
    p = solve_plan(_problem([]))
    assert p.breakdown.per_load_eur == {}
    assert "per_load_eur" not in p.to_dict()["breakdown"]
    b = p.breakdown
    assert b.total_eur == pytest.approx(
        b.import_eur
        + b.export_eur
        + b.wear_eur
        + b.margin_eur
        + b.terminal_eur
        + b.spill_penalty_eur
    )


def test_default_breakdown_constructor_still_works():
    b = ObjectiveBreakdown(1.0, -0.5, 0.1, 0.0, 0.0, 0.0)
    assert b.per_load_eur == {}
    assert b.total_eur == pytest.approx(0.6)


def test_each_load_has_own_value_and_parts_sum_to_total(plan):
    parts = plan.breakdown.per_load_eur
    assert {"ev", "boiler", "battery", "house"} <= set(parts)
    assert parts["ev"] > 0 and parts["boiler"] > 0
    assert parts["ev"] != parts["boiler"]
    assert sum(parts.values()) == pytest.approx(plan.breakdown.total_eur)
    assert plan.to_dict()["breakdown"]["per_load_eur"] == parts


def test_allocation_is_computed_by_the_solve(monkeypatch, plan):
    real = model_mod._per_load_costs

    def zero_boiler(*a, **k):
        out = real(*a, **k)
        out["boiler"] = 0.0
        return out

    monkeypatch.setattr(model_mod, "_per_load_costs", zero_boiler)
    other = solve_plan(_problem([_ev(), _boiler()], pv_kwh=[0.0] * N))
    assert other.breakdown.per_load_eur["boiler"] == 0.0
    # The remainder absorbs it, so the sum still holds but the boiler differs.
    assert (
        other.breakdown.per_load_eur["boiler"] != plan.breakdown.per_load_eur["boiler"]
    )


def test_shadow_joint_report_shows_per_load_costs(plan):
    res = sj.from_plan(plan, 0.25)
    assert res.per_load_eur == plan.breakdown.per_load_eur
    block = shadow_joint_block(res)
    assert block["per_load_eur"]["ev"] == pytest.approx(res.per_load_eur["ev"])
    assert set(block["per_load_eur"]) == set(plan.breakdown.per_load_eur)
    json.dumps(block)


def test_shadow_joint_report_without_allocation_is_none():
    assert shadow_joint_block(sj.ShadowJointResult(status="ok"))["per_load_eur"] is None
