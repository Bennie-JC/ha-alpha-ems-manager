"""Start the real integration from a literal beta.58 entry and beta.58 stores.

The program branch must load what beta.58 (1.0.0-beta.58, ``main`` at 04ac121)
left behind and lose nothing: every option key and value, every beta.58 entity
id, and the learned and forecast-history data, also after a restart.

Everything here is invented and written out literally on purpose. The option
keys come from ``const.py`` and the config-flow schemas on ``main`` at 04ac121
(all 34 ``CONF_*`` constants). The stores are planted with explicit literal
versions and are never re-stamped with the current minor, so the real store
migration path runs.
"""

from __future__ import annotations

import copy

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.const import (
    CONF_CONTROL_MODE,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    FORECAST_STORAGE_MINOR_VERSION,
    FORECAST_STORAGE_VERSION,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION,
)
from custom_components.alpha_ems_manager.migration import map_permit_options

from .conftest import TEST_TIMEZONE, set_sensor
from .fixtures.beta58_seed import (
    BETA58_OPTIONS_FIXTURE,
    DATA_KEYS,
    DAY_ONE,
    PLANTED_BALANCE,
    PLANTED_DAYS,
    SEED_TIMEZONE,
    SOURCE_STATES,
    plant_documents,
)
from .forecast_helpers import NORMAL

#: Every option key beta.58 defines: the 34 ``CONF_*`` values of
#: ``custom_components/alpha_ems_manager/const.py`` on ``main`` at commit
#: 04ac121a04db0eb00fd2eb76827054f6b74c6602, checked against the data step and
#: every options-flow schema of ``config_flow.py`` there. Sorted.
BETA58_OPTION_KEYS = [
    "allow_battery_export",
    "allow_grid_charging",
    "battery_capacity_kwh",
    "battery_investment_date",
    "battery_investment_eur",
    "battery_max_charge_kw",
    "battery_max_discharge_kw",
    "battery_min_soc_percent",
    "battery_power_entity",
    "battery_power_sign",
    "battery_round_trip_efficiency_percent",
    "battery_soc_entity",
    "battery_subsidy_eur",
    "battery_throughput_cost_eur_per_kwh",
    "control_execution_enabled",
    "control_export_margin_percent",
    "control_horizon_minutes",
    "daily_house_load_entity",
    "ev_power_entity",
    "frank_entry_id",
    "grid_charge_budget_kwh",
    "grid_charge_margin_eur_per_kwh",
    "grid_export_energy_entity",
    "grid_power_entity",
    "grid_power_sign",
    "has_pv",
    "house_load_entity",
    "minimum_trade_gain_eur",
    "name",
    "other_one_time_credit_eur",
    "pv_power_entity",
    "selected_solcast_site_ids",
    "solcast_entry_id",
    "use_pv_forecast",
]

#: Pinned keys that are not a ``CONF_*`` value in ``const.py``. At 04ac121 every
#: option key is a ``CONF_*`` constant. ``control_horizon_minutes`` has lost its
#: constant since (retired at minor 13) but beta.58 still stored it.
NOT_CONF_KEYS: frozenset[str] = frozenset({"control_horizon_minutes"})

#: The options the migration chain adds to this entry: ``steering`` (2.1 -> 2.2)
#: and the Frank supplier profile (2.3 -> 2.4).
MINOR2_NEW_OPTIONS = {
    "steering": "ems_lp",
    # 2.3 -> 2.4 (the beta.58 entry links an FQP entry): the Frank profile.
    "supplier_id": "frank-energie",
    "contract_id": "dynamic",
}

#: Ids of every entity beta.58 registers for this entry. Derived once by running
#: this very test file's fixture against beta.58::
#:
#:     git worktree add /tmp/beta58 04ac121
#:     cp tests/test_ems_ng_beta58_entry_startup.py /tmp/beta58/tests/
#:     (in /tmp/beta58, print sorted ids of the registry entries of the domain
#:      after ``async_setup`` of the fixture entry, as in ``_entity_ids``)
BETA58_ENTITY_IDS = [
    "select.test_ems_control_mode",
    "sensor.test_ems_battery_return",
    "sensor.test_ems_control_state",
    "sensor.test_ems_economic_action",
    "sensor.test_ems_economic_value",
    "sensor.test_ems_expected_house_load_today",
    "sensor.test_ems_expected_house_load_tomorrow",
    "sensor.test_ems_next_planned_action",
    "sensor.test_ems_planned_battery_power",
    "sensor.test_ems_usable_battery_energy",
]


