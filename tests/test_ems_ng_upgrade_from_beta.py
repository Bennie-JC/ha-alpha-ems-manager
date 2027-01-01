"""Upgrade from the current beta to the EMS-NG minor-2 config entry, and back.

Synthetic values only. A (2, 1) entry as the current beta wrote it, plus a
learning document and a forecast-history document, must survive the (2, 1) ->
(2, 8) migration; the previous migrate handler must accept the migrated entry;
and code that only knows minor 1 must leave the migrated entry, its options and
the EMS-NG store alone.
"""

from __future__ import annotations

import copy
import json
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.alpha_ems_manager as integration
from custom_components.alpha_ems_manager import async_migrate_entry
from custom_components.alpha_ems_manager.config_flow import AlphaEmsConfigFlow
from custom_components.alpha_ems_manager.const import (
    CONF_CONTROL_MODE,
    CONF_FRANK_ENTRY_ID,
    CONF_STEERING,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DEFAULT_STEERING,
    DOMAIN,
    EMS_STORAGE_KEY,
    SENSOR_NG_TARIFFS_UPDATED,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION_EMS,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

from .test_beta6_upgrade import (
    DAY_ONE,
    beta6_forecast_documents,
    beta6_learning_document,
)

OPTIONS = {"future_option": "keep me", "control_horizon_minutes": 35}


def _storage_keys(entry_id: str) -> tuple[str, str]:
    return (
        f"alpha_ems_manager.{entry_id}.learning",
        EMS_STORAGE_KEY.format(entry_id=entry_id),
    )


def _plant(hass_storage: dict, entry_id: str) -> None:
    """Plant a current-minor learning document and a forecast-history pair."""
    learning_key, _ = _storage_keys(entry_id)
    document = beta6_learning_document(entry_id)
    document["minor_version"] = STORAGE_MINOR_VERSION
    hass_storage[learning_key] = document
    hass_storage.update(beta6_forecast_documents(entry_id))


@pytest.fixture
async def beta_entry(
    hass: HomeAssistant,
    hass_storage: dict,
    source_entities: None,
    config_data: dict,
) -> MockConfigEntry:
    """A (2, 1) entry from the current config-flow payload, without steering."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Alpha EMS",
        data=dict(config_data),
        options=dict(OPTIONS),
        version=CONFIG_ENTRY_VERSION,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    _plant(hass_storage, entry.entry_id)
    return entry


def _learned_view(entry: MockConfigEntry) -> dict:
    """Learned and forecast content as plain values, independent of storage minors."""
    coordinator = entry.runtime_data
    days = {
        key: (record.measured, record.interval_count)
        for key, record in coordinator.store.days.items()
    }
    return {
        "days": days,
        "balance": (
            coordinator.store.balance.ok_samples,
            coordinator.store.balance.total_samples,
        ),
    }


async def old_migrate(hass, entry):
    """Literal copy of the previous handler's tail (``__init__.py``, current beta)."""
    return entry.version == CONFIG_ENTRY_VERSION


async def test_bare_migration_changes_only_the_options(
    hass: HomeAssistant, hass_storage: dict, beta_entry: MockConfigEntry
) -> None:
    storage = copy.deepcopy(hass_storage)
    data = copy.deepcopy(dict(beta_entry.data))
    options = dict(beta_entry.options)

    assert await async_migrate_entry(hass, beta_entry) is True

    assert hass_storage == storage
    assert dict(beta_entry.data) == data
    # The fixture entry links an FQP entry (``frank_entry_id`` in its data), so the
    # 2.4 step adds the own engine plus the Frank profile, spelled out here.
    assert beta_entry.data[CONF_FRANK_ENTRY_ID]
    marker = beta_entry.options["migration_backup"]
    assert marker["source_minor_version"] == 5
    retired = {"control_horizon_minutes": options.pop("control_horizon_minutes")}
    assert dict(beta_entry.options) == {
        **options,
        "_retired_options": retired,
        "migration_backup": marker,
        CONF_STEERING: STEERING_EMS_LP,
        "supplier_id": "frank-energie",
        "contract_id": "dynamic",
        "value_origin": {},
        # The 2.9 step defaults the EV shadow gate to "shadow" (#3522).
        "ev_control_stage": "shadow",
        # The 2.17 step adds the inverter AC limit and the display model.
        "inverter_ac_max_kw": 10.0,
        "inverter_model": "SMILE-G3-T10",
        # The 2.18 step adds the derived boiler comfort value (default band).
        "boiler_comfort_c": 52.5,
        **dict.fromkeys(
            (
                "permit_battery",
                "permit_ev",
                "permit_boiler",
                "permit_airco",
                "permit_pv_curtail",
            ),
            False,
        ),
    }
    assert DEFAULT_STEERING == STEERING_EMS_LP
    assert (beta_entry.version, beta_entry.minor_version) == (
        2,
        CONFIG_ENTRY_MINOR_VERSION,
    )


async def _unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_full_setup_keeps_entities_and_learned_data(
    hass: HomeAssistant, hass_storage: dict, beta_entry: MockConfigEntry
) -> None:
    registry = er.async_get(hass)

    # The beta: it knows minor 1 only, so the (2, 1) entry loads unmigrated.
    with (
        patch.object(integration, "CONFIG_ENTRY_MINOR_VERSION", 1),
        patch.object(AlphaEmsConfigFlow, "MINOR_VERSION", 1),
    ):
        assert await hass.config_entries.async_setup(beta_entry.entry_id)
        await hass.async_block_till_done()
        assert beta_entry.minor_version == 1
        await _unload(hass, beta_entry)
    snapshot = {
        e.unique_id: e.entity_id
        for e in registry.entities.values()
        if e.platform == DOMAIN and e.config_entry_id == beta_entry.entry_id
    }
    assert snapshot
    # What the beta stored is back to the planted documents for the upgrade.
    _plant(hass_storage, beta_entry.entry_id)

    # The program branch: HA runs the migration, then sets the entry up.
    assert await hass.config_entries.async_setup(beta_entry.entry_id)
    await hass.async_block_till_done()
    assert beta_entry.state is ConfigEntryState.LOADED
    assert (beta_entry.version, beta_entry.minor_version) == (
        2,
        CONFIG_ENTRY_MINOR_VERSION,
    )
    assert beta_entry.options[CONF_STEERING] == STEERING_EMS_LP

    # #2343 deliberately drops the tariffs-updated sensor once the selected
    # contract can never get an auto-confirmed period; nothing else may go.
    coordinator = beta_entry.runtime_data
    dropped = {
        unique_id
        for unique_id in snapshot
        if unique_id.endswith(f"_{SENSOR_NG_TARIFFS_UPDATED}")
        and getattr(coordinator, "tariff_auto_confirm_possible", None) is False
    }
    for unique_id, entity_id in snapshot.items():
        if unique_id in dropped:
            assert hass.states.get(entity_id) is None
            continue
        assert any(
            registry.async_get_entity_id(platform, DOMAIN, unique_id) == entity_id
            for platform in (
                "sensor",
                "select",
                "binary_sensor",
                "switch",
                "number",
                "time",
            )
        )
        if registry.async_get(entity_id).disabled_by is not None:
            # Disabled by default (duplicate sensors #5314, technical sensors):
            # kept in the registry (asserted above), without a state.
            assert hass.states.get(entity_id) is None
            continue
        assert hass.states.get(entity_id) is not None
    ours = {
        e.unique_id
        for e in registry.entities.values()
        if e.platform == DOMAIN and e.config_entry_id == beta_entry.entry_id
    }
    assert ours == set(snapshot) - dropped

    view = _learned_view(beta_entry)
    planted = beta6_learning_document(beta_entry.entry_id)["data"]
    assert {d.isoformat() for d in view["days"]} == set(planted["days"])
    for day, (measured, count) in view["days"].items():
        assert list(measured) == planted["days"][day.isoformat()]["m"]
        assert count == planted["days"][day.isoformat()]["n"]
    assert view["balance"] == (planted["balance"]["ok"], planted["balance"]["total"])
    history = beta_entry.runtime_data.history
    await history.async_ensure_days([DAY_ONE])
    snapshot_row = history.snapshots(DAY_ONE)[0]
    assert snapshot_row.fingerprint == "0123456789abcdef"
    assert snapshot_row.predicted == (0.125,) * 96
    assert history.outcome(DAY_ONE).actual == (0.1,) * 96

    _, ems_key = _storage_keys(beta_entry.entry_id)
    assert ems_key not in hass_storage


async def test_old_handler_accepts_the_migrated_entry(
    hass: HomeAssistant, beta_entry: MockConfigEntry
) -> None:
    assert await async_migrate_entry(hass, beta_entry) is True
    snapshot = (
        beta_entry.version,
        beta_entry.minor_version,
        copy.deepcopy(dict(beta_entry.data)),
        copy.deepcopy(dict(beta_entry.options)),
    )

    assert await old_migrate(hass, beta_entry) is True

    assert snapshot == (
        beta_entry.version,
        beta_entry.minor_version,
        dict(beta_entry.data),
        dict(beta_entry.options),
    )


async def test_migrating_twice_gives_the_same_result(
    hass: HomeAssistant, hass_storage: dict, beta_entry: MockConfigEntry
) -> None:
    assert await async_migrate_entry(hass, beta_entry) is True
    first = (
        beta_entry.version,
        beta_entry.minor_version,
        copy.deepcopy(dict(beta_entry.data)),
        copy.deepcopy(dict(beta_entry.options)),
        copy.deepcopy(hass_storage),
    )
    assert await async_migrate_entry(hass, beta_entry) is True
    assert first == (
        beta_entry.version,
        beta_entry.minor_version,
        dict(beta_entry.data),
        dict(beta_entry.options),
        hass_storage,
    )


def _reset_steering_step(hass, entry) -> None:
    """Mutant: a step that rewrites the options of an entry already at (2, 18)."""
    options = {**entry.options, CONF_STEERING: DEFAULT_STEERING}
    hass.config_entries.async_update_entry(entry, options=options, minor_version=19)


async def _downgrade_run(
    hass: HomeAssistant,
    hass_storage: dict,
    entry: MockConfigEntry,
    *,
    mutant: bool = False,
) -> tuple[str, dict, dict]:
    """Set up a (2, 18) entry with code that only knows minor 1 (or the mutant)."""
    _, ems_key = _storage_keys(entry.entry_id)
    hass_storage[ems_key] = {
        "version": STORAGE_VERSION_EMS,
        "minor_version": 1,
        "key": ems_key,
        "data": LearnedState(load={"w": [0.25, 0.5]}).to_dict(),
    }
    raw_before = json.dumps(hass_storage[ems_key], sort_keys=True)
    options_before = dict(entry.options)

    minor = 19 if mutant else 1
    patches = [
        patch.object(integration, "CONFIG_ENTRY_MINOR_VERSION", minor),
        patch(
            "custom_components.alpha_ems_manager.const.CONFIG_ENTRY_MINOR_VERSION",
            minor,
        ),
        patch.object(AlphaEmsConfigFlow, "MINOR_VERSION", minor),
    ]
    if mutant:
        patches.append(
            patch.dict(integration._MINOR_STEPS, {(2, 18): _reset_steering_step})
        )
    for p in patches:
        p.start()
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    finally:
        for p in reversed(patches):
            p.stop()
    return raw_before, options_before, hass_storage


def _assert_downgrade_safe(
    entry: MockConfigEntry, raw_before: str, options_before: dict, storage: dict
) -> None:
    _, ems_key = _storage_keys(entry.entry_id)
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    # The control select writes the single control mode once at startup, and a
    # fresh entry maps to ``off`` (never toward ``active``). Nothing else moves.
    # The climate options are filled from the (empty) room store by setup (#5303).
    assert dict(entry.options) == {
        **options_before,
        CONF_CONTROL_MODE: "off",
        "climate_central_on": True,
        "climate_excluded_rooms": [],
    }
    assert json.dumps(storage[ems_key], sort_keys=True) == raw_before


async def test_new_code_at_minor_1_leaves_entry_and_ems_store_alone(
    hass: HomeAssistant, hass_storage: dict, beta_entry: MockConfigEntry
) -> None:
    assert await async_migrate_entry(hass, beta_entry) is True
    hass.config_entries.async_update_entry(
        beta_entry, options={**beta_entry.options, CONF_STEERING: STEERING_ALPHAESS_OWN}
    )
    result = await _downgrade_run(hass, hass_storage, beta_entry)
    _assert_downgrade_safe(beta_entry, *result)

    # Learned content is intact (read through a fresh setup at the real minor).
    learning_key, _ = _storage_keys(beta_entry.entry_id)
    document = hass_storage[learning_key]
    planted = beta6_learning_document(beta_entry.entry_id)["data"]
    assert {k: v["m"] for k, v in document["data"]["days"].items()} == {
        k: v["m"] for k, v in planted["days"].items()
    }
    assert document["data"]["balance"] == planted["balance"]


async def test_mutation_guard_fails_when_the_step_reruns_on_a_2_3_entry(
    hass: HomeAssistant, hass_storage: dict, beta_entry: MockConfigEntry
) -> None:
    assert await async_migrate_entry(hass, beta_entry) is True
    hass.config_entries.async_update_entry(
        beta_entry, options={**beta_entry.options, CONF_STEERING: STEERING_ALPHAESS_OWN}
    )
    result = await _downgrade_run(hass, hass_storage, beta_entry, mutant=True)
    # The options check itself must be what catches the mutant.
    with pytest.raises(AssertionError):
        assert dict(beta_entry.options) == result[1]
    with pytest.raises(AssertionError):
        _assert_downgrade_safe(beta_entry, *result)
