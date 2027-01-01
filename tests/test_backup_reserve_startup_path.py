"""Startup path of a stored raised reserve, through the real coordinator.

Follows a persisted financial raise from ``async_prepare`` (the restore) to the
first ``_async_backup_reserve_step`` write, on a real coordinator with a fake
hub behind the real ``modbus.write_register`` service call. Synthetic data only.

Pinned outcomes:

* a restored raise in a plan-less first round (no plan rows, with or without a
  persisted anchor) is KEPT to its stored end (#3769): the handover hands the
  writer the live SoC only, so no write goes out; without a SoC, or during an
  outage or with control off, the raise ends at once as before
  (``financial_end``), with the budget untouched;
* with a plan target handed over, the raise is kept until its end;
* nothing is written before a refresh runs, and the stored raise stays intact.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun import freeze_time
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_WRITE_REGISTER,
    NEVER_WRITE_REGISTERS,
)
from custom_components.alpha_ems_manager.backup_reserve import FINANCIAL_MAX_RAISE_S
from custom_components.alpha_ems_manager.const import (
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    DOMAIN,
    RUNTIME_STORAGE_KEY,
    RUNTIME_STORAGE_VERSION,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from tests.test_backup_reserve_writer import FakeHub

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
EMERGENCY = 20.0
RAISED = 60
HUB = "alpha_hub"


class _Reader:
    """Stands in for the modbus read path; reads the fake hub."""

    hub: FakeHub

    def __init__(self, hass: Any, hub: str, unit: int) -> None:
        self.read_holding_registers = type(self).hub.read


def _stored(until: datetime, **extra: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "cursor": {},
        "backup_reserve": {
            "day": NOW.date().isoformat(),
            "today": 1,
            "financial_today": 1,
            "total": 3,
            "last_at": (NOW - timedelta(hours=1)).isoformat(),
            "last_level": RAISED,
            "mismatch": False,
            "mismatch_level": None,
            "financial_target": float(RAISED),
            "financial_until": until.isoformat(),
            **extra,
        },
    }


class _Setup:
    def __init__(self, coord: AlphaEmsCoordinator, hub: FakeHub, svc: list) -> None:
        self.coord, self.hub, self.service_calls = coord, hub, svc


@pytest.fixture
async def setup(hass: HomeAssistant, hass_storage: dict, freezer, request):
    freezer.move_to(NOW)
    hub = FakeHub()
    hub.value = RAISED  # the inverter still holds the raised level
    _Reader.hub = hub
    calls: list[dict[str, Any]] = []

    async def _write(call: ServiceCall) -> None:
        calls.append(dict(call.data))
        hub.value = call.data["value"][0]
        hub.writes.append((call.data["address"], call.data["value"][0]))

    hass.services.async_register("modbus", "write_register", _write)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="ems",
        data={},
        options={CONF_PROBE_HUB: HUB, CONF_MANAGED_BACKUP_RESERVE: True},
    )
    entry.add_to_hass(hass)
    coord = AlphaEmsCoordinator(hass, entry)
    coord.backup_reserve._settle_s = 0  # no 2 s read-back settle in the test
    coord._reserve_percent_now = lambda: EMERGENCY  # emergency level 20 %
    hass_storage[RUNTIME_STORAGE_KEY.format(entry_id=entry.entry_id)] = {
        "version": RUNTIME_STORAGE_VERSION,
        "data": _stored(NOW + getattr(request, "param", timedelta(hours=2))),
    }
    with (
        patch.object(coord_mod, "HubHoldingReader", _Reader),
        patch.object(AlphaEmsCoordinator, "_start_register_probe"),
        patch.object(AlphaEmsCoordinator, "_seed_own_prices"),
    ):
        await coord.async_prepare()
        yield _Setup(coord, hub, calls)
    await hass.async_block_till_done()


def _assert_safe(s: _Setup) -> None:
    """Never 0x0712 / 0x084F; 0x0850 only through the writer's service call."""
    addresses = {a for a, _ in s.hub.writes}
    assert not addresses & set(NEVER_WRITE_REGISTERS)
    assert addresses <= {BACKUP_RESERVE_WRITE_REGISTER}
    assert [c["address"] for c in s.service_calls] == [a for a, _ in s.hub.writes]
    assert all(c["hub"] == HUB for c in s.service_calls)


def _handover(target: float, until_s: float, soc: float = 90.0):
    def _fn(now: datetime) -> dict[str, Any]:
        return {
            "financial_target": target,
            "financial_until": time.monotonic() + until_s,
            "soc_pct": soc,
        }

    return _fn


async def test_prepare_restores_the_raise_without_any_write(setup) -> None:
    w = setup.coord.backup_reserve
    assert w.financial_active
    assert w.to_dict()["financial_target"] == float(RAISED)
    assert setup.hub.writes == []
    assert w.to_dict()["today"] == 1  # the restore did not spend the budget
    _assert_safe(setup)


async def test_no_plan_target_without_a_soc_waits_at_the_first_step(setup) -> None:
    """No SoC (and no gate open): the restored raise waits and writes nothing."""
    s = setup
    assert s.coord._financial_reserve_handover(NOW) == {}  # not active, no plan
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    w = s.coord.backup_reserve
    assert w.snapshot()["restored_hold_state"] == "waiting"
    assert w.last_return_to_emergency_at is None
    assert w.to_dict()["financial_target"] == float(RAISED)
    assert w.to_dict()["today"] == 1  # nothing spent
    assert w.to_dict()["financial_today"] == 1
    assert w.to_dict()["financial_end_today"] == 0
    _assert_safe(s)


async def test_plan_target_keeps_the_raise_until_its_end(setup, freezer) -> None:
    s = setup
    s.coord._financial_reserve_handover = _handover(float(RAISED), 7200.0)
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    assert s.coord.backup_reserve.financial_active
    freezer.move_to(NOW + timedelta(hours=1))
    await s.coord._async_backup_reserve_step(NOW + timedelta(hours=1))
    assert s.hub.writes == []
    _assert_safe(s)


async def test_the_end_passing_writes_the_emergency_level(setup, freezer) -> None:
    s = setup
    s.coord._financial_reserve_handover = _handover(float(RAISED), 7200.0)
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    later = NOW + timedelta(hours=2, minutes=1)
    freezer.move_to(later)
    s.coord._financial_reserve_handover = lambda now: {}
    await s.coord._async_backup_reserve_step(later)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    _assert_safe(s)


async def test_no_refresh_writes_nothing_and_keeps_the_stored_raise(setup) -> None:
    """Setup done, first refresh never ran (or failed before the step)."""
    s = setup
    store = s.coord.runtime_store.get("backup_reserve")
    assert store["financial_target"] == float(RAISED)
    assert s.hub.writes == [] and s.service_calls == []
    assert s.coord.backup_reserve.financial_active
    _assert_safe(s)


async def test_a_failing_handover_still_writes_the_emergency_level(setup) -> None:
    s = setup

    def _boom(now: datetime) -> dict[str, Any]:
        raise RuntimeError("plan unavailable")

    s.coord._financial_reserve_handover = _boom
    s.coord.backup_reserve.drop_financial()  # a raise in force, no restored hold
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    _assert_safe(s)


async def test_a_failed_hub_read_writes_nothing(setup) -> None:
    s = setup
    s.hub.fail_read = True
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    _assert_safe(s)


def test_the_cap_constant_bounds_the_restored_raise() -> None:
    assert FINANCIAL_MAX_RAISE_S == 12 * 3600


EXPIRED = [timedelta(minutes=-1)]


