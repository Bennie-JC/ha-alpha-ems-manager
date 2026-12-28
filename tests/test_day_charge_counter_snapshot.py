"""Day-start charge-counter snapshots (#4796): the real ``_sample`` and the store."""

from __future__ import annotations

import math
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.storage import (
    MAX_DAY_CHARGE_COUNTERS,
    LearningStore,
    sanitise_day_charge_counters,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .start_cooldown_helpers import _coordinator
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


async def test_sample_records_the_first_reading_of_each_local_day(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    cursor = coordinator.battery_flow_meter._charge._cursor
    start = cursor.replace(hour=1, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    coordinator.store.day_charge_counters = {}
    reading = {"kwh": 1234.5}
    monkeypatch.setattr(
        coordinator, "read_battery_charge_counter_kwh", lambda: reading["kwh"]
    )

    coordinator._sample(start)
    day = start.date().isoformat()
    assert coordinator.store.day_charge_counters == {day: 1234.5}

    reading["kwh"] = 1240.0  # a later sample of the same day never overwrites
    coordinator._sample(start + timedelta(minutes=5))
    assert coordinator.store.day_charge_counters == {day: 1234.5}

    # a missing counter stores nothing for a new day
    reading["kwh"] = None
    coordinator._sample(start + timedelta(days=1))
    assert coordinator.store.day_charge_counters == {day: 1234.5}

    # only the newest MAX_DAY_CHARGE_COUNTERS days are kept
    reading["kwh"] = 1300.0
    for n in range(1, MAX_DAY_CHARGE_COUNTERS + 3):
        coordinator._sample(start + timedelta(days=n))
    kept = coordinator.store.day_charge_counters
    assert len(kept) == MAX_DAY_CHARGE_COUNTERS
    assert day not in kept
    last = (start + timedelta(days=MAX_DAY_CHARGE_COUNTERS + 2)).date().isoformat()
    assert last in kept


def test_sanitiser_drops_corrupt_entries_and_trims() -> None:
    assert sanitise_day_charge_counters(None) == {}
    assert sanitise_day_charge_counters([1]) == {}
    raw = {
        "2026-12-20": 1.0,
        "not-a-date": 2.0,
        "2026-12-21": True,
        "2026-12-22": math.nan,
        "2026-12-23": "5",
        "2026-12-24": 4,
        "2026-12-25": 5.5,
        "2026-12-26": 6.5,
        "2026-12-27": 7.5,
    }
    assert sanitise_day_charge_counters(raw) == {
        "2026-12-24": 4.0,
        "2026-12-25": 5.5,
        "2026-12-26": 6.5,
        "2026-12-27": 7.5,
    }


async def test_learning_store_round_trips_the_snapshots(hass) -> None:
    store = LearningStore(hass, "entry")
    assert "day_charge_counters" not in store.to_dict()
    store.day_charge_counters = {"2026-12-27": 100.0, "2026-12-28": 112.8}
    payload = store.to_dict()
    assert payload["day_charge_counters"] == {"2026-12-27": 100.0, "2026-12-28": 112.8}

    reloaded = LearningStore(hass, "entry")
    reloaded._store.async_load = AsyncMock(return_value=payload)
    await reloaded.async_load("UTC")
    assert reloaded.day_charge_counters == store.day_charge_counters

    corrupt = LearningStore(hass, "entry")
    corrupt._store.async_load = AsyncMock(
        return_value={**payload, "day_charge_counters": "junk"}
    )
    await corrupt.async_load("UTC")
    assert corrupt.day_charge_counters == {}
