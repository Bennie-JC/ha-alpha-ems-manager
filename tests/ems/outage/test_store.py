"""Outage configuration store: round trip, safe empty load, write guard."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.outage.const import (
    ACTION_OFF,
    PRIORITY_P0,
    PRIORITY_P1,
)
from custom_components.alpha_ems_manager.ems.outage.policy_schema import (
    KIND_AREA,
    KIND_DEVICE,
    OutagePolicy,
    PolicyError,
    TargetPolicy,
)
from custom_components.alpha_ems_manager.ems.outage.store import (
    OUTAGE_STORAGE_KEY,
    OUTAGE_STORAGE_VERSION,
    OutageConfigStore,
)

ENTRY = "abc"
KEY = OUTAGE_STORAGE_KEY.format(entry_id=ENTRY)


def _policy() -> OutagePolicy:
    return OutagePolicy(
        targets=(
            TargetPolicy("kitchen", KIND_AREA, PRIORITY_P1, frozenset({ACTION_OFF})),
            TargetPolicy("fridge", KIND_DEVICE, PRIORITY_P0),
        )
    )


def _good_payload() -> dict[str, Any]:
    return {
        "version": 1,
        "policy": {
            "balance_profile": "intelligent",
            "targets": [
                {
                    "target_id": "kitchen",
                    "kind": "area",
                    "priority": PRIORITY_P1,
                    "allowed_actions": [ACTION_OFF],
                    "essential_control": False,
                }
            ],
        },
    }


def _seed(hass_storage: dict, data: Any, version: int = OUTAGE_STORAGE_VERSION):
    hass_storage[KEY] = {
        "version": version,
        "minor_version": 1,
        "key": KEY,
        "data": data,
    }


async def test_missing_file_is_empty_without_flag(hass: HomeAssistant) -> None:
    store = OutageConfigStore(hass, ENTRY)
    assert await store.async_load() == OutagePolicy()
    assert store.load_failed is False


async def test_save_then_load_after_restart(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    await OutageConfigStore(hass, ENTRY).async_save(_policy())
    assert KEY in hass_storage
    restarted = OutageConfigStore(hass, ENTRY)
    assert await restarted.async_load() == _policy()
    assert restarted.load_failed is False


async def test_good_payload_loads(hass: HomeAssistant, hass_storage: dict) -> None:
    _seed(hass_storage, _good_payload())
    policy = await OutageConfigStore(hass, ENTRY).async_load()
    assert [t.target_id for t in policy.targets] == ["kitchen"]


def _unknown_envelope() -> dict[str, Any]:
    d = _good_payload()
    d["extra"] = 1
    return d


def _unknown_policy_key() -> dict[str, Any]:
    d = _good_payload()
    d["policy"]["extra"] = 1
    return d


def _unknown_target_key() -> dict[str, Any]:
    d = _good_payload()
    d["policy"]["targets"][0]["extra"] = 1
    return d


def _wrong_inner_version() -> dict[str, Any]:
    d = _good_payload()
    d["version"] = 99
    return d


def _invalid_policy() -> dict[str, Any]:
    d = _good_payload()
    d["policy"]["targets"][0]["priority"] = "P9"
    return d


@pytest.mark.parametrize(
    "data",
    [
        "garbage",
        ["list"],
        {},
        {"version": 1},
        _unknown_envelope(),
        _unknown_policy_key(),
        _unknown_target_key(),
        _wrong_inner_version(),
        _invalid_policy(),
    ],
)
async def test_bad_content_loads_empty_and_flags(
    hass: HomeAssistant, hass_storage: dict, data: Any
) -> None:
    _seed(hass_storage, data)
    store = OutageConfigStore(hass, ENTRY)
    policy = await store.async_load()
    assert policy == OutagePolicy()
    assert policy.targets == ()
    assert store.load_failed is True


async def test_unknown_storage_version_loads_empty(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    _seed(hass_storage, _good_payload(), version=99)
    store = OutageConfigStore(hass, ENTRY)
    assert await store.async_load() == OutagePolicy()
    assert store.load_failed is True


async def test_corrupt_json_loads_empty(hass: HomeAssistant, monkeypatch) -> None:
    store = OutageConfigStore(hass, ENTRY)

    async def boom() -> Any:
        raise ValueError("bad json")

    monkeypatch.setattr(store._store, "async_load", boom)
    assert await store.async_load() == OutagePolicy()
    assert store.load_failed is True


async def test_flag_resets_after_good_load(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    _seed(hass_storage, "garbage")
    store = OutageConfigStore(hass, ENTRY)
    await store.async_load()
    assert store.load_failed is True
    _seed(hass_storage, _good_payload())
    hass_storage.pop(KEY)
    await store.async_save(_policy())
    store._store._data = None
    await store.async_load()
    assert store.load_failed is False


async def test_save_rejects_invalid_policy(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    bad = OutagePolicy(targets=(TargetPolicy("x", KIND_AREA, "P9"),))
    with pytest.raises(PolicyError):
        await OutageConfigStore(hass, ENTRY).async_save(bad)
    assert KEY not in hass_storage
