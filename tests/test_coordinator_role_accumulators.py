"""Role accumulators: real QuarterAccumulator plus the pairing in ``_ingest``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
from custom_components.alpha_ems_manager.ems_runtime.roles import (
    build_role_accumulators,
    pair_role_quarter,
    role_entities,
    sample_roles,
)
from custom_components.alpha_ems_manager.quarter import QuarterResult
from custom_components.alpha_ems_manager.storage import index_for_start_utc

START = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def _hass(values: dict[str, str | None]) -> SimpleNamespace:
    def get(entity_id: str):
        value = values.get(entity_id)
        if value is None:
            return None
        return SimpleNamespace(state=value, attributes={"unit_of_measurement": "W"})

    return SimpleNamespace(states=SimpleNamespace(get=get))


def test_no_roles_means_no_accumulators() -> None:
    assert role_entities({}) == {}
    assert role_entities({CONF_DEVICE_ROLES: {"sensor.a": "base", "b": "ev"}}) == {}
    assert build_role_accumulators({}, UTC) == {}
    assert pair_role_quarter({}, START) is None


def test_roles_group_entities_and_skip_base_ev_ignore() -> None:
    roles = {
        "sensor.a": "airco",
        "sensor.b": "airco",
        "sensor.c": "boiler",
        "sensor.d": "base",
        "sensor.e": "ignore",
        "sensor.f": "deferrable",
    }
    assert role_entities({CONF_DEVICE_ROLES: roles}) == {
        "airco": ("sensor.a", "sensor.b"),
        "boiler": ("sensor.c",),
        "deferrable": ("sensor.f",),
    }


def test_ingest_stores_role_energy_and_none_below_coverage(
    setup_integration: MockConfigEntry,
) -> None:
    coordinator = setup_integration.runtime_data
    entities = {"airco": ("sensor.airco",), "boiler": ("sensor.boiler",)}
    accs = build_role_accumulators(entities, UTC)
    hass = _hass({"sensor.airco": "1000", "sensor.boiler": "2000"})
    collected: dict[str, list[QuarterResult]] = {r: [] for r in accs}
    # Quarter 10:00: both readable (airco 0.25 kWh, boiler 0.5 kWh).
    for minute in range(16):
        moment = START + timedelta(minutes=minute)
        for role, res in sample_roles(hass, accs, entities, moment).items():
            collected[role].extend(res)
    # Quarter 10:15: the boiler is unavailable the whole quarter.
    hass = _hass({"sensor.airco": "1000", "sensor.boiler": None})
    for minute in range(16, 31):
        moment = START + timedelta(minutes=minute)
        for role, res in sample_roles(hass, accs, entities, moment).items():
            collected[role].extend(res)
    assert len(collected["airco"]) == 2 and len(collected["boiler"]) == 2
    house = [
        QuarterResult(
            start_utc=START + timedelta(minutes=15 * i),
            day=START.date(),
            slot=40 + i,
            energy_kwh=1.0,
            coverage=1.0,
        )
        for i in range(2)
    ]
    coordinator._ingest(house, [], role_results=collected)
    record = coordinator.store.get_or_create(
        START.date(), dt_util.get_default_time_zone()
    )
    first = index_for_start_utc(START.date(), START, record.tz)
    assert record.role_kwh["airco"][first] == 0.25
    assert record.role_kwh["airco"][first + 1] == 0.25
    assert record.role_kwh["boiler"][first] == 0.5
    assert record.role_kwh["boiler"][first + 1] is None
    assert "deferrable" not in record.role_kwh
