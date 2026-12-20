"""Role accumulators: real QuarterAccumulator plus the pairing in ``_ingest``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_DEVICE_POWER_ENTITIES,
    CONF_DEVICE_ROLES,
)
from custom_components.alpha_ems_manager.ems_runtime.roles import (
    build_role_accumulators,
    pair_role_quarter,
    read_role_w,
    role_entities,
    sample_roles,
    unmapped_role_sources,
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


def test_role_entities_use_the_stored_power_entity() -> None:
    options = {
        CONF_DEVICE_ROLES: {"sensor.a_kwh": "airco", "sensor.b_kwh": "boiler"},
        CONF_DEVICE_POWER_ENTITIES: {"sensor.a_kwh": "sensor.a_w"},
    }
    assert role_entities(options) == {
        "airco": ("sensor.a_w",),
        "boiler": ("sensor.b_kwh",),
    }


def test_read_role_w_reads_watts_from_the_power_entity() -> None:
    def get(entity_id: str):
        if entity_id == "sensor.a_w":
            return SimpleNamespace(
                state="1.5", attributes={"unit_of_measurement": "kW"}
            )
        return SimpleNamespace(
            state="12.0",
            attributes={"unit_of_measurement": "kWh", "state_class": "total"},
        )

    hass = SimpleNamespace(states=SimpleNamespace(get=get))
    options = {
        CONF_DEVICE_ROLES: {"sensor.a_kwh": "airco"},
        CONF_DEVICE_POWER_ENTITIES: {"sensor.a_kwh": "sensor.a_w"},
    }
    assert read_role_w(hass, role_entities(options)["airco"]) == pytest.approx(1500.0)
    # Without the mapping the cumulative statistic is unreadable, as before.
    assert read_role_w(hass, ("sensor.a_kwh",)) is None


def _hass_with(states: dict):
    def get(entity_id: str):
        return states.get(entity_id)

    return SimpleNamespace(states=SimpleNamespace(get=get))


def test_unmapped_kwh_statistic_is_skipped_with_hass() -> None:
    options = {
        CONF_DEVICE_ROLES: {
            "sensor.a_kwh": "airco",
            "sensor.b_kwh": "boiler",
            "sensor.c_w": "airco",
            "sensor.d_kwh": "deferrable",
        },
        CONF_DEVICE_POWER_ENTITIES: {"sensor.a_kwh": "sensor.a_w"},
    }
    hass = _hass_with(
        {
            "sensor.a_kwh": SimpleNamespace(
                state="3", attributes={"unit_of_measurement": "kWh"}
            ),
            "sensor.b_kwh": SimpleNamespace(
                state="12.0", attributes={"unit_of_measurement": "kWh"}
            ),
            "sensor.c_w": SimpleNamespace(
                state="800", attributes={"unit_of_measurement": "W"}
            ),
        }
    )
    got = role_entities(options, hass)
    assert got["airco"] == (
        "sensor.a_w",
        "sensor.c_w",
    )  # mapped + watt
    assert "boiler" not in got  # kWh state, skipped
    assert got["deferrable"] == ("sensor.d_kwh",)  # no state: fallback kept
    assert unmapped_role_sources(options, hass) == ("sensor.b_kwh",)
    # Without hass nothing changes.
    assert role_entities(options)["boiler"] == ("sensor.b_kwh",)


def test_skipped_role_stores_none_not_zero() -> None:
    options = {CONF_DEVICE_ROLES: {"sensor.b_kwh": "boiler"}}
    hass = _hass_with(
        {
            "sensor.b_kwh": SimpleNamespace(
                state="12.0", attributes={"unit_of_measurement": "kWh"}
            )
        }
    )
    assert role_entities(options, hass) == {}
    # Not skipped (no hass): the unreadable reading is None, never zero.
    assert read_role_w(hass, role_entities(options)["boiler"]) is None


def _start_with_roles(coordinator, hass, monkeypatch, options, states) -> None:
    """Run the real ``async_start`` with role options and the given states."""
    from custom_components.alpha_ems_manager import coordinator as coord_mod

    real = coord_mod.ev_options
    monkeypatch.setattr(coord_mod, "ev_options", lambda c: {**real(c), **options})
    for entity_id, (state, unit) in states.items():
        hass.states.async_set(entity_id, state, {"unit_of_measurement": unit})
    coordinator.async_start()


async def test_async_start_warns_once_and_skips_unmapped_kwh(
    hass, setup_integration: MockConfigEntry, monkeypatch, caplog
) -> None:
    coordinator = setup_integration.runtime_data
    options = {
        CONF_DEVICE_ROLES: {"sensor.boiler_kwh": "boiler", "sensor.airco_w": "airco"}
    }
    caplog.set_level("WARNING")
    _start_with_roles(
        coordinator,
        hass,
        monkeypatch,
        options,
        {"sensor.boiler_kwh": ("12.0", "kWh"), "sensor.airco_w": ("900", "W")},
    )
    warnings = [
        r
        for r in caplog.records
        if r.levelname == "WARNING" and "Role sub-meters" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert "sensor.boiler_kwh" in warnings[0].getMessage()
    assert "sensor.airco_w" not in warnings[0].getMessage()
    assert coordinator._role_unmapped == ("sensor.boiler_kwh",)
    assert coordinator._role_entities == {"airco": ("sensor.airco_w",)}
    assert set(coordinator._role_accumulators) == {"airco"}

    # The skipped role has no series at all: nothing stored, never a zero.
    # Fresh accumulators on the fixed clock, built from what setup resolved (the
    # live ones were already fed by the real clock).
    accs = build_role_accumulators(coordinator._role_entities, UTC)
    collected: dict[str, list[QuarterResult]] = {"airco": []}
    for minute in range(16):
        moment = START + timedelta(minutes=minute)
        for role, res in sample_roles(
            hass, accs, coordinator._role_entities, moment
        ).items():
            collected[role].extend(res)
    house = [
        QuarterResult(
            start_utc=START,
            day=START.date(),
            slot=40,
            energy_kwh=1.0,
            coverage=1.0,
        )
    ]
    coordinator._ingest(house, [], role_results=collected)
    record = coordinator.store.get_or_create(
        START.date(), dt_util.get_default_time_zone()
    )
    first = index_for_start_utc(START.date(), START, record.tz)
    assert "boiler" not in record.role_kwh
    assert record.role_kwh["airco"][first] == pytest.approx(0.225, abs=0.03)


async def test_async_start_does_not_warn_when_nothing_is_skipped(
    hass, setup_integration: MockConfigEntry, monkeypatch, caplog
) -> None:
    coordinator = setup_integration.runtime_data
    options = {CONF_DEVICE_ROLES: {"sensor.airco_w": "airco"}}
    caplog.set_level("WARNING")
    _start_with_roles(
        coordinator, hass, monkeypatch, options, {"sensor.airco_w": ("900", "W")}
    )
    assert coordinator._role_unmapped == ()
    assert not [r for r in caplog.records if "Role sub-meters" in r.getMessage()]
