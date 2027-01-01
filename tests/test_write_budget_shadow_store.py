"""WriteBudgetShadowStore: persistence of the shadow day records (#5631)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems_write_budget_shadow_store import (
    WriteBudgetShadowStore,
)

from .ems.integration.conftest import requires_solver
from .test_hold_not_executed import (  # noqa: F401
    START,
    _fresh_writer,
    _plain_rows,
    _step,
    env,
)
from .test_write_budget_shadow_wiring import SITES, _arm

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.write_budget_shadow"


def _rec(n: int = 0) -> dict[str, Any]:
    return {"start": f"2026-03-01T0{n}:00:00+00:00", "outcome": "skipped"}


async def test_round_trip_after_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = WriteBudgetShadowStore(hass, ENTRY)
    await store.async_load()
    store.days["2026-03-01"] = [_rec(1), _rec(2)]
    await store.async_flush()
    assert KEY in hass_storage
    reloaded = WriteBudgetShadowStore(hass, ENTRY)
    await reloaded.async_load()
    assert reloaded.days == {"2026-03-01": [_rec(1), _rec(2)]}


async def test_only_the_last_seven_days_are_kept(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = WriteBudgetShadowStore(hass, ENTRY)
    for d in range(1, 11):
        store.days[f"2026-03-{d:02d}"] = [_rec()]
    await store.async_flush()
    assert sorted(hass_storage[KEY]["data"]["days"]) == [
        f"2026-03-{d:02d}" for d in range(4, 11)
    ]
    reloaded = WriteBudgetShadowStore(hass, ENTRY)
    await reloaded.async_load()
    assert len(reloaded.days) == 7


@pytest.mark.parametrize(
    "stored",
    [
        {"version": 1, "key": KEY, "data": "garbage"},
        {"version": 1, "key": KEY, "data": {"days": ["x"]}},
        {"version": 1, "key": KEY, "data": {"days": {"d": "x", "e": [1, _rec()]}}},
        {"version": 0, "key": KEY, "data": {"days": {"d": [_rec()]}}},
    ],
)
async def test_bad_or_older_schema_loads_without_raising(
    hass: HomeAssistant, hass_storage: dict[str, Any], stored: dict[str, Any]
) -> None:
    hass_storage[KEY] = stored
    store = WriteBudgetShadowStore(hass, ENTRY)
    await store.async_load()
    assert all(isinstance(r, dict) for v in store.days.values() for r in v)
    if stored["version"] == 0:
        assert store.days == {}


async def test_remove_deletes_the_file(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = WriteBudgetShadowStore(hass, ENTRY)
    store.days["2026-03-01"] = [_rec()]
    await store.async_flush()
    assert KEY in hass_storage
    await store.async_remove()
    assert KEY not in hass_storage and store.days == {}


async def test_ten_decisions_are_one_delayed_save() -> None:
    store = WriteBudgetShadowStore.__new__(WriteBudgetShadowStore)
    store._store = SimpleNamespace(async_delay_save=MagicMock(), async_save=AsyncMock())
    store.days = {}
    for i in range(10):
        store.days["2026-03-01"] = [_rec()] * (i + 1)
        store.schedule_save()
    assert store._store.async_delay_save.call_count == 10
    assert all(c.args[1] == 60 for c in store._store.async_delay_save.call_args_list)
    store._store.async_save.assert_not_awaited()
    await store.async_flush()
    store._store.async_save.assert_awaited_once()


def test_write_site_allow_list_names_the_store() -> None:
    from .test_ems_write_sites import STORE_MODULES

    assert "ems_write_budget_shadow_store.py" in STORE_MODULES


def _shutdown_coord(store, shadow) -> SimpleNamespace:
    return SimpleNamespace(
        _cancel_arm_observation=MagicMock(),
        _capture_open_integration=MagicMock(),
        store=SimpleNamespace(async_save_now=AsyncMock()),
        runtime_store=SimpleNamespace(async_flush=AsyncMock()),
        evidence_store=SimpleNamespace(async_flush=AsyncMock()),
        history=SimpleNamespace(async_save_now=AsyncMock()),
        plan_execution_hold_store=None,
        hold_gate_comparison_store=store,
        write_budget_shadow_store=shadow,
    )


async def test_shutdown_flushes_the_store_and_survives_a_failure() -> None:
    hold = SimpleNamespace(async_flush=AsyncMock())
    shadow = SimpleNamespace(async_flush=AsyncMock())
    coord = _shutdown_coord(hold, shadow)
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    shadow.async_flush.assert_awaited_once()

    shadow.async_flush = AsyncMock(side_effect=OSError)
    coord.history.async_save_now.reset_mock()
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    coord.history.async_save_now.assert_awaited_once()

    # A failing hold-gate flush does not stop the new store's flush.
    hold.async_flush = AsyncMock(side_effect=OSError)
    shadow.async_flush = AsyncMock()
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    shadow.async_flush.assert_awaited_once()


class _Mem:
    def __init__(self) -> None:
        self.saves: list[int] = []

    def async_delay_save(self, func, delay) -> None:
        self.saves.append(delay)


def _attach(env) -> WriteBudgetShadowStore:  # noqa: F811
    store = WriteBudgetShadowStore.__new__(WriteBudgetShadowStore)
    store._store = _Mem()
    store.days = {}
    env.coord.write_budget_shadow_store = store
    return store


@requires_solver
async def test_night_plan_and_reserve_writes_equal_with_store_absent(env) -> None:  # noqa: F811
    async def run() -> list:
        out = []
        for site in SITES:
            _arm(env, site)
            await _step(env)
            out.append((list(env.writes), _plain_rows(env)))
        return out

    assert env.coord.write_budget_shadow_store is None
    absent = await run()
    store = _attach(env)
    present = await run()
    assert store.days and store._store.saves
    assert present == absent
    assert absent[2][0][0], "the worthy night hold writes the reserve"


@requires_solver
async def test_records_resume_from_the_store_after_restart(env) -> None:  # noqa: F811
    store = _attach(env)
    _arm(env, "skipped")
    await _step(env)
    (day,) = store.days
    kept = list(store.days[day])
    assert kept
    # A restart: the coordinator memory is empty, the store is not.
    env.coord._write_budget_shadow_records.clear()
    env.coord.write_budget_shadow_days.clear()
    _arm(env, "skipped")
    await _step(env)
    assert store.days[day][: len(kept)] == kept
    assert len(store.days[day]) > len(kept)
