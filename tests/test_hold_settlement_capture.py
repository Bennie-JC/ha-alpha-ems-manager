"""Hold periods are captured, settled and kept in the decision-day store (#3784)."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_mod
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_WRITE_REGISTER,
)
from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
from custom_components.alpha_ems_manager.ems_decision_day_store import DecisionDayStore
from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

from .ems.insight.test_decision_runner import _hold_setup
from .test_backup_reserve_startup_path import setup  # noqa: F401
from .test_financial_reserve_handover import (
    _NOW,
    _charge_view,
    _real_step_setup,
)

T0 = datetime(2026, 12, 20, 22, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=15)
DAY = "2026-12-20"
# Battery 10 kWh, floor 10 %, 5 kWh stored: 4 kWh held; one-way eta 0.9, wear 0.018.
SETTLEMENT = 4 * (0.30 * 0.9 - 0.018) - 4 * (0.10 * 0.9 - 0.018)


def _rig(monkeypatch, store, *, prices=True, socs=(60.0, 58.0)):
    runner, coord, inputs, outcome, _now = _hold_setup(monkeypatch)
    battery = inputs.problem.battery
    battery.capacity_kwh, battery.min_soc_frac = 10.0, 0.1
    battery.max_soc_frac = 0.95
    inputs.problem.emergency_floor_frac = None
    feed = iter(socs)
    coord._read_soc_percent = lambda: next(feed, None)
    coord.config = SimpleNamespace(battery_round_trip_efficiency_percent=81.0)
    rows = [(T0, "m", 0.2, 0.10), (T1, "m", 0.2, 0.30)] if prices else []
    coord.priced_quarters = lambda: rows
    coord.decision_day_store = store
    return runner, coord, inputs, outcome


def _round(runner, coord, inputs, outcome, action, now) -> None:
    coord.insight = SimpleNamespace(next_action=action)
    # The runner classifies the first plan row: a discharge row ends the hold.
    kwh = 1.0 if action is Action.DISCHARGE else 0.0
    outcome.plan.steps[0] = StepPlan(0, 0, 0, 0, kwh, 0, 0, 0, 4.0, 0.0)
    runner._set_decision_explanation(coord, inputs, outcome, now=now)


def _hold_then_discharge(monkeypatch, store, **kw):
    runner, coord, inputs, outcome = _rig(monkeypatch, store, **kw)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0 + timedelta(minutes=5))
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    return runner, coord


def _assert_settled_row(store) -> None:
    row = store.get_row(DAY)
    assert row is not None
    holds = row["holds"]
    assert len(holds) == 1
    hold = holds[0]
    assert hold["reason"] is None
    assert hold["settlement_eur"] == pytest.approx(SETTLEMENT, abs=1e-5)
    assert hold["hold_kwh"] == pytest.approx(4.0)
    assert hold["soc_start_pct"] == 60.0 and hold["soc_end_pct"] == 58.0
    assert hold["start_quarter"] == T0.isoformat()
    assert hold["end_quarter"] == T1.isoformat()


async def test_hold_then_discharge_gives_one_settled_row_that_survives_reload(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "e1")
    await store.async_load()
    _hold_then_discharge(monkeypatch, store)
    _assert_settled_row(store)
    await store.async_flush()
    again = DecisionDayStore(hass, "e1")
    await again.async_load()
    _assert_settled_row(again)


async def test_unsettleable_hold_is_stored_with_none_and_a_reason(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "e2")
    await store.async_load()
    _hold_then_discharge(monkeypatch, store, prices=False)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["settlement_eur"] is None and hold["realised_eur"] is None
    assert hold["reason"] == "no_start_price"
    store2 = DecisionDayStore(hass, "e3")
    await store2.async_load()
    _hold_then_discharge(monkeypatch, store2, socs=(None, None))
    (hold,) = store2.get_row(DAY)["holds"]
    assert hold["settlement_eur"] is None and hold["reason"] == "no_soc"


async def test_second_hold_appends_and_an_open_hold_writes_nothing(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "e4")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(
        monkeypatch, store, socs=(60.0, 58.0, 57.0, 56.0)
    )
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    assert store.get_row(DAY) is None  # still open
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    _round(runner, coord, inputs, outcome, Action.HOLD, T1 + timedelta(minutes=15))
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1 + timedelta(minutes=30))
    assert len(store.get_row(DAY)["holds"]) == 2


async def test_a_failing_store_never_reaches_the_caller(monkeypatch) -> None:
    class Boom:
        def get_row(self, day):
            raise RuntimeError("boom")

    runner, coord, inputs, outcome = _rig(monkeypatch, Boom())
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    assert coord.decision_explanation is not None


@pytest.mark.parametrize("feature", [True, False], ids=["with-hold-log", "without"])
async def test_real_step_sends_and_plans_are_identical_with_and_without_the_feature(
    setup,  # noqa: F811
    hass: HomeAssistant,
    monkeypatch,
    feature,
) -> None:
    """AC-5: a HOLD then DISCHARGE runner round beside the real reserve writer.

    The writer sends a real raise through the fake modbus service; the recorded
    sequence is non-empty and equal with and without the hold log.
    """
    s = setup
    # One-quarter hold plan: lift the #3384 minimum as the other real-step tests do.
    monkeypatch.setattr(coordinator_mod, "FINANCIAL_HOLD_MIN_QUARTERS", 1)
    soc = [96.4]
    view = _charge_view()
    _real_step_setup(s, view, soc, 15.0)
    store = DecisionDayStore(hass, f"ac5{feature}")
    await store.async_load()
    runner, _stub, inputs, outcome = _rig(monkeypatch, store)
    s.coord.priced_quarters = lambda: [(T0, "m", 0.2, 0.10), (T1, "m", 0.2, 0.30)]
    s.coord.decision_day_store = store
    s.coord.holding_benefit = {"benefit_eur": 0.37}
    if not feature:
        monkeypatch.setattr(ShadowRunner, "_track_hold", lambda *a, **k: None)

    plans = []
    for action, now in ((Action.HOLD, T0), (Action.DISCHARGE, T1)):
        _round(runner, s.coord, inputs, outcome, action, now)
        plans.append(copy.deepcopy(outcome.plan))
        if action is Action.HOLD:  # the writer reacts to the held quarter
            await s.coord._async_backup_reserve_step(_NOW)

    # One raise to floor(96.4) = 96, identical in both runs and not empty.
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 96)]
    assert s.service_calls == [
        {"hub": "alpha_hub", "slave": 1, "address": 2128, "value": [96]}
    ]
    assert lp_series_rows(view, None, True)[0]["action"] == "hold"
    # Same plan rows as the fixed input of each round, with and without the log.
    assert [p.steps[0].discharge_ac_kwh for p in plans] == [0.0, 1.0]
    assert (store.get_row(DAY) is not None) is feature


# --- mutation checks: each call site on its own turns a named test red -------


async def _full_flow(hass: HomeAssistant, monkeypatch, name: str) -> None:
    store = DecisionDayStore(hass, name)
    await store.async_load()
    _hold_then_discharge(monkeypatch, store)
    _assert_settled_row(store)


async def test_the_flow_is_green_unmutated(hass, monkeypatch) -> None:
    await _full_flow(hass, monkeypatch, "m0")


async def test_without_the_capture_the_flow_is_red(hass, monkeypatch) -> None:
    monkeypatch.setattr(ShadowRunner, "_hold_capture", lambda *a, **k: None)
    with pytest.raises(AssertionError):
        await _full_flow(hass, monkeypatch, "m1")


async def test_without_the_settle_call_the_flow_is_red(hass, monkeypatch) -> None:
    real = ems_runner.settle_hold

    def unsettled(decision, *_a):
        return real(decision, {}, None, None)

    monkeypatch.setattr(ems_runner, "settle_hold", unsettled)
    with pytest.raises(AssertionError):
        await _full_flow(hass, monkeypatch, "m2")


async def test_without_the_row_write_the_flow_is_red(hass, monkeypatch) -> None:
    monkeypatch.setattr(ShadowRunner, "_hold_write", staticmethod(lambda *a: None))
    with pytest.raises(AssertionError):
        await _full_flow(hass, monkeypatch, "m3")


# --- hold_kwh is measured above the active reserve floor ---------------------


def _captured_kwh(monkeypatch, *, soc0, reserve, max_frac=0.95) -> float:
    runner, coord, inputs, _outcome = _rig(monkeypatch, None)
    problem = inputs.problem
    problem.soc0_kwh = soc0
    problem.battery.max_soc_frac = max_frac
    problem.emergency_floor_frac = None if reserve is None else [reserve, reserve]
    runner._hold_capture(coord, problem, T0)
    return runner._hold_open["kwh"]


def test_hold_kwh_is_measured_above_the_reserve(monkeypatch) -> None:
    assert _captured_kwh(monkeypatch, soc0=5.0, reserve=0.40) == pytest.approx(1.0)


def test_hold_kwh_without_a_reserve_uses_the_physical_floor(monkeypatch) -> None:
    assert _captured_kwh(monkeypatch, soc0=5.0, reserve=None) == pytest.approx(4.0)


def test_hold_kwh_is_zero_below_the_reserve(monkeypatch) -> None:
    assert _captured_kwh(monkeypatch, soc0=3.0, reserve=0.40) == 0.0


def test_a_reserve_above_the_ceiling_is_capped(monkeypatch) -> None:
    # Ceiling 60 %: a 0.90 reserve counts as 6 kWh, so 6.5 kWh stored holds 0.5.
    kwh = _captured_kwh(monkeypatch, soc0=6.5, reserve=0.90, max_frac=0.60)
    assert kwh == pytest.approx(0.5)


def test_reverting_to_the_physical_floor_turns_the_reserve_case_red(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        ems_runner,
        "_natural_floor_kwh",
        lambda problem, step: (
            problem.battery.capacity_kwh * problem.battery.min_soc_frac
        ),
    )
    with pytest.raises(AssertionError):
        assert _captured_kwh(monkeypatch, soc0=5.0, reserve=0.40) == pytest.approx(1.0)


# --- leak beside the price comparison (#4249) --------------------------------


def _measure(runner, slot, lost=None) -> None:
    """Put a resolved, measured trace of ``slot`` (and its leak) into the runner."""
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    pe = runner.plan_execution
    pe.traces.append(QuarterTrace(slot, 0.0, -(lost or 0.0), 1))
    if lost:
        pe._hold_leaks.setdefault(slot.date(), []).append(
            {
                "quarter_start": slot.isoformat(),
                "kwh_lost": lost,
                "kwh_excluded": 0.0,
                "adjustment": "applied",
                "price_eur_kwh": None,
                "soc_start_pct": 60.0,
                "soc_end_pct": 59.0,
            }
        )


async def test_a_resolved_window_is_stored_with_the_leak_at_once(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "l1")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _measure(runner, T0, 0.3)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["basis"] == "price_comparison" and hold["schema"] == 4
    assert hold["leak_kwh"] == pytest.approx(0.3)
    assert hold["leak_eur_indicative"] == pytest.approx(0.3 * 0.10)  # export of T0
    assert hold["leak_reason"] is None
    assert hold["settlement_eur"] == pytest.approx(SETTLEMENT, abs=1e-5)
    assert runner._hold_pending is None


async def test_a_measured_window_without_a_leak_is_zero_not_none(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "l2")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _measure(runner, T0)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["leak_kwh"] == 0.0 and hold["leak_eur_indicative"] == 0.0


async def test_a_late_quarter_replaces_the_stored_entry_once(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "l3")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (first,) = store.get_row(DAY)["holds"]
    assert first["leak_kwh"] is None and first["leak_eur_indicative"] is None
    assert first["leak_reason"] == "window_unresolved"
    assert len(runner._hold_pending) == 1
    # Still unresolved: nothing changes.
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1 + timedelta(minutes=5))
    assert store.get_row(DAY)["holds"] == [first]
    _measure(runner, T0, 0.4)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1 + timedelta(minutes=10))
    (hold,) = store.get_row(DAY)["holds"]  # one entry for that start_quarter
    assert hold["leak_kwh"] == pytest.approx(0.4)
    assert hold["leak_eur_indicative"] == pytest.approx(0.04)
    assert hold["leak_reason"] is None
    for key in ("settlement_eur", "realised_eur", "counterfactual_eur", "hold_kwh"):
        assert hold[key] == first[key]
    assert runner._hold_pending == []


async def test_a_restart_leaves_the_unresolved_entry_untouched(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "l4")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (first,) = store.get_row(DAY)["holds"]
    fresh, coord2, inputs2, outcome2 = _rig(monkeypatch, store)  # restart
    assert fresh._hold_pending is None
    _measure(fresh, T0, 0.4)
    _round(
        fresh, coord2, inputs2, outcome2, Action.DISCHARGE, T1 + timedelta(minutes=5)
    )
    assert store.get_row(DAY)["holds"] == [first]
    assert first["leak_reason"] == "window_unresolved"


async def test_a_stale_pending_record_is_dropped(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "l5")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    limit = ems_runner.HOLD_PENDING_MAX_AGE
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1 + limit)
    assert len(runner._hold_pending) == 1  # exactly at the limit: kept
    _round(
        runner,
        coord,
        inputs,
        outcome,
        Action.DISCHARGE,
        T1 + limit + timedelta(minutes=15),
    )
    assert runner._hold_pending == []
    _measure(runner, T0, 0.4)
    _round(
        runner,
        coord,
        inputs,
        outcome,
        Action.DISCHARGE,
        T1 + limit + timedelta(minutes=30),
    )
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["leak_kwh"] is None and hold["leak_reason"] == "window_unresolved"


async def test_without_the_replace_the_late_update_is_red(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Mutation: a replace that only appends duplicates the hold."""
    monkeypatch.setattr(ems_runner, "replace_hold", ems_runner.append_hold)
    store = DecisionDayStore(hass, "l6")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    _measure(runner, T0, 0.4)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1 + timedelta(minutes=5))
    assert len(store.get_row(DAY)["holds"]) == 2


