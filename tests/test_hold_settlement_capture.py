"""Hold periods are captured, settled and kept in the decision-day store (#3784)."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
from custom_components.alpha_ems_manager.ems_decision_day_store import DecisionDayStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

from .ems.insight.test_decision_runner import _hold_setup

T0 = datetime(2026, 12, 20, 22, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=15)
DAY = "2026-12-20"
# Battery 10 kWh, floor 10 %, 5 kWh stored: 4 kWh held; one-way eta 0.9, wear 0.018.
SETTLEMENT = 4 * (0.30 * 0.9 - 0.018) - 4 * (0.10 * 0.9 - 0.018)


def _rig(monkeypatch, store, *, prices=True, socs=(60.0, 58.0)):
    runner, coord, inputs, outcome, _now = _hold_setup(monkeypatch)
    battery = inputs.problem.battery
    battery.capacity_kwh, battery.min_soc_frac = 10.0, 0.1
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


async def test_steering_is_identical_with_and_without_the_feature(
    hass: HomeAssistant, monkeypatch
) -> None:
    def run(enabled: bool):
        if not enabled:
            monkeypatch.setattr(ShadowRunner, "_track_hold", lambda *a, **k: None)
        runner, coord, inputs, outcome = _rig(monkeypatch, None)
        sends: list[Any] = []
        coord.hass.services.async_call = lambda *a, **k: sends.append((a, k))
        coord.send_command = lambda *a, **k: sends.append(("send", a, k))
        coord.decision_day_store = DecisionDayStore(hass, f"s{enabled}")
        plans = []
        for action, now in ((Action.HOLD, T0), (Action.DISCHARGE, T1)):
            _round(runner, coord, inputs, outcome, action, now)
            plans.append(copy.deepcopy(outcome.plan))
        return sends, coord.decision_explanation, plans

    on = run(True)
    monkeypatch.undo()
    off = run(False)
    assert on[0] == off[0] == []
    assert on[1] == off[1] and on[2] == off[2]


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
