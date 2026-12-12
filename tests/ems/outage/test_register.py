"""Recovery register: persistence through the store, first-entry-wins, removal."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.outage.policy_schema import OutagePolicy
from custom_components.alpha_ems_manager.ems.outage.register import (
    OutageRegister,
    RegisterEntry,
)
from custom_components.alpha_ems_manager.ems.outage.store import (
    OUTAGE_STORAGE_KEY,
    OutageConfigStore,
)

KEY = OUTAGE_STORAGE_KEY.format(entry_id="abc")


def _entry(device_id: str = "boiler1", kind: str = "boiler", **kw) -> RegisterEntry:
    return RegisterEntry(device_id, kind, kw.pop("prev", "on"), 1000.0, **kw)


async def test_survives_restart(hass: HomeAssistant, hass_storage: dict) -> None:
    reg = OutageRegister(OutageConfigStore(hass, "abc"))
    assert await reg.add(_entry("a", "compressor", min_off_seconds=600))
    assert await reg.add(_entry("b", "generic", prev=42))
    assert KEY in hass_storage
    again = OutageRegister(OutageConfigStore(hass, "abc"))
    await again.async_load()
    assert again.entries() == reg.entries()
    assert again.get("a").min_off_seconds == 600


async def test_remove_persists_and_unknown_is_false(hass: HomeAssistant) -> None:
    reg = OutageRegister(OutageConfigStore(hass, "abc"))
    await reg.add(_entry("a"))
    assert await reg.remove("a")
    assert not await reg.remove("a")
    again = OutageRegister(OutageConfigStore(hass, "abc"))
    await again.async_load()
    assert len(again) == 0


async def test_second_add_keeps_first_previous_state(hass: HomeAssistant) -> None:
    reg = OutageRegister(OutageConfigStore(hass, "abc"))
    assert await reg.add(_entry("a", prev="on"))
    assert not await reg.add(_entry("a", prev="off"))
    assert reg.get("a").previous_state == "on"


async def test_register_and_policy_do_not_overwrite_each_other(
    hass: HomeAssistant,
) -> None:
    store = OutageConfigStore(hass, "abc")
    reg = OutageRegister(store)
    await reg.add(_entry("a"))
    await store.async_save(OutagePolicy())
    assert len(await store.async_load_register()) == 1
    await store.async_save_register([])
    assert await store.async_load() == OutagePolicy()
    assert store.load_failed is False


async def test_invalid_rows_are_skipped_and_counted(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    good = _entry("a").to_dict()
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {
            "version": 1,
            "policy": {"balance_profile": "intelligent", "targets": []},
            "register": [good, {"device_id": "x"}, "junk"],
        },
    }
    reg = OutageRegister(OutageConfigStore(hass, "abc"))
    await reg.async_load()
    assert [e.device_id for e in reg.entries()] == ["a"]
    assert reg.skipped_rows == 1


@pytest.mark.parametrize(
    "stored",
    [
        "not a mapping",
        {"version": 99, "policy": {}, "register": []},
        {"version": 1, "policy": {}, "register": "junk"},
    ],
)
async def test_corrupt_storage_loads_empty_with_flag(
    hass: HomeAssistant, hass_storage: dict, stored: object
) -> None:
    hass_storage[KEY] = {"version": 1, "minor_version": 1, "key": KEY, "data": stored}
    reg = OutageRegister(OutageConfigStore(hass, "abc"))
    await reg.async_load()
    assert reg.entries() == ()
    assert reg.corrupt is True


async def test_missing_or_good_storage_is_not_corrupt(hass: HomeAssistant) -> None:
    reg = OutageRegister(OutageConfigStore(hass, "abc"))
    await reg.async_load()
    assert reg.corrupt is False
    await reg.add(_entry("a"))
    again = OutageRegister(OutageConfigStore(hass, "abc"))
    await again.async_load()
    assert again.corrupt is False
    assert len(again) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"device_id": ""},
        {"device_kind": "toaster"},
        {"min_off_seconds": -1},
        {"min_off_seconds": 1.5},
        {"min_off_seconds": True},
    ],
)
def test_entry_validation(kwargs: dict) -> None:
    base = {"device_id": "a", "device_kind": "generic", "previous_state": 1}
    with pytest.raises(ValueError, match=r"device_id|device_kind|min_off"):
        RegisterEntry(changed_at=0.0, **{**base, **kwargs})
