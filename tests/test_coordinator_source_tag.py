"""Source tag on day records: fingerprint, device sharing, cache and hand-over."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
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


def test_quarter_handover_passes_cached_tag() -> None:
    src = Path(coord_mod.__file__).read_text(encoding="utf-8")
    assert "source_tag=self._source_tag" in src


def test_record_without_tag_is_none() -> None:
    assert DayRecord(day=date(2026, 1, 1), tz_key="UTC").source_tag is None
