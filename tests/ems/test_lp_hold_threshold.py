"""Minimum net benefit for financial holding (invented data).

The LP stores energy for later only when the benefit per stored kWh beats
``Problem.hold_threshold_eur_kwh``. The cost sits on every ``charge_ac`` kWh,
next to (not instead of) the grid-charge hurdle, and is not wear.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.model import _objective

from .lp_scenario_helpers import STEPS_PER_DAY, battery, make_problem

N = STEPS_PER_DAY
HALF = N // 2
LOW, HIGH = 0.10, 0.20
# Net value of one AC kWh bought at LOW and used at HIGH (eta 0.95 each, no wear).
GAIN = HIGH * 0.95 * 0.95 - LOW  # 0.0805


def _problem(pv=0.0, export=0.0, **extra):
    imp = [LOW] * HALF + [HIGH] * HALF
    return make_problem(
        imp,
        [export] * N,
        [0.0] * HALF + [0.25] * HALF,
        [pv] * HALF + [0.0] * HALF,
        battery(wear=0.0),
        0.0,
        **extra,
    )


def _stored(problem) -> float:
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return float(sum(sol.charge_ac_kwh))


def test_zero_threshold_is_today_s_plan() -> None:
    assert _stored(_problem()) == pytest.approx(
        _stored(_problem(hold_threshold_eur_kwh=0.0))
    )
    assert _stored(_problem()) > 1.0


def test_stores_when_the_gain_exceeds_the_threshold() -> None:
    assert _stored(_problem(hold_threshold_eur_kwh=GAIN - 0.03)) > 1.0


def test_does_not_store_when_the_gain_is_below_the_threshold() -> None:
    assert _stored(_problem(hold_threshold_eur_kwh=GAIN + 0.01)) == pytest.approx(
        0.0, abs=1e-6
    )


def test_pv_surplus_is_taxed_too() -> None:
    # PV surplus exports at 0; storing it is worth HIGH * eta^2 per AC kWh.
    pv_gain = HIGH * 0.95 * 0.95
    assert _stored(_problem(pv=0.5, hold_threshold_eur_kwh=pv_gain - 0.03)) > 1.0
    assert _stored(
        _problem(pv=0.5, hold_threshold_eur_kwh=pv_gain + 0.01)
    ) == pytest.approx(0.0, abs=1e-6)


def test_adds_to_the_grid_charge_hurdle() -> None:
    # Each alone leaves the run profitable; the sum does not.
    assert _stored(_problem(hurdle_eur_kwh=0.03, hold_threshold_eur_kwh=0.0)) > 1.0
    assert _stored(_problem(hurdle_eur_kwh=0.0, hold_threshold_eur_kwh=0.06)) > 1.0
    assert _stored(_problem(hurdle_eur_kwh=0.03, hold_threshold_eur_kwh=0.04)) > 1.0
    assert _stored(
        _problem(hurdle_eur_kwh=0.03, hold_threshold_eur_kwh=0.06)
    ) == pytest.approx(0.0, abs=1e-6)


def test_cost_vector_is_separate_from_wear_and_hurdle() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.model import _index

    problem = _problem(hurdle_eur_kwh=0.03, hold_threshold_eur_kwh=0.04)
    idx = _index(problem)
    terms = _objective(problem, idx)
    assert (terms["hold_threshold"][idx["charge_ac"]] == 0.04).all()
    assert terms["hold_threshold"].sum() == pytest.approx(0.04 * N)
    assert terms["margin"][idx["grid_charge"]] == pytest.approx(0.03)
    assert not terms["wear"][idx["charge_ac"]].any()
    zero = _objective(_problem(hurdle_eur_kwh=0.03), idx)
    assert (zero["wear"] == terms["wear"]).all()
    assert not zero["hold_threshold"].any()


@pytest.mark.parametrize("bad", [-0.01, float("nan"), float("inf")])
def test_invalid_threshold_is_rejected(bad) -> None:
    with pytest.raises(ValueError, match="hold_threshold_eur_kwh"):
        build_and_solve(_problem(hold_threshold_eur_kwh=bad))


# --- AC-5: the threshold never produces a dispatch HOLD command ---------------


@pytest.mark.parametrize("threshold", [0.0, 0.02, 0.5], ids=["off", "default", "high"])
def test_threshold_builds_no_hold_command(threshold) -> None:
    """Holding goes through the reserve only: the built command rows hold nothing."""
    from dataclasses import replace

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.execution import translate as t
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        plan_to_quarter_rows,
    )
    from custom_components.alpha_ems_manager.ems_runtime import shadow

    from .test_hold_quarter_end_to_end import _PREFER_KEEP, START, _plan, _problem

    problem = replace(_problem(_PREFER_KEEP), hold_threshold_eur_kwh=threshold)
    # no coordinator can make a hold executable, whatever the threshold
    flag = shadow._hold_executable(object(), START)
    assert flag is False
    _s, _o, _p, held, reasons = _plan(problem, hold_executable=flag)
    rows = plan_to_quarter_rows(held, START)
    rows = tuple(
        ems_runner._held_row(
            r, reasons[st.step], st.discharge_ac_kwh > ems_runner._NATURAL_TOL_KWH
        )
        if st.step in reasons
        else r
        for st, r in zip(held.steps, rows, strict=True)
    )
    assert rows
    holds = [r for r in rows if r.action == t.ACTION_HOLD]
    assert holds
    # every hold row is display-only: it carries a not-executable reason, so no
    # dispatch HOLD (mode 2, power 0) is ever written for it
    # (#3276: a quarter the floor holds names the cause in ``hold_reason``)
    assert all(r.not_executable is not None or r.hold_reason for r in holds)
    assert all(
        t.step_has_no_battery_command(st, START, True, flag)
        for st, r in zip(held.steps, rows, strict=True)
        if r.action == t.ACTION_HOLD
    )
