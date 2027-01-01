"""The boiler plan-error section: one bounded record per settled day (shadow)."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.coordinator import _boiler_day_settlement
from custom_components.alpha_ems_manager.ems_runtime.boiler_plan_error import (
    BANDS,
    MAX_DAYS,
    BoilerPlanErrorStore,
    build_day_record,
)

DAY = date(2026, 12, 20)


def _record(**kw):
    base = {
        "interval_count": 96,
        "role_kwh": {"boiler": [0.5] * 96},
        "boiler_planned_kwh": [0.25] * 96,
        "boiler_components": None,
        "boiler_temp_c": [50.0] * 96,
    }
    return SimpleNamespace(**{**base, **kw})


def test_bands_hold_aggregates_of_the_difference() -> None:
    rec = build_day_record(DAY, [0.25] * 96, [0.5] * 96, [50.0] * 96, 96)
    assert rec is not None and rec["day"] == "2026-12-20"
    assert len(rec["bands"]) == BANDS
    for band in rec["bands"]:
        assert band["n"] == 24
        assert band["delta_kwh"] == pytest.approx(6.0)
        assert band["temp_mean_c"] == 50.0


def test_uncovered_band_is_none_not_zero_and_empty_day_is_no_record() -> None:
    planned: list[float | None] = [0.25] * 96
    for i in range(24):
        planned[i] = None
    rec = build_day_record(DAY, planned, [0.5] * 96, None, 96)
    assert rec["bands"][0]["delta_kwh"] is None
    assert rec["bands"][0]["temp_mean_c"] is None
    assert rec["bands"][1]["delta_kwh"] == pytest.approx(6.0)
    assert build_day_record(DAY, None, [0.5] * 96, None, 96) is None
    assert build_day_record(DAY, [0.1] * 92, [0.1] * 92, None, 0) is None


@pytest.mark.parametrize("quarters", [92, 100])
def test_dst_days_fill_every_quarter_once(quarters: int) -> None:
    rec = build_day_record(DAY, [0.1] * quarters, [0.2] * quarters, None, quarters)
    assert sum(b["n"] for b in rec["bands"]) == quarters


async def test_round_trip_cap_and_removal(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    store = BoilerPlanErrorStore(hass, "e1")
    for i in range(MAX_DAYS + 5):
        store.record_day(
            build_day_record(DAY + timedelta(days=i), [0.1] * 96, [0.2] * 96, None, 96)
        )
    assert len(store.days) == MAX_DAYS
    assert min(store.days) == (DAY + timedelta(days=5)).isoformat()
    # a second settlement of the same day replaces, never adds
    store.record_day(
        build_day_record(DAY + timedelta(days=9), [0.1] * 96, [0.9] * 96, None, 96)
    )
    assert len(store.days) == MAX_DAYS
    await store.async_flush()
    key = "alpha_ems_manager.e1.boiler_plan_error"
    assert len(hass_storage[key]["data"]["days"]) == MAX_DAYS

    again = BoilerPlanErrorStore(hass, "e1")
    await again.async_load()
    assert again.days == store.days

    await again.async_remove()
    assert key not in hass_storage and again.days == {}


async def test_unreadable_document_loads_empty(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    hass_storage["alpha_ems_manager.e2.boiler_plan_error"] = {
        "version": 1,
        "key": "alpha_ems_manager.e2.boiler_plan_error",
        "data": {"days": {"bad": 1, "2026-12-01": {"bands": "x"}}},
    }
    store = BoilerPlanErrorStore(hass, "e2")
    await store.async_load()
    assert store.days == {}


def test_settlement_point_adds_one_record_per_day() -> None:
    store = SimpleNamespace(
        days={}, record_day=lambda r: store.days.update({r["day"]: r})
    )
    coord = SimpleNamespace(
        boiler_plan_error_store=store,
        _prices_for_day=lambda day, n: ([0.2] * n, None),
    )
    result = _boiler_day_settlement(coord, _record(), DAY)
    assert result["coverage"] == 1.0
    _boiler_day_settlement(coord, _record(), DAY)
    assert list(store.days) == [DAY.isoformat()]
    # an unsettled day adds nothing
    _boiler_day_settlement(
        coord, _record(boiler_planned_kwh=None), DAY + timedelta(days=1)
    )
    assert len(store.days) == 1


def test_a_failing_store_never_breaks_the_settlement() -> None:
    def boom(_r):
        raise RuntimeError("x")

    coord = SimpleNamespace(
        boiler_plan_error_store=SimpleNamespace(record_day=boom),
        _prices_for_day=lambda day, n: ([0.2] * n, None),
    )
    assert _boiler_day_settlement(coord, _record(), DAY)["coverage"] == 1.0


async def test_entry_wiring_and_removal(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    from custom_components.alpha_ems_manager import async_remove_entry

    coord = setup_integration.runtime_data
    assert isinstance(coord.boiler_plan_error_store, BoilerPlanErrorStore)
    coord.boiler_plan_error_store.record_day(
        build_day_record(DAY, [0.1] * 96, [0.2] * 96, None, 96)
    )
    await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    key = f"alpha_ems_manager.{setup_integration.entry_id}.boiler_plan_error"
    assert key in hass_storage
    await async_remove_entry(hass, setup_integration)
    assert key not in hass_storage
