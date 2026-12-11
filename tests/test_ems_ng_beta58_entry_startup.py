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
from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.const import (
    DOMAIN,
    FORECAST_STORAGE_MINOR_VERSION,
    FORECAST_STORAGE_VERSION,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION,
)

from .conftest import TEST_TIMEZONE, set_sensor
from .forecast_helpers import NORMAL

DAY_ONE = NORMAL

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
#: option key is a ``CONF_*`` constant, so the set is empty.
NOT_CONF_KEYS: frozenset[str] = frozenset()

#: A beta.58 entry as a user who configured everything would have it. Invented
#: values; deliberately NOT built from ``BETA58_OPTION_KEYS``. The Frank entry id
#: is replaced with the id of the registered Frank entry when the entry is built.
BETA58_OPTIONS_FIXTURE = {
    "name": "Test EMS",
    "house_load_entity": "sensor.test_house_load",
    "daily_house_load_entity": "sensor.test_house_load_today",
    "ev_power_entity": "sensor.test_ev_power",
    "has_pv": True,
    "pv_power_entity": "sensor.test_pv_power",
    "battery_soc_entity": "sensor.test_battery_soc",
    "battery_power_entity": "sensor.test_battery_power",
    "battery_power_sign": "negative_is_charge",
    "grid_power_entity": "sensor.test_grid_power",
    "grid_power_sign": "positive_is_import",
    "grid_export_energy_entity": "sensor.test_grid_export_energy",
    "frank_entry_id": "<replaced by the registered Frank entry id>",
    "use_pv_forecast": False,
    "solcast_entry_id": "test-solcast-entry",
    "selected_solcast_site_ids": ["site_a", "site_b"],
    "battery_capacity_kwh": 12.5,
    "battery_min_soc_percent": 12.0,
    "battery_max_charge_kw": 4.5,
    "battery_max_discharge_kw": 4.0,
    "battery_round_trip_efficiency_percent": 88.0,
    "control_horizon_minutes": 35,
    "control_export_margin_percent": 7,
    "control_execution_enabled": False,
    "grid_charge_budget_kwh": 6.5,
    "minimum_trade_gain_eur": 0.08,
    "grid_charge_margin_eur_per_kwh": 0.03,
    "battery_throughput_cost_eur_per_kwh": 0.012,
    "battery_investment_eur": 5400.0,
    "battery_subsidy_eur": 400.0,
    "other_one_time_credit_eur": 50.0,
    "battery_investment_date": "2025-03-14",
    "allow_grid_charging": True,
    "allow_battery_export": False,
}

#: What beta.58's config flow stores in ``data`` (the source and battery steps);
#: every other key lives in ``options``.
DATA_KEYS = frozenset(
    {
        "name",
        "house_load_entity",
        "daily_house_load_entity",
        "ev_power_entity",
        "has_pv",
        "pv_power_entity",
        "battery_soc_entity",
        "battery_power_entity",
        "battery_power_sign",
        "grid_power_entity",
        "grid_power_sign",
        "grid_export_energy_entity",
        "frank_entry_id",
        "use_pv_forecast",
        "solcast_entry_id",
    }
)

#: The only option the 2.1 -> 2.2 handler adds (``_migrate_2_1_to_2_2`` sets
#: ``steering`` and nothing else; ``git diff main -- __init__.py`` confirms it).
MINOR2_NEW_OPTIONS = {"steering": "legacy_dp"}

#: Ids of every entity beta.58 registers for this entry. Derived once by running
#: this very test file's fixture against beta.58::
#:
#:     git worktree add /tmp/beta58 04ac121
#:     cp tests/test_ems_ng_beta58_entry_startup.py /tmp/beta58/tests/
#:     (in /tmp/beta58, print sorted ids of the registry entries of the domain
#:      after ``async_setup`` of the fixture entry, as in ``_entity_ids``)
BETA58_ENTITY_IDS = [
    "select.test_ems_control_mode",
    "sensor.test_ems_battery_recommendation",
    "sensor.test_ems_battery_return",
    "sensor.test_ems_control_state",
    "sensor.test_ems_current_campaign",
    "sensor.test_ems_dynamic_battery_reserve",
    "sensor.test_ems_economic_action",
    "sensor.test_ems_economic_value",
    "sensor.test_ems_expected_house_load_today",
    "sensor.test_ems_expected_house_load_tomorrow",
    "sensor.test_ems_forecast_error_7_days",
    "sensor.test_ems_forecast_error_yesterday",
    "sensor.test_ems_last_campaign_result",
    "sensor.test_ems_learning_confidence",
    "sensor.test_ems_learning_days",
    "sensor.test_ems_next_planned_action",
    "sensor.test_ems_planned_battery_power",
    "sensor.test_ems_usable_battery_energy",
]