@pytest.mark.parametrize("setup", EXPIRED, indirect=True)
@pytest.mark.parametrize(
    ("reserve", "emergency"),
    [(None, 40), (20.0, 20), (60.0, 60)],
    ids=["off", "on-not-raised", "on-raised"],
)
async def test_expired_stored_raise_returns_to_the_real_base_level(
    setup, reserve, emergency
) -> None:
    """Policy floor (effective_min_soc) differs from the real write floor."""
    s = setup
    coord = s.coord
    coord._reserve_percent_now = lambda: reserve
    # The policy floor is not the level written: a different value must not leak.
    policy_floor = 45.0
    assert policy_floor not in (emergency, 20, 40, 60)
    s.hub.value = 80  # the register still holds a level above every base
    coord.config = replace(coord.config, battery_min_soc_percent=policy_floor)
    w = coord.backup_reserve
    assert w.snapshot()["last_start_path"] == "expired_at_start"
    await coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, emergency)]
    assert w.snapshot()["last_start_path"] == "expired_at_start"
    assert w.to_dict()["financial_end_today"] == 1
    await coord._async_backup_reserve_step(NOW + timedelta(minutes=1))
    assert len(s.hub.writes) == 1  # exactly one write
    _assert_safe(s)


async def test_kept_stored_raise_is_reported_and_not_written(setup) -> None:
    s = setup
    assert s.coord.backup_reserve.snapshot()["last_start_path"] == "kept_at_start"
    s.coord._financial_reserve_handover = _handover(float(RAISED), 7200.0)
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    _assert_safe(s)


async def test_unload_release_leaves_the_financial_budget_alone(setup) -> None:
    """The unload release is a financial_end write: financial_today stays 1."""
    s = setup
    await s.coord.async_release_financial_reserve()
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    stored = s.coord.backup_reserve.to_dict()
    assert stored["financial_today"] == 1
    assert stored["financial_end_today"] == 1
    _assert_safe(s)


async def test_unload_release_plus_startup_reraise_spends_one_financial_write(
    setup, freezer
) -> None:
    """The step before the unload wrote the raise; the re-raise is a re-assert."""
    s = setup
    w = s.coord.backup_reserve
    w._real.financial_today = 0  # a fresh day: only the raise below is financial
    s.coord._financial_reserve_handover = _handover(float(RAISED), 7200.0)
    await s.coord._async_backup_reserve_step(NOW)  # validates the restored raise
    await s.coord.async_release_financial_reserve()
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    later = NOW + timedelta(minutes=16)  # past the 15 min write interval
    freezer.move_to(later)
    await s.coord._async_backup_reserve_step(later)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, RAISED)
    assert w.to_dict()["financial_today"] == 0
    assert w.to_dict()["financial_reassert_today"] == 1
    assert w.to_dict()["financial_end_today"] == 1
    _assert_safe(s)


# --- real unload / setup cycles ----------------------------------------------

CYCLE_TARGET = 80


@pytest.fixture
def cycle(hass: HomeAssistant, hass_storage: dict, mock_config_entry, source_entities):
    """A real entry with the managed reserve on; setup and unload are the real ones."""
    hub = FakeHub()
    hub.value = int(EMERGENCY)
    _Reader.hub = hub
    calls: list[dict[str, Any]] = []

    async def _write(call: ServiceCall) -> None:
        calls.append(dict(call.data))
        hub.value = call.data["value"][0]
        hub.writes.append((call.data["address"], call.data["value"][0]))

    hass.services.async_register("modbus", "write_register", _write)
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={CONF_PROBE_HUB: HUB, CONF_MANAGED_BACKUP_RESERVE: True},
    )
    state: dict[str, Any] = {"until_s": 2 * 3600.0}

    def _target_handover(self: Any, now: datetime) -> dict[str, Any]:
        if state.get("plan_off"):
            return {}
        return {
            "financial_target": float(CYCLE_TARGET),
            "financial_until": time.monotonic() + state["until_s"],
            "soc_pct": 90.0,
        }

    with (
        patch.object(coord_mod, "HubHoldingReader", _Reader),
        patch.object(AlphaEmsCoordinator, "_start_register_probe"),
        patch.object(AlphaEmsCoordinator, "_seed_own_prices"),
        patch.object(
            AlphaEmsCoordinator, "_reserve_percent_now", lambda self: EMERGENCY
        ),
        patch.object(
            AlphaEmsCoordinator, "_financial_reserve_handover", _target_handover
        ),
        # Time runs on from NOW (so waits in setup finish); tick() moves it.
        freeze_time(NOW, tick=True) as clock,
    ):
        state["clock"] = clock
        yield type(
            "Cycle",
            (),
            {"hub": hub, "calls": calls, "entry": mock_config_entry, "state": state},
        )


async def _real_setup(hass: HomeAssistant, c: Any) -> AlphaEmsCoordinator:
    # #5361 caps a raise at the live SoC at dispatch; the fixture battery sits at
    # 55 %, so the live read is pinned to the 90 % the handovers here state, also
    # for the refresh that runs inside the setup itself.
    with patch.object(AlphaEmsCoordinator, "_read_soc_percent", lambda self: 90.0):
        if c.entry.disabled_by is not None:
            # Re-enabling an entry sets it up itself.
            await hass.config_entries.async_set_disabled_by(c.entry.entry_id, None)
        else:
            assert await hass.config_entries.async_setup(c.entry.entry_id)
        await hass.async_block_till_done()
    coord = c.entry.runtime_data
    coord.backup_reserve._settle_s = 0
    coord._read_soc_percent = lambda: 90.0
    return coord


async def _real_unload(hass: HomeAssistant, c: Any, *, disable: bool = False) -> None:
    """The config entry unload runs the real ``async_unload_entry`` hook.

    ``disable`` disables the entry through the real core call, which sets
    ``disabled_by`` and then unloads it.
    """
    if disable:
        await hass.config_entries.async_set_disabled_by(
            c.entry.entry_id, ConfigEntryDisabler.USER
        )
    else:
        assert await hass.config_entries.async_unload(c.entry.entry_id)
    await hass.async_block_till_done()


async def _cycle_step(coord: AlphaEmsCoordinator, c: Any) -> None:
    c.state["clock"].tick(timedelta(minutes=16))  # past the 15 min write interval
    await coord._async_backup_reserve_step(dt_util.now())


async def test_restart_cycles_keep_the_raise_and_write_nothing(
    hass: HomeAssistant, hass_storage: dict, cycle
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    assert c.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, CYCLE_TARGET)]
    for _ in (1, 2):
        await _real_unload(hass, c)
        assert c.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, CYCLE_TARGET)]
        stored = coord.runtime_store.get("backup_reserve")
        assert stored["financial_target"] == float(CYCLE_TARGET)
        assert stored["financial_until"] is not None
        assert stored["last_unload_path"] == "kept_on_unload"
        assert stored.get("released_level") is None
        # The flushed document (after the real unload) holds path and raise.
        key = RUNTIME_STORAGE_KEY.format(entry_id=c.entry.entry_id)
        doc = hass_storage[key]["data"]["backup_reserve"]
        assert doc["last_unload_path"] == "kept_on_unload"
        assert doc["financial_target"] == float(CYCLE_TARGET)
        assert doc["financial_until"] == stored["financial_until"]
        c.state["clock"].tick(timedelta(minutes=1))
        coord = await _real_setup(hass, c)
        assert coord.backup_reserve.snapshot()["last_unload_path"] == "kept_on_unload"
        await _cycle_step(coord, c)
    assert len(c.hub.writes) == 1  # no restart cost a write
    _assert_cycle_safe(c)


async def test_a_disabled_entry_releases_the_raise_and_records_the_path(
    hass: HomeAssistant, cycle
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    await _real_unload(hass, c, disable=True)
    assert c.hub.writes == [
        (BACKUP_RESERVE_WRITE_REGISTER, CYCLE_TARGET),
        (BACKUP_RESERVE_WRITE_REGISTER, int(EMERGENCY)),
    ]
    stored = coord.runtime_store.get("backup_reserve")
    assert stored["last_unload_path"] == "released_on_disable"
    assert stored["financial_target"] is None
    assert stored["released_level"] == CYCLE_TARGET
    c.state["clock"].tick(timedelta(minutes=1))
    coord = await _real_setup(hass, c)
    assert coord.backup_reserve.snapshot()["last_unload_path"] == "released_on_disable"
    _assert_cycle_safe(c)


async def test_the_releasing_restart_cycle_keeps_the_financial_budget(
    hass: HomeAssistant, cycle
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    for n in (1, 2):
        await _real_unload(hass, c, disable=True)
        assert c.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, int(EMERGENCY))
        c.state["clock"].tick(timedelta(minutes=1))
        coord = await _real_setup(hass, c)
        await _cycle_step(coord, c)
        assert c.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, CYCLE_TARGET)
        real = coord.backup_reserve.to_dict()
        assert real["financial_today"] == 1
        assert real["financial_reassert_today"] == n
    assert len(c.hub.writes) == 1 + 2 * 2
    _assert_cycle_safe(c)