async def test_missed_hold_is_stored_from_the_commanded_record(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "m1")
    await store.async_load()
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _measure(runner, T0, None)
    runner.plan_execution._hold_commanded.setdefault(T0.date(), []).append(
        {
            "quarter_start": T0.isoformat(),
            "kwh_lost": 0.3,
            "kwh_excluded": 0.0,
            "adjustment": "applied",
            "price_eur_kwh": 0.20,
            "soc_start_pct": 60.0,
            "soc_end_pct": 59.0,
        }
    )
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (hold,) = store.get_row(DAY)["holds"]
    # A commanded quarter that discharged is settled with its kWh, never as 0.
    assert hold["leak_kwh"] == pytest.approx(0.3)
    assert hold["leak_eur_indicative"] == pytest.approx(0.3 * 0.10, abs=1e-5)
    assert hold["missed_hold_kwh"] == pytest.approx(0.3)
    # recharge price = export of the end quarter (0.30), round trip 81 %.
    assert hold["missed_hold_eur_indicative"] == pytest.approx(
        0.3 * (0.30 - 0.20 * 0.81), abs=1e-5
    )
    assert hold["missed_hold_reason"] is None


# --- #5165: a commanded hold that discharged is never settled as 0 ------------

_KWHS = (-0.392, -0.521, -0.466, -0.331, -0.269, -0.264)
_SOCS = (59.6, 57.6, 55.6, 53.6, 51.6, 50.6, 49.6)


