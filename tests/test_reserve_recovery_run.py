"""An admitted reserve-recovery run whose window opens charges, or the floor holds.

Synthetic values only (#2113). The battery is below its reserve floor and a run
was admitted from a plan whose recovery charge row covers the next quarter.
When that quarter opens, a newer publication has already been solved: it moved
its own recovery row one quarter on, so its decision for the open quarter is a
``hold`` with reason ``below_reserve``. Two things used to go wrong together:

1. that hold vetoed the admitted run's frozen recovery charge
   (``align_with_decision``), so the control evaluate had no intent and ended in
   ``nothing_to_command``;
2. the open quarter and the admitted run without a record kept the floor hold
   away, so nothing stopped the battery discharging below the reserve.

Now the recovery charge is commanded, and whenever the run still commands
nothing (no run record) the volatile floor hold is written.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from types import SimpleNamespace

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import build_command
from custom_components.alpha_ems_manager.control import (
    ControlIntent,
    align_with_decision,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution.decision import decide_quarter
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_HOLD,
    RowSpec,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

from .test_floor_enforcement_own_mode import NOW, _coordinator, _fake, _reserve
from .test_floor_hold_gap import (
    _arm_own_charge,
    _assert_hold,
    _enforce,
    _lp,
    _run,
    _tick_ready,
)

#: The quarter the admitted run's recovery row covers; it is open at ``NOW``.
Q_START = NOW
Q_END = NOW + timedelta(minutes=15)
FLOOR_KWH = 2.0
SOC_KWH = 1.6
RECOVERY_KW = 1.2
CONTROLLED_KW = 1.0  # the run's own rate after the dispatch clamps
FINANCIAL = str(const.PurchaseClass.FINANCIAL)
RECOVERY = str(const.PurchaseClass.RESERVE_RECOVERY)


def _row(action=ACTION_HOLD, kwh=0.0) -> RowSpec:
    return RowSpec(Q_START, Q_END, action, kwh, kwh, 0.0, 0.0, 1.0)


def _newer_hold():
    """The newer plan's decision for the open quarter: hold, below the reserve."""
    decision = decide_quarter(
        _row(), floor_kwh=FLOOR_KWH, soc_kwh=SOC_KWH, plan_id="newer"
    )
    assert decision.action == ACTION_HOLD
    assert decision.reason == const.REASON_BELOW_RESERVE
    return decision


def _own_recovery():
    """The admitted plan's own decision for the quarter: a recovery charge."""
    row = _row(ACTION_CHARGE, RECOVERY_KW * 0.25)
    decision = decide_quarter(
        row, floor_kwh=FLOOR_KWH, soc_kwh=SOC_KWH, plan_id="admitted"
    )
    assert decision.action == ACTION_CHARGE
    return decision


def _charge(kw=CONTROLLED_KW) -> ControlIntent:
    return ControlIntent(
        action=ACTION_CHARGE,
        energy_ac_kwh=kw * 0.25,
        average_power_kw=kw,
        interval_hours=0.25,
        floor_soc_percent=20.0,
        ceiling_soc_percent=100.0,
        energy_limit_bound=False,
        horizon_minutes=20,
        target_day=date(2026, 12, 14),
        start_index=48,
        built_at=NOW,
        reason=const.EXECUTION_INTENT_GRID_CHARGE,
        policy="stage_b_quarter",
        policy_version=1,
    )


def _quarter(purchase_reason=RECOVERY, *, opens=Q_START):
    """The quarter frozen at admission (only the fields the control path reads)."""
    return SimpleNamespace(
        quarter_start=Q_START,
        intent=const.EXECUTION_INTENT_GRID_CHARGE,
        purchase_reason=purchase_reason,
        open_at=lambda now: opens <= now < Q_END,
    )


def _plan():
    return SimpleNamespace(
        state=SimpleNamespace(limits=SimpleNamespace(max_soc_percent=100.0)),
        reserve=SimpleNamespace(write_floor_percent=20.0),
        target_day=date(2026, 12, 14),
        start_index=48,
    )


def _control(decision, quarter):
    """A real coordinator without its constructor, wired for the control intent."""
    coord = object.__new__(AlphaEmsCoordinator)
    coord.ems_live = SimpleNamespace(
        source=SOURCE_LP, blocked_reason=None, quarter_decisions=(decision,)
    )
    coord._quarter = quarter
    coord._stage_b_decision = SimpleNamespace()
    # The controller's setpoint for the open quarter: a charge, signed negative.
    coord._dispatch_setpoint = lambda now: SimpleNamespace(applied_kw=-CONTROLLED_KW)
    coord._quarter_is_satisfied = lambda now: False
    return coord