async def test_a_normal_unload_without_a_raise_records_no_path(
    hass: HomeAssistant, cycle, caplog: pytest.LogCaptureFixture
) -> None:
    c = cycle
    c.state["plan_off"] = True
    coord = await _real_setup(hass, c)
    with caplog.at_level(logging.INFO, logger=coord_mod.__name__):
        await _real_unload(hass, c)
    assert not [r for r in caplog.records if "last_unload_path" in r.getMessage()]
    coord = await _real_setup(hass, c)
    assert coord.backup_reserve.snapshot()["last_unload_path"] is None


async def test_a_raise_whose_end_passed_during_the_restart_is_a_normal_write(
    hass: HomeAssistant, cycle
) -> None:
    c = cycle
    c.state["until_s"] = 20 * 60.0  # the raise ends 20 min after the first step
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    await _real_unload(hass, c, disable=True)
    c.state["clock"].tick(timedelta(minutes=30))  # the released end passes while down
    c.state["until_s"] = 2 * 3600.0
    coord = await _real_setup(hass, c)
    assert coord.backup_reserve._released_level is None
    await _cycle_step(coord, c)
    real = coord.backup_reserve.to_dict()
    assert (real["financial_today"], real["financial_reassert_today"]) == (2, 0)
    _assert_cycle_safe(c)


async def test_the_combined_raise_cap_holds_across_a_restart(
    hass: HomeAssistant, cycle
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    real = coord.backup_reserve._real
    real.financial_today, real.financial_reassert_today = 2, 4  # persisted below
    await _real_unload(hass, c, disable=True)
    n = len(c.hub.writes)
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    assert len(c.hub.writes) == n  # the re-raise is held back, nothing written
    assert coord.backup_reserve.last_decision_reason == "held_back:pending_daily_cap"
    assert coord.backup_reserve.to_dict()["financial_reassert_today"] == 4
    _assert_cycle_safe(c)


async def test_a_plan_ending_while_running_then_a_reraise_is_a_reassert(
    hass: HomeAssistant, cycle
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)  # the raise is written
    c.state["plan_off"] = True
    await _cycle_step(coord, c)  # the plan ends while running: released
    assert c.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, int(EMERGENCY))
    assert coord.backup_reserve.to_dict()["released_level"] == CYCLE_TARGET
    c.state["plan_off"] = False
    await _cycle_step(coord, c)
    assert c.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, CYCLE_TARGET)
    real = coord.backup_reserve.to_dict()
    assert (real["financial_today"], real["financial_reassert_today"]) == (1, 1)
    _assert_cycle_safe(c)


def _assert_cycle_safe(c: Any) -> None:
    addresses = {a for a, _ in c.hub.writes}
    assert not addresses & set(NEVER_WRITE_REGISTERS)
    assert addresses <= {BACKUP_RESERVE_WRITE_REGISTER}


# --- persisted financial anchor (12 h cap survives a restart) ---------------


def _real_handover(s: _Setup, result: Any) -> None:
    """Make the real handover see an active plan with the given target result."""
    c = s.coord
    c._outage_gate_open = lambda: False
    c.control_mode = coord_mod.CONTROL_MODE_ACTIVE
    c.config = _Cfg(c.config)
    c.lp_plan_view = lambda: None
    c._read_soc_percent = lambda: 90.0
    s.result = result


class _Cfg:
    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.control_execution_enabled = True
        self.allow_grid_charging = True

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


_ROW = object()  # a non-empty plan: the target function is patched


@pytest.fixture(autouse=True)
def _long_hold_window(monkeypatch):
    """The plan rows here are placeholders: the hold-window gate sees a long hold."""
    monkeypatch.setattr(coord_mod, "hold_window_seconds", lambda *a: 4 * 3600.0)


def _patched_target(result_fn):
    return patch.object(coord_mod, "financial_reserve_target", result_fn)


def _saved(s: _Setup) -> dict[str, Any]:
    return s.coord.runtime_store.get("backup_reserve")


async def test_setting_the_anchor_persists_it_with_an_unchanged_writer(setup) -> None:
    s = setup
    _real_handover(s, None)
    w = s.coord.backup_reserve
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: []),
        _patched_target(lambda *a: (float(RAISED), NOW + timedelta(hours=2))),
    ):
        await s.coord._async_backup_reserve_step(NOW)
    assert s.coord._financial_anchor == NOW
    assert _saved(s)["financial_anchor"] == NOW.isoformat()
    assert w.financial_active


async def test_restored_anchor_ends_the_raise_at_anchor_plus_cap(setup) -> None:
    s = setup
    anchor = NOW - timedelta(hours=10)
    s.coord.runtime_store.set_section(
        "backup_reserve", {**_saved(s), "financial_anchor": anchor.isoformat()}
    )
    coord_mod._restore_backup_reserve(s.coord)
    assert s.coord._financial_anchor == anchor
    _real_handover(s, None)
    seen: list[Any] = []

    def _target(*a: Any) -> tuple[float, datetime]:
        seen.append(a)
        return float(RAISED), NOW + timedelta(hours=8)

    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(_target),
    ):
        out = s.coord._financial_reserve_handover(NOW)
        assert s.coord._financial_anchor == anchor  # kept, not reset to now
        assert out["financial_until"] - time.monotonic() == pytest.approx(
            2 * 3600, abs=5
        )  # anchor + 12 h, not now + 12 h / plan end
        out = s.coord._financial_reserve_handover(anchor + timedelta(hours=12))
        assert out == {}  # cap spent
        assert not s.coord._financial_anchor_restored


@pytest.mark.parametrize("gate", ["control_off", "outage", "no_hold"], ids=lambda g: g)
async def test_anchor_clears_and_persists_none(setup, gate) -> None:
    s = setup
    _real_handover(s, None)
    s.coord._financial_anchor = NOW
    s.coord.runtime_store.set_section(
        "backup_reserve", {**_saved(s), "financial_anchor": NOW.isoformat()}
    )
    result = (float(RAISED), NOW + timedelta(hours=2))
    if gate == "control_off":
        s.coord.control_mode = "off"
    elif gate == "outage":
        s.coord._outage_gate_open = lambda: True
    else:
        result = None
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(lambda *a: result),
    ):
        await s.coord._async_backup_reserve_step(NOW)
    assert s.coord._financial_anchor is None
    assert _saved(s)["financial_anchor"] is None


@pytest.mark.parametrize(
    "value",
    [
        (NOW - timedelta(seconds=FINANCIAL_MAX_RAISE_S + 1)).isoformat(),
        (NOW + timedelta(minutes=5)).isoformat(),
        "not a date",
        12345,
        None,
    ],
    ids=["too_old", "future", "garbage", "not_a_string", "none"],
)
async def test_unusable_stored_anchor_restores_as_none(setup, value) -> None:
    s = setup
    s.coord.runtime_store.set_section(
        "backup_reserve", {**_saved(s), "financial_anchor": value}
    )
    coord_mod._restore_backup_reserve(s.coord)
    assert s.coord._financial_anchor is None


async def test_restore_ignores_the_anchor_key_and_old_sections(setup) -> None:
    s = setup
    w = s.coord.backup_reserve
    base = _saved(s)
    s.coord.runtime_store.set_section(
        "backup_reserve", {**base, "financial_anchor": NOW.isoformat()}
    )
    coord_mod._restore_backup_reserve(s.coord)
    assert w.to_dict()["total"] == 3
    assert w.to_dict()["financial_target"] == float(RAISED)
    assert w.to_dict()["last_at"] == base["last_at"]
    assert "financial_anchor" not in w.to_dict()
    s.coord.runtime_store.set_section("backup_reserve", dict(base))  # no key
    coord_mod._restore_backup_reserve(s.coord)
    assert w.to_dict()["total"] == 3
    assert s.coord._financial_anchor is None


