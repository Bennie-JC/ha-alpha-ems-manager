"""Trading gain versus self-consumption: positive exactly when the plan trades."""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    TRADING_GAIN_TEXT_EN,
    TRADING_GAIN_TEXT_NL,
)
from custom_components.alpha_ems_manager.ems.insight.report import insight_report
from custom_components.alpha_ems_manager.ems.insight.self_consumption_compare import (
    lp_result,
    simulate_self_consumption,
)
from custom_components.alpha_ems_manager.ems.insight.trading_gain import (
    TRADING_GAIN_EPSILON_EUR,
    trading_gain_vs_self_consumption_eur,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    TerminalValue,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems.planner.compare import (
    FIRST_ACTION_TOLERANCE_KWH,
)
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from tests.ems.lp_scenario_helpers import STEPS_PER_DAY, battery, make_problem

BASE = 0.25
SPREADS = (0.0, 0.02, 0.05, 0.1, 0.2, 0.3, 0.45)
PV_SCALES = (0.0, 0.3, 1.0)


def _problem(spread: float, pv_scale: float, days: int = 2, soc0: float = 0.0):
    bat = battery()
    imp, exp, load, pv = [], [], [], []
    for t in range(days * STEPS_PER_DAY):
        h = (t % STEPS_PER_DAY) / 4.0
        price = BASE - spread if h < 6 else BASE + spread if 17 <= h < 21 else BASE
        imp.append(price)
        exp.append(price)
        load.append(0.12 + (0.25 if 17 <= h < 22 else 0.0))
        sun = math.sin(math.pi * (h - 7) / 10) if 7 <= h <= 17 else 0.0
        pv.append(0.45 * sun * pv_scale)
    terminal = TerminalValue.constant(bat.usable_kwh, 0.12)
    return make_problem(imp, exp, load, pv, bat, soc0, terminal)


def _trading_kwh(problem, sol) -> float:
    """Grid-charge plus export-arbitrage energy of the plan."""
    total = 0.0
    for i, e, load, pv in zip(
        sol.import_kwh, sol.export_kwh, problem.load_kwh, problem.pv_kwh, strict=True
    ):
        total += max(0.0, i - max(load - pv, 0.0))
        total += max(0.0, e - max(pv - load, 0.0))
    return total


@pytest.mark.parametrize("pv_scale", PV_SCALES)
@pytest.mark.parametrize("spread", SPREADS)
def test_trading_in_plan_implies_positive_gain(spread, pv_scale):
    problem = _problem(spread, pv_scale)
    sol = build_and_solve(problem)
    gain = trading_gain_vs_self_consumption_eur(problem, sol)
    assert gain is not None
    if _trading_kwh(problem, sol) > FIRST_ACTION_TOLERANCE_KWH:
        assert gain > TRADING_GAIN_EPSILON_EUR
    if spread == 0.0:
        assert _trading_kwh(problem, sol) <= FIRST_ACTION_TOLERANCE_KWH
        if pv_scale == 0.0:
            # With PV the LP also beats the baseline without trading (it exports
            # surplus instead of cycling it at a loss), so only the PV-free case
            # is "about zero".
            assert abs(gain) <= TRADING_GAIN_EPSILON_EUR


def test_a_wide_spread_really_trades():
    """Guard for the property above: it must not pass vacuously."""
    problem = _problem(0.3, 0.0)
    sol = build_and_solve(problem)
    assert _trading_kwh(problem, sol) > 1.0
    assert trading_gain_vs_self_consumption_eur(problem, sol) > 1.0


def test_unknown_when_plan_does_not_fit_the_problem():
    problem = _problem(0.3, 0.0)
    other = build_and_solve(_problem(0.3, 0.0, days=1))
    assert trading_gain_vs_self_consumption_eur(problem, other) is None


def test_report_carries_figure_unit_and_both_texts():
    block = insight_report(None, None, None, trading_gain=1.25)
    assert block["trading_gain_vs_self_consumption_eur"] == 1.25
    expl = block["trading_gain_explanation"]
    assert expl == {
        "unit": "EUR",
        "en": TRADING_GAIN_TEXT_EN,
        "nl": TRADING_GAIN_TEXT_NL,
    }
    assert "wear" in expl["en"] and "slijtage" in expl["nl"]
    assert (
        insight_report(None, None, None)["trading_gain_vs_self_consumption_eur"] is None
    )


def test_trading_gain_text_mentions_end_soc():
    assert "end-of-horizon SoC" in TRADING_GAIN_TEXT_EN
    assert "not the sum of the plan's charge and discharge rows" in (
        TRADING_GAIN_TEXT_EN
    )
    assert "eind-SoC" in TRADING_GAIN_TEXT_NL
    assert "niet de som van de laad- en ontlaadrijen" in TRADING_GAIN_TEXT_NL


def _outcome(plan, status="ok", fallback=False):
    return SimpleNamespace(plan=plan, status=status, horizon_fallback=fallback)


def test_runner_stores_and_clears_the_figure():
    problem = _problem(0.3, 0.0)
    sol = build_and_solve(problem)
    coordinator = SimpleNamespace(insight_reports={})
    inputs = SimpleNamespace(problem=problem)
    runner = ShadowRunner()

    runner._set_trading_gain(coordinator, inputs, _outcome(SimpleNamespace(raw=sol)))
    assert coordinator.insight_reports["trading_gain"] > 1.0

    runner._set_trading_gain(coordinator, inputs, _outcome(None, "idle"))
    assert "trading_gain" in coordinator.insight_reports  # idle keeps it

    runner._set_trading_gain(
        coordinator, inputs, _outcome(SimpleNamespace(raw=sol), fallback=True)
    )
    assert "trading_gain" not in coordinator.insight_reports


def _loads_problem(loads, pv=0.0):
    from tests.ems.test_optimizer_loads import _problem as loads_problem

    p = loads_problem(loads)
    return dataclasses.replace(
        p,
        import_price=[0.3] * p.steps,
        export_price=[0.1] * p.steps,
        pv_kwh=[pv] * p.steps,
        soc0_kwh=0.0,
    )


@pytest.mark.parametrize(
    "loads",
    [
        [("boiler", 0.0, 2.0, 1.0)],
        [("airco", 0.0, 1.5, 1.2), ("ev", 0.0, 3.0, 2.0)],
    ],
)
@pytest.mark.parametrize("pv", [0.0, 0.1])
def test_flexible_loads_do_not_bias_the_gain_with_flat_prices(loads, pv):
    from tests.ems.test_optimizer_loads import PowerLoad

    problem = _loads_problem([PowerLoad(*a) for a in loads], pv)
    sol = build_and_solve(problem)
    assert sol.load_kw  # the loads really are in the LP
    gain = trading_gain_vs_self_consumption_eur(problem, sol)
    assert gain == pytest.approx(0.0, abs=1e-6)


def test_without_flexible_loads_in_reference_the_gain_would_be_biased():
    from tests.ems.test_optimizer_loads import PowerLoad

    problem = _loads_problem([PowerLoad("boiler", 1.0, 2.0)])
    sol = build_and_solve(problem)
    biased = lp_result(problem, sol, 0.0).net_eur - (
        simulate_self_consumption(problem, 0.0).net_eur
    )
    assert abs(biased) > 0.1


def test_reserve_floor_applies_to_both_lp_and_reference():
    """The reference may not drain below the reserve the LP also honours."""
    problem = dataclasses.replace(
        _problem(0.3, 0.0, soc0=4.0),
        emergency_floor_frac=(0.40,) * (2 * STEPS_PER_DAY),
    )
    sol = build_and_solve(problem)
    assert min(sol.soc_kwh) >= 3.2 - 1e-6
    assert simulate_self_consumption(problem).end_soc_kwh >= 3.2 - 1e-9
    gain = trading_gain_vs_self_consumption_eur(problem, sol)
    assert gain is not None
