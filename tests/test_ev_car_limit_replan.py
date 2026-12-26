"""A change of the car charge limit replans the EV plan (#4265). Synthetic ids."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant, callback

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution import ev_executor

from .test_ems_shadow_runner import NOW
from .test_ev_shadow import _run, _session_coord

LIMIT = "sensor.synthetic_car_limit"


def _watcher(hass: HomeAssistant, entity: str | None = LIMIT):
    """A stand-in with only what the listener needs; the real methods run."""
    unsubs: list = []
    stub = SimpleNamespace(
        hass=hass,
        entry=SimpleNamespace(
            data={},
            options={"ev_charge_limit_entity": entity} if entity else {},
            async_on_unload=unsubs.append,
        ),
        async_request_refresh=AsyncMock(),
    )
    stub._handle_ev_car_limit_change = callback(
        lambda event: AlphaEmsCoordinator._handle_ev_car_limit_change(stub, event)
    )
    AlphaEmsCoordinator._start_ev_car_limit_watch(stub)
    return stub, unsubs


async def test_each_limit_change_requests_one_refresh(hass: HomeAssistant) -> None:
    """AC-1."""
    stub, _ = _watcher(hass)
    hass.states.async_set(LIMIT, "100")
    await hass.async_block_till_done()
    base = stub.async_request_refresh.await_count
    hass.states.async_set(LIMIT, "80")
    await hass.async_block_till_done()
    assert stub.async_request_refresh.await_count == base + 1
    hass.states.async_set(LIMIT, "90")
    await hass.async_block_till_done()
    assert stub.async_request_refresh.await_count == base + 2


async def test_unavailable_and_identical_values_request_nothing(
    hass: HomeAssistant,
) -> None:
    """AC-2."""
    hass.states.async_set(LIMIT, "80")
    stub, _ = _watcher(hass)
    for value in ("unavailable", "unknown"):
        hass.states.async_set(LIMIT, value)
        await hass.async_block_till_done()
    assert stub.async_request_refresh.await_count == 0
    hass.states.async_set(LIMIT, "80")  # back from unavailable: a real change
    await hass.async_block_till_done()
    assert stub.async_request_refresh.await_count == 1
    hass.states.async_set(LIMIT, "80", {"note": "attribute only"})
    await hass.async_block_till_done()
    hass.states.async_remove(LIMIT)
    await hass.async_block_till_done()
    assert stub.async_request_refresh.await_count == 1


async def test_unload_unsubscribes_and_no_service_call(hass: HomeAssistant) -> None:
    """AC-6."""
    stub, unsubs = _watcher(hass)
    assert len(unsubs) == 1
    unsubs[0]()
    hass.states.async_set(LIMIT, "70")
    await hass.async_block_till_done()
    assert stub.async_request_refresh.await_count == 0
    _unused, none_unsubs = _watcher(hass, None)
    assert none_unsubs == []


def _limit_coord(monkeypatch, limit):
    coord = _session_coord(monkeypatch, 6.0, word="on")
    options = {**coord.entry.options, "ev_charge_limit_entity": LIMIT}
    coord.entry = SimpleNamespace(data={}, options=options)
    getter = coord.hass.states.get.side_effect
    coord.hass.states.get = MagicMock(
        side_effect=lambda e: (
            SimpleNamespace(
                state=str(limit["v"]),
                last_changed=NOW,
                attributes={"unit_of_measurement": "%"},
            )
            if e == LIMIT
            else getter(e)
        )
    )
    return coord


def test_one_point_limit_change_replans_with_the_new_limit(monkeypatch) -> None:
    """AC-3 (a change below REPLAN_NEED_KWH); AC-5 is the mutation check below."""
    limit = {"v": 80}
    coord = _limit_coord(monkeypatch, limit)
    runner = coord.ems_shadow
    _run(coord)
    assert runner.ev_planner_calls == 1
    first_need = runner._ev_spec.required_kwh
    diag = runner.ev_shadow_diagnostics(coord)
    assert diag["plan_car_limit_pct"] == 80.0
    assert diag["plan_target_source"] == runner._ev_target_source
    limit["v"] = 79
    _run(coord, NOW + timedelta(seconds=60))
    assert first_need - runner._ev_spec.required_kwh == pytest.approx(0.5)
    assert ev_executor.REPLAN_NEED_KWH >= 0.5  # not beyond the need threshold
    assert runner.ev_planner_calls == 2 and runner.ev_last_replan == "target"
    assert runner.ev_shadow_diagnostics(coord)["plan_car_limit_pct"] == 79.0
    # an unchanged limit does not replan again
    _run(coord, NOW + timedelta(seconds=120))
    assert runner.ev_planner_calls == 2


def test_removing_target_changed_loses_the_replan(monkeypatch) -> None:
    """AC-5: without the target condition the 1-point change reuses the plan."""
    real = ems_runner.replan_reason
    monkeypatch.setattr(
        ems_runner,
        "replan_reason",
        lambda **kw: real(**{**kw, "target_changed": False}),
    )
    limit = {"v": 80}
    coord = _limit_coord(monkeypatch, limit)
    runner = coord.ems_shadow
    _run(coord)
    limit["v"] = 79
    _run(coord, NOW + timedelta(seconds=60))
    assert runner.ev_planner_calls == 1  # the replan of AC-3 is gone


def test_two_changes_before_a_cycle_plan_with_the_last_value(monkeypatch) -> None:
    """AC-4: the coalesced run reads the latest limit."""
    limit = {"v": 80}
    coord = _limit_coord(monkeypatch, limit)
    runner = coord.ems_shadow
    _run(coord)
    limit["v"] = 70
    limit["v"] = 75  # both changes land inside one debounce cooldown
    _run(coord, NOW + timedelta(seconds=60))
    assert runner.ev_planner_calls == 2
    assert runner.ev_shadow_diagnostics(coord)["plan_car_limit_pct"] == 75.0
    assert runner._ev_planned_target_pct == pytest.approx(75.0)


async def test_real_setup_registers_the_listener_and_unload_removes_it(
    hass: HomeAssistant,
    mock_config_entry,
    source_entities,
    monkeypatch,
) -> None:
    """AC-1, AC-6 through the real async_setup_entry / async_unload_entry."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={**mock_config_entry.options, "ev_charge_limit_entity": LIMIT},
    )
    refresh = AsyncMock()
    monkeypatch.setattr(AlphaEmsCoordinator, "async_request_refresh", refresh)
    hass.states.async_set(LIMIT, "100")
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    base = refresh.await_count
    hass.states.async_set(LIMIT, "80")
    await hass.async_block_till_done()
    assert refresh.await_count == base + 1
    hass.states.async_set(LIMIT, "unavailable")
    hass.states.async_set(LIMIT, "80")  # identical to the last real value, new event
    await hass.async_block_till_done()
    after_noise = refresh.await_count
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(LIMIT, "60")
    await hass.async_block_till_done()
    assert refresh.await_count == after_noise


def test_restore_keeps_the_limit_and_source_of_the_stored_plan(monkeypatch) -> None:
    """The restored plan reports what it was made with, not the current limit."""
    from .test_ev_plan_restore import _cycle, _fresh, _Store

    runner = ems_runner.ShadowRunner()
    runner._ev_planned_target_pct = 80.0
    runner._ev_car_limit_pct = 80.0
    runner._ev_target_source = "car_limit"
    store = _Store()
    _cycle(runner, store, NOW + timedelta(minutes=7))
    assert store.saved[0]["plan_car_limit_pct"] == 80.0
    fresh = _fresh(store.saved[0])
    fresh._ev_planned_target_pct = 80.0
    fresh._ev_car_limit_pct = 90.0  # the car limit moved while Home Assistant was down
    fresh._ev_target_source = "option"
    _cycle(fresh, _Store(), NOW + timedelta(minutes=10))
    assert fresh._ev_plan_restore_outcome == "restored"
    assert fresh._ev_plan_car_limit_pct == 80.0
    assert fresh._ev_plan_target_source == "car_limit"