async def test_unload_keeps_the_stored_anchor(setup) -> None:
    s = setup
    s.coord._financial_anchor = NOW - timedelta(hours=3)
    await s.coord.async_release_financial_reserve()
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    assert s.coord._financial_anchor == NOW - timedelta(hours=3)
    assert _saved(s)["financial_anchor"] == (NOW - timedelta(hours=3)).isoformat()


async def test_anchor_alone_triggers_the_save_when_the_writer_is_unchanged(
    setup,
) -> None:
    s = setup
    s.coord._financial_reserve_handover = lambda now: {}
    await s.coord._async_backup_reserve_step(NOW)  # ends the raise, settles state
    settled = s.coord.backup_reserve.to_dict()
    s.coord._financial_anchor = NOW
    await s.coord._async_backup_reserve_step(NOW)
    assert s.coord.backup_reserve.to_dict() == settled  # writer did not change
    assert _saved(s)["financial_anchor"] == NOW.isoformat()
    s.coord._financial_anchor = None
    await s.coord._async_backup_reserve_step(NOW)
    assert _saved(s)["financial_anchor"] is None


# --- a restored anchor survives the first gated or empty rounds (#3171) ------

RESTORED = NOW - timedelta(hours=10)


def _restore(s: _Setup, anchor: datetime = RESTORED) -> None:
    s.coord.runtime_store.set_section(
        "backup_reserve", {**_saved(s), "financial_anchor": anchor.isoformat()}
    )
    coord_mod._restore_backup_reserve(s.coord)
    _real_handover(s, None)


def _gate(s: _Setup, gate: str) -> None:
    if gate == "control_off":
        s.coord.control_mode = "off"
    elif gate in ("outage", "blind_source"):
        # The outage gate is open for a blind (unknown) source as well.
        s.coord._outage_gate_open = lambda: True


def _kept(s: _Setup, anchor: datetime = RESTORED) -> None:
    assert s.coord._financial_anchor == anchor
    assert s.coord._financial_anchor_restored
    assert _saved(s)["financial_anchor"] == anchor.isoformat()


GATES = ["control_off", "outage", "blind_source", "empty_rows"]


@pytest.mark.parametrize("gate", GATES)
async def test_restored_anchor_survives_the_first_round(setup, gate) -> None:
    s = setup
    _restore(s)
    assert s.coord._financial_anchor_restored
    _gate(s, gate)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: []),
        _patched_target(lambda *a: (float(RAISED), NOW + timedelta(hours=2))),
    ):
        # Only the plan-less round hands the writer the SoC (#3769); the gated
        # rounds hand over nothing, as before.
        expected = {"soc_pct": 90.0} if gate == "empty_rows" else {}
        assert s.coord._financial_reserve_handover(NOW) == expected
        await s.coord._async_backup_reserve_step(NOW)
    _kept(s)


async def test_empty_rows_without_a_restored_anchor_is_unchanged(setup) -> None:
    s = setup  # first boot / migration: nothing stored, anchor = now
    s.coord.runtime_store.set_section(
        "backup_reserve",
        {k: v for k, v in _saved(s).items() if k != "financial_anchor"},
    )
    coord_mod._restore_backup_reserve(s.coord)
    assert s.coord._financial_anchor is None
    assert not s.coord._financial_anchor_restored
    _real_handover(s, None)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: []),
        _patched_target(lambda *a: (float(RAISED), NOW + timedelta(hours=2))),
    ):
        await s.coord._async_backup_reserve_step(NOW)
    assert s.coord._financial_anchor == NOW
    assert _saved(s)["financial_anchor"] == NOW.isoformat()


async def test_rows_without_a_hold_clear_the_restored_anchor(setup) -> None:
    s = setup
    _restore(s)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(lambda *a: None),
    ):
        await s.coord._async_backup_reserve_step(NOW)
    assert s.coord._financial_anchor is None
    assert not s.coord._financial_anchor_restored
    assert _saved(s)["financial_anchor"] is None


async def test_a_holding_plan_round_keeps_the_anchor_and_never_extends(setup) -> None:
    s = setup
    _restore(s)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(lambda *a: (float(RAISED), NOW + timedelta(hours=8))),
    ):
        out = s.coord._financial_reserve_handover(NOW)
        await s.coord._async_backup_reserve_step(NOW)
    assert s.coord._financial_anchor == RESTORED
    assert not s.coord._financial_anchor_restored
    assert _saved(s)["financial_anchor"] == RESTORED.isoformat()
    assert out["financial_until"] - time.monotonic() <= 2 * 3600 + 5


@pytest.mark.parametrize("gate", ["control_off", "blind_source", "outage"])
async def test_spent_cap_clears_the_restored_anchor_while_gated(setup, gate) -> None:
    s = setup
    _restore(s)
    _gate(s, gate)
    later = RESTORED + timedelta(seconds=FINANCIAL_MAX_RAISE_S)
    with patch.object(coord_mod, "lp_series_rows", lambda *a, **k: []):
        await s.coord._async_backup_reserve_step(later - timedelta(seconds=1))
        _kept(s)
        await s.coord._async_backup_reserve_step(later)
    assert s.coord._financial_anchor is None
    assert not s.coord._financial_anchor_restored
    assert _saved(s)["financial_anchor"] is None


async def test_control_active_but_blind_keeps_the_anchor_until_the_cap(setup) -> None:
    s = setup
    _restore(s)
    s.coord._outage_gate_open = lambda: True  # active control, source blind
    await s.coord._async_backup_reserve_step(NOW)
    _kept(s)
    later = RESTORED + timedelta(seconds=FINANCIAL_MAX_RAISE_S)
    await s.coord._async_backup_reserve_step(later)
    assert s.coord._financial_anchor is None
    assert _saved(s)["financial_anchor"] is None


async def test_restored_raise_is_released_by_its_own_end_and_not_extended(
    setup, freezer
) -> None:
    s = setup
    anchor = NOW - timedelta(hours=8)  # cap ends after the stored raise
    _restore(s, anchor)
    stored_until = _saved(s)["financial_until"]
    s.coord.control_mode = "off"
    later = NOW + timedelta(hours=2, minutes=1)
    freezer.move_to(later)
    await s.coord._async_backup_reserve_step(later)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    assert s.coord._financial_anchor == anchor  # kept, never moved later
    assert not s.coord.backup_reserve.financial_active
    assert _saved(s)["financial_until"] in (None, stored_until)
    _assert_safe(s)


async def test_spent_cap_still_holds_nothing_with_a_restored_anchor(setup) -> None:
    s = setup
    _restore(s)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(lambda *a: (float(RAISED), NOW + timedelta(hours=20))),
    ):
        later = RESTORED + timedelta(hours=12, seconds=1)
        assert s.coord._financial_reserve_handover(later) == {}
        assert s.coord._financial_anchor == RESTORED


# --- failed release on unload is visible after the restart --------------------


async def _failed_unload(hass: HomeAssistant, c: Any, coord: Any, how: str) -> None:
    """Unload through the real hook while the release step fails or times out."""
    real = AlphaEmsCoordinator._async_run_backup_reserve_step

    async def _step(self: Any, writer: Any, now: datetime, **kw: Any) -> None:
        if writer.financial_active and not kw and how == "raise":
            raise RuntimeError("hub gone")
        if writer.financial_active and not kw and how == "timeout":
            await asyncio.sleep(30)
        await real(self, writer, now, **kw)

    with (
        patch.object(AlphaEmsCoordinator, "_async_run_backup_reserve_step", _step),
        patch.object(coord_mod, "_RELEASE_FINANCIAL_TIMEOUT_S", 0.01),
    ):
        await _real_unload(hass, c, disable=True)


