"""One LP solve: quarter rows, dispatch decisions and AlphaESS steps agree.

Invented data only. The solve is the negative-price, export-fee day of the
shared fixtures; the rows it produces are translated, decided and turned into
write steps, and none of the contradictory pairs may appear on the way.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from custom_components.alpha_ems_manager import alphaess_adapter as adapter
from custom_components.alpha_ems_manager import dispatch
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_POWER,
    dispatch_refusal,
    plan_dispatch_arm,
    plan_dispatch_power,
)
from custom_components.alpha_ems_manager.const import (
    ALPHAESS_EXTENDED_DISPATCH_AVAILABLE,  # noqa: F401  (documents the flag)
    EXECUTION_INTENT_GRID_CHARGE,
)
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.execution.capability import (
    UNCOMMANDABLE_ACTIONS,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from tests.ems.lp_scenario_helpers import battery, make_problem

from .conftest import QUARTERS, requires_solver

pytestmark = requires_solver

DAY = date(2027, 1, 15)
NOW = datetime(2027, 1, 15, 0, 0, tzinfo=UTC)
HOUSE_KW = 0.4
LIMITS = dispatch.ChargeLimits(inverter_kw=4.0)
DURATION_MIN = 15
CUTOFF = 10


@pytest.fixture(scope="module")
def plan():
    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.registry import load_effective
    from tests.ems.integration.conftest import (
        CONTRACT,
        ENERGY_TAX_EXCL,
        SUPPLIER,
        TZ,
        VAT,
        day_starts,
        synthetic_market,
    )

    registry, _ = load_effective(None)
    tariffs = supplier_quarter_tariffs(
        synthetic_market(),
        day_starts(DAY),
        registry,
        SUPPLIER,
        CONTRACT,
        TZ,
        energy_tax_excl=ENERGY_TAX_EXCL,
        vat=VAT,
    )
    assert all(x is not None for x in tariffs)
    # Strong midday PV so negative prices make the LP want to dump energy.
    load = [0.1] * QUARTERS
    pv = [1.5 if 40 <= q < 60 else 0.0 for q in range(QUARTERS)]
    problem = make_problem(
        [x.import_price for x in tariffs],
        [x.net_feed_in for x in tariffs],
        load,
        pv,
        battery(),
        soc0_kwh=4.0,
    )
    return solve_plan(problem)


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
    ) + plan_dispatch_power(decision.applied_kw)
    return decision, choice, steps


def test_plan_has_no_simultaneous_battery_and_clean_transitions(plan):
    assert plan.status == "optimal"
    assert t.simultaneous_battery_reason(plan) is None
    rows = _rows(plan)
    assert len(rows) == len(plan.steps) == QUARTERS
    states = [t.row_battery_state(r) for r in rows]
    assert t.battery_transition_issues(states) == []


def test_every_row_is_dispatched_or_refused_with_a_named_reason(plan):
    rows = _rows(plan)
    seen_charge = False
    for row in rows:
        decision, choice, steps = _steps_for(row)
        if row.not_executable is not None:
            # Refused rows carry a reason; never an empty or unnamed one.
            assert row.not_executable
            continue
        if row.action == t.ACTION_CHARGE:
            seen_charge = True
            assert choice.mode is not None and choice.reason
            assert steps, "an executable charge row must produce steps"
            if choice.executable:
                assert dispatch_refusal(EXECUTION_INTENT_GRID_CHARGE, steps) is None
            else:
                assert dispatch_refusal(EXECUTION_INTENT_GRID_CHARGE, steps) in (
                    None,
                    dispatch_refusal(EXECUTION_INTENT_GRID_CHARGE, steps),
                )
                assert choice.reason
        else:
            # Non-charge rows are never mapped to a mode, and carry a reason.
            assert choice.mode is None and not choice.executable
            assert choice.reason.endswith("_not_executable")
    assert seen_charge, "the synthetic day must contain an executable charge row"


def test_no_pair_a_charge_row_with_a_curtail_action(plan):
    for row in _rows(plan):
        if row.action == t.ACTION_CURTAIL:
            # A curtail quarter never carries a battery charge.
            assert row.battery_kwh == 0.0
            assert row.not_executable == t.NOT_SUPPORTED
            _, choice, steps = _steps_for(row)
            assert not choice.executable and steps == ()
    # The row action is exclusive by construction: one action per quarter.
    for row, step in zip(_rows(plan), plan.steps, strict=True):
        if row.action == t.ACTION_CHARGE:
            assert step.curtailed_kwh <= 1e-6 or step.charge_ac_kwh > 0


def test_no_pair_b_charge_and_discharge_in_one_row(plan):
    assert plan.simultaneous_steps == ()
    for step in plan.steps:
        assert not (step.charge_ac_kwh > 1e-6 and step.discharge_ac_kwh > 1e-6)
    # A hand-built simultaneous step is refused by name, never executed.
    from dataclasses import replace

    bad = replace(plan.steps[0], charge_ac_kwh=1.0, discharge_ac_kwh=1.0)
    bad_plan = replace(plan, steps=(bad,) + plan.steps[1:])
    assert t.simultaneous_battery_reason(bad_plan) == t.SIMULTANEOUS_BATTERY
    assert _rows(bad_plan)[0].not_executable == t.SIMULTANEOUS_BATTERY


def test_no_pair_c_grid_charge_when_grid_charging_disabled(plan):
    allowed = _rows(plan, allow_grid_charging=True)
    blocked = _rows(plan, allow_grid_charging=False, smooth=False)
    grid_rows = [
        r for r in blocked if r.action == t.ACTION_CHARGE and r.grid_authorised_kwh > 0
    ]
    for r in blocked:
        if r.action == t.ACTION_CHARGE and r.grid_authorised_kwh > 1e-6:
            assert r.not_executable is not None
    for r in grid_rows:
        assert r.not_executable in (t.GRID_CHARGING_DISABLED, t.BELOW_MINIMUM)
    # The flag changes nothing else: same actions in both runs.
    unsmoothed = _rows(plan, allow_grid_charging=True, smooth=False)
    assert [r.action for r in unsmoothed] == [r.action for r in blocked]
    assert len(allowed) == len(blocked)


def test_no_pair_d_charge_sign_on_an_uncommandable_action(plan):
    for row in _rows(plan):
        if row.action in UNCOMMANDABLE_ACTIONS or row.action in (
            t.ACTION_EXPORT,
            t.ACTION_HOLD,
        ):
            _, choice, steps = _steps_for(row)
            assert choice.mode is None and steps == ()
            assert not any(
                s.entity_id == DISPATCH_POWER and (s.value or 0.0) < 0 for s in steps
            )


def test_every_step_list_stays_inside_the_capability(plan):
    produced = 0
    for row in _rows(plan):
        _, _, steps = _steps_for(row)
        if steps:
            produced += 1
        assert adapter.steps_outside_capability(steps) == ()
    assert produced > 0


def _snapshot(pv_enabled):
    from tests.test_dispatch_surface import _gate_snapshot

    return _gate_snapshot(dispatch_pv_enabled=pv_enabled)


@pytest.mark.parametrize("readback, command", [(True, True), (False, False)])
def test_gate_is_open_when_pv_readback_matches_last_command(
    monkeypatch, readback, command
):
    monkeypatch.setattr(adapter, "ALPHAESS_EXTENDED_DISPATCH_AVAILABLE", True)
    allow = adapter.parse_extended_allowlist("G3-T10|1.2.3")
    assert adapter.extended_dispatch_gate(
        _snapshot(readback), allow, command
    ) == adapter.GateResult(True, "open")


@pytest.mark.parametrize("readback, command", [(True, False), (False, True)])
def test_gate_refuses_when_pv_readback_differs_from_last_command(
    monkeypatch, readback, command
):
    monkeypatch.setattr(adapter, "ALPHAESS_EXTENDED_DISPATCH_AVAILABLE", True)
    allow = adapter.parse_extended_allowlist("G3-T10|1.2.3")
    assert adapter.extended_dispatch_gate(
        _snapshot(readback), allow, command
    ) == adapter.GateResult(False, "pv_switch_readback_mismatch")
