"""Shadow-plan euro delta at equal end SoC: pure estimate, diagnostics only."""

from __future__ import annotations

import ast
import asyncio
import inspect
import textwrap
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager import shadow_value as sv
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from tests.test_ems_bridge import _snap

PRICES = (0.10, 0.20, 0.30, 0.20)  # mean 0.20


def _est(**kw):
    args = {
        "shadow_objective_eur": -1.5,
        "live_objective_eur": -1.0,
        "shadow_end_soc_kwh": 6.0,
        "live_end_soc_kwh": 4.0,
        "export_prices": PRICES,
    }
    args.update(kw)
    return sv.shadow_value_estimate(**args)


def test_delta_equals_the_formula_with_a_hand_computed_value():
    # profits: shadow 1.5, live 1.0 -> 0.5; SoC 2 kWh * 0.20 = 0.40; delta 0.10
    block = _est()
    assert block["delta_eur"] == pytest.approx(0.10)
    assert block["pricing_basis"] == "mean(export_prices)"
    assert block["valuation_price_eur_kwh"] == pytest.approx(0.20)
    assert block["is_estimate"] is True


def test_block_reports_end_soc_and_objective_for_both_plans():
    block = _est()
    assert block["shadow"] == {
        "objective_eur": -1.5,
        "profit_eur": 1.5,
        "end_soc_kwh": 6.0,
    }
    assert block["live"] == {
        "objective_eur": -1.0,
        "profit_eur": 1.0,
        "end_soc_kwh": 4.0,
    }


def test_equal_end_soc_gives_the_plain_objective_difference():
    block = _est(shadow_end_soc_kwh=5.0, live_end_soc_kwh=5.0)
    assert block["delta_eur"] == pytest.approx(0.5)  # -(-1.5) - -(-1.0)


def test_lower_shadow_end_soc_is_credited():
    # shadow stores 2 kWh less: the delta rises by 2 * 0.20
    assert _est(shadow_end_soc_kwh=2.0)["delta_eur"] == pytest.approx(0.5 + 0.40)


def test_block_key_set_is_pinned():
    block = _est()
    assert set(block) == {
        "delta_eur",
        "is_estimate",
        "pricing_basis",
        "valuation_price_eur_kwh",
        "pricing_note",
        "shadow",
        "live",
    }
    assert (
        set(block["shadow"])
        == set(block["live"])
        == {
            "objective_eur",
            "profit_eur",
            "end_soc_kwh",
        }
    )
    assert "bound" not in str(block).lower()


@pytest.mark.parametrize(
    "kw",
    [
        {"export_prices": ()},
        {"export_prices": (0.1, float("nan"))},
        {"shadow_objective_eur": float("inf")},
        {"live_end_soc_kwh": None},
    ],
)
def test_unusable_input_gives_no_block(kw):
    assert _est(**kw) is None


# --- runner wiring -------------------------------------------------------------


class _Hass:
    async def async_add_executor_job(self, fn, *args):
        return fn(*args)


def _run(live_plan, problem):
    runner = ems_runner.ShadowRunner()
    runner.recognition_ok = True
    coord = SimpleNamespace(hass=_Hass(), shadow_evidence_floor_percent=lambda: 0.0)
    asyncio.run(runner._async_shadow_pv_only(coord, problem, live_plan))
    return runner


def test_runner_stores_the_delta_of_the_real_solve_pair():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    live = solve_plan(problem)
    runner = _run(live, problem)
    block = runner.shadow_value
    assert block is not None
    mean = sum(problem.export_price) / len(problem.export_price)
    shadow_obj = block["shadow"]["objective_eur"]
    expected = (-shadow_obj + live.objective_eur) - (
        block["shadow"]["end_soc_kwh"] - live.end_soc_kwh
    ) * mean
    assert block["delta_eur"] == pytest.approx(expected, abs=1e-3)
    assert block["live"]["end_soc_kwh"] == pytest.approx(live.end_soc_kwh, abs=1e-3)


def test_runner_without_a_matching_live_plan_has_no_block():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    assert _run(None, problem).shadow_value is None
    short = SimpleNamespace(steps=(), objective_eur=0.0, end_soc_kwh=0.0)
    assert _run(short, problem).shadow_value is None


def test_diagnostics_key_set_is_pinned_next_to_the_counter():
    runner = ems_runner.ShadowRunner()
    runner.last_outcome = SimpleNamespace(status="ok")
    diag = runner.diagnostics()
    assert "shadow_evidence" in diag and "shadow_value" in diag
    assert diag["shadow_value"] is None
    runner.shadow_value = _est()
    assert set(runner.diagnostics()["shadow_value"]) == set(_est())


def test_value_code_reaches_no_actuator_or_service():
    for fn in (sv.shadow_value_estimate, ems_runner.ShadowRunner._shadow_value):
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
        called = {
            n.func.attr
            if isinstance(n.func, ast.Attribute)
            else getattr(n.func, "id", "")
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
        }
        assert not {c for c in called if "write" in c or "call" in c or "save" in c}