def _commanded(coord, now=NOW):
    """The intent the control evaluate executes, built as the refresh builds it."""
    plan = _plan()
    stage_b = coord._stage_b_intent(plan=plan, now=now)
    return coord._resolve_intent(
        stage_b, plan=plan, now=now, stage_b_holds_the_run=True
    )


# --- Site 1: the below-reserve hold does not veto a recovery charge ----------


def test_a_recovery_charge_passes_a_below_reserve_hold_unchanged() -> None:
    charge = _charge()
    assert align_with_decision(charge, _newer_hold(), recovery_charge=True) is charge


def test_only_a_recovery_charge_beside_a_below_reserve_hold_passes() -> None:
    hold = _newer_hold()
    # Not a recovery buy: the decision stays the authority.
    assert align_with_decision(_charge(), hold) is None
    # A hold above the floor is not a reserve veto: dropped as before.
    plain = decide_quarter(_row(), floor_kwh=FLOOR_KWH, soc_kwh=FLOOR_KWH + 1.0)
    assert align_with_decision(_charge(), plain, recovery_charge=True) is None
    # Never a discharge, whatever the flag.
    discharge = dataclasses.replace(_charge(), action=ACTION_DISCHARGE)
    assert align_with_decision(discharge, hold, recovery_charge=True) is None


# --- Site 2: the coordinator passes the admitted quarter's recovery flag -----


def test_the_admitted_recovery_run_charges_when_its_window_opens() -> None:
    # Baseline: the quarter decision is the admitted plan's own recovery charge.
    intent = _commanded(_control(_own_recovery(), _quarter()))
    assert intent is not None and intent.action == ACTION_CHARGE
    assert intent.average_power_kw == CONTROLLED_KW


def test_a_superseded_recovery_run_still_charges_beside_the_newer_hold() -> None:
    coord = _control(_newer_hold(), _quarter())
    assert coord._recovery_quarter_open(NOW) is True
    intent = _commanded(coord)
    # Commanded, not "nothing to command": a charge at the run's own rate.
    assert intent is not None and intent.action == ACTION_CHARGE
    assert intent.average_power_kw == CONTROLLED_KW
    command = build_command(intent)
    assert command.action == ACTION_CHARGE
    assert command.power_kw > 0.0


def test_a_financial_quarter_beside_the_hold_still_commands_nothing() -> None:
    coord = _control(_newer_hold(), _quarter(FINANCIAL))
    assert coord._recovery_quarter_open(NOW) is False
    assert _commanded(coord) is None


def test_a_closed_quarter_is_not_an_open_recovery_quarter() -> None:
    coord = _control(_newer_hold(), _quarter(opens=Q_END))
    assert coord._recovery_quarter_open(NOW) is False
    coord._quarter = None
    assert coord._recovery_quarter_open(NOW) is False


# --- Sites 3-5: without a run record the floor hold is written ---------------


async def test_the_enforcement_writes_the_hold_beside_an_open_quarter(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, executed=_newer_hold().power_kw)
    coord._quarter = _quarter()
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)


async def test_the_enforcement_writes_the_hold_for_an_open_run_without_a_record(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, executed=_newer_hold().power_kw)
    coord._carried = _run(opens=NOW)
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    _assert_hold(fake, coord)


async def test_a_run_record_beside_the_open_quarter_is_busy(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, executed=_newer_hold().power_kw)
    coord._quarter = _quarter()
    coord._carried = _run(opens=NOW)
    # The run armed and its charge runs.
    await _arm_own_charge(hass)
    coord.store.execution_record = {"run_id": "run-1"}
    writes = fake.total_writes
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_BUSY
    assert fake.total_writes == writes


async def test_the_tick_holds_the_floor_for_a_below_reserve_hold_decision(
    hass: HomeAssistant, monkeypatch
) -> None:
    # The evidence state: admitted run, window open, quarter open, no record,
    # the current decision a below-reserve hold, SoC below the rounded floor.
    fake = _fake(hass)
    coord = _lp(hass, kw=RECOVERY_KW, executed=_newer_hold().power_kw)
    coord._quarter = _quarter()
    coord._carried = _run(opens=NOW)
    ticks = _tick_ready(coord, monkeypatch, fake)
    await coord._async_correct_setpoint(NOW)
    _assert_hold(fake, coord)
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]


async def test_the_tick_holds_the_floor_in_own_mode_beside_an_open_quarter(
    hass: HomeAssistant, monkeypatch
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, 22))
    coord._read_soc_percent = lambda: 21.0
    coord._quarter = _quarter()
    coord._carried = _run(opens=NOW)
    ticks = _tick_ready(coord, monkeypatch, fake)
    await coord._async_correct_setpoint(NOW)
    _assert_hold(fake, coord)
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]
