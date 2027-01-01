"""Option ``pv_charge_surplus_only`` (#5481): real LP, synthetic fixtures only.

ON adds ``grid_charge >= charge_ac - max(0, pv - load)`` per step, so PV that
only replaces imported house load cannot be booked as battery PV charge.
OFF must leave the LP untouched.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from tests.ems.integration.conftest import requires_solver
from tests.ems.optimizer.test_grid_margin_single_count_night import _problem

pytestmark = requires_solver

TOL = 1e-6
N = 16


def _micro(**kw) -> Problem:
    """PV below load in quarters 0-3 (micro charges), surplus in 4-7, dear evening."""
    return _problem(
        steps=N,
        import_price=[0.30] * 8 + [0.38] * 8,
        export_price=[0.05] * N,
        load_kwh=[0.3] * 8 + [0.6] * 8,
        pv_kwh=[0.2] * 4 + [0.5] * 4 + [0.0] * 8,
        soc0_kwh=2.0,
        **kw,
    )


def _night(**kw) -> Problem:
    """Cheap first 8 quarters, dear last 8 with load; no PV."""
    return _problem(
        steps=N,
        import_price=[0.10] * 8 + [0.40] * 8,
        export_price=[0.05] * N,
        load_kwh=[0.05] * 8 + [0.6] * 8,
        pv_kwh=[0.0] * N,
        soc0_kwh=1.0,
        **kw,
    )


def _charge(plan) -> list[float]:
    return [round(s.charge_ac_kwh, 6) for s in plan.steps]


def _surplus(p: Problem, t: int) -> float:
    return max(0.0, p.pv_kwh[t] - p.load_kwh[t])


def _over_surplus(plan, p: Problem) -> list[float]:
    """Charge above the PV surplus per step (grid charging; must be 0 here)."""
    return [s.charge_ac_kwh - _surplus(p, t) for t, s in enumerate(plan.steps)]


# Fixed expectations: the plan of the code before the row existed (option absent).
NIGHT_OFF_CHARGE = [0.0, 0.0, 0.0, 0.400562, 1.25, 1.25, 1.25, 1.25] + [0.0] * 8
MICRO_OFF_CHARGE = [0.2] * 4 + [0.5] * 4 + [0.0] * 8


def test_ac2_micro_pv_charge_disappears_with_option_on() -> None:
    p_on = _micro(pv_charge_surplus_only=True)
    off = solve_plan(_micro())
    on = solve_plan(p_on)
    # the fixture is discriminating: OFF books PV as charge while importing
    for t in range(4):
        assert off.steps[t].charge_ac_kwh > 0.1
        assert off.steps[t].import_kwh > 0.1
    # ON: PV below load in quarters 0-3, so nothing is charged while importing
    for t in range(4):
        assert on.steps[t].charge_ac_kwh == pytest.approx(0.0, abs=TOL)
    assert max(_over_surplus(on, p_on)) <= TOL


def test_ac3_pv_surplus_still_charges_without_hurdle() -> None:
    p = _micro(pv_charge_surplus_only=True)
    on = solve_plan(p)
    # quarter 4 has 0.2 kWh surplus, no import: the battery takes it
    s = on.steps[4]
    assert s.import_kwh == pytest.approx(0.0, abs=TOL)
    assert s.charge_ac_kwh == pytest.approx(_surplus(p, 4), abs=TOL)


def test_ac4_no_grid_charging_charge_never_exceeds_surplus() -> None:
    off_p = _micro(allow_grid_charging=False)
    p = _micro(allow_grid_charging=False, pv_charge_surplus_only=True)
    off = solve_plan(off_p)
    on = solve_plan(p)
    # discriminating: OFF charges above the surplus in the PV < load quarters
    assert any(
        s.charge_ac_kwh > _surplus(off_p, t) + 0.05 for t, s in enumerate(off.steps)
    )
    for t, s in enumerate(on.steps):
        assert s.charge_ac_kwh <= _surplus(p, t) + TOL
    assert sum(_charge(on)) > 0.0  # the surplus is still used


def test_ac5_night_grid_charge_lands_in_cheapest_quarters() -> None:
    off = solve_plan(_night())
    omitted = solve_plan(_night())
    on = solve_plan(_night(pv_charge_surplus_only=True))
    assert _charge(solve_plan(_night(pv_charge_surplus_only=False))) == _charge(off)
    assert _charge(omitted) == NIGHT_OFF_CHARGE
    assert _charge(on) == NIGHT_OFF_CHARGE
    charge = _charge(on)
    assert sum(charge[:8]) > 0.5 and sum(charge[8:]) == 0.0
    assert [s.soc_kwh for s in on.steps] == pytest.approx(
        [s.soc_kwh for s in off.steps], abs=TOL
    )


def test_off_plan_equals_fixed_expectation_and_adds_no_row() -> None:
    """OFF == the pre-change plan (fixed vector), not a second call of itself."""
    assert _charge(solve_plan(_micro(pv_charge_surplus_only=False))) == MICRO_OFF_CHARGE
    assert _charge(solve_plan(_micro())) == MICRO_OFF_CHARGE


def test_ac7_with_grid_margin_single_count_both_on() -> None:
    p = _micro(pv_charge_surplus_only=True, grid_margin_single_count=True)
    plan = solve_plan(p)
    # single count makes grid charging pay, but never as micro PV charge
    assert _charge(plan)[:4] == [0.0] * 4
    night = solve_plan(
        _night(pv_charge_surplus_only=True, grid_margin_single_count=True)
    )
    charge = _charge(night)
    assert sum(charge[:8]) > 0.5 and sum(charge[8:]) == 0.0


def test_row_is_built_only_with_option(monkeypatch) -> None:
    """Row count grows by one per step with the option on, not without it."""
    import highspy

    counts: list[int] = []
    real = highspy.Highs.addRow

    def spy(self, *a, **k):
        counts[-1] += 1
        return real(self, *a, **k)

    monkeypatch.setattr(highspy.Highs, "addRow", spy)
    for flag in (False, True):
        counts.append(0)
        solve_plan(_night(pv_charge_surplus_only=flag))
    assert counts[1] - counts[0] == N
