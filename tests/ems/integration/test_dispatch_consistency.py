"""One LP solve: quarter rows, dispatch decisions and AlphaESS steps agree.

Invented data only. Each scenario is one LP solve on the negative-price,
export-fee day of the shared fixtures; the rows it produces are translated,
decided and turned into write steps, and none of the contradictory pairs may
appear on the way. Every "no pair" test first asserts that the situation it
rules out really occurs in the solved plan, so it cannot pass on empty input.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from custom_components.alpha_ems_manager import alphaess_adapter as adapter
from custom_components.alpha_ems_manager import dispatch
from custom_components.alpha_ems_manager.alphaess_device import (
    CommandStep,
    dispatch_refusal,
    plan_dispatch_arm,
    plan_dispatch_power,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_REFUSE_DISPATCH_SIGN,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_HOLD,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.execution.capability import (
    UNCOMMANDABLE_ACTIONS,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from tests.dispatch_labels import STANDARD_MODE_LABELS
from tests.ems.lp_scenario_helpers import INV, battery, make_problem

from .conftest import QUARTERS, requires_solver

pytestmark = requires_solver

DAY = date(2027, 1, 15)
NOW = datetime(2027, 1, 15, 0, 0, tzinfo=UTC)
HOUSE_KW = 0.4
LIMITS = dispatch.ChargeLimits(inverter_kw=4.0)
DURATION_MIN = 15
CUTOFF = 10
CURTAIL_INV = InverterSpec(max_ac_kw=10.0, curtail_supported=True)

#: name -> (load kWh per quarter, pv kWh per quarter, soc0 kWh, inverter)
_MIDDAY_PV = [1.5 if 40 <= q < 60 else 0.0 for q in range(QUARTERS)]
_BIG_PV = [3.0 if 40 <= q < 60 else 0.0 for q in range(QUARTERS)]
_EVENING_LOAD = [1.0 if 68 <= q < 84 else 0.1 for q in range(QUARTERS)]
SCENARIOS = {
    # PV charges the battery and exports at midday, evening is self-consumed.
    "pv_day": ([0.1] * QUARTERS, _MIDDAY_PV, 4.0, INV),
    # Far more PV than battery and grid can take at a negative feed-in price.
    "curtail_day": ([0.1] * QUARTERS, _BIG_PV, 4.0, CURTAIL_INV),
    # No PV, empty battery, expensive evening: the LP charges from the grid.
    "grid_day": (_EVENING_LOAD, [0.0] * QUARTERS, 0.0, INV),
}


@pytest.fixture
def solve(day_tariffs):
    """Factory: solve one scenario of ``SCENARIOS`` into a ``PlanResult``."""

    def build(name):
        load, pv, soc0, inverter = SCENARIOS[name]
        tariffs = day_tariffs(DAY)
        problem = make_problem(
            [x.import_price for x in tariffs],
            [x.net_feed_in for x in tariffs],
            load,
            pv,
            battery(),
            soc0_kwh=soc0,
            inverter=inverter,
        )
        plan = solve_plan(problem)
        assert plan.status == "Optimal"
        return plan

    return build


def _rows(plan, allow_grid_charging=True, smooth=True):
    return t.plan_to_quarter_rows(plan, NOW, allow_grid_charging, smooth)


def _steps_for(row):
    """The decision, mode and write steps the dispatch path derives for a row."""
    decision = dispatch.decide(
        desired_grid_kw=row.desired_grid_kw,
        house_load_kw=HOUSE_KW,
        pv_kw=0.0,
        limits=LIMITS,
        last_applied_kw=None,
    )
    choice = dispatch.mode_for(row.action, signed_power_kw=decision.applied_kw)
    if choice.mode is None:
        return decision, choice, ()
    steps = plan_dispatch_arm(
        mode=choice.mode,
        power_kw=decision.applied_kw,
        cutoff_soc_percent=CUTOFF,
        duration_minutes=DURATION_MIN,
        mode_labels=STANDARD_MODE_LABELS,
    ) + plan_dispatch_power(decision.applied_kw)
    return decision, choice, steps


def _charge_rows_with_steps(rows):
    """Executable charge rows with the steps produced for them."""
    out = []
    for row in rows:
        if row.action == t.ACTION_CHARGE and row.not_executable is None:
            out.append((row, *_steps_for(row)))
    return out


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_plan_has_no_simultaneous_battery_and_clean_transitions(solve, name):
    plan = solve(name)
    assert t.simultaneous_battery_reason(plan) is None
    rows = _rows(plan)
    assert len(rows) == len(plan.steps) == QUARTERS
    states = [t.row_battery_state(r) for r in rows]
    assert t.battery_transition_issues(states) == []


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_row_is_dispatched_or_refused_with_a_named_reason(solve, name):
    rows = _rows(solve(name))
    dispatched = refused = 0
    for row in rows:
        decision, choice, steps = _steps_for(row)
        if row.not_executable is not None:
            assert row.not_executable  # refused by name, never silently dropped
            if row.not_executable == t.PV_CHARGE_NOT_STEERABLE:
                refused += 1
            continue
        if row.action == t.ACTION_CHARGE:
            assert choice.mode is not None and steps
            refusal = dispatch_refusal(
                EXECUTION_INTENT_GRID_CHARGE, steps, mode_labels=STANDARD_MODE_LABELS
            )
            if choice.executable:
                dispatched += 1
                assert refusal is None
                assert decision.applied_kw < 0
            else:
                # A charge without grid import (PV-only) cannot be commanded
                # on this release: refused by name, and the sign gate agrees.
                assert choice.reason == "charge_requires_negative_power"
                assert decision.applied_kw >= 0
                assert refusal in (None, CONTROL_REFUSE_DISPATCH_SIGN)
                refused += 1
        else:
            # Executable non-charge rows (export) are never mapped to a mode here.
            assert choice.mode is None and not choice.executable
            assert choice.reason.endswith("_not_executable")
            assert steps == ()
    assert dispatched + refused > 0, "the scenario must contain charge rows"


def test_no_pair_a_charge_row_with_a_curtail_action(solve):
    plan = solve("curtail_day")
    rows = _rows(plan)
    curtail_rows = [r for r in rows if r.action == t.ACTION_CURTAIL]
    # The situation exists: the LP curtails PV, and some quarters curtail *and*
    # charge at once.
    assert curtail_rows, "the scenario must contain curtail rows"
    both = [
        (r, s)
        for r, s in zip(rows, plan.steps, strict=True)
        if s.curtailed_kwh > 1e-6 and s.charge_ac_kwh > 1e-6
    ]
    assert both, "the scenario must contain quarters that charge and curtail"
    # One action per quarter: a quarter that charges is a charge row, never a
    # curtail row, so no row carries both.
    for row, _ in both:
        assert row.action == t.ACTION_CHARGE
        assert row.battery_kwh > 0.0
    # A curtail row is a pure curtail: no battery energy, refused by name, and
    # no write steps are ever built for it (the curtail row stays uncommandable).
    for row in curtail_rows:
        assert row.battery_kwh == 0.0
        assert row.not_executable == t.NOT_SUPPORTED
        _, choice, steps = _steps_for(row)
        assert choice.mode is None and not choice.executable and steps == ()
        assert row.action in UNCOMMANDABLE_ACTIONS


def test_no_pair_b_charge_and_discharge_in_one_row(solve):
    for name in SCENARIOS:
        plan = solve(name)
        assert plan.simultaneous_steps == ()
        assert not any(
            s.charge_ac_kwh > 1e-6 and s.discharge_ac_kwh > 1e-6 for s in plan.steps
        )
    # A simultaneous step does occur in a hand-built plan: refused by name in
    # the plan check and on its row, and no steps are built for it.
    plan = solve("pv_day")
    index = next(i for i, r in enumerate(_rows(plan)) if r.action == t.ACTION_CHARGE)
    bad = replace(plan.steps[index], charge_ac_kwh=1.0, discharge_ac_kwh=1.0)
    steps = (*plan.steps[:index], bad, *plan.steps[index + 1 :])
    bad_plan = replace(plan, steps=steps)
    assert t.simultaneous_battery_reason(bad_plan) == t.SIMULTANEOUS_BATTERY
    row = _rows(bad_plan)[index]
    assert row.not_executable == t.SIMULTANEOUS_BATTERY
    assert row.action != t.ACTION_CHARGE or row.not_executable is not None


def test_no_pair_c_grid_charge_when_grid_charging_disabled(solve):
    plan = solve("grid_day")
    allowed = _rows(plan, allow_grid_charging=True, smooth=False)
    blocked = _rows(plan, allow_grid_charging=False, smooth=False)
    # The situation exists: with grid charging allowed, the LP charges from the
    # grid and those rows are executable.
    grid_rows = [
        i
        for i, r in enumerate(allowed)
        if r.action == t.ACTION_CHARGE and r.grid_authorised_kwh > 1e-6
    ]
    assert grid_rows, "the scenario must contain grid-import charge rows"
    assert all(allowed[i].not_executable is None for i in grid_rows)
    # With it disabled, every one of them is refused by name and gets no steps.
    for i in grid_rows:
        assert blocked[i].not_executable == t.GRID_CHARGING_DISABLED
    assert not [
        r
        for r in blocked
        if r.action == t.ACTION_CHARGE
        and r.grid_authorised_kwh > 1e-6
        and r.not_executable is None
    ]
    # The flag changes nothing else.
    assert [r.action for r in allowed] == [r.action for r in blocked]


def test_no_pair_c_charge_without_grid_import_stays_executable(solve):
    # PV-only charging is unaffected by the flag: the refusal is for imports.
    # It is refused by its own reason, never as grid-charging-disabled.
    rows = _rows(solve("pv_day"), allow_grid_charging=False)
    charge = [r for r in rows if r.action == t.ACTION_CHARGE]
    assert charge and all(r.grid_authorised_kwh <= 1e-6 for r in charge)
    assert t.GRID_CHARGING_DISABLED not in {r.not_executable for r in charge}
    assert any(r.not_executable == t.PV_CHARGE_NOT_STEERABLE for r in charge)


def test_no_pair_d_charge_sign_on_an_uncommandable_action(solve):
    rows = [r for name in SCENARIOS for r in _rows(solve(name))]
    by_action = {r.action for r in rows}
    # The situation exists: every uncommandable or non-charge action is present.
    assert {t.ACTION_CURTAIL, t.ACTION_SELF_CONSUME, t.ACTION_EXPORT} <= by_action
    charge_steps = plan_dispatch_power(-2.0)
    assert any(s.value < 0 for s in charge_steps)
    for row in rows:
        if row.action == t.ACTION_CHARGE:
            continue
        # A charge-signed power never selects a mode for these actions ...
        choice = dispatch.mode_for(row.action, signed_power_kw=-2.0)
        assert choice.mode is None and not choice.executable
        # ... and the step builder never emits one for the row.
        _, _, steps = _steps_for(row)
        assert not [s for s in steps if isinstance(s, CommandStep) and s.value < 0]
    # The sign gate itself refuses a charge sign for any non-charge intent.
    for intent in (EXECUTION_INTENT_NET_EXPORT, EXECUTION_INTENT_HOLD, None):
        assert (
            dispatch_refusal(intent, charge_steps, mode_labels=STANDARD_MODE_LABELS)
            == CONTROL_REFUSE_DISPATCH_SIGN
        )
    # Positive control: the same steps are fine for the charge intent.
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE, charge_steps, mode_labels=STANDARD_MODE_LABELS
        )
        is None
    )
    # Charge rows do carry the negative sign.
    produced = _charge_rows_with_steps(_rows(solve("grid_day")))
    assert produced
    for _, decision, _, steps in produced:
        assert decision.applied_kw < 0
        assert (
            dispatch_refusal(
                EXECUTION_INTENT_GRID_CHARGE, steps, mode_labels=STANDARD_MODE_LABELS
            )
            is None
        )


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_step_list_stays_inside_the_capability(solve, name):
    produced = 0
    for row in _rows(solve(name)):
        _, _, steps = _steps_for(row)
        if steps:
            produced += 1
        assert adapter.steps_outside_capability(steps) == ()
    assert produced > 0
    # Positive control: a foreign entity is reported, so an empty result means
    # something.
    foreign = (CommandStep("switch", "turn_on", "switch.not_ours"),)
    assert adapter.steps_outside_capability(foreign) == ("switch.not_ours",)


def _snapshot(pv_enabled):
    from tests.test_dispatch_surface import _gate_snapshot

    return _gate_snapshot(dispatch_pv_enabled=pv_enabled)


@pytest.mark.parametrize(("readback", "command"), [(True, True), (False, False)])
def test_gate_is_open_when_pv_readback_matches_last_command(
    monkeypatch, readback, command
):
    allow = adapter.parse_extended_allowlist("G3-T10|1.2.3")
    assert adapter.extended_dispatch_gate(
        _snapshot(readback), allow, command
    ) == adapter.GateResult(True, "open")


@pytest.mark.parametrize(("readback", "command"), [(True, False), (False, True)])
def test_gate_refuses_when_pv_readback_differs_from_last_command(
    monkeypatch, readback, command
):
    allow = adapter.parse_extended_allowlist("G3-T10|1.2.3")
    assert adapter.extended_dispatch_gate(
        _snapshot(readback), allow, command
    ) == adapter.GateResult(False, "pv_switch_readback_mismatch")