def guard_problems(
    fixture_keys: set[str], pinned: list[str], conf_values: set[str]
) -> list[str]:
    """Return what is wrong between the fixture, the pinned list and ``const.py``."""
    problems = []
    if len(set(pinned)) != len(pinned) or not all(isinstance(k, str) for k in pinned):
        problems.append("the pinned list holds a duplicate or a non-string")
    problems += [f"fixture lacks {k}" for k in sorted(set(pinned) - fixture_keys)]
    problems += [f"fixture has extra {k}" for k in sorted(fixture_keys - set(pinned))]
    problems += [
        f"{k} is no CONF_* value"
        for k in sorted(set(pinned) - conf_values - NOT_CONF_KEYS)
    ]
    return problems


def _conf_values() -> set[str]:
    return {v for n, v in vars(const).items() if n.startswith("CONF_")}


def test_fixture_keys_match_the_pinned_beta58_keys_and_const() -> None:
    assert (
        guard_problems(set(BETA58_OPTIONS_FIXTURE), BETA58_OPTION_KEYS, _conf_values())
        == []
    )
    assert sorted(BETA58_OPTION_KEYS) == BETA58_OPTION_KEYS
    assert set(BETA58_OPTIONS_FIXTURE) >= DATA_KEYS


def test_shared_seed_matches_the_test_helpers() -> None:
    """The pytest-free seed duplicates two literals; they must not drift."""
    assert DAY_ONE == NORMAL
    assert SEED_TIMEZONE == TEST_TIMEZONE


def test_the_guard_fails_on_a_key_added_dropped_or_not_a_constant() -> None:
    fixture = set(BETA58_OPTIONS_FIXTURE)
    conf = _conf_values()
    assert guard_problems(fixture | {"new_key"}, BETA58_OPTION_KEYS, conf) == [
        "fixture has extra new_key"
    ]
    assert guard_problems(fixture - {"has_pv"}, BETA58_OPTION_KEYS, conf) == [
        "fixture lacks has_pv"
    ]
    renamed = [*BETA58_OPTION_KEYS, "removed_option"]
    assert guard_problems(fixture | {"removed_option"}, renamed, conf) == [
        "removed_option is no CONF_* value"
    ]
    assert guard_problems(fixture, BETA58_OPTION_KEYS, conf - {"has_pv"}) == [
        "has_pv is no CONF_* value"
    ]


def _plant(hass_storage: dict, entry_id: str) -> dict:
    documents = plant_documents(entry_id)
    hass_storage.update(copy.deepcopy(documents))
    return documents


