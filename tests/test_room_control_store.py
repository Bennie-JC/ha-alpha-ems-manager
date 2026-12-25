"""RoomControlStore: restart round trip, corrupt or failing reads, wiring."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.alpha_ems_manager.ems.execution.room_block import (
    RoomBlockState,
    is_blocked,
    set_central,
    set_override,
    set_permanent_off,
)
from custom_components.alpha_ems_manager.ems_store import RoomControlStore

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)


def _store(disk: dict):
    """A RoomControlStore whose Store keeps data in ``disk``."""
    fake = MagicMock()

    async def _save(data):
        disk["data"] = data

    async def _load():
        return disk.get("data")

    fake.async_save = AsyncMock(side_effect=_save)
    fake.async_load = AsyncMock(side_effect=_load)
    with patch("custom_components.alpha_ems_manager.ems_store.Store") as cls:
        cls.return_value = fake
        store = RoomControlStore(MagicMock(), "entry")
    return store, fake, cls


def test_state_survives_simulated_restart_including_central():
    disk: dict = {}
    state = set_override(RoomBlockState(), "a", NOW, timedelta(hours=1))
    state = set_central(set_permanent_off(state, "b"), False)
    first, _, _ = _store(disk)
    asyncio.run(first.async_save(state))
    second, _, _ = _store(disk)  # a new instance, as after a restart
    loaded = asyncio.run(second.async_load())
    assert loaded == state
    assert loaded.central_on is False
    assert is_blocked(set_central(loaded, True), "b", NOW + timedelta(days=9))


def test_missing_store_gives_empty_state():
    store, _, _ = _store({})
    assert asyncio.run(store.async_load()) == RoomBlockState()


def test_corrupt_store_gives_empty_state():
    store, _, _ = _store({"data": ["garbage", 1]})
    assert asyncio.run(store.async_load()) == RoomBlockState()


def test_failed_read_gives_empty_state_and_warning(caplog):
    store, fake, _ = _store({})
    fake.async_load = AsyncMock(side_effect=OSError("disk"))
    assert asyncio.run(store.async_load()) == RoomBlockState()
    assert "Room control store could not be read" in caplog.text


def test_storage_key_is_per_entry_and_version_one():
    _, _, cls = _store({})
    _, version, key = cls.call_args.args
    assert version == 1
    assert key.endswith(".entry.room_control")
