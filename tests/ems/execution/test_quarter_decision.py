"""One frozen decision per quarter: LP row plus the reserve-recovery rule."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    REASON_BELOW_RESERVE,
    PurchaseClass,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    effective_discharge_floor_percent,
)
from custom_components.alpha_ems_manager.ems.execution.decision import (
    attach_decisions,
    decide_quarter,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_HOLD,
    RowSpec,
)

T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)
CAPACITY = 10.0


def _row(i=0, action=ACTION_CHARGE, kwh=1.0, **kw) -> RowSpec:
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
        **kw,
    )


# off: protection only; on-not-raised: reserve below protection; on-raised: higher wins.
STATES = {
    "off": (20.0, None, 2.0),
    "on_not_raised": (20.0, 10.0, 2.0),
    "on_raised": (20.0, 60.0, 6.0),
}


@pytest.mark.parametrize("state", STATES)
def test_floor_comes_from_the_reserve_rule(state):
    protection, reserve, floor_kwh = STATES[state]
    floor = effective_discharge_floor_percent(protection, reserve) / 100 * CAPACITY
    assert floor == pytest.approx(floor_kwh)
    # Below the floor with a recovery charge row: recovery charge, never hold.
    below = decide_quarter(_row(kwh=0.5), floor_kwh=floor, soc_kwh=floor - 0.4)
    assert below.action == ACTION_CHARGE
    assert below.purchase_class is PurchaseClass.RESERVE_RECOVERY
    assert below.reason != REASON_BELOW_RESERVE
    assert below.floor_kwh == floor
    assert below.power_kw == pytest.approx(1.6)
    # Above the floor the decision equals the LP row.
    row = _row(kwh=1.0)
    above = decide_quarter(row, floor_kwh=floor, soc_kwh=floor + 3.0)
    assert (above.action, above.power_kw) == (ACTION_CHARGE, 4.0)
    assert above.purchase_class is PurchaseClass.FINANCIAL


def test_recovery_is_cut_to_the_shortfall():
    d = decide_quarter(_row(kwh=0.3), floor_kwh=2.0, soc_kwh=1.8)
    assert d.purchase_class is PurchaseClass.RESERVE_RECOVERY
    assert d.power_kw == pytest.approx(0.2 / 0.25)


def test_large_financial_buy_below_floor_is_kept_whole():
    # Same rule as lp_target_classified: a target beyond shortfall + minimum buy.
    d = decide_quarter(_row(kwh=1.0), floor_kwh=2.0, soc_kwh=1.8)
    assert d.purchase_class is PurchaseClass.FINANCIAL
    assert d.power_kw == pytest.approx(4.0)


def test_below_floor_without_charge_row_holds_with_veto_reason():
    d = decide_quarter(_row(action=ACTION_HOLD, kwh=0.0), floor_kwh=2.0, soc_kwh=1.0)
    assert (d.action, d.power_kw, d.reason) == (ACTION_HOLD, 0.0, REASON_BELOW_RESERVE)


def test_above_floor_hold_row_stays_hold():
    d = decide_quarter(_row(action=ACTION_HOLD, kwh=0.0), floor_kwh=2.0, soc_kwh=5.0)
    assert (d.action, d.power_kw, d.reason) == (ACTION_HOLD, 0.0, None)


def test_unknown_soc_follows_the_lp_row():
    d = decide_quarter(_row(kwh=1.0), floor_kwh=2.0, soc_kwh=None)
    assert (d.action, d.power_kw) == (ACTION_CHARGE, 4.0)


def test_not_executable_charge_row_is_not_a_recovery_charge():
    d = decide_quarter(_row(not_executable="below_minimum"), floor_kwh=2.0, soc_kwh=1.0)
    assert d.action == ACTION_HOLD and d.reason == REASON_BELOW_RESERVE


def test_tiny_precautionary_buy_is_blocked():
    d = decide_quarter(_row(kwh=0.01), floor_kwh=2.0, soc_kwh=5.0)
    assert d.action == ACTION_HOLD
    assert d.purchase_class is PurchaseClass.PRECAUTIONARY_BLOCKED


def test_decision_is_immutable():
    d = decide_quarter(_row(), floor_kwh=2.0, soc_kwh=5.0)
    with pytest.raises(FrozenInstanceError):
        d.action = ACTION_HOLD  # type: ignore[misc]


def test_exactly_one_frozen_decision_per_quarter():
    rows = tuple(_row(i, kwh=0.3) for i in range(4))
    out = attach_decisions(rows, floor_kwh=2.0, soc_kwh=1.5, plan_id="p")
    assert [r.decision.start for r in out] == [r.start for r in rows]
    assert all(r.decision.plan_id == "p" for r in out)
    # The measured SoC applies to the first quarter only.
    assert out[0].decision.purchase_class is PurchaseClass.RESERVE_RECOVERY
    assert out[1].decision.purchase_class is PurchaseClass.FINANCIAL
    # A second pass never replaces a decision.
    again = attach_decisions(out, floor_kwh=9.0, soc_kwh=0.0)
    assert [r.decision for r in again] == [r.decision for r in out]
    with pytest.raises(FrozenInstanceError):
        out[0].decision = None  # type: ignore[misc]
