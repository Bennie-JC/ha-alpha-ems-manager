"""Guard: what is displayed is what is executed, both read from one Decision.

Fails when the displayed action, power or reason differs from the executed
intent (up to ``dispatch.quantise_kw``), when an intent runs against its
decision, or when a consumer goes back to deriving the action from elsewhere.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor
from custom_components.alpha_ems_manager.const import REASON_BELOW_RESERVE
from custom_components.alpha_ems_manager.control import (
    ControlIntent,
    align_with_decision,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.dispatch import quantise_kw
from custom_components.alpha_ems_manager.ems.execution.decision import (
    as_view,
    attach_decisions,
    decide_quarter,
    decision_at,
    signed_power_kw,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_HOLD,
    RowSpec,
)

PKG = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


def _row(action=ACTION_CHARGE, kwh=1.0, *, i=0, recovery=False) -> RowSpec:
    start = T0 + timedelta(minutes=15 * i)
    return RowSpec(
        start,
        start + timedelta(minutes=15),
        action,
        kwh,
        kwh,
        0.0,
        0.0,
        1.0,
        recovery=recovery,
    )


def _intent(action, kw, *, holds=False) -> ControlIntent:
    return ControlIntent(
        action=action,
        energy_ac_kwh=kw * 0.25,
        average_power_kw=kw,
        interval_hours=0.25,
        floor_soc_percent=20.0,
        energy_limit_bound=False,
        horizon_minutes=20,
        target_day=date(2027, 1, 5),
        start_index=8,
        built_at=T0,
        reason="x",
        policy="stage_b",
        policy_version=1,
        holds_at_zero=holds,
    )


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(sensor.dt_util, "utcnow", lambda: T0 + timedelta(minutes=1))


def _coordinator(decision):
    return SimpleNamespace(
        current_quarter_decision=lambda: decision, display_plan_view=lambda: None
    )


def test_below_floor_with_recovery_shows_charge_everywhere():
    d = decide_quarter(_row(kwh=0.5), floor_kwh=2.0, soc_kwh=1.6)
    # Displayed: charge, positive power, a recovery reason, never below_reserve.
    assert d.action == ACTION_CHARGE and d.reason != REASON_BELOW_RESERVE
    assert as_view(d)["action"] == ACTION_CHARGE
    assert sensor._planned_power_value(_coordinator(d)) == pytest.approx(
        signed_power_kw(d)
    )
    assert signed_power_kw(d) > 0
    # Executed: the charge passes, the reserve guard's hold-style discharge does not.
    charge = _intent(ACTION_CHARGE, d.power_kw)
    executed = align_with_decision(charge, d)
    assert executed is not None and executed.action == ACTION_CHARGE
    assert quantise_kw(executed.average_power_kw) == quantise_kw(d.power_kw)
    assert align_with_decision(_intent(ACTION_DISCHARGE, 1.0), d) is None


def test_charge_intent_beside_a_run_above_the_tolerance_is_unchanged():
    rows = [_row(kwh=0.2, i=i, recovery=True) for i in range(3)]
    d = attach_decisions(rows, floor_kwh=2.6, soc_kwh=2.0)[0].decision
    assert d.action == ACTION_CHARGE
    charge = _intent(ACTION_CHARGE, d.power_kw)
    assert align_with_decision(charge, d) is charge


def test_held_run_gets_no_charge_intent():
    rows = [_row(kwh=0.2, i=i, recovery=True) for i in range(3)]
    d = attach_decisions(rows, floor_kwh=2.2, soc_kwh=2.0)[0].decision
    assert d.action == ACTION_HOLD and d.power_kw == 0.0
    # Execution asks for 0 kW (rest, passes unchanged); a moving charge is dropped.
    rest = _intent(ACTION_CHARGE, 0.0)
    assert align_with_decision(rest, d) is rest
    assert align_with_decision(_intent(ACTION_CHARGE, 0.8), d) is None


def test_a_charge_beside_a_hold_decision_is_dropped():
    d = decide_quarter(_row(ACTION_HOLD, 0.0), floor_kwh=2.0, soc_kwh=5.0)
    assert align_with_decision(_intent(ACTION_CHARGE, 3.0), d) is None


def test_a_hold_beside_below_reserve_never_executes_a_charge():
    d = decide_quarter(_row(ACTION_HOLD, 0.0), floor_kwh=2.0, soc_kwh=1.0)
    assert d.reason == REASON_BELOW_RESERVE
    assert align_with_decision(_intent(ACTION_CHARGE, 3.0), d) is None


def test_executed_charge_never_exceeds_the_displayed_power():
    d = decide_quarter(_row(kwh=0.5), floor_kwh=2.0, soc_kwh=1.6)
    shown = signed_power_kw(d)
    executed = align_with_decision(_intent(ACTION_CHARGE, shown + 2.0), d)
    assert executed is not None
    assert quantise_kw(executed.average_power_kw) <= quantise_kw(shown)
    assert executed.energy_ac_kwh == pytest.approx(executed.average_power_kw * 0.25)
    # A lower executed rate (a clamp) is kept, never raised to the display.
    lower = align_with_decision(_intent(ACTION_CHARGE, 0.5), d)
    assert lower is not None and lower.average_power_kw == 0.5


def test_a_rest_passes_and_no_decision_changes_nothing():
    d = decide_quarter(_row(ACTION_HOLD, 0.0), floor_kwh=2.0, soc_kwh=5.0)
    rest = _intent(ACTION_CHARGE, 0.0, holds=True)
    assert align_with_decision(rest, d) is rest
    charge = _intent(ACTION_CHARGE, 3.0)
    assert align_with_decision(charge, None) is charge
    assert align_with_decision(None, d) is None


def test_discharge_is_shown_negative_and_matches_a_discharge_intent():
    d = decide_quarter(_row(ACTION_DISCHARGE, 1.0), floor_kwh=2.0, soc_kwh=5.0)
    assert signed_power_kw(d) == pytest.approx(-4.0)
    assert align_with_decision(_intent(ACTION_DISCHARGE, 4.0), d) is not None
    assert align_with_decision(_intent(ACTION_CHARGE, 4.0), d) is None


def test_decision_at_picks_the_quarter_containing_now():
    d = decide_quarter(_row(), floor_kwh=0.0, soc_kwh=None)
    assert decision_at((d,), T0 + timedelta(minutes=14)) is d
    assert decision_at((d,), T0 + timedelta(minutes=15)) is None


def _bare_coordinator(decisions, *, source="lp"):
    """A real coordinator class without its constructor, with the decision store."""
    coord = object.__new__(AlphaEmsCoordinator)
    coord.ems_live = SimpleNamespace(
        source=source, blocked_reason=None, quarter_decisions=decisions
    )
    coord.ems_shadow = SimpleNamespace(last_plan_view=None)
    return coord


def _plan():
    return SimpleNamespace(
        state=SimpleNamespace(limits=SimpleNamespace(max_soc_percent=100.0)),
        reserve=SimpleNamespace(write_floor_percent=20.0),
        target_day=date(2027, 1, 5),
        start_index=8,
        # A Phase-3 decision that disagrees with the frozen one: it must not be read.
        decision=SimpleNamespace(
            action=ACTION_DISCHARGE, reason="plan_says_discharge", decided=True
        ),
    )


def _executed(coord, stage_b, *, holds=False):
    return coord._resolve_intent(
        stage_b, plan=_plan(), now=T0, stage_b_holds_the_run=holds
    )


def test_coordinator_executes_what_the_dashboard_shows():
    # Below the floor with recovery: shown and executed are both a charge.
    d = decide_quarter(_row(kwh=0.5), floor_kwh=2.0, soc_kwh=1.6)
    coord = _bare_coordinator((d,))
    shown = sensor._planned_power_value(coord)
    executed = _executed(coord, _intent(ACTION_CHARGE, 9.0))
    assert shown is not None and shown > 0
    assert executed.action == as_view(d)["action"] == ACTION_CHARGE
    assert quantise_kw(executed.average_power_kw) <= quantise_kw(shown)
    # A hold decision shows 0 and executes no charge, whatever Stage B asked for.
    held = decide_quarter(_row(ACTION_HOLD, 0.0), floor_kwh=2.0, soc_kwh=5.0)
    coord = _bare_coordinator((held,))
    assert sensor._planned_power_value(coord) == 0.0
    assert _executed(coord, _intent(ACTION_CHARGE, 3.0)) is None


def test_fallback_intent_comes_from_the_decision_not_the_plan():
    # The plan's own decision says discharge; the frozen decision says hold.
    held = decide_quarter(_row(ACTION_HOLD, 0.0), floor_kwh=2.0, soc_kwh=5.0)
    intent = _executed(_bare_coordinator((held,)), None)
    assert intent is not None and intent.action == ACTION_HOLD
    assert intent.average_power_kw == 0.0 and intent.reason == ACTION_HOLD
    # A discharge decision executes at the displayed power.
    dis = decide_quarter(_row(ACTION_DISCHARGE, 1.0), floor_kwh=2.0, soc_kwh=5.0)
    coord = _bare_coordinator((dis,))
    intent = _executed(coord, None)
    assert intent.action == ACTION_DISCHARGE
    assert intent.average_power_kw == pytest.approx(-sensor._planned_power_value(coord))
    # No decision: no opinion, never the plan's.
    assert _executed(_bare_coordinator(()), None) is None
    # Stage B holding the run keeps the fallback silent.
    assert _executed(_bare_coordinator((dis,)), None, holds=True) is None


def test_displayed_and_executed_agree_for_every_action():
    for action, kwh in (
        (ACTION_CHARGE, 1.0),
        (ACTION_DISCHARGE, 1.0),
        (ACTION_HOLD, 0),
    ):
        d = decide_quarter(_row(action, kwh), floor_kwh=0.0, soc_kwh=None)
        coord = _bare_coordinator((d,))
        shown = sensor._planned_power_value(coord)
        stage_b = _intent(action, abs(shown)) if action != ACTION_HOLD else None
        executed = _executed(coord, stage_b)
        got = 0.0 if executed is None else executed.average_power_kw
        sign = -1.0 if action == ACTION_DISCHARGE else 1.0
        assert quantise_kw(sign * got) == quantise_kw(shown), action


def test_consumers_read_the_decision_not_the_plan_decision():
    for name in ("sensor.py", "diagnostics.py", "steering_status.py"):
        text = (PKG / name).read_text()
        assert not re.search(r"\.decision\.(action|reason|request)", text), name
    assert "current_quarter_decision" in (PKG / "sensor.py").read_text()
    assert "current_quarter_decision" in (PKG / "diagnostics.py").read_text()
    # The executed intent never goes through the Phase-3 projection.
    coordinator = (PKG / "coordinator.py").read_text()
    assert "translate(plan" not in coordinator
    assert "from .control import (\n    align_with_decision,\n    decision_intent," in (
        coordinator
    )
