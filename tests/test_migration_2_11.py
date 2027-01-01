"""Config entry 2.10 -> 2.11, the boiler resolver, validation and role feed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import (
    _migrate_2_10_to_2_11,
    async_migrate_entry,
)
from custom_components.alpha_ems_manager.boiler_sources import (
    ERR_ENERGY_OTHER_ROLE,
    ERR_POWER_EQUALS_BATTERY,
    ERR_POWER_EQUALS_EV,
    ERR_POWER_EQUALS_GRID,
    ERR_POWER_EQUALS_HOUSE_LOAD,
    ERR_POWER_EQUALS_PV,
    ERR_POWER_EQUALS_ROLE_POWER,
    ERR_POWER_NOT_POWER_SENSOR,
    boiler_sources,
    validate_boiler_sources,
)
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_POWER_ENTITY,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
    CONF_DEVICE_POWER_ENTITIES,
    CONF_DEVICE_ROLES,
    CONF_EV_CONTROL_STAGE,
    CONF_EV_POWER_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_EV_CONTROL_STAGE,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems_runtime.roles import (
    role_entities,
    unmapped_role_sources,
)

E_BOILER = "sensor.boiler_energy"
P_BOILER = "sensor.boiler_power"
OPTS = {
    CONF_DEVICE_ROLES: {E_BOILER: "boiler", "sensor.ac_energy": "airco"},
    CONF_DEVICE_POWER_ENTITIES: {E_BOILER: P_BOILER, "sensor.ac_energy": "sensor.ac_p"},
    "other": {"a": 1},
}


def _entry(hass, options, minor=10):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=minor, data={"n": 1}, options=options
    )
    entry.add_to_hass(hass)
    return entry


INVERTER_OPTIONS = {
    "inverter_ac_max_kw": 10.0,
    "inverter_model": "SMILE-G3-T10",
    "boiler_comfort_c": 52.5,  # minor 18: derived from the default band
}


async def test_migration_copies_the_boiler_pair(hass: HomeAssistant) -> None:
    entry = _entry(hass, OPTS)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION == 18
    assert entry.options[CONF_BOILER_ENERGY_ENTITY] == E_BOILER
    assert entry.options[CONF_BOILER_POWER_ENTITY] == P_BOILER
    rest = {
        k: v
        for k, v in entry.options.items()
        if k not in (CONF_BOILER_ENERGY_ENTITY, CONF_BOILER_POWER_ENTITY)
    }
    assert rest == {
        **OPTS,
        CONF_EV_CONTROL_STAGE: DEFAULT_EV_CONTROL_STAGE,
        **INVERTER_OPTIONS,
    }


async def test_migration_is_idempotent_and_keeps_explicit_values(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass, {**OPTS, CONF_BOILER_POWER_ENTITY: "sensor.mine"})
    _migrate_2_10_to_2_11(hass, entry)
    assert entry.options[CONF_BOILER_POWER_ENTITY] == "sensor.mine"
    first = dict(entry.options)
    _migrate_2_10_to_2_11(hass, entry)
    assert dict(entry.options) == first


@pytest.mark.parametrize(
    "options",
    [
        {"other": 1},
        {CONF_DEVICE_ROLES: {"sensor.ac_energy": "airco"}},
        {CONF_DEVICE_ROLES: {E_BOILER: "boiler"}},  # no mapped power: not guessed
        {
            CONF_DEVICE_ROLES: {E_BOILER: "boiler", "sensor.b2": "boiler"},
            CONF_DEVICE_POWER_ENTITIES: {E_BOILER: P_BOILER, "sensor.b2": "sensor.p2"},
        },  # ambiguous: not guessed
    ],
)
async def test_migration_leaves_other_entries_untouched(
    hass: HomeAssistant, options
) -> None:
    entry = _entry(hass, options)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.options) == {
        **options,
        CONF_EV_CONTROL_STAGE: DEFAULT_EV_CONTROL_STAGE,
        **INVERTER_OPTIONS,
    }


async def test_downgrade_is_left_as_is(hass: HomeAssistant) -> None:
    entry = _entry(hass, OPTS, minor=13)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.options) == {**OPTS, **INVERTER_OPTIONS}


def test_resolver_new_keys_old_keys_both_and_unmapped() -> None:
    new = {CONF_BOILER_ENERGY_ENTITY: "sensor.e", CONF_BOILER_POWER_ENTITY: "sensor.p"}
    assert boiler_sources(new) == ("sensor.e", "sensor.p")
    assert boiler_sources(OPTS) == (E_BOILER, P_BOILER)
    assert boiler_sources({**OPTS, **new}) == ("sensor.e", "sensor.p")
    assert boiler_sources({CONF_DEVICE_ROLES: {E_BOILER: "boiler"}}) == (
        E_BOILER,
        E_BOILER,
    )
    assert boiler_sources({}) == (None, None)


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (OPTS, (P_BOILER,)),
        (
            {
                **OPTS,
                CONF_BOILER_ENERGY_ENTITY: E_BOILER,
                CONF_BOILER_POWER_ENTITY: P_BOILER,
            },
            (P_BOILER,),
        ),
        ({CONF_DEVICE_ROLES: {E_BOILER: "boiler"}}, (E_BOILER,)),
    ],
)
def test_role_entities_boiler_is_unchanged(options, expected) -> None:
    assert role_entities(options)["boiler"] == expected


def test_role_entities_new_power_key_wins() -> None:
    opts = {**OPTS, CONF_BOILER_POWER_ENTITY: "sensor.other_p"}
    assert role_entities(opts)["boiler"] == ("sensor.other_p",)
    assert role_entities(opts)["airco"] == ("sensor.ac_p",)


VALID = {**OPTS, CONF_HOUSE_LOAD_ENTITY: "sensor.house"}


def test_validation_accepts_the_valid_case() -> None:
    assert validate_boiler_sources(VALID) == []


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        (
            {CONF_BOILER_POWER_ENTITY: "sensor.ac_p"},
            ERR_POWER_EQUALS_ROLE_POWER,
        ),
        ({CONF_HOUSE_LOAD_ENTITY: P_BOILER}, ERR_POWER_EQUALS_HOUSE_LOAD),
        ({CONF_GRID_POWER_ENTITY: P_BOILER}, ERR_POWER_EQUALS_GRID),
        ({CONF_PV_POWER_ENTITY: P_BOILER}, ERR_POWER_EQUALS_PV),
        ({CONF_BATTERY_POWER_ENTITY: P_BOILER}, ERR_POWER_EQUALS_BATTERY),
        ({CONF_EV_POWER_ENTITY: P_BOILER}, ERR_POWER_EQUALS_EV),
        (
            {CONF_BOILER_ENERGY_ENTITY: "sensor.ac_energy"},
            ERR_ENERGY_OTHER_ROLE,
        ),
        ({CONF_BOILER_POWER_ENTITY: "switch.boiler"}, ERR_POWER_NOT_POWER_SENSOR),
    ],
)
def test_validation_rejects_each_double_counting_case(patch, code) -> None:
    assert code in validate_boiler_sources({**VALID, **patch})


def test_validation_rejects_a_non_power_state() -> None:
    state = SimpleNamespace(state="12", attributes={"unit_of_measurement": "kWh"})
    _Hass = lambda: SimpleNamespace(states=SimpleNamespace(get=lambda _id: state))  # noqa: E731
    assert ERR_POWER_NOT_POWER_SENSOR in validate_boiler_sources(VALID, _Hass())


def test_role_entities_unmapped_keeps_other_roles_when_boiler_key_is_set() -> None:
    kwh = SimpleNamespace(state="5", attributes={"unit_of_measurement": "kWh"})
    hass = SimpleNamespace(states=SimpleNamespace(get=lambda _id: kwh))
    opts = {
        CONF_DEVICE_ROLES: {
            "sensor.boiler_kwh": "boiler",
            "sensor.ac_kwh": "airco",
        },
        CONF_BOILER_POWER_ENTITY: P_BOILER,
    }
    assert role_entities(opts, hass)["boiler"] == (P_BOILER,)
    # The boiler's own unmapped statistic is replaced; the airco's stays.
    assert unmapped_role_sources(opts, hass) == ("sensor.ac_kwh",)
    # Without the new key both are unmapped, as before.
    legacy = {CONF_DEVICE_ROLES: opts[CONF_DEVICE_ROLES]}
    assert set(unmapped_role_sources(legacy, hass)) == {
        "sensor.boiler_kwh",
        "sensor.ac_kwh",
    }
