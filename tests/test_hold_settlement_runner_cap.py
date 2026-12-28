"""The runner feeds the physical discharge cap into the hold settlement (#4783)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems_decision_day_store import DecisionDayStore

from .test_hold_settlement_capture import (
    DAY,
    T0,
    T1,
    _hold_then_discharge,
    _measure,
    _rig,
    _round,
)

# Rig: 4 kWh held, one quarter. Round numbers, not installation values.


def _config(runner, coord, *, power=5.0, limit=0.4, load=0.1):
    coord.config = SimpleNamespace(
        battery_round_trip_efficiency_percent=81.0,
        battery_max_discharge_kw=power,
        max_export_kw=limit,
    )


def _run(monkeypatch, store, *, power=5.0, limit=0.4, load=0.1, windows=1):
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _config(runner, coord, power=power, limit=limit)
    inputs.problem.load_kwh = [load] * 12
    end = T0 + timedelta(minutes=15 * windows)
    coord.priced_quarters = lambda: [
        (T0 + timedelta(minutes=15 * i), "m", 0.2, 0.10 + 0.05 * i)
        for i in range(windows + 1)
    ]
    for i in range(windows):
        _round(
            runner, coord, inputs, outcome, Action.HOLD, T0 + timedelta(minutes=15 * i)
        )
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, end)
    return runner, coord


async def _store(hass, name):
    store = DecisionDayStore(hass, name)
    await store.async_load()
    return store


async def test_capped_volume_is_settled_through_hold_close(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _store(hass, "c1")
    runner, _ = _run(monkeypatch, store)
    (hold,) = store.get_row(DAY)["holds"]
    # cap = min(5 * 0.25, 0.1 + 0.4 * 0.25) = 0.2 kWh of 4 kWh held
    assert hold["hold_kwh"] == pytest.approx(4.0)
    assert hold["settled_kwh"] == pytest.approx(0.2)
    assert hold["cash"] is False
    assert hold["settlement_eur"] == pytest.approx(0.2 * 0.05 * 0.9, abs=1e-5)
    assert runner.hold_cap_reason is None


async def test_unknown_limit_or_load_settles_uncapped_with_the_reason(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _store(hass, "c2")
    runner, _ = _run(monkeypatch, store, limit=None)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["settled_kwh"] == pytest.approx(4.0) and hold["reason"] is None
    assert runner.hold_cap_reason == "cap_no_export_limit"

    store = await _store(hass, "c3")
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _config(runner, coord)
    inputs.problem.load_kwh = []  # load unknown: never an invented zero
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["settled_kwh"] == pytest.approx(4.0)
    assert runner.hold_cap_reason == "cap_no_load"


async def test_several_quarters_sum_and_never_exceed_hold_kwh(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _store(hass, "c4")
    _run(monkeypatch, store, windows=3)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["settled_kwh"] == pytest.approx(3 * 0.2)

    store = await _store(hass, "c5")
    _run(monkeypatch, store, windows=3, power=100.0, limit=100.0, load=50.0)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["settled_kwh"] == pytest.approx(hold["hold_kwh"]) == pytest.approx(4.0)


async def test_pending_resettle_keeps_settled_kwh_and_cash(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _store(hass, "c6")
    runner, coord, inputs, outcome = _rig(monkeypatch, store)
    _config(runner, coord)
    inputs.problem.load_kwh = [0.1] * 12
    _round(runner, coord, inputs, outcome, Action.HOLD, T0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, T1)  # window unresolved
    (first,) = store.get_row(DAY)["holds"]
    assert first["leak_reason"] == "window_unresolved"
    assert first["settled_kwh"] == pytest.approx(0.2)
    assert len(runner._hold_pending) == 1

    _measure(runner, T0, 0.05)
    runner._hold_resolve_pending(coord, T1 + timedelta(minutes=15))
    (second,) = store.get_row(DAY)["holds"]
    assert second["leak_kwh"] == pytest.approx(0.05)
    assert second["settled_kwh"] == first["settled_kwh"]
    assert second["cash"] is False
    assert second["settlement_eur"] == first["settlement_eur"]


async def test_hold_then_discharge_helper_still_settles_uncapped_without_config(
    hass: HomeAssistant, monkeypatch
) -> None:
    store = await _store(hass, "c7")
    _hold_then_discharge(monkeypatch, store)
    (hold,) = store.get_row(DAY)["holds"]
    assert hold["settled_kwh"] == pytest.approx(4.0)


def test_with_leak_copies_settled_kwh_and_cash() -> None:
    from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
        HoldDecision,
        settle_hold,
        with_leak,
    )

    s = settle_hold(
        HoldDecision("a", "b", 50.0, 50.0, 4.0),
        {"a": 0.1, "b": 0.3},
        0.02,
        81.0,
        max_dischargeable_kwh=0.2,
    )
    filled = with_leak(s, [], {})
    assert filled.settled_kwh == 0.2 and filled.cash is False
