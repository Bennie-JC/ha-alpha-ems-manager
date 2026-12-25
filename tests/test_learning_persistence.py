"""Trusted learned knowledge survives a gap, a restart and an upgrade.

One regression suite over every self-learning component (#2308). Per learner:

* gap: the learner's own step runs on unavailable inputs and the trusted value
  is kept (the airco RC model in ``ems_runtime/load_models.py`` is the
  reference pattern);
* restart: the state is saved and reloaded through a fresh store;
* upgrade: a payload of a previous storage layout is loaded by today's code
  and its value comes back unchanged (also with another minor version).

A case a learner fails is a strict xfail whose reason names the problem; it
is never skipped. Every number is synthetic.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_rt
from custom_components.alpha_ems_manager.ems_store import EmsLearnedStore

from .fixtures import learning_persistence_seed as seed

XFAIL: dict[tuple[str, str], str] = {}


def _cases(case: str) -> list[Any]:
    params = []
    for name in seed.LEARNER_IDS:
        reason = XFAIL.get((name, case))
        marks = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
        params.append(pytest.param(name, id=name, marks=marks))
    return params


@pytest.fixture
def learner(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    return seed.learners(monkeypatch)[request.param]


async def _reload(hass: HomeAssistant, state: LearnedState) -> LearnedState:
    store = EmsLearnedStore(hass, seed.ENTRY_ID)
    store.async_save(state)
    await store.async_flush()
    fresh = EmsLearnedStore(hass, seed.ENTRY_ID)
    loaded = await fresh.async_load()
    assert not fresh.read_only
    return loaded


async def test_learned_legionella_energy_survives_save_and_restore(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.const import (
        BOILER_LEGIONELLA_LEARNED_KEY,
    )

    entry = {"kwh": 2.4, "cycles": 3}
    loaded = await _reload(
        hass, LearnedState(extra={BOILER_LEGIONELLA_LEARNED_KEY: entry})
    )
    assert loaded.extra[BOILER_LEGIONELLA_LEARNED_KEY] == entry


def test_every_learner_names_its_module_and_section(monkeypatch) -> None:
    table = seed.learners(monkeypatch)
    assert set(table) == set(seed.LEARNER_IDS)
    for item in table.values():
        assert item.module.endswith(".py")
        assert item.section


@pytest.mark.parametrize("learner", _cases("gap"), indirect=True)
async def test_gap_keeps_trusted_value(learner: seed.Learner) -> None:
    values = learner.gap_values or learner.values
    state = learner.trusted()
    trusted = values(state)
    assert all(v is not None for v in _flat(trusted)), "seed holds no trusted value"
    after = await learner.gap(state)
    assert values(after) == trusted


async def test_round_trip_gap_resolves_from_last_trusted(monkeypatch) -> None:
    """After a gap the planner still gets the trusted value, source last_trusted."""
    from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
        SOURCE_LAST_TRUSTED,
    )

    state = seed.trusted_battery_state()
    after = await seed.battery_gap(state, monkeypatch)
    # The learned round trip survives the empty round ...
    assert after.battery["round_trip"] == 0.85
    # ... and, with no windows to vouch for it, the resolver still falls back
    # on the stored last-trusted value.
    resolved = seed.resolved_round_trip(after)
    assert resolved.source == SOURCE_LAST_TRUSTED
    assert resolved.value_pct == 85.0


@pytest.mark.parametrize("learner", _cases("restart"), indirect=True)
async def test_restart_reloads_equal_value(
    hass: HomeAssistant, hass_storage: dict[str, Any], learner: seed.Learner
) -> None:
    state = learner.trusted()
    loaded = await _reload(hass, state)
    assert learner.values(loaded) == learner.values(state)
    assert loaded.to_dict() == state.to_dict()
    assert hass_storage[seed.ems_key()]["data"] == state.to_dict()


@pytest.mark.parametrize("learner", _cases("upgrade"), indirect=True)
async def test_previous_layout_is_migrated_unchanged(
    hass: HomeAssistant, hass_storage: dict[str, Any], learner: seed.Learner
) -> None:
    hass_storage[seed.ems_key()] = seed.envelope(learner.previous_layout())
    store = EmsLearnedStore(hass, seed.ENTRY_ID)
    loaded = await store.async_load()
    assert not store.read_only
    assert loaded.version == 3
    assert learner.values(loaded) == learner.previous_values()


@pytest.mark.parametrize("learner", _cases("upgrade_minor"), indirect=True)
async def test_previous_minor_version_is_migrated_unchanged(
    hass: HomeAssistant, hass_storage: dict[str, Any], learner: seed.Learner
) -> None:
    hass_storage[seed.ems_key()] = seed.envelope(learner.previous_layout(), minor=0)
    store = EmsLearnedStore(hass, seed.ENTRY_ID)
    loaded = await store.async_load()
    assert not store.read_only
    assert learner.values(loaded) == learner.previous_values()


async def test_battery_restart_restores_the_estimate(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The coordinator rebuilds ``learned_battery`` from the reloaded section."""
    from types import SimpleNamespace

    loaded = await _reload(hass, seed.trusted_battery_state())
    coord = SimpleNamespace(ems_learned=loaded, learned_battery=None)
    learned_rt.restore_learned_battery(coord)
    assert coord.learned_battery == seed.TRUSTED_BATTERY


def _flat(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [x for v in value.values() for x in _flat(v)]
    if isinstance(value, (tuple, list)):
        return [x for v in value for x in _flat(v)]
    return [value]
