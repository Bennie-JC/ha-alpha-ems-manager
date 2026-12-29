"""Mode: shadow. The displayed hold amount is capped at the deliverable energy (#5020).

Display only: the stored decision explanation, the ``worthy`` rule and the
night plan are untouched. ``deliverable_ac_kwh`` caps the energy in the
displayed net figure only.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR,
    would_be_worthy,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.ems.insight.test_decision_runner import _hold_setup
from tests.test_investment_plan_unchanged import _night_problem, _wear

ETA = 0.9
CAPACITY = 22.8
# 29-12 shape: SoC 45.2 %, reserve 40 %, 12.7 kWh discharge planned tomorrow.
SOC0 = 0.452 * CAPACITY
FLOOR = 0.40 * CAPACITY


def _shape(monkeypatch, *, soc0=SOC0, tomorrow_kwh=12.7 / 4):
    runner, coord, inputs, outcome, now = _hold_setup(
        monkeypatch, tomorrow_kwh=tomorrow_kwh
    )
    problem = inputs.problem
    problem.soc0_kwh = soc0
    problem.battery.capacity_kwh = CAPACITY
    problem.battery.min_soc_frac = 0.1
    problem.battery.max_soc_frac = 0.9
    problem.emergency_floor_frac = (0.40,) * 12
    return runner, coord, inputs, outcome, now


def _run(monkeypatch, **kw):
    runner, coord, inputs, outcome, now = _shape(monkeypatch, **kw)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    return coord.decision_explanation


def test_29_12_shape_displays_at_most_the_deliverable_energy(monkeypatch) -> None:
    found = _run(monkeypatch)
    deliverable = (SOC0 - FLOOR) * ETA  # about 1.07 kWh AC
    # per kWh: 0.40 * 0.9 - 0.20 - 0.02 = 0.14
    assert found.display_benefit_eur == round(deliverable * 0.14, 2) == 0.15
    assert found.display_benefit_eur < 1.25
    uncapped = 12.7 * 0.14
    assert uncapped > 1.25 > found.display_benefit_eur


def test_discharge_below_deliverable_keeps_the_pre_change_value(monkeypatch) -> None:
    found = _run(monkeypatch, tomorrow_kwh=0.1)  # 0.4 kWh tomorrow < 1.07
    assert found.display_benefit_eur == round(0.4 * 0.14, 2) == 0.06


def test_zero_deliverable_hides_the_tradeoff(monkeypatch) -> None:
    found = _run(monkeypatch, soc0=FLOOR - 1.0)
    assert found.display_benefit_eur == 0.37  # falls back to holding_benefit
    assert "for tomorrow" not in found.text_full_en


@pytest.mark.parametrize("soc0", [SOC0, FLOOR + 0.5])
def test_stored_fields_and_worthy_do_not_see_the_capped_figure(
    monkeypatch, soc0
) -> None:
    runner, coord, inputs, outcome, now = _shape(monkeypatch, soc0=soc0)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    shown = coord.decision_explanation
    stored = dataclasses.replace(shown, benefit_eur=0.9)  # above the 0.10 gate
    shown_stored = ems_runner._hold_display(
        coord, stored, outcome, inputs.problem, ETA, now
    )
    assert shown_stored.benefit_eur == 0.9
    assert shown_stored.alternative == stored.alternative
    assert shown_stored.reasons == stored.reasons
    capped = shown_stored.display_benefit_eur
    assert capped is not None and capped < 0.9
    window = 4 * 900.0
    live = would_be_worthy(False, shown_stored.benefit_eur, None, window)["worthy"]
    assert live is True
    if soc0 != SOC0:
        # the capped figure alone would not pass the gate
        assert capped < FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR
        assert would_be_worthy(False, capped, None, window)["worthy"] is False


def test_no_hold_shape_keeps_the_stored_explanation(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.insight.explain import Action

    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch, action=Action.HOLD)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    assert coord.decision_explanation.benefit_eur is None  # as before the change


def test_night_plan_and_reserve_identical_with_and_without_the_cap() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    problem = _night_problem(wear)
    cap = ems_runner._deliverable_ac_kwh(problem, ETA)
    after = build_and_solve(problem)
    assert cap is not None and cap > 0.0  # helper really evaluated
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    assert problem.emergency_floor_frac == _night_problem(wear).emergency_floor_frac
