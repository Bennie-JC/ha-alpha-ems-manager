"""Night fixture for ``planned_action_follows_model`` (#4797).

Mode: off by default (option planned_action_follows_model). With the option
absent and with the default the same synthetic night problem gives the same
battery rows and reserve, and a modelled hold is recorded exactly as before
(label, planned number); an absent key resolves to off.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import numpy as np
import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    hold_adjustment,
    hold_leak_kwh,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runner import _quarter_floor

from .test_ems_shadow_runner import NOW
from .test_investment_plan_unchanged import _night_problem, _wear
from .test_planned_action_follows_model import _record, _run


def _plan(options: dict):
    return build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh))


def test_night_plan_identical_with_the_option_absent_and_default() -> None:
    absent = _plan({})
    default = _plan({const.CONF_PLANNED_ACTION_FOLLOWS_MODEL: False})
    assert float(absent.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(absent.charge_ac_kwh, default.charge_ac_kwh)
    assert np.array_equal(absent.discharge_ac_kwh, default.discharge_ac_kwh)
    assert np.array_equal(absent.soc_kwh, default.soc_kwh)
    assert absent.emergency_floor_kwh == default.emergency_floor_kwh
    assert absent.physical_floor_kwh == default.physical_floor_kwh


@pytest.mark.parametrize("modelled", [None, -0.40, -0.35])
def test_recorded_rows_identical_with_the_option_absent_and_default(
    monkeypatch, modelled
) -> None:
    """quarter_history input (label, number) is the same absent and default."""
    assert _record(monkeypatch, option=None, modelled=modelled) == _record(
        monkeypatch, option=False, modelled=modelled
    )


def _settled(monkeypatch, option, modelled):
    """Run the quarter, feed the measured flow, close and resolve it.

    Returns the recorded plan, the executed (closed and resolved) trace, the
    hold-settlement results and the writes the coordinator saw.
    """
    writes = MagicMock()
    coord = _run(monkeypatch, option=option, modelled=modelled, writes=writes)
    trace = coord.ems_shadow.plan_execution
    slot = _quarter_floor(NOW)
    plan = trace._planned[slot]
    for minute in (0, 14):
        trace.sample(
            slot + timedelta(minutes=minute),
            0.0,
            1600.0,
            soc_pct=69.0 - minute / 7,
            reserve_pct=40.0,
            hold_active=False,
        )
    trace.sample(
        slot + timedelta(minutes=15),
        0.0,
        1600.0,
        soc_pct=67.0,
        reserve_pct=40.0,
        hold_active=False,
    )
    trace.resolve(slot, -1.6, -0.40, "integrated", None, 1.0, 1.6)
    executed = trace.traces[-1]
    action = executed.planned_action or ""
    return {
        "plan": plan,
        "executed": executed,
        "adjustment": hold_adjustment(action, executed),
        "leak": hold_leak_kwh(action, executed),
        "writes": writes.mock_calls,
    }


@pytest.mark.parametrize("modelled", [None, -0.40, -0.35])
def test_settlement_executed_rows_and_writes_identical_absent_and_default(
    monkeypatch, modelled
) -> None:
    """Hold settlement, executed battery rows and inverter writes: same either way.

    The shadow runner and its plan-execution record never write to the inverter:
    the coordinator write recorder stays empty with the option absent and off.
    """
    absent = _settled(monkeypatch, None, modelled)
    default = _settled(monkeypatch, False, modelled)
    assert absent["plan"] == default["plan"]
    assert absent["executed"] == default["executed"]
    assert absent["adjustment"] == default["adjustment"]
    assert absent["leak"] == default["leak"]
    assert absent["writes"] == default["writes"] == []
    assert absent["executed"].measured_battery_kwh == pytest.approx(-0.40)
    if modelled is not None:
        # The default keeps the contradicting label, so the leak is still seen.
        assert absent["executed"].planned_action == "hold"
        # The option does vary the outcome: on, the settlement no longer sees a leak.
        on = _settled(monkeypatch, True, modelled)
        assert on["executed"].planned_action == "self_consume"
        assert on["leak"] is None
        assert absent["leak"] is not None
        assert on["writes"] == []