@pytest.mark.parametrize(
    ("how", "word"), [("raise", "failed"), ("timeout", "timed out")]
)
async def test_a_failed_release_is_visible_after_unload_and_setup(
    hass: HomeAssistant, cycle, caplog: pytest.LogCaptureFixture, how: str, word: str
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)  # the raise is written
    n = len(c.hub.writes)
    assert coord.backup_reserve.snapshot()["release_failed"] is False
    with caplog.at_level(logging.WARNING, logger=coord_mod.__name__):
        await _failed_unload(hass, c, coord, how)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("Financial reserve release" in m and word in m for m in warnings)
    assert len(c.hub.writes) == n  # nothing was written: the raise stays
    stored = coord.runtime_store.get("backup_reserve")
    assert datetime.fromisoformat(stored["release_failed_at"]).tzinfo is not None
    assert stored["financial_target"] == float(CYCLE_TARGET)  # raise intact
    # The first refresh of the new setup runs a real step, which would clear
    # the flag at once: hold it back here to see what the restore produced.
    with patch.object(AlphaEmsCoordinator, "_async_backup_reserve_step"):
        coord = await _real_setup(hass, c)
    snap = coord.backup_reserve.snapshot()
    assert snap["release_failed"] is True
    assert datetime.fromisoformat(snap["release_failed_at"]).tzinfo is not None
    # The first successful step clears the flag and the stored key.
    await _cycle_step(coord, c)
    snap = coord.backup_reserve.snapshot()
    assert (snap["release_failed"], snap["release_failed_at"]) == (False, None)
    assert "release_failed_at" not in coord.runtime_store.get("backup_reserve")
    _assert_cycle_safe(c)


async def test_a_successful_release_logs_no_warning_and_sets_no_flag(
    hass: HomeAssistant, cycle, caplog: pytest.LogCaptureFixture
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    with caplog.at_level(logging.WARNING, logger=coord_mod.__name__):
        await _real_unload(hass, c, disable=True)
    assert not [r for r in caplog.records if "release" in r.getMessage().lower()]
    assert "release_failed_at" not in coord.runtime_store.get("backup_reserve")
    coord = await _real_setup(hass, c)
    assert coord.backup_reserve.snapshot()["release_failed"] is False


async def test_an_unload_without_a_raise_writes_nothing_and_sets_no_flag(
    hass: HomeAssistant, cycle, caplog: pytest.LogCaptureFixture
) -> None:
    c = cycle
    c.state["plan_off"] = True  # no plan target: no raise is ever written
    coord = await _real_setup(hass, c)
    assert not coord.backup_reserve.financial_active
    with caplog.at_level(logging.WARNING, logger=coord_mod.__name__):
        await _real_unload(hass, c)
    assert c.hub.writes == []
    assert not [r for r in caplog.records if "release" in r.getMessage().lower()]
    assert "release_failed_at" not in (coord.runtime_store.get("backup_reserve") or {})
    coord = await _real_setup(hass, c)
    assert coord.backup_reserve.snapshot()["release_failed"] is False


@pytest.mark.parametrize(
    "bad", ["garbage", "2026-12-19T12:00:00", 5, None, ""], ids=repr
)
async def test_a_malformed_stored_release_failure_reads_as_false(
    hass: HomeAssistant, hass_storage: dict, cycle, bad: Any
) -> None:
    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    await _failed_unload(hass, c, coord, "raise")
    key = RUNTIME_STORAGE_KEY.format(entry_id=c.entry.entry_id)
    hass_storage[key]["data"]["backup_reserve"]["release_failed_at"] = bad
    with patch.object(AlphaEmsCoordinator, "_async_backup_reserve_step"):
        coord = await _real_setup(hass, c)
    snap = coord.backup_reserve.snapshot()
    assert (snap["release_failed"], snap["release_failed_at"]) == (False, None)


async def test_the_write_log_survives_the_real_restore_path(setup) -> None:
    from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

    s = setup
    log = [
        {"at": f"t{i}", "level": 35 + i, "kind": "financial", "reason": f"r{i}"}
        for i in range(4)
    ]
    s.coord.runtime_store.set_section("backup_reserve", {**_saved(s), "write_log": log})
    coord_mod._restore_backup_reserve(s.coord)
    # Entries stored before #3257 carry no source: it is derived from the kind.
    expected = [{**e, "source": "financial_plan", "benefit_eur": None} for e in log]
    assert backup_reserve_block(s.coord.backup_reserve)["write_log_today"] == expected
    assert s.coord.backup_reserve.to_dict()["write_log"] == expected


# -- the level over the first control round after a restart (#3253) ----------
#
# The 10 seen on the helper right after a restart is the read-back of an unset
# or reset register (the fake hub below returns it), not a value the EMS
# chooses: the EMS only ever writes ``target_pct`` through the managed writer,
# and it never writes below the owner's 10 % cutoff. These tests pin that the
# level the EMS intends and writes in the first round is the restored raise
# while valid, else the emergency level, never the fallback 10.

FALLBACK = 10
# emergency reserve states: off (no level), on-not-raised, on-raised
EMERGENCY_STATES = {"off": None, "on_not_raised": 20.0, "on_raised": 35.0}


def _block(s: _Setup) -> dict[str, Any]:
    return s.coord.backup_reserve.snapshot()


def _written(s: _Setup) -> list[int]:
    return [c["value"][0] for c in s.service_calls]


@pytest.mark.parametrize("state", list(EMERGENCY_STATES), ids=lambda k: k)
@pytest.mark.parametrize("stored", ["valid", "expired", "absent"])
async def test_first_round_after_restart_never_lands_on_the_fallback(
    setup, freezer, state, stored
) -> None:
    s = setup
    emergency = EMERGENCY_STATES[state]
    s.coord._reserve_percent_now = lambda: emergency
    w = s.coord.backup_reserve
    if stored == "absent":
        w.drop_financial()
    elif stored == "expired":
        freezer.move_to(NOW + timedelta(hours=3))
    now = dt_util.now()
    s.coord._read_soc_percent = lambda: 90.0  # a restored hold waits without it
    s.hub.value = FALLBACK  # the read-back right after the restart
    handover = _handover(float(RAISED), 7200.0)
    s.coord._financial_reserve_handover = (
        handover if stored == "valid" else (lambda n: {})
    )
    await s.coord._async_backup_reserve_step(now)
    block = _block(s)
    values = _written(s) + [
        v for v in (block["target_pct"], block["intended_write_pct"]) if v is not None
    ]
    assert FALLBACK not in values
    if stored == "valid":
        assert block["target_pct"] == RAISED
        assert block["intended_write_pct"] == RAISED
        assert _written(s) == [RAISED]
    elif emergency is not None:
        assert block["target_pct"] == int(emergency)
        assert _written(s) == [int(emergency)]
    else:
        assert block["target_pct"] is None or block["target_pct"] != FALLBACK
    _assert_safe(s)


@pytest.mark.parametrize("state", list(EMERGENCY_STATES), ids=lambda k: k)
async def test_no_round_after_restart_lands_on_the_fallback_or_spends_budget(
    setup, freezer, state
) -> None:
    """Rounds through the raise, its end and after: never 10, no extra spend."""
    s = setup
    emergency = EMERGENCY_STATES[state]
    s.coord._reserve_percent_now = lambda: emergency
    s.hub.value = FALLBACK
    before = s.coord.backup_reserve.to_dict()["financial_today"]
    s.coord._financial_reserve_handover = _handover(float(RAISED), 7200.0)
    seen: list[int | None] = []
    for minutes, active in ((0, True), (30, True), (60, True), (125, False)):
        freezer.move_to(NOW + timedelta(minutes=minutes))
        s.coord._financial_reserve_handover = (
            _handover(float(RAISED), 7200.0 - minutes * 60.0)
            if active
            else (lambda n: {})
        )
        await s.coord._async_backup_reserve_step(dt_util.now())
        b = _block(s)
        seen += [b["target_pct"], b["intended_write_pct"]]
        assert b["target_pct"] != FALLBACK
        assert b["intended_write_pct"] != FALLBACK
        assert FALLBACK not in _written(s)
    # the raise is written once; the end writes the emergency level, if any
    assert _written(s)[:1] == [RAISED]
    assert s.coord.backup_reserve.to_dict()["financial_today"] == before + 1
    assert s.coord.backup_reserve.to_dict()["financial_end_today"] <= 1
    _assert_safe(s)


# --- removal of the entry (released_on_remove) -------------------------------


def _store_removal_probe(c: Any) -> tuple[list[int], Any]:
    """Record how many hub writes had happened when each store removal ran."""
    seen: list[int] = []

    async def _spy(self: Any) -> None:
        seen.append(len(c.hub.writes))

    return seen, _spy


async def test_remove_releases_a_kept_raise_once_before_the_store_removals(
    hass: HomeAssistant, cycle, caplog: pytest.LogCaptureFixture
) -> None:
    from custom_components.alpha_ems_manager.const import PENDING_RELEASE_DATA_KEY
    from custom_components.alpha_ems_manager.storage import LearningStore

    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    assert c.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, CYCLE_TARGET)]
    seen, spy = _store_removal_probe(c)
    with (
        patch.object(LearningStore, "async_remove", spy),
        caplog.at_level(logging.INFO, logger=coord_mod.__name__),
    ):
        assert await hass.config_entries.async_remove(c.entry.entry_id)
        await hass.async_block_till_done()
    assert c.hub.writes == [
        (BACKUP_RESERVE_WRITE_REGISTER, CYCLE_TARGET),
        (BACKUP_RESERVE_WRITE_REGISTER, int(EMERGENCY)),
    ]
    assert seen == [2]  # the release ran before the first store removal
    assert any("released_on_remove" in r.getMessage() for r in caplog.records)
    assert coord.backup_reserve.snapshot()["last_unload_path"] == "kept_on_unload"
    assert hass.data.get(PENDING_RELEASE_DATA_KEY, {}) == {}
    _assert_cycle_safe(c)