@pytest.fixture
async def beta58_entry(
    hass: HomeAssistant, hass_storage: dict, frank_config_entry: MockConfigEntry
) -> MockConfigEntry:
    """A (2, 1) entry with every beta.58 key, and the beta.58 stores planted."""
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    for entity_id, state, unit, device_class, state_class in SOURCE_STATES:
        set_sensor(hass, entity_id, state, unit, device_class, state_class)
    merged = {
        **BETA58_OPTIONS_FIXTURE,
        "frank_entry_id": frank_config_entry.entry_id,
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test EMS",
        data={k: v for k, v in merged.items() if k in DATA_KEYS},
        options={k: v for k, v in merged.items() if k not in DATA_KEYS},
        version=2,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    return entry


def _entity_ids(hass: HomeAssistant, entry: MockConfigEntry) -> list[str]:
    registry = er.async_get(hass)
    return sorted(
        e.entity_id
        for e in registry.entities.values()
        if e.platform == DOMAIN and e.config_entry_id == entry.entry_id
    )


async def _flush(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Write everything pending, so a lossy rewrite cannot hide behind a delay.

    The coordinator's own flush is used instead of moving the clock past the
    save delays: a clock jump would also run live refreshes, which legitimately
    add balance samples and so change the planted counters.
    """
    await hass.async_block_till_done()
    await entry.runtime_data.async_shutdown_store()
    await hass.async_block_till_done()


async def _assert_intact(
    hass: HomeAssistant,
    hass_storage: dict,
    entry: MockConfigEntry,
    planted: dict,
    expected: dict,
) -> None:
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)

    # Every original key and value survived; the 2.2 options were added.
    stored = {**entry.data, **entry.options}
    # Minor 13 moved the retired horizon key under ``_retired_options``.
    retired = entry.options["_retired_options"]
    assert set(retired) == {"control_horizon_minutes"}
    for key, value in expected.items():
        if key in retired:
            assert key not in stored
            assert retired[key] == value, key
        else:
            assert stored[key] == value, key
    assert set(expected) - set(retired) <= set(stored)
    for key, value in MINOR2_NEW_OPTIONS.items():
        assert entry.options[key] == value
    # The 2.5 -> 2.6 step also records its backup marker (never an EV key).
    backup = entry.options["migration_backup"]
    assert backup["source_minor_version"] <= 5
    assert entry.options[CONF_CONTROL_MODE] == "off"
    assert set(entry.options) - set(expected) == set(MINOR2_NEW_OPTIONS) | {
        "_retired_options",
        "migration_backup",
        "value_origin",
        "ev_control_stage",
        # Copied from the room switch store at setup (#5324).
        "climate_central_on",
        "climate_excluded_rooms",
        # Added by the 2.16 -> 2.17 step.
        "inverter_ac_max_kw",
        "inverter_model",
        # Added by the 2.17 -> 2.18 step.
        "boiler_comfort_c",
        # The single control mode, written once at startup as ``off``.
        CONF_CONTROL_MODE,
        *map_permit_options({}),
    }

    # No beta.58 entity is gone or renamed (later entities may be added).
    ids = _entity_ids(hass, entry)
    assert set(BETA58_ENTITY_IDS) <= set(ids)
    for entity_id in BETA58_ENTITY_IDS:
        if entity_id == "sensor.test_ems_economic_value":
            # Disabled by default as a duplicate (#5314): kept in the registry
            # (asserted above), without a state.
            assert hass.states.get(entity_id) is None
            continue
        assert hass.states.get(entity_id) is not None

    # The learned data in memory equals the planted data.
    store = entry.runtime_data.store
    assert {d.isoformat() for d in store.days} == set(PLANTED_DAYS)
    for day, record in store.days.items():
        offset = PLANTED_DAYS[day.isoformat()]
        assert list(record.measured) == [0.1 + offset / 100] * 96
        assert record.interval_count == 96
    assert (store.balance.ok_samples, store.balance.total_samples) == (
        PLANTED_BALANCE["ok"],
        PLANTED_BALANCE["total"],
    )
    history = entry.runtime_data.history
    await history.async_ensure_days([DAY_ONE])
    row = history.snapshots(DAY_ONE)[0]
    assert row.fingerprint == "0123456789abcdef"
    assert row.predicted == (0.125,) * 96
    assert history.outcome(DAY_ONE).actual == (0.1,) * 96

    # After the delayed saves fired the stores hold the same content, rewritten
    # at the current versions (which proves a rewrite really happened).
    await _flush(hass, entry)
    learning_key = f"alpha_ems_manager.{entry.entry_id}.learning"
    document = hass_storage[learning_key]
    assert (document["version"], document["minor_version"]) == (
        STORAGE_VERSION,
        STORAGE_MINOR_VERSION,
    )
    assert set(document["data"]["days"]) == set(PLANTED_DAYS)
    for day, raw in document["data"]["days"].items():
        assert raw["m"] == planted[learning_key]["data"]["days"][day]["m"]
        assert raw["s"] == planted[learning_key]["data"]["days"][day]["s"]
    assert document["data"]["balance"] == planted[learning_key]["data"]["balance"]
    for key, original in planted.items():
        if key == learning_key:
            continue
        rewritten = hass_storage[key]
        assert (rewritten["version"], rewritten["minor_version"]) == (
            FORECAST_STORAGE_VERSION,
            FORECAST_STORAGE_MINOR_VERSION,
        )
        # Live refreshes add today's rows and month; the planted ones are intact.
        for day, planted_row in original["data"]["days"].items():
            assert rewritten["data"]["days"][day] == planted_row
        assert set(original["data"].get("months", [])) <= set(
            rewritten["data"].get("months", [])
        )


async def test_beta58_entry_and_stores_upgrade_losslessly_and_survive_a_restart(
    hass: HomeAssistant, hass_storage: dict, beta58_entry: MockConfigEntry
) -> None:
    planted = _plant(hass_storage, beta58_entry.entry_id)
    expected = {
        **BETA58_OPTIONS_FIXTURE,
        "frank_entry_id": beta58_entry.data["frank_entry_id"],
    }
    # The plant is what beta.58 wrote: the old minors, not the current ones.
    learning_key = f"alpha_ems_manager.{beta58_entry.entry_id}.learning"
    assert hass_storage[learning_key]["minor_version"] == 9
    assert (beta58_entry.version, beta58_entry.minor_version) == (2, 1)
    assert "steering" not in beta58_entry.options

    assert await hass.config_entries.async_setup(beta58_entry.entry_id)
    await hass.async_block_till_done()
    await _assert_intact(hass, hass_storage, beta58_entry, planted, expected)

    # Restart: unload, then set up again from what was stored.
    assert await hass.config_entries.async_unload(beta58_entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(beta58_entry.entry_id)
    await hass.async_block_till_done()
    await _assert_intact(hass, hass_storage, beta58_entry, planted, expected)