def _commanded_window(runner, kwhs=_KWHS, *, skip=None):
    """Six planned-hold quarters closed on time with a written 0.0 kW command."""
    from custom_components.alpha_ems_manager.ems.insight import plan_execution as pe

    trace = pe.PlanExecutionTrace()
    runner.plan_execution = trace
    for i, kwh in enumerate(kwhs):
        slot = T0 + i * pe.QUARTER
        trace.plan(slot, 0.0, no_command=False, action="hold", price=0.2)
        trace.command(slot + timedelta(seconds=118), 0.0)
        for at, pct in ((slot, _SOCS[i]), (slot + pe.QUARTER, _SOCS[i + 1])):
            trace.sample(
                at, 0.0, 1000.0, soc_pct=pct, reserve_pct=40.0, hold_active=False
            )
        trace.close(slot + pe.QUARTER, _SOCS[i + 1])
        if i != skip:
            trace.resolve(slot, -1.6, kwh, "integrated", None, 1.0, 1.6)
    return T0, T0 + len(kwhs) * pe.QUARTER


def _settle_window(runner, start, end):
    from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
        HoldDecision,
        HoldSettlement,
    )

    decision = HoldDecision(start.isoformat(), end.isoformat(), 59.6, 49.6, 4.0)
    export = {(start + timedelta(minutes=15 * i)).isoformat(): 0.1 for i in range(7)}
    return runner._hold_with_leak(
        HoldSettlement(decision, None, None, None),
        start.isoformat(),
        end.isoformat(),
        export,
        81.0,
    )