async def test_remove_without_a_raise_writes_nothing(
    hass: HomeAssistant, cycle
) -> None:
    from custom_components.alpha_ems_manager.const import PENDING_RELEASE_DATA_KEY

    c = cycle
    c.state["plan_off"] = True
    await _real_setup(hass, c)
    assert await hass.config_entries.async_remove(c.entry.entry_id)
    await hass.async_block_till_done()
    assert c.hub.writes == []
    assert hass.data.get(PENDING_RELEASE_DATA_KEY, {}) == {}


async def test_a_failing_release_does_not_stop_the_removal(
    hass: HomeAssistant, cycle, caplog: pytest.LogCaptureFixture
) -> None:
    from custom_components.alpha_ems_manager.storage import LearningStore

    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)

    async def _boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("hub gone")

    removed: list[bool] = []

    async def _spy(self: Any) -> None:
        removed.append(True)

    with (
        patch.object(AlphaEmsCoordinator, "_async_run_backup_reserve_step", _boom),
        patch.object(LearningStore, "async_remove", _spy),
        caplog.at_level(logging.WARNING, logger=coord_mod.__name__),
    ):
        assert await hass.config_entries.async_remove(c.entry.entry_id)
        await hass.async_block_till_done()
    assert removed == [True]
    assert any(
        r.levelno == logging.WARNING and "release failed" in r.getMessage()
        for r in caplog.records
    )
    assert len(c.hub.writes) == 1


async def test_reload_drops_the_pending_release_and_disable_then_remove_is_once(
    hass: HomeAssistant, cycle
) -> None:
    from custom_components.alpha_ems_manager.const import PENDING_RELEASE_DATA_KEY

    c = cycle
    coord = await _real_setup(hass, c)
    await _cycle_step(coord, c)
    await _real_unload(hass, c)
    pending = hass.data[PENDING_RELEASE_DATA_KEY]
    assert pending[c.entry.entry_id] is coord
    c.state["clock"].tick(timedelta(minutes=1))
    coord = await _real_setup(hass, c)
    assert hass.data[PENDING_RELEASE_DATA_KEY] == {}
    assert len(c.hub.writes) == 1  # the reload wrote nothing
    await _cycle_step(coord, c)
    await _real_unload(hass, c, disable=True)  # released once, at disable
    assert len(c.hub.writes) == 2
    assert hass.data[PENDING_RELEASE_DATA_KEY] == {}
    assert await hass.config_entries.async_remove(c.entry.entry_id)
    await hass.async_block_till_done()
    assert len(c.hub.writes) == 2


# --- #3769: a restored hold survives the first plan-less round -----------------


def _plan_less(s: _Setup, soc: float | None = 90.0, anchor: datetime | None = None):
    """Real handover with no plan rows, optionally with a persisted anchor."""
    c = s.coord
    if anchor is not None:
        c.runtime_store.set_section(
            "backup_reserve", {**_saved(s), "financial_anchor": anchor.isoformat()}
        )
        coord_mod._restore_backup_reserve(c)
    _real_handover(s, None)
    c._read_soc_percent = lambda: soc
    return patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [])


@pytest.mark.parametrize(
    "anchor", [NOW - timedelta(hours=2), None], ids=["anchor", "no_anchor"]
)
async def test_restored_hold_is_kept_through_a_plan_less_first_round(
    setup, anchor
) -> None:
    """AC-1, AC-2, AC-3: nothing is written and the raise stays restored."""
    s = setup
    w = s.coord.backup_reserve
    with _plan_less(s, anchor=anchor):
        assert s.coord._financial_reserve_handover(NOW) == {"soc_pct": 90.0}
        await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    assert w.financial_active
    assert w.snapshot()["last_start_path"] == "kept_at_start"
    assert w.to_dict()["financial_target"] == float(RAISED)
    assert w.to_dict()["financial_today"] == 1
    if anchor is not None:
        assert s.coord._financial_anchor == anchor  # never moved
        assert s.coord._financial_anchor_restored
    _assert_safe(s)


@pytest.mark.parametrize(
    "anchor", [NOW - timedelta(hours=2), None], ids=["anchor", "no_anchor"]
)
async def test_restored_hold_ends_at_the_stored_end(setup, freezer, anchor) -> None:
    """AC-4: with the one renewal spent, financial_end follows at the stored end."""
    s = setup
    with _plan_less(s, anchor=anchor):
        s.coord.backup_reserve._fin_renewals = 1  # a renewed hold (#3798)
        await s.coord._async_backup_reserve_step(NOW)
        assert s.hub.writes == []
        mid = NOW + timedelta(hours=1, minutes=59)
        freezer.move_to(mid)
        await s.coord._async_backup_reserve_step(mid)
        assert s.hub.writes == []
        later = NOW + timedelta(hours=2, minutes=1)
        freezer.move_to(later)
        await s.coord._async_backup_reserve_step(later)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    assert s.coord.backup_reserve.to_dict()["financial_end_today"] == 1
    _assert_safe(s)


@pytest.mark.parametrize(
    "anchor", [NOW - timedelta(hours=2), None], ids=["anchor", "no_anchor"]
)
@pytest.mark.parametrize("gate", ["outage", "control_off", "no_soc"])
async def test_gates_keep_todays_outcome_for_a_restored_hold(
    setup, gate, anchor
) -> None:
    """The gated handover hands over no target; the writer keeps the hold."""
    s = setup
    with _plan_less(s, soc=None if gate == "no_soc" else 90.0, anchor=anchor):
        if gate == "outage":
            s.coord._outage_gate_open = lambda: True
        elif gate == "control_off":
            s.coord.control_mode = "off"
        out = s.coord._financial_reserve_handover(NOW)
        assert out == {}
        await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []  # a restored hold waits, it does not end
    w = s.coord.backup_reserve
    assert w.financial_active
    expected = "waiting" if gate == "no_soc" else "kept"
    assert w.snapshot()["restored_hold_state"] == expected
    _assert_safe(s)


@pytest.mark.parametrize(
    ("extra", "level"),
    [
        ({}, RAISED),  # stored last_level valid
        ({"last_level": None}, RAISED),  # missing: floor(target)
        ({"last_level": "x"}, RAISED),  # invalid
        ({"last_level": 99}, RAISED),  # above floor(target)
        ({"last_level": 5}, RAISED),  # below the band
        ({"last_level": 50}, 50),  # valid and not above the target
    ],
    ids=["valid", "none", "junk", "above", "below_band", "lower"],
)
async def test_restore_seeds_the_held_level(setup, extra, level) -> None:
    """AC-6: _fin_level is a defined int after the restore."""
    s = setup
    w = s.coord.backup_reserve
    w.drop_financial()  # the fixture restored once already: start from nothing
    assert w._fin_level is None
    w.restore(
        _stored(NOW + timedelta(hours=2), **extra)["backup_reserve"],
        day=NOW.date().isoformat(),
        now=time.monotonic(),
        age_s=60.0,
        now_utc=NOW.timestamp(),
    )
    assert w._fin_level == level
    assert w.financial_raised_level == level


