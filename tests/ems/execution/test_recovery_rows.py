"""Recovery rows are classified per quarter row, never as financial.

Synthetic data only. The reserve state decides the floor the shortfall is
measured against: off and on-not-raised use the configured minimum, on-raised
the higher emergency floor (the higher floor wins).
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import PurchaseClass
from custom_components.alpha_ems_manager.ems.execution.decision import (
    attach_decisions,
    decide_quarter,
    mark_recovery_rows,
)
from custom_components.alpha_ems_manager.ems.execution.purchase_class import (
    PurchaseMarket,
    purchase_verdict,
    recovery_verdict,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_HOLD,
    RowSpec,
)

T0 = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
SOC = 1.0
MIN_FLOOR = 2.0
RAISED_FLOOR = 3.0

#: reserve state -> floor the recovery works against
RESERVE_STATES = {
    "off": MIN_FLOOR,
    "on_not_raised": MIN_FLOOR,
    "on_raised": RAISED_FLOOR,
}
reserve_state = pytest.mark.parametrize(
    "floor", RESERVE_STATES.values(), ids=RESERVE_STATES.keys()
)


def _row(i, kwh, *, action=ACTION_CHARGE, export=0.0, **kw):
    start = T0 + timedelta(minutes=15 * i)
    return RowSpec(
        start=start,
        end=start + timedelta(minutes=15),
        action=action,
        battery_kwh=kwh,
        grid_authorised_kwh=kwh,
        grid_export_target_kwh=export,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=kwh * 4,
        **kw,
    )


def _plan_rows(floor):
    """A recovery charge of the shortfall, a gap, then a larger trade charge."""
    shortfall = floor - SOC
    return (
        _row(0, shortfall / 2),
        _row(1, shortfall / 2),
        _row(2, 0.0, action=ACTION_HOLD),
        _row(3, 1.0),
        _row(4, 1.0),
    )


def test_recovery_flag_only_appears_in_as_dict_when_true():
    assert "recovery" not in _row(0, 1.0).as_dict()
    assert _row(0, 1.0, recovery=True).as_dict()["recovery"] is True


@reserve_state
def test_marks_the_earliest_charge_rows_up_to_the_shortfall(floor):
    rows = mark_recovery_rows(_plan_rows(floor), floor - SOC)
    assert [r.recovery for r in rows] == [True, True, False, False, False]


@reserve_state
def test_no_shortfall_marks_nothing(floor):
    assert not any(r.recovery for r in mark_recovery_rows(_plan_rows(floor), 0.0))
    nan = mark_recovery_rows(_plan_rows(floor), float("nan"))
    assert not any(r.recovery for r in nan)


def test_a_big_row_beyond_the_budget_is_a_trade_row():
    rows = mark_recovery_rows((_row(0, 1.0 + 3.0), _row(1, 0.1)), 1.0)
    assert [r.recovery for r in rows] == [False, False]


def test_a_trading_row_is_never_recovery():
    rows = mark_recovery_rows((_row(0, 0.5, export=0.2), _row(1, 0.5)), 1.0)
    # Marking stops at the trading row: later rows are not earliest-first.
    assert [r.recovery for r in rows] == [False, False]


@reserve_state
def test_recovery_verdict_is_never_financial_and_trims_to_the_shortfall(floor):
    shortfall = floor - SOC
    full = recovery_verdict(shortfall + 0.05, shortfall)
    assert full.purchase_class is PurchaseClass.RESERVE_RECOVERY
    assert full.kept_kwh == pytest.approx(shortfall)
    assert recovery_verdict(shortfall, float("nan")).kept_kwh == 0.0


@reserve_state
def test_a_later_recovery_quarter_is_not_judged_as_a_trade(floor):
    """Without the mark a quarter with no measured SoC would be financial."""
    row = _row(1, 0.5, recovery=True)
    bad_market = PurchaseMarket(0.5, 0.1, 0.95, 0.95)
    marked = decide_quarter(row, floor_kwh=floor, soc_kwh=None, market=bad_market)
    assert marked.purchase_class is PurchaseClass.RESERVE_RECOVERY
    assert marked.refusal is None
    plain = decide_quarter(
        dataclasses.replace(row, recovery=False),
        floor_kwh=floor,
        soc_kwh=None,
        market=bad_market,
    )
    assert plain.refusal is not None


@reserve_state
def test_recovery_and_trade_rows_give_two_targets(floor):
    rows = mark_recovery_rows(_plan_rows(floor), floor - SOC)
    now = T0 - timedelta(minutes=1)
    rec, rec_class = ems_runner.lp_target_classified(
        rows, now, floor, SOC, klass="recovery"
    )
    trade, trade_class = ems_runner.lp_target_classified(
        rows, now, floor, SOC, klass="trade"
    )
    assert rec_class is PurchaseClass.RESERVE_RECOVERY
    assert rec["reason"] == "reserve_recovery_buy"
    assert rec["battery_target_kwh"] == pytest.approx(floor - SOC)
    assert rec["window_start"] == T0.isoformat()
    assert trade_class is PurchaseClass.FINANCIAL
    assert trade["battery_target_kwh"] == pytest.approx(2.0)
    assert trade["window_start"] == (T0 + timedelta(minutes=45)).isoformat()
    assert rec["plan_id"] != trade["plan_id"]
    # Default (no klass) keeps the old single-target return: the recovery side.
    assert ems_runner.lp_target_classified(rows, now, floor, SOC)[1] is rec_class


@reserve_state
def test_a_recovery_row_is_never_financial_whatever_the_neighbours(floor):
    rows = mark_recovery_rows(_plan_rows(floor), floor - SOC)
    # A neighbouring trade row that trades (exports) must not taint the recovery.
    rows = (*rows[:3], _row(3, 1.0, export=0.5), *rows[4:])
    _, cls = ems_runner.lp_target_classified(rows, T0, floor, SOC, klass="recovery")
    assert cls is PurchaseClass.RESERVE_RECOVERY


@reserve_state
@pytest.mark.parametrize(
    ("later", "kept"), [(0.10, False), (0.60, True)], ids=["below", "above"]
)
def test_trade_row_is_tested_against_break_even(floor, later, kept):
    rows = mark_recovery_rows(_plan_rows(floor), floor - SOC)
    market = PurchaseMarket(0.30, later, 0.95, 0.95, 0.01, 0.0)
    target, cls = ems_runner.lp_target_classified(
        rows, T0, floor, SOC, klass="trade", trade_market=market
    )
    if kept:
        assert cls is PurchaseClass.FINANCIAL and target is not None
    else:
        assert cls is PurchaseClass.PRECAUTIONARY_BLOCKED and target is None
    # Whatever the trade verdict, the recovery side is unaffected.
    assert (
        ems_runner.lp_target_classified(rows, T0, floor, SOC, klass="recovery")[1]
        is PurchaseClass.RESERVE_RECOVERY
    )


@reserve_state
def test_trade_side_never_becomes_recovery_even_below_the_floor(floor):
    """Unknown SoC for the trade side: ``purchase_verdict`` never says recovery."""
    verdict = purchase_verdict(None, floor, 0.3)
    assert verdict.purchase_class is not PurchaseClass.RESERVE_RECOVERY


@reserve_state
def test_unmarked_rows_keep_the_legacy_single_target(floor):
    rows = _plan_rows(floor)
    target, cls = ems_runner.lp_target_classified(rows, T0, floor, SOC)
    assert target is not None and cls is not None
    assert not any("recovery" in r.as_dict() for r in rows)


@reserve_state
def test_charge_targets_returns_recovery_first_then_trade(floor):
    rows = attach_decisions(
        mark_recovery_rows(_plan_rows(floor), floor - SOC),
        floor_kwh=floor,
        soc_kwh=SOC,
    )
    selector = ems_runner.LiveSelector()
    pairs = selector._charge_targets(rows, T0, floor, SOC, None)
    assert [c for _, c in pairs] == [
        PurchaseClass.RESERVE_RECOVERY,
        PurchaseClass.FINANCIAL,
    ]
    only_trade = selector._charge_targets(
        tuple(r for r in rows if not r.recovery), T0, floor, SOC, None
    )
    assert len(only_trade) == 1
