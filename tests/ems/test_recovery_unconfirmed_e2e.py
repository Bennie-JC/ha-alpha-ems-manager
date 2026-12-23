"""End to end: empty battery plus unconfirmed tariffs gives a bounded recovery.

Synthetic install: 20 kWh battery, no emergency reserve, 10 % configured minimum
SoC, state of charge at 5 %, grid charging allowed, tariff options unset (the
supplier profile stays unconfirmed). The chain under test is the runner cycle
(``ShadowRunner.async_run``), the live selector's blocked branch and the
admission of the published target. Expected: one charge-only reserve-recovery
target, bounded by the shortfall to the configured minimum; no export and no
financial charge.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import CONF_STEERING, STEERING_EMS_LP
from custom_components.alpha_ems_manager.execution import (
    EXECUTION_INTENT_GRID_CHARGE,
    admit_plan,
    carry_forward,
    parse_target,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_ems_shadow_runner import CONFIG_FIELDS, _coordinator, _view
from tests.test_ems_shadow_runner import NOW as RUNNER_NOW

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

CAPACITY = 20.0
MIN_KWH = 2.0  # 10 % of 20 kWh
SOC_KWH = 1.0  # 5 %
SHORTFALL = MIN_KWH - SOC_KWH
# The LP plans against the rounded write floor: one percent of the pack higher.
PLANNED_SHORTFALL = SHORTFALL + 0.01 * CAPACITY
REASON = "blocked_unconfirmed_tariffs"


def _coord():
    coord = _coordinator(lambda p, s: solve_plan(p, time_limit_s=s))
    coord.config = SimpleNamespace(
        **{**CONFIG_FIELDS, "battery_capacity_kwh": CAPACITY}
    )
    return coord


def _view_at(soc_kwh):
    plan = SimpleNamespace(state=SimpleNamespace(energy_kwh=soc_kwh))
    return dataclasses.replace(_view(), plan=plan)


def _measured(coord):
    """The measured-SoC argument of the production call (absent before it existed)."""
    if (
        "measured_soc_kwh"
        not in inspect.signature(ems_runner.LiveSelector.select).parameters
    ):
        return {}
    return {"measured_soc_kwh": coord.ems_shadow.measured_soc_kwh}


def _cycle(coord, view):
    """Runner cycle, then the selector call with the production arguments."""
    outcome = asyncio.run(coord.ems_shadow.async_run(coord, RUNNER_NOW, view))
    assert outcome is not None and outcome.plan is not None
    selector = ems_runner.LiveSelector()
    now = RUNNER_NOW + timedelta(minutes=1)
    targets = selector.select(
        STEERING_EMS_LP,
        outcome,
        now,
        reserve_floor_kwh=MIN_KWH,  # shadow._write_floor_kwh without a battery plan
        **_measured(coord),
        allow_grid_charging=True,
        guard=coord.ems_shadow.input_guard,
        tariffs=coord.ems_shadow.tariff_assessment,
    )
    return outcome, selector, targets, now


def test_empty_battery_unconfirmed_tariffs_yield_a_bounded_recovery_command():
    coord = _coord()
    outcome, selector, targets, now = _cycle(coord, _view_at(SOC_KWH))
    assert coord.ems_shadow.tariff_assessment.confirmed is False
    # The budget reached the LP although the emergency reserve is off.
    assert coord.ems_shadow.last_outcome is outcome
    assert sum(s.grid_charge_kwh for s in outcome.plan.steps) > 0.0
    # The runner publishes exactly one reserve-recovery charge, nothing else.
    assert selector.blocked_reason == REASON
    assert selector.source == "lp" and not selector.own_mode_active
    assert len(targets) == 1
    target = targets[0]
    assert target["purchase_class"] == "reserve_recovery_buy"
    assert target["charge_source"] == "grid"
    assert target["purpose"] != "export"
    assert 0.0 < target["battery_target_kwh"] <= PLANNED_SHORTFALL + 1e-6
    # Admission accepts it and the carried run is a grid charge.
    parsed = parse_target(target)
    assert parsed is not None and parsed.intent == EXECUTION_INTENT_GRID_CHARGE
    carry = carry_forward(None, targets, now)
    assert carry.carried is not None
    assert carry.refused is None
    admitted = admit_plan(parsed, run=carry.carried, now=now)
    assert admitted is not None
    assert admitted.intent == EXECUTION_INTENT_GRID_CHARGE
    assert admitted.rows
    assert sum(r.battery_kwh for r in admitted.rows) <= PLANNED_SHORTFALL + 1e-6
    for row in admitted.rows:
        assert row.grid_export_target_kwh == 0.0
        assert row.grid_export_caused_kwh == 0.0
        assert row.grid_authorised_kwh <= PLANNED_SHORTFALL + 1e-6


def test_battery_at_the_minimum_publishes_no_recovery():
    coord = _coord()
    outcome = asyncio.run(
        coord.ems_shadow.async_run(coord, RUNNER_NOW, _view_at(MIN_KWH + 3.0))
    )
    selector = ems_runner.LiveSelector()
    targets = selector.select(
        STEERING_EMS_LP,
        outcome,
        RUNNER_NOW + timedelta(minutes=1),
        reserve_floor_kwh=MIN_KWH,
        guard=coord.ems_shadow.input_guard,
        tariffs=coord.ems_shadow.tariff_assessment,
    )
    assert targets == ()
    assert selector.reason == REASON


def test_the_bridge_keeps_the_measured_soc_next_to_the_clamped_start():
    coord = _coord()
    asyncio.run(coord.ems_shadow.async_run(coord, RUNNER_NOW, _view_at(SOC_KWH)))
    assert getattr(coord.ems_shadow, "measured_soc_kwh", None) == pytest.approx(SOC_KWH)
    asyncio.run(coord.ems_shadow.async_run(coord, RUNNER_NOW, _view_at(7.0)))
    assert getattr(coord.ems_shadow, "measured_soc_kwh", None) == pytest.approx(7.0)


def test_a_pack_inside_its_window_is_not_forced_to_charge():
    coord = _coord()
    outcome = asyncio.run(
        coord.ems_shadow.async_run(coord, RUNNER_NOW, _view_at(MIN_KWH + 3.0))
    )
    assert sum(s.grid_charge_kwh for s in outcome.plan.steps) == pytest.approx(0.0)


def test_a_charge_beyond_the_shortfall_is_refused_under_the_block():
    """The runner's recovery filter: a financial purchase never passes."""
    coord = _coord()
    outcome, _selector, _targets, now = _cycle(coord, _view_at(SOC_KWH))
    first = outcome.plan.steps[0]
    big = dataclasses.replace(
        first,
        charge_ac_kwh=first.charge_ac_kwh + 4.0,
        soc_kwh=first.soc_kwh + 4.0,
    )
    plan = dataclasses.replace(outcome.plan, steps=(big, *outcome.plan.steps[1:]))
    selector = ems_runner.LiveSelector()
    targets = selector.select(
        STEERING_EMS_LP,
        dataclasses.replace(outcome, plan=plan),
        now,
        reserve_floor_kwh=MIN_KWH,
        allow_grid_charging=True,
        guard=coord.ems_shadow.input_guard,
        tariffs=coord.ems_shadow.tariff_assessment,
        **_measured(coord),
    )
    assert targets == ()
    assert selector.reason == REASON