async def test_no_raise_or_change_write_after_the_restore(setup) -> None:
    """AC-6: the step after the restore writes no raise and no change."""
    s = setup
    with _plan_less(s, soc=95.0):
        await s.coord._async_backup_reserve_step(NOW)
        await s.coord._async_backup_reserve_step(NOW + timedelta(minutes=1))
    assert s.hub.writes == []
    assert s.coord.backup_reserve.to_dict()["financial_today"] == 1


async def test_a_soc_below_the_restored_level_still_lowers_it(setup) -> None:
    """AC-7: the SoC cap lowers the level through the normal write path."""
    s = setup
    with _plan_less(s, soc=50.0):
        await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 50)]
    _assert_safe(s)


async def test_released_stored_hold_can_be_reasserted_in_reserved_slot(
    setup, freezer
) -> None:
    """A restored raise, released, then wanted again: a reassert, not a new raise."""
    s = setup
    w = s.coord.backup_reserve
    ledger = w._real
    ledger.financial_today = 2  # of 3 plan slots: only the reserved slot is left
    # The restored raise is released (a plan released it), then ended once.
    w.drop_financial(NOW.timestamp())
    s.coord._read_soc_percent = lambda: 90.0
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    later = NOW + timedelta(minutes=20)
    freezer.move_to(later)
    assert w.financial_restore_available(later.timestamp())
    s.coord._outage_gate_open = lambda: False
    s.coord.control_mode = coord_mod.CONTROL_MODE_ACTIVE
    s.coord.config = _Cfg(s.coord.config)
    s.coord.lp_plan_view = lambda: None
    s.coord._read_soc_percent = lambda: 90.0
    s.coord.holding_benefit = {"benefit_eur": 0.5}  # known: the hold gate passes
    until = later + timedelta(hours=1, minutes=30)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(lambda *a: (float(RAISED), until)),
    ):
        await s.coord._async_backup_reserve_step(later)
    assert s.hub.writes[-1] == (BACKUP_RESERVE_WRITE_REGISTER, RAISED)
    d = w.to_dict()
    assert d["financial_reassert_today"] == 1
    assert d["financial_today"] == 2  # unchanged
    assert "hold_last_slot_reserved" not in ledger.hold_skips_today
    _assert_safe(s)


async def test_restart_during_a_hold_replays_the_24_12_incident(setup) -> None:
    """Budget 2 of 3 used, stored 99 % raise, first plan round skipped: kept."""
    s = setup
    w = s.coord.backup_reserve
    w._real.financial_today = 2
    stored = _stored(
        NOW + timedelta(hours=2),
        financial_today=2,
        last_level=99,
        financial_target=99.0,
    )["backup_reserve"]
    w.restore(
        stored,
        day=NOW.date().isoformat(),
        now=time.monotonic(),
        age_s=60.0,
        now_utc=NOW.timestamp(),
    )
    s.hub.value = 99
    with _plan_less(s, soc=99.0):
        await s.coord._async_backup_reserve_step(NOW)
        await s.coord._async_backup_reserve_step(NOW + timedelta(minutes=5))
    assert s.hub.writes == []
    assert w.financial_active
    assert w.snapshot()["last_start_path"] == "kept_at_start"
    assert w.to_dict()["financial_target"] == 99.0
    _assert_safe(s)


# --- #3798: one plan-less renewal of the restored hold at its stored end --------

END = NOW + timedelta(hours=2)  # the stored end of the default fixture


async def _rounds(s: _Setup, freezer, minutes: list[int]) -> None:
    for m in minutes:
        at = END + timedelta(minutes=m)
        freezer.move_to(at)
        await s.coord._async_backup_reserve_step(at)


async def test_plan_less_rounds_after_the_stored_end_renew_the_hold_once(
    setup, freezer
) -> None:
    """AC-1, AC-2, AC-6: six plan-less rounds across the end write nothing."""
    s = setup
    w = s.coord.backup_reserve
    with _plan_less(s, anchor=NOW - timedelta(hours=10)):
        await _rounds(s, freezer, [-30, -15, 0, 15, 30, 45])
        assert s.hub.writes == []
        until = datetime.fromisoformat(w.to_dict()["financial_until"])
        assert w.to_dict()["financial_renewals"] == 1
        assert END < until <= END + timedelta(minutes=45) + timedelta(hours=12)
        assert until == END + timedelta(hours=12)
        assert w.financial_active
        assert _saved(s)["financial_renewals"] == 1
        # The renewed window is held to its end, then the hold ends once.
        await _rounds(s, freezer, [12 * 60 - 1])
        assert s.hub.writes == []
        await _rounds(s, freezer, [12 * 60 + 1])
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    assert w.to_dict()["financial_renewals"] == 0
    _assert_safe(s)


async def test_a_second_plan_less_renewal_is_refused_after_a_restart(
    setup, freezer
) -> None:
    """AC-3: two windows at most; the second end writes financial_end."""
    s = setup
    w = s.coord.backup_reserve
    with _plan_less(s, anchor=NOW - timedelta(hours=10)):
        await _rounds(s, freezer, [0, 15])
        assert w.to_dict()["financial_renewals"] == 1
        renewed_end = datetime.fromisoformat(w.to_dict()["financial_until"])
        # Second restart, restored from what was persisted.
        w.restore(
            dict(w.to_dict()),
            day=NOW.date().isoformat(),
            now=time.monotonic(),
            age_s=60.0,
            now_utc=(END + timedelta(minutes=16)).timestamp(),
        )
        assert w._fin_renewals == 1
        await _rounds(s, freezer, [12 * 60 - 1])
        assert s.hub.writes == []
        assert w.to_dict()["financial_renewals"] == 1
        await _rounds(s, freezer, [12 * 60 + 1])
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    assert w.to_dict()["financial_end_today"] == 1
    assert renewed_end - (NOW - timedelta(hours=10)) <= timedelta(hours=24)
    _assert_safe(s)


async def test_a_restored_hold_that_ends_is_logged_with_its_anchor(
    setup, freezer
) -> None:
    """#3799: the end of a restored hold records restored_hold_ended + anchor."""
    s = setup
    w = s.coord.backup_reserve
    anchor = NOW - timedelta(hours=10)
    with _plan_less(s, anchor=anchor):
        await _rounds(s, freezer, [0, 15])
        assert w.to_dict()["financial_renewals"] == 1
        assert not [
            d for d in s.coord._reserve_decisions if d["kind"] == "financial_hold_end"
        ]
        await _rounds(s, freezer, [12 * 60 + 1])
    ends = [d for d in s.coord._reserve_decisions if d["kind"] == "financial_hold_end"]
    assert len(ends) == 1
    assert ends[0]["reason"] == "restored_hold_ended"
    assert ends[0]["anchor"] == anchor.isoformat()
    assert {a for a, _ in s.hub.writes} <= {BACKUP_RESERVE_WRITE_REGISTER}


async def test_the_renewal_never_passes_24h_after_the_anchor(setup) -> None:
    """AC-3: an anchor bounds the renewed end."""
    s = setup
    w = s.coord.backup_reserve
    anchor = END - timedelta(hours=11)  # the end lies 11 h after the anchor
    assert w.renew_restored_hold(END.timestamp(), anchor.timestamp())
    until = datetime.fromtimestamp(w._restored_until_utc, UTC)
    assert until == anchor + timedelta(hours=23)
    assert not w.renew_restored_hold(END.timestamp(), anchor.timestamp())


async def test_renewal_reads_no_plan(setup, freezer) -> None:
    """AC-4: stored fields only; a plan lookup that raises is never reached."""
    s = setup
    c = s.coord

    def _boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("plan accessed")

    c.lp_plan_view = _boom
    c._read_soc_percent = lambda: 90.0
    freezer.move_to(END)
    with patch.object(coord_mod, "lp_series_rows", _boom):
        assert coord_mod._restored_hold_handover(c, END) == {"soc_pct": 90.0}
    assert c.backup_reserve.to_dict()["financial_renewals"] == 1


