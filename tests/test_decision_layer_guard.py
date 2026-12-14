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
from custom_components.alpha_ems_manager.dispatch import quantise_kw
from custom_components.alpha_ems_manager.ems.execution.decision import (
    as_view,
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


def _row(action=ACTION_CHARGE, kwh=1.0) -> RowSpec:
    return RowSpec(T0, T0 + timedelta(minutes=15), action, kwh, kwh, 0.0, 0.0, 1.0)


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


def _coordinator(decision):
    return SimpleNamespace(current_quarter_decision=lambda: decision)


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


def test_consumers_read_the_decision_not_the_plan_decision():
    # The planned power sensor, the decision sensor and diagnostics go through
    # the decision accessor; none of them reads ``plan.decision.action``.
    for name in ("sensor.py", "diagnostics.py", "steering_status.py"):
        text = (PKG / name).read_text()
        assert not re.search(r"\.decision\.(action|reason|request)", text), name
    assert "current_quarter_decision" in (PKG / "sensor.py").read_text()
    assert "current_quarter_decision" in (PKG / "diagnostics.py").read_text()
    coordinator = (PKG / "coordinator.py").read_text()
    assert "align_with_decision(intent," in coordinator
    # Every intent that reaches the command is aligned before build_command.
    assert coordinator.index("align_with_decision(intent,") < coordinator.index(
        "requested = build_command(intent)"
    )
