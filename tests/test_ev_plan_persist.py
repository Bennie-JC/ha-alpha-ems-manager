"""``ShadowRunner._persist_ev_plan``: dirty-flag gated save of the EV plan."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner


class _Store:
    def __init__(self, fail: bool = False) -> None:
        self.saved: list[dict[str, Any]] = []
        self.fail = fail

    async def async_save(self, data: dict[str, Any]) -> None:
        if self.fail:
            raise OSError("disk full")
        self.saved.append(data)


def _run(store: _Store | None, runner: ShadowRunner) -> None:
    asyncio.run(runner._persist_ev_plan(SimpleNamespace(ev_plan_store=store)))


def test_not_dirty_does_not_save() -> None:
    store, runner = _Store(), ShadowRunner()
    _run(store, runner)
    assert store.saved == []


def test_dirty_saves_once_and_clears_flag() -> None:
    store, runner = _Store(), ShadowRunner()
    runner._ev_plan_dirty = True
    runner._ev_plan_saved = {"old": 1}
    _run(store, runner)
    assert store.saved == [{}]
    assert runner._ev_plan_dirty is False
    _run(store, runner)
    assert len(store.saved) == 1


def test_failing_save_is_swallowed_with_debug_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    runner = ShadowRunner()
    runner._ev_plan_dirty = True
    runner._ev_plan_saved = {"old": 1}
    with caplog.at_level(logging.DEBUG, logger=ems_runner.__name__):
        _run(_Store(fail=True), runner)
    assert any(
        r.levelno == logging.DEBUG and "EV plan not persisted" in r.getMessage()
        for r in caplog.records
    )
    assert runner._ev_plan_dirty is True  # retried on the next cycle


def test_missing_store_is_a_noop() -> None:
    runner = ShadowRunner()
    runner._ev_plan_dirty = True
    _run(None, runner)
    assert runner._ev_plan_dirty is True


def test_restore_ev_plan_only_keeps_the_dict() -> None:
    runner = ShadowRunner()
    runner.restore_ev_plan({"a": 1})
    assert runner._ev_plan_stored == {"a": 1}
    assert runner._ev_plan_dirty is False


def test_awaited_at_every_ev_write_persist_site() -> None:
    src = inspect.getsource(ems_runner)
    sites = re.findall(r"await (\w+)\._persist_ev_write\(coordinator\)\n(\s+)", src)
    assert len(sites) == 4
    for owner, indent in sites:
        assert f"{indent}await {owner}._persist_ev_plan(coordinator)\n" in src
    # Three write sites plus the shadow branch of ``_write_ev``: a changed
    # read-test verdict is saved there with the plan, then the plan alone.
    assert src.count("._persist_ev_plan(coordinator)") == 5


def test_snapshot_equal_to_saved_is_not_saved_again() -> None:
    store, runner = _Store(), ShadowRunner()
    runner._ev_plan_saved = {}
    runner._ev_plan_dirty = True
    _run(store, runner)
    assert store.saved == [] and runner._ev_plan_dirty is False


def _charging(now, since, power=6.0):
    from custom_components.alpha_ems_manager.ems.planner.ev_inputs import EvState

    return EvState(
        True, charging_now=True, running_since=since, power_kw=power, soc=None
    )


def _session_cycle(runner, store, state, now):
    runner._note_ev_session(state, now)
    _run(store, runner)


def test_session_saved_on_change_heartbeat_and_cleared() -> None:
    from datetime import UTC, datetime, timedelta

    t0 = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)
    store, runner = _Store(), ShadowRunner()
    state = _charging(t0, t0)
    runner._ev_energy.update(t0, t0, 6.0, None)
    _session_cycle(runner, store, state, t0)
    assert len(store.saved) == 1
    assert store.saved[0]["session"]["running_since"] == t0.isoformat()
    assert "version" not in store.saved[0]
    # Identical data inside the heartbeat: no save.
    for s in (10, 60, 299):
        now = t0 + timedelta(seconds=s)
        runner._ev_energy.update(now, t0, 0.0, None)
        _session_cycle(runner, store, state, now)
    assert len(store.saved) == 1
    # kwh moved by 0.5: save (6 kW for 300 s = 0.5 kWh).
    now = t0 + timedelta(seconds=300)
    runner._ev_energy.update(now, t0, 0.0, None)
    runner._ev_energy.kwh += 0.5
    _session_cycle(runner, store, state, now)
    assert len(store.saved) == 2 and store.saved[-1]["session"]["kwh"] == 0.5
    # Heartbeat without movement.
    now = t0 + timedelta(seconds=599)
    runner._ev_energy.update(now, t0, 0.0, None)
    _session_cycle(runner, store, state, now)
    assert len(store.saved) == 2
    now = t0 + timedelta(seconds=600)
    runner._ev_energy.update(now, t0, 0.0, None)
    _session_cycle(runner, store, state, now)
    assert len(store.saved) == 3
    # The session ends: the part is cleared and the dict is empty.
    runner._ev_energy.update(now, None, 0.0, None)
    _session_cycle(runner, store, replace_state(state), now)
    assert store.saved[-1] == {} and len(store.saved) == 4


def replace_state(state):
    import dataclasses

    return dataclasses.replace(state, charging_now=False, running_since=None)


def test_snapshot_with_and_without_session_and_plan() -> None:
    runner = ShadowRunner()
    assert runner._ev_plan_snapshot() == {}
    runner._ev_session = {"running_since": "x"}
    assert runner._ev_plan_snapshot() == {"session": {"running_since": "x"}}


def test_shadow_write_ev_persists_the_computed_plan() -> None:
    """Stage shadow: ``_write_ev`` saves the dirty plan, sends no service call."""
    from unittest.mock import AsyncMock, MagicMock

    store, runner = _Store(), ShadowRunner()
    runner.ev_plan = ems_runner.EvDevicePlan(
        ems_runner.EvIntent(False, 0.0, 0.0, None), 0.0, 0.0, None, 1
    )
    runner._ev_session = {"running_since": "x"}
    runner._ev_plan_dirty = True
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    coordinator = SimpleNamespace(
        hass=hass,
        entry=SimpleNamespace(data={}, options={"ev_control_stage": "shadow"}),
        control_mode="active",
        own_contexts=None,
        ev_plan_store=store,
    )
    asyncio.run(runner._write_ev(coordinator))
    assert len(store.saved) == 1 and runner._ev_plan_dirty is False
    hass.services.async_call.assert_not_called()