@pytest.mark.parametrize("gate", ["outage", "control_off", "no_soc", "no_level"])
async def test_gates_still_end_the_hold_at_the_stored_end(setup, freezer, gate) -> None:
    """AC-5: outage, unknown SoC, changed mode or a changed level: no renewal."""
    s = setup
    w = s.coord.backup_reserve
    with _plan_less(s, soc=None if gate == "no_soc" else 90.0):
        if gate == "outage":
            s.coord._outage_gate_open = lambda: True
        elif gate == "control_off":
            s.coord.control_mode = "off"
        elif gate == "no_level":
            w._real.last_level = 40  # the register no longer holds the raise
        await _rounds(s, freezer, [1])
    assert w.to_dict()["financial_renewals"] == 0
    if gate == "no_soc":
        # Without a SoC the restored hold keeps waiting, past its stored end.
        assert w.to_dict()["financial_target"] == float(RAISED)
        assert w.snapshot()["restored_hold_state"] == "waiting"
        assert s.hub.writes == []
        _assert_safe(s)
        return
    assert w.to_dict()["financial_target"] is None
    if gate == "outage":
        assert s.hub.writes == []
    else:
        assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    _assert_safe(s)


async def test_a_plan_target_resets_the_renewal_counter(setup, freezer) -> None:
    """AC-3: a plan-backed refresh counts as a new hold."""
    s = setup
    w = s.coord.backup_reserve
    w._fin_renewals = 1
    s.coord._financial_reserve_handover = _handover(float(RAISED), 7200.0)
    await s.coord._async_backup_reserve_step(NOW)
    assert w.to_dict()["financial_renewals"] == 0


# --- a restored hold waits (#3887) -------------------------------------------


def _budget(s: _Setup) -> tuple[Any, Any, Any]:
    d = s.coord.backup_reserve.to_dict()
    snap = s.coord.backup_reserve.snapshot()
    return d["financial_today"], d["today"], snap["financial_writes_remaining"]


async def test_restored_hold_waits_without_soc_and_steering(setup) -> None:
    """AC-1/AC-5: no SoC, control not active: nothing written, budget intact."""
    s = setup
    w = s.coord.backup_reserve
    before = _budget(s)
    assert s.coord._read_soc_percent() is None
    for _ in range(3):
        await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == [] and s.service_calls == []
    assert s.hub.value == RAISED
    assert w.snapshot()["restored_hold_state"] == "waiting"
    assert w.snapshot()["last_decision_reason"] == "restored_hold_waiting"
    assert _budget(s) == before
    assert w.financial_active
    _assert_safe(s)


async def test_waiting_hold_is_kept_once_the_soc_and_a_plan_arrive(setup) -> None:
    """AC-2: after the wait, a plan holding the quarter keeps it, no write."""
    s = setup
    w = s.coord.backup_reserve
    await s.coord._async_backup_reserve_step(NOW)
    assert w.snapshot()["restored_hold_state"] == "waiting"
    _real_handover(s, None)  # control active, gate closed, SoC 90
    s.coord.lp_plan_view = lambda: None
    until = NOW + timedelta(hours=1, minutes=30)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(lambda *a: (float(RAISED), until)),
    ):
        await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    assert w.snapshot()["restored_hold_state"] == "kept"
    assert s.hub.value == RAISED
    _assert_safe(s)


async def test_waiting_hold_ends_once_at_the_stored_end_with_a_soc(
    setup, freezer
) -> None:
    """AC-3: end passed and SoC known: exactly one financial_end."""
    s = setup
    w = s.coord.backup_reserve
    later = NOW + timedelta(hours=2, minutes=1)
    freezer.move_to(later)
    await s.coord._async_backup_reserve_step(later)  # no SoC: still waiting
    assert s.hub.writes == []
    assert w.snapshot()["restored_hold_state"] == "waiting"
    s.coord._read_soc_percent = lambda: 90.0
    await s.coord._async_backup_reserve_step(later)
    await s.coord._async_backup_reserve_step(later)
    assert s.hub.writes == [(BACKUP_RESERVE_WRITE_REGISTER, 20)]
    assert w.snapshot()["restored_hold_state"] == "ended"
    assert w.to_dict()["financial_end_today"] == 1
    _assert_safe(s)


async def test_open_outage_gate_keeps_a_restored_hold_with_a_known_soc(setup) -> None:
    """AC-4: gate open, SoC known: the hold is kept and nothing is written."""
    s = setup
    w = s.coord.backup_reserve
    _real_handover(s, None)
    s.coord._outage_gate_open = lambda: True
    before = _budget(s)
    assert s.coord._financial_reserve_handover(NOW) == {}
    await s.coord._async_backup_reserve_step(NOW)
    assert s.hub.writes == []
    assert s.hub.value == RAISED
    assert w.snapshot()["restored_hold_state"] == "kept"
    assert w.to_dict()["financial_end_today"] == 0
    assert _budget(s) == before
    _assert_safe(s)


async def test_a_restored_hold_that_ends_closes_the_hold_gate_window(
    setup, freezer
) -> None:
    """#5409: the restored-hold end clears the comparison window; no reopen."""
    s = setup
    s.coord._hold_gate_open = ("2026-01-01", datetime(2099, 1, 1, tzinfo=UTC))
    with _plan_less(s, anchor=NOW - timedelta(hours=10)):
        await _rounds(s, freezer, [0, 15])
        assert s.coord._hold_gate_open is not None  # renewed, still running
        await _rounds(s, freezer, [12 * 60 + 1])
    ends = [d for d in s.coord._reserve_decisions if d["kind"] == "financial_hold_end"]
    assert [d["reason"] for d in ends] == ["restored_hold_ended"]
    assert s.coord._hold_gate_open is None


async def test_a_restored_hold_adds_no_hold_gate_decision_and_stays_closed(
    setup, freezer
) -> None:
    """#5409: with the option on, restoration skips the gate sites entirely."""
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
        HoldGateComparisonStore,
    )

    s = setup
    store = HoldGateComparisonStore.__new__(HoldGateComparisonStore)
    store._store = None
    store.days = {}
    store.schedule_save = lambda: None
    s.coord.hold_gate_comparison_store = store
    s.coord.config = replace(s.coord.config, hold_value_cumulative=True)
    assert s.coord._hold_gate_open is None
    with _plan_less(s, anchor=NOW - timedelta(hours=10)):
        await _rounds(s, freezer, [0, 15, 30])
        assert s.coord._hold_gate_open is None  # still restored, never reopened
        assert store.days == {}  # no decision recorded for the restored hold
        await _rounds(s, freezer, [12 * 60 + 1])
    ends = [d for d in s.coord._reserve_decisions if d["kind"] == "financial_hold_end"]
    assert [d["reason"] for d in ends] == ["restored_hold_ended"]
    assert s.coord._hold_gate_open is None
    assert store.days == {}


async def test_a_restored_hold_with_a_plan_skips_the_hold_gate_sites(setup) -> None:
    """#5409: real handover with a plan on a restored hold records no decision."""
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
        HoldGateComparisonStore,
    )

    s = setup
    store = HoldGateComparisonStore.__new__(HoldGateComparisonStore)
    store._store = None
    store.days = {}
    store.schedule_save = lambda: None
    s.coord.hold_gate_comparison_store = store
    s.coord.config = replace(s.coord.config, hold_value_cumulative=True)
    anchor = NOW - timedelta(hours=1)
    s.coord.runtime_store.set_section(
        "backup_reserve", {**_saved(s), "financial_anchor": anchor.isoformat()}
    )
    coord_mod._restore_backup_reserve(s.coord)
    assert s.coord._financial_anchor_restored
    _real_handover(s, None)
    with (
        patch.object(coord_mod, "lp_series_rows", lambda *a, **k: [_ROW]),
        _patched_target(lambda *a: (float(RAISED), NOW + timedelta(hours=8))),
    ):
        out = s.coord._financial_reserve_handover(NOW)
    assert out.get("financial_target") == float(RAISED)  # the hold carries on
    assert store.days == {}
    assert s.coord._hold_gate_open is None


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