# Storage versions beta.58 wrote, as explicit literals (not the current constants).
BETA58_LEARNING_VERSION = (2, 9)
BETA58_FORECAST_VERSION = (1, 8)

PLANTED_DAYS = {
    (DAY_ONE - timedelta(days=offset)).isoformat(): offset for offset in range(1, 7)
}
PLANTED_BALANCE = {"ok": 374, "total": 378}
SOURCE_STATES = (
    ("sensor.test_house_load", 1800, "W", "power", "measurement"),
    ("sensor.test_house_load_today", 4.2, "kWh", "energy", "total"),
    ("sensor.test_ev_power", 0, "W", "power", "measurement"),
    ("sensor.test_pv_power", 2500, "W", "power", "measurement"),
    ("sensor.test_battery_soc", 55, "%", "battery", "measurement"),
    ("sensor.test_battery_power", -500, "W", "power", "measurement"),
    ("sensor.test_grid_power", -200, "W", "power", "measurement"),
    ("sensor.test_grid_export_energy", 12.5, "kWh", "energy", "total_increasing"),
)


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


def beta58_learning_document(entry_id: str) -> dict:
    """A learning document as beta.58 wrote it (2 / 9), with the optional arrays."""
    return {
        "version": BETA58_LEARNING_VERSION[0],
        "minor_version": BETA58_LEARNING_VERSION[1],
        "key": f"alpha_ems_manager.{entry_id}.learning",
        "data": {
            "days": {
                day: {
                    "tz": TEST_TIMEZONE,
                    "n": 96,
                    "m": [0.1 + offset / 100] * 96,
                    "s": [50.0 + offset] * 96,
                    "p": [0.05] * 96,
                    "gi": [0.02] * 96,
                    "gx": [0.01] * 96,
                }
                for day, offset in PLANTED_DAYS.items()
            },
            "balance": dict(PLANTED_BALANCE),
            "last_finalized": "2026-08-18T21:45:00+00:00",
        },
    }


def beta58_forecast_documents(entry_id: str) -> dict:
    """A forecast index and one month partition as beta.58 wrote them (1 / 8)."""
    index_key = f"alpha_ems_manager.{entry_id}.forecast_index"
    month_key = f"alpha_ems_manager.{entry_id}.forecast.{DAY_ONE:%Y-%m}"
    version, minor = BETA58_FORECAST_VERSION
    day = DAY_ONE.isoformat()
    return {
        index_key: {
            "version": version,
            "minor_version": minor,
            "key": index_key,
            "data": {
                "months": [f"{DAY_ONE:%Y-%m}"],
                "days": {
                    day: {
                        "n": 96,
                        "fp": ["0123456789abcdef"],
                        "fin": "2026-08-20T00:05:00+00:00",
                        "sum": {
                            "n": 96,
                            "c": 96,
                            "ps": 12.0,
                            "as": 9.6,
                            "ae": 2.4,
                            "h": 0,
                            "fg": [],
                            "mr": 2,
                        },
                    }
                },
            },
        },
        month_key: {
            "version": version,
            "minor_version": minor,
            "key": month_key,
            "data": {
                "days": {
                    day: {
                        "s": [
                            {
                                "iat": "2026-08-19T10:05:00+00:00",
                                "tz": TEST_TIMEZONE,
                                "n": 96,
                                "h": 0,
                                "av": True,
                                "ur": None,
                                "fp": "0123456789abcdef",
                                "mv": 1,
                                "mp": "aaaaaaaaaaaaaaaa",
                                "bd": "none",
                                "ctx": {},
                                "p": [0.125] * 96,
                                "f": "0" * 96,
                            }
                        ],
                        "o": {
                            "fin": "2026-08-20T00:05:00+00:00",
                            "tz": TEST_TIMEZONE,
                            "n": 96,
                            "a": [0.1] * 96,
                            "s": "0" * 96,
                            "ev": None,
                            "fl": [],
                        },
                    }
                }
            },
        },
    }


def _plant(hass_storage: dict, entry_id: str) -> dict:
    documents = {
        f"alpha_ems_manager.{entry_id}.learning": beta58_learning_document(entry_id),
        **beta58_forecast_documents(entry_id),
    }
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
    assert (entry.version, entry.minor_version) == (2, 2)

    # Every original key and value survived; the 2.2 options were added.
    stored = {**entry.data, **entry.options}
    for key, value in expected.items():
        assert stored[key] == value, key
    assert set(expected) <= set(stored)
    for key, value in MINOR2_NEW_OPTIONS.items():
        assert entry.options[key] == value
    assert set(entry.options) - set(expected) == set(MINOR2_NEW_OPTIONS)

    # No beta.58 entity is gone or renamed (later entities may be added).
    ids = _entity_ids(hass, entry)
    assert set(BETA58_ENTITY_IDS) <= set(ids)
    for entity_id in BETA58_ENTITY_IDS:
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