def test_the_coordinator_live_targets_hook_publishes_the_recovery_target():
    """Call-site test: ``live_targets`` hands the measured SoC to the selector."""
    coord = _coord()
    # A real entry carries data next to options; the planner merges both (#3593).
    coord.entry = SimpleNamespace(data={}, options={CONF_STEERING: STEERING_EMS_LP})
    coord.ems_live = ems_runner.LiveSelector()
    coord._restart_armed = True  # the restart gate is tested on its own
    coord.ems_fallback_notices = ems_runner.FallbackNotices()
    coord._execution_revisions = {}
    coord.execution_targets = ()
    coord._lp_ran_this_refresh = False
    targets = asyncio.run(
        coord._async_live_targets(RUNNER_NOW + timedelta(minutes=1), _view_at(SOC_KWH))
    )
    assert len(targets) == 1
    assert targets[0]["purchase_class"] == "reserve_recovery_buy"
    assert coord.ems_live.blocked_reason == REASON


def test_confirmed_tariffs_trim_the_recovery_to_the_shortfall(
    confirmed_tariffs,  # noqa: F811
):
    """Confirmed tariffs: the buy carries a reason; recovery stays within the floor."""
    coord = _coord()
    _outcome, selector, targets, _now = _cycle(coord, _view_at(SOC_KWH))
    assert coord.ems_shadow.tariff_assessment.confirmed is True
    assert selector.blocked_reason is None
    charges = [t for t in targets if t["intent"] == EXECUTION_INTENT_GRID_CHARGE]
    assert charges and all(t["reason"] for t in charges)
    recovery = [t for t in charges if t["purchase_class"] == "reserve_recovery_buy"]
    for t in recovery:
        assert t["reason"] == "reserve_recovery_buy"
        # The start SoC is derived (end SoC less the AC charge), a slight
        # underestimate by the conversion loss, so allow that margin.
        assert 0.0 < t["battery_target_kwh"] <= SHORTFALL + 0.1
        assert t["reserve_floor_kwh"] == pytest.approx(MIN_KWH)


@pytest.mark.parametrize("floor", [MIN_KWH, MIN_KWH + 1.0], ids=["floor", "raised"])
def test_recovery_and_a_later_trade_charge_publish_two_targets(
    confirmed_tariffs,  # noqa: F811
    floor,
):
    """Counts, the gate and the targets cope with a recovery plus a trade target."""
    coord = _coord()
    outcome, _selector, _targets, now = _cycle(coord, _view_at(SOC_KWH))
    steps = list(outcome.plan.steps)
    shortfall = floor - SOC_KWH
    for i in range(len(steps)):
        steps[i] = dataclasses.replace(
            steps[i], import_kwh=0.0, charge_ac_kwh=0.0, pv_used_kwh=0.0
        )
    steps[0] = dataclasses.replace(
        steps[0],
        import_kwh=shortfall,
        charge_ac_kwh=shortfall,
        soc_kwh=SOC_KWH + shortfall,
    )
    steps[6] = dataclasses.replace(
        steps[6], import_kwh=1.0, charge_ac_kwh=1.0, soc_kwh=steps[5].soc_kwh + 1.0
    )
    plan = dataclasses.replace(outcome.plan, steps=tuple(steps))
    selector = ems_runner.LiveSelector()
    targets = selector.select(
        STEERING_EMS_LP,
        dataclasses.replace(outcome, plan=plan),
        now,
        reserve_floor_kwh=floor,
        allow_grid_charging=True,
        guard=coord.ems_shadow.input_guard,
        tariffs=coord.ems_shadow.tariff_assessment,
        **_measured(coord),
    )
    classes = [t["purchase_class"] for t in targets]
    assert classes == ["reserve_recovery_buy", "financial"]
    assert selector.purchase_class_counts["reserve_recovery_buy"] == 1
    assert selector.purchase_class_counts["financial"] == 1
    assert selector.precautionary_blocked_count == 0
    recovery = targets[0]
    assert recovery["battery_target_kwh"] <= shortfall + 1e-6
    assert all(
        "recovery" not in r or r["recovery"] for r in recovery["quarter_schedule"]
    )
