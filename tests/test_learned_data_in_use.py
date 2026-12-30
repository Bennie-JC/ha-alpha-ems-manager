"""After upgrade and restart the optimizer inputs use the seeded learned values.

Storage alone is not proof (``test_learned_data_upgrade.py``): the values must
reach the optimizer. The seeds come from ``tests/fixtures/learned_seed.py``;
the load, PV and battery sections are replaced by values that differ clearly
from the defaults (the shared seed's load counts sit below the learned-load
minimum of 8 samples and its PV section has no correction factors, so those
would legitimately fall back to legacy). Readers asserted through:
``ems_runner.snapshot_from_refresh`` (``_load_series``, ``_pv_series``,
``battery_round_trip_learned``), ``ems_bridge.effective_round_trip_percent``
and ``diagnostics._device_demand_report`` (the only reader of the per-device
demand entry).
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import async_migrate_entry, ems_runner
from custom_components.alpha_ems_manager.const import (
    EMS_STORAGE_KEY,
)
from custom_components.alpha_ems_manager.diagnostics import _device_demand_report
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    BatteryEstimate,
)
from custom_components.alpha_ems_manager.ems_bridge import (
    build_problem_inputs,
    effective_round_trip_percent,
)
from custom_components.alpha_ems_manager.ems_runtime import load_models

from . import upgrade_fixtures as uf
from .fixtures import learned_seed
from .tariff_fixtures import confirmed_tariffs  # noqa: F401
from .test_ems_shadow_runner import NOW, _view
from .test_learned_data_upgrade import (  # noqa: F401
    RESERVE_STATES,
    _flush,
    _inside_seeded_month,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

ROUND_TRIP = 0.87
LOAD_SCALE = 1.5
PV_FACTOR = 1.2


def _learned_overrides(data: dict[str, Any]) -> None:
    """Replace load, PV and battery of the seeded EMS document in place."""
    data["load"] = {
        "ratio": [LOAD_SCALE] * 48,
        "count": [10] * 48,
        "errors": [0.25, 0.5],
        "resets": 0,
    }
    data["pv"] = {
        "alpha": 0.3,
        "factors": {
            "total": dict.fromkeys(("morning", "midday", "afternoon"), PV_FACTOR)
        },
        "pending": [],
    }
    data["battery"] = dataclasses.asdict(
        BatteryEstimate(
            standby_w=None,
            round_trip=ROUND_TRIP,
            capacity_kwh=None,
            confidence={"round_trip": 0.9},
        )
    )


async def _upgrade_and_restart(hass, hass_storage, builder, reserve, config_data, seed):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = builder(hass, {**config_data})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **RESERVE_STATES[reserve]}
    )
    seeds = None
    if seed:
        seeds = learned_seed.seed_learned(hass_storage, entry.entry_id)
        _learned_overrides(
            hass_storage[EMS_STORAGE_KEY.format(entry_id=entry.entry_id)]["data"]
        )
    assert await async_migrate_entry(hass, entry) is True
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _flush(hass, entry)
    assert await hass.config_entries.async_setup(entry.entry_id)  # the restart
    await hass.async_block_till_done()
    return entry, seeds


def _inputs(coordinator):
    """Snapshot, the legacy baseline and the sources via the runner path."""
    view = _view()
    sources: dict[str, str] = {}
    snap = ems_runner.snapshot_from_refresh(coordinator, NOW, view, sources)
    plain = SimpleNamespace(config=coordinator.config)
    legacy = ems_runner.snapshot_from_refresh(plain, NOW, view)
    return snap, legacy, sources


@pytest.mark.parametrize("reserve", list(RESERVE_STATES))
@pytest.mark.parametrize("builder", [uf.beta63_entry, uf.beta64_entry])
async def test_load_pv_and_device_demand_come_from_the_seeds(
    hass: HomeAssistant, hass_storage, builder, reserve, config_data, source_entities
) -> None:
    entry, seeds = await _upgrade_and_restart(
        hass, hass_storage, builder, reserve, config_data, True
    )
    coordinator = entry.runtime_data
    snap, legacy, sources = _inputs(coordinator)

    assert sources == {
        "load": ems_runner.LOAD_SOURCE_LEARNED,
        "pv": ems_runner.PV_SOURCE_CORRECTED,
    }
    # Values, not only sources: the seeded scale / correction factor applied.
    assert legacy.load_forecast is not None and legacy.pv_forecast is not None
    assert snap.load_forecast.p50 == pytest.approx(
        [v * LOAD_SCALE for v in legacy.load_forecast.p50]
    )
    assert snap.pv_forecast.p50 == pytest.approx(
        [v * PV_FACTOR for v in legacy.pv_forecast.p50]
    )
    assert snap.load_forecast.p50 != pytest.approx(legacy.load_forecast.p50)
    assert snap.pv_forecast.p50 != pytest.approx(legacy.pv_forecast.p50)
    assert build_problem_inputs(snap).inputs is not None

    seeded = seeds[EMS_STORAGE_KEY.format(entry_id=entry.entry_id)]["data"]
    seeded_demand = seeded[load_models.DEVICE_DEMAND_KEY]
    assert coordinator.ems_learned.extra[load_models.DEVICE_DEMAND_KEY] == seeded_demand
    report = _device_demand_report(coordinator)
    for role, entry_ in seeded_demand.items():
        assert report["devices"][role] == {
            "kwh_per_day": entry_["kwh_per_day"],
            "unit": "kWh/day",
            "value": entry_["kwh_per_day"],
            "source": "learned",
            "confidence": entry_["confidence"],
            "share_of_house_load": entry_["share_of_house_load"],
        }


@pytest.mark.parametrize("reserve", list(RESERVE_STATES))
@pytest.mark.parametrize("builder", [uf.beta63_entry, uf.beta64_entry])
async def test_learned_round_trip_is_used_after_restart(
    hass: HomeAssistant, hass_storage, builder, reserve, config_data, source_entities
) -> None:
    entry, _ = await _upgrade_and_restart(
        hass, hass_storage, builder, reserve, config_data, True
    )
    coordinator = entry.runtime_data
    snap, _legacy, _sources = _inputs(coordinator)
    assert snap.battery_round_trip_learned == ROUND_TRIP
    assert effective_round_trip_percent(
        snap.battery_round_trip_efficiency_percent,
        snap.battery_round_trip_learned,
        snap.battery_round_trip_confidence,
        snap.battery_efficiency_override_percent,
    ) == pytest.approx(snap.battery_round_trip_efficiency_percent)
    # The learned value is restored (asserted above); the snapshot carries no
    # windows_valid yet (P-1143), so the configured anchor stays the LP value.


@pytest.mark.parametrize("reserve", list(RESERVE_STATES))
@pytest.mark.parametrize("builder", [uf.beta63_entry, uf.beta64_entry])
async def test_empty_stores_give_defaults_and_legacy_sources(
    hass: HomeAssistant, hass_storage, builder, reserve, config_data, source_entities
) -> None:
    entry, _ = await _upgrade_and_restart(
        hass, hass_storage, builder, reserve, config_data, False
    )
    coordinator = entry.runtime_data
    snap, legacy, sources = _inputs(coordinator)

    assert sources == {
        "load": ems_runner.LOAD_SOURCE_LEGACY,
        "pv": ems_runner.PV_SOURCE_LEGACY,
    }
    assert snap.load_forecast == legacy.load_forecast
    assert snap.pv_forecast == legacy.pv_forecast
    assert snap.battery_round_trip_learned is None
    assert effective_round_trip_percent(
        snap.battery_round_trip_efficiency_percent,
        snap.battery_round_trip_learned,
        snap.battery_round_trip_confidence,
        snap.battery_efficiency_override_percent,
    ) == pytest.approx(coordinator.config.battery_round_trip_efficiency_percent)
    assert load_models.DEVICE_DEMAND_KEY not in coordinator.ems_learned.extra


def test_restore_learned_battery_edge_cases() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_runtime import (
        restore_learned_battery,
    )

    def run(battery: Any) -> Any:
        coord = SimpleNamespace(
            ems_learned=LearnedState(battery=battery), learned_battery=None
        )
        restore_learned_battery(coord)
        return coord.learned_battery

    assert run({}) is None
    assert run({"unknown_only": 1}) is None  # required fields missing: stays unset
    restored = run(
        {"standby_w": 20.0, "round_trip": 0.87, "capacity_kwh": 9.0, "extra": 1}
    )
    assert restored.round_trip == 0.87 and restored.capacity_kwh == 9.0
