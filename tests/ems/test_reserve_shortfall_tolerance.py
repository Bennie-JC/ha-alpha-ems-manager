"""One shared reserve-shortfall tolerance for the LP and the execution side.

Synthetic data only: capacity 20 kWh, write floor 41 %, SoC 40.4 % (a gap of
0.12 kWh, inside the 1 % tolerance of 0.2 kWh).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    STEERING_EMS_LP,
    PurchaseClass,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.shortfall import (
    RECOVERY_SHORTFALL_TOLERANCE_FRAC,
    reserve_shortfall_kwh,
)
from custom_components.alpha_ems_manager.ems.execution.decision import (
    attach_decisions,
    decide_quarter,
    mark_recovery_rows,
)
from custom_components.alpha_ems_manager.ems.execution.purchase_class import (
    purchase_verdict,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_HOLD,
    RowSpec,
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer import model
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

CAP = 20.0
FLOOR = 0.41 * CAP
SOC_NOISE = 0.404 * CAP  # 0.12 kWh below the floor, inside the tolerance
SOC_REAL = 0.39 * CAP  # 2 points below the floor
T0 = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
TINY = 0.05  # a sub-minimum charge the LP plans for the noise gap


def _row(kwh=TINY, **kw):
    return RowSpec(
        start=T0,
        end=T0 + timedelta(minutes=15),
        action=ACTION_CHARGE,
        battery_kwh=kwh,
        grid_authorised_kwh=kwh,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=kwh * 4,
        **kw,
    )


def _step(i, charge=0.0):
    return StepPlan(
        step=i,
        import_kwh=charge,
        export_kwh=0.0,
        charge_ac_kwh=charge,
        discharge_ac_kwh=0.0,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=SOC_NOISE,
        stored_energy_value_eur_kwh=0.0,
    )


def _outcome(steps):
    plan = PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=None,
        steps=tuple(steps),
        end_soc_kwh=SOC_NOISE,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    return PlannerOutcome(plan=plan, status="ok", solve_ms=5.0, trigger="x")


# --- the helper ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("soc", "expected"),
    [
        (40.5, 0.0),  # just inside
        (40.0, 0.0),  # exactly the tolerance (1 kWh of 100): not a shortfall
        (39.9, 1.1),  # just outside: the whole gap, not the excess
        (45.0, 0.0),  # above the floor
        (float("nan"), 0.0),
        (None, 0.0),
    ],
)
def test_helper_boundary(soc, expected):
    assert reserve_shortfall_kwh(41.0, soc, 100.0) == pytest.approx(expected)
    assert RECOVERY_SHORTFALL_TOLERANCE_FRAC == 0.01


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), None])
def test_helper_non_finite_inputs_are_no_shortfall(bad):
    assert reserve_shortfall_kwh(bad, 1.0, CAP) == 0.0
    assert reserve_shortfall_kwh(FLOOR, 1.0, bad) == 0.0


def test_model_reexports_the_constant_and_the_lp_uses_the_helper():
    assert model.RECOVERY_SHORTFALL_TOLERANCE_FRAC == RECOVERY_SHORTFALL_TOLERANCE_FRAC
    assert model.reserve_shortfall_kwh is reserve_shortfall_kwh


# --- one test per execution site ----------------------------------------------


def test_purchase_verdict_site():
    noise = purchase_verdict(SOC_NOISE, FLOOR, TINY, capacity_kwh=CAP)
    assert noise.purchase_class is PurchaseClass.PRECAUTIONARY_BLOCKED
    real = purchase_verdict(SOC_REAL, FLOOR, TINY, capacity_kwh=CAP)
    assert real.purchase_class is PurchaseClass.RESERVE_RECOVERY
    # Unset capacity keeps today's untolerated behaviour.
    legacy = purchase_verdict(SOC_NOISE, FLOOR, TINY)
    assert legacy.purchase_class is PurchaseClass.RESERVE_RECOVERY


def test_lp_target_classified_site():
    rows = mark_recovery_rows((_row(),), 5.0)
    target, cls = ems_runner.lp_target_classified(
        rows, T0, FLOOR, SOC_NOISE, klass="recovery", capacity_kwh=CAP
    )
    # The recovery verdict is cut to the shortfall, which is 0 inside the
    # tolerance: nothing is bought (untolerated it would keep the 0.05 kWh).
    assert target is not None and target["battery_target_kwh"] == 0.0
    rows = mark_recovery_rows((_row(0.5),), 5.0)
    target, cls = ems_runner.lp_target_classified(
        rows, T0, FLOOR, SOC_REAL, klass="recovery", capacity_kwh=CAP
    )
    assert cls is PurchaseClass.RESERVE_RECOVERY
    assert target["battery_target_kwh"] == pytest.approx(FLOOR - SOC_REAL)


def _selector():
    selector = ems_runner.LiveSelector()
    selector.problem = SimpleNamespace(battery=SimpleNamespace(capacity_kwh=CAP))
    return selector


def _run_select(soc, monkeypatch):
    """Run the selector; record the _hold_rounded shortfall and the marking."""
    selector = _selector()
    seen = {"hold": [], "mark": []}

    def hold(outcome, plan, anchor=None, recovery_kwh=0.0, *a, **k):
        seen["hold"].append(recovery_kwh)
        return plan, {}

    real_mark = ems_runner.mark_recovery_rows

    def mark(rows, shortfall):
        seen["mark"].append(shortfall)
        return real_mark(rows, shortfall)

    monkeypatch.setattr(selector, "_hold_rounded", hold)
    monkeypatch.setattr(ems_runner, "mark_recovery_rows", mark)
    outcome = _outcome([_step(0, TINY), _step(1), _step(2), _step(3)])
    out = selector.select(
        STEERING_EMS_LP,
        outcome,
        T0 + timedelta(minutes=7),
        reserve_floor_kwh=FLOOR,
        measured_soc_kwh=soc,
    )
    return selector, out, seen


def test_hold_rounded_shortfall_site(monkeypatch):
    _, _, seen = _run_select(SOC_NOISE, monkeypatch)
    assert seen["hold"] == [0.0]
    _, _, seen = _run_select(SOC_REAL, monkeypatch)
    assert seen["hold"] == [pytest.approx(FLOOR - SOC_REAL)]


def test_mark_recovery_rows_site(monkeypatch):
    _, _, seen = _run_select(SOC_NOISE, monkeypatch)
    assert seen["mark"] == [0.0]
    _, _, seen = _run_select(SOC_REAL, monkeypatch)
    assert seen["mark"] == [pytest.approx(FLOOR - SOC_REAL)]


# --- AC-2 / AC-3 through the runner ----------------------------------------------


def test_noise_gap_runner_level_no_recovery_and_hold(monkeypatch):
    selector, out, _ = _run_select(SOC_NOISE, monkeypatch)
    first = selector.quarter_decisions[0]
    assert first.action == ACTION_HOLD
    assert first.reason != "reserve_recovery_buy"
    assert all(
        d.purchase_class != PurchaseClass.RESERVE_RECOVERY
        for d in selector.quarter_decisions
    )
    assert not any(t.get("reason") == "reserve_recovery_buy" for t in out)
    assert selector.purchase_class_counts[str(PurchaseClass.RESERVE_RECOVERY)] == 0


def test_noise_gap_rows_decisions_and_lp_series_hold():
    outcome = _outcome([_step(0, TINY), _step(1), _step(2), _step(3)])
    rows = plan_to_quarter_rows(outcome.plan, T0)
    rows = mark_recovery_rows(rows, ems_runner._shortfall(FLOOR, SOC_NOISE, CAP))
    assert not any(r.recovery for r in rows)
    rows = attach_decisions(rows, floor_kwh=FLOOR, soc_kwh=SOC_NOISE, capacity_kwh=CAP)
    assert rows[0].decision.action == ACTION_HOLD
    assert rows[0].decision.purchase_class is not PurchaseClass.RESERVE_RECOVERY
    # The LP side: the shared helper gives no shortfall either.
    assert reserve_shortfall_kwh(FLOOR, SOC_NOISE, CAP) == 0.0
    # decide_quarter alone, first quarter.
    d = decide_quarter(_row(), floor_kwh=FLOOR, soc_kwh=SOC_NOISE, capacity_kwh=CAP)
    assert d.action == ACTION_HOLD


def test_real_gap_is_still_recovered_in_full(monkeypatch):
    shortfall = FLOOR - SOC_REAL
    rows = mark_recovery_rows(
        (_row(shortfall),), ems_runner._shortfall(FLOOR, SOC_REAL, CAP)
    )
    assert rows[0].recovery
    d = decide_quarter(
        _row(shortfall), floor_kwh=FLOOR, soc_kwh=SOC_REAL, capacity_kwh=CAP
    )
    assert d.purchase_class is PurchaseClass.RESERVE_RECOVERY
    assert d.power_kw == pytest.approx(shortfall * 4)
