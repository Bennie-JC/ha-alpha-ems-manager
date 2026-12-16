"""Source tag on day records: fingerprint, device sharing, cache and hand-over."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.quarter import QuarterResult
from custom_components.alpha_ems_manager.storage import DayRecord, LearningStore

GRID, PV, LOAD = "sensor.g", "sensor.p", "sensor.l"


def _make(grid=GRID, pv=PV, load=LOAD, devices=None):
    coord = object.__new__(AlphaEmsCoordinator)
    coord.hass = MagicMock()
    coord.config = SimpleNamespace(
        grid_power_entity=grid, pv_power_entity=pv, house_load_entity=load
    )
    coord._devices = devices or {}
    return coord


def _registry(coord):
    registry = MagicMock()
    registry.async_get.side_effect = lambda eid: (
        SimpleNamespace(device_id=coord._devices[eid])
        if coord._devices.get(eid)
        else None
    )
    return registry


def _tag(coord):
    with patch.object(coord_mod.er, "async_get", return_value=_registry(coord)):
        return coord._compute_source_tag()


def test_same_entities_same_fingerprint_and_ids_not_stored() -> None:
    a, b = _tag(_make()), _tag(_make())
    assert a["fingerprint"] == b["fingerprint"]
    assert GRID not in str(a)


def test_changing_any_entity_changes_fingerprint() -> None:
    base = _tag(_make())["fingerprint"]
    assert _tag(_make(grid="sensor.g2"))["fingerprint"] != base
    assert _tag(_make(pv="sensor.p2"))["fingerprint"] != base
    assert _tag(_make(load="sensor.l2"))["fingerprint"] != base


def test_single_device_true_false_and_unknown() -> None:
    one = {GRID: "d1", PV: "d1", LOAD: "d1"}
    two = {GRID: "d1", PV: "d2", LOAD: "d1"}
    assert _tag(_make(devices=one))["single_device"] is True
    assert _tag(_make(devices=two))["single_device"] is False
    assert _tag(_make(devices={GRID: "d1", PV: "d1"}))["single_device"] is None
    assert _tag(_make())["single_device"] is None


def test_missing_entity_gives_none() -> None:
    assert _tag(_make(grid=None)) is None
    assert _tag(_make(pv="")) is None
    assert _tag(_make(load=None)) is None


def test_registry_error_gives_unknown_device() -> None:
    coord = _make()
    with patch.object(coord_mod.er, "async_get", side_effect=RuntimeError):
        assert coord._compute_source_tag()["single_device"] is None


def test_lookup_only_on_refresh_and_new_record_tag_follows_options() -> None:
    coord = _make(devices={GRID: "d1", PV: "d1", LOAD: "d1"})
    coord.store = LearningStore.__new__(LearningStore)
    coord.store.days = {}
    coord.store.prune = lambda reference: 0
    tz = ZoneInfo("Europe/Amsterdam")
    with patch.object(
        coord_mod.er, "async_get", return_value=_registry(coord)
    ) as lookup:
        coord.refresh_source_tag()
        assert lookup.call_count == 1
        first = coord._source_tag
        for day in (date(2026, 1, 1), date(2026, 1, 1)):
            coord.store.get_or_create(day, tz, source_tag=coord._source_tag)
        assert lookup.call_count == 1  # never per quarter
        coord.config.pv_power_entity = "sensor.other"
        coord.refresh_source_tag()
        assert lookup.call_count == 2
    second = coord._source_tag
    assert second != first
    old = coord.store.get_or_create(date(2026, 1, 1), tz, source_tag=second)
    new = coord.store.get_or_create(date(2026, 1, 2), tz, source_tag=second)
    assert old.source_tag == first
    assert new.source_tag == second


def test_record_without_tag_is_none() -> None:
    assert DayRecord(day=date(2026, 1, 1), tz_key="UTC").source_tag is None


def _quarter(day: date, slot: int = 40):
    from datetime import UTC, datetime

    return QuarterResult(
        start_utc=datetime(day.year, day.month, day.day, 12, tzinfo=UTC),
        day=day,
        slot=slot,
        energy_kwh=0.2,
        coverage=1.0,
    )


@pytest.mark.usefixtures("setup_integration")
async def test_setup_computes_the_tag_and_ingest_hands_it_over(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Through the real coordinator: ``__init__`` tags, ``_ingest`` passes it on."""
    coordinator = setup_integration.runtime_data
    assert coordinator._source_tag == coordinator._compute_source_tag()
    with patch.object(
        AlphaEmsCoordinator, "refresh_source_tag", autospec=True
    ) as at_setup:
        AlphaEmsCoordinator(hass, setup_integration)
    assert at_setup.call_count == 1

    tag = {"fingerprint": "feedface0000", "single_device": True}
    coordinator._source_tag = tag
    day = date(2031, 3, 5)
    seen: list[dict | None] = []
    real = coordinator.store.get_or_create

    def spy(d, tz, **kwargs):
        seen.append(kwargs.get("source_tag"))
        return real(d, tz, **kwargs)

    with patch.object(coordinator.store, "get_or_create", side_effect=spy):
        coordinator._ingest([_quarter(day)], [])
    assert seen == [tag]
    assert coordinator.store.days[day].source_tag == tag

    # An options change: a new tag reaches a new day; the existing day keeps its own.
    new_tag = {"fingerprint": "0123456789ab", "single_device": False}
    coordinator._source_tag = new_tag
    next_day = date(2031, 3, 6)
    coordinator._ingest([_quarter(day, 41), _quarter(next_day)], [])
    assert coordinator.store.days[day].source_tag == tag
    assert coordinator.store.days[next_day].source_tag == new_tag