async def test_commanded_hold_window_is_settled_with_its_leak_kwh(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "c5165a")
    await store.async_load()
    runner, *_ = _rig(monkeypatch, store)
    start, end = _commanded_window(runner)
    got = _settle_window(runner, start, end)
    assert got.missed_hold_kwh == pytest.approx(2.243, abs=0.001)
    assert got.leak_kwh == pytest.approx(2.243, abs=0.001)
    assert got.leak_eur_indicative == pytest.approx(2.243 * 0.1, abs=0.001)
    assert got.leak_reason is None
    assert not runner.plan_execution._hold_leaks  # no double count


async def test_commanded_window_with_an_unmeasured_quarter_is_never_zero(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "c5165b")
    await store.async_load()
    runner, *_ = _rig(monkeypatch, store)
    start, end = _commanded_window(runner, skip=2)
    got = _settle_window(runner, start, end)
    assert got.leak_kwh is None and got.leak_reason is not None
    assert got.missed_hold_kwh is None


async def test_commanded_quarters_below_the_threshold_count_nothing(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = DecisionDayStore(hass, "c5165c")
    await store.async_load()
    runner, *_ = _rig(monkeypatch, store)
    start, end = _commanded_window(runner, kwhs=(-0.05,) * 6)
    got = _settle_window(runner, start, end)
    assert got.leak_kwh == 0.0 and got.missed_hold_kwh == 0.0


async def _real_store(hass):
    store = DecisionDayStore(hass, "e9")
    await store.async_load()
    return store


def _planned_rig(monkeypatch, store, *, priced_planned_end=True):
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    rows = [(T0, "m", 0.2, 0.10), (T1, "m", 0.2, 0.30)]
    if priced_planned_end:
        rows.append((T0 + timedelta(hours=2), "m", 0.2, 0.60))
    coord.priced_quarters = lambda: rows
    return runner, coord, inputs, outcome


async def test_early_stopped_hold_stores_planned_and_actual_end_and_missed_eur(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _real_store(hass)
    runner, coord, inputs, outcome = _planned_rig(monkeypatch, store)
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (hold,) = store.get_row(DAY)["holds"]
    # Plan rows 1..7 hold, step 8 discharges: the run ends two hours after T0.
    assert hold["planned_end"] == (T0 + timedelta(hours=2)).isoformat()
    assert hold["actual_end"] == T1.isoformat()
    assert hold["early_end_reason"] is None
    expected = 4 * (0.60 * 0.9 - 0.018) - 4 * (0.30 * 0.9 - 0.018)
    assert hold["early_end_missed_eur"] == pytest.approx(expected, abs=1e-5)


async def test_early_stopped_hold_without_planned_end_price_keeps_the_reason(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _real_store(hass)
    runner, coord, inputs, outcome = _planned_rig(
        monkeypatch, store, priced_planned_end=False
    )
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["early_end_missed_eur"] is None
    assert hold["early_end_reason"] == "no_end_price"


def test_planned_hold_end_of_rows() -> None:
    row = lambda i, a: SimpleNamespace(  # noqa: E731
        action=a,
        start=T0 + timedelta(minutes=15 * i),
        end=T0 + timedelta(minutes=15 * (i + 1)),
    )
    end = ShadowRunner._planned_hold_end
    assert (
        end([row(0, "hold"), row(1, "hold"), row(2, "discharge")])
        == (T0 + timedelta(minutes=30)).isoformat()
    )
    assert (
        end([row(0, "hold"), row(1, "hold")])
        == (T0 + timedelta(minutes=30)).isoformat()
    )
    assert end([row(0, "discharge"), row(1, "hold")]) is None
    assert end([]) is None


async def test_a_hold_whose_plan_rows_fail_has_no_planned_end(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _real_store(hass)
    runner, coord, _inputs, outcome = _planned_rig(monkeypatch, store)

    def boom(*a, **k):
        raise ValueError

    monkeypatch.setattr(ems_runner, "plan_to_quarter_rows", boom)
    assert runner._hold_capture_planned_end(coord, outcome.plan, T0) is None


def _floor_plan(effective, write_floor):
    return SimpleNamespace(
        reserve=SimpleNamespace(
            effective_min_soc_percent=effective, write_floor_percent=write_floor
        )
    )


@pytest.mark.parametrize(
    ("effective", "write_floor", "expected"),
    [
        (30.0, 10.0, 0.0),  # emergency reserve off: floor is the cutoff
        (45.0, 10.0, 0.0),  # on, not raised: effective policy minimum is ignored
        (15.0, 40.0, 25.0),  # on, raised: the write floor binds (10 + 15 capped)
    ],
)
async def test_minutes_below_reserve_counts_against_the_write_floor(
    hass: HomeAssistant, monkeypatch, effective, write_floor, expected
) -> None:
    store = await _real_store(hass)
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    coord.current_soc_percent = 30.0
    coord.data = {"battery_plan": _floor_plan(effective, write_floor)}
    # Rounds 10 and 40 minutes apart: the second step is capped at 15 minutes.
    for minutes in (0, 10, 50):
        _round(
            runner,
            coord,
            inputs,
            outcome,
            Action.SELF_CONSUME,
            T0 + timedelta(minutes=minutes),
        )
    assert store.get_row(DAY)["minutes_below_reserve"] == expected


async def test_minutes_below_reserve_stays_unset_without_soc_or_floor(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _real_store(hass)
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    coord.data = {"battery_plan": _floor_plan(20.0, 40.0)}  # no SoC read
    for minutes in (0, 10):
        _round(
            runner,
            coord,
            inputs,
            outcome,
            Action.SELF_CONSUME,
            T0 + timedelta(minutes=minutes),
        )
    coord.current_soc_percent = 30.0
    coord.data = {}  # no plan, so no floor
    for minutes in (20, 30):
        _round(
            runner,
            coord,
            inputs,
            outcome,
            Action.SELF_CONSUME,
            T0 + timedelta(minutes=minutes),
        )
    row = store.get_row(DAY)
    assert row is None or "minutes_below_reserve" not in row
