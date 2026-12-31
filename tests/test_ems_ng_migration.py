"""Config-entry minor migrations up to (2, 7): steering, legacy_dp, FQP, DP sensors."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _MINOR_STEPS, async_migrate_entry
from custom_components.alpha_ems_manager.config_flow import AlphaEmsConfigFlow
from custom_components.alpha_ems_manager.const import (
    CONF_CONTRACT_ID,
    CONF_FRANK_ENTRY_ID,
    CONF_STEERING,
    CONF_SUPPLIER_ID,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DEFAULT_STEERING,
    DOMAIN,
    DOMAIN_FRANK,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.history_store import ForecastHistoryStore
from custom_components.alpha_ems_manager.storage import LearningStore
from tests.fixtures.beta59 import entry as beta59

DATA = {"name": "Home", "house_load_entity": "sensor.load"}
OWN: dict = {}
OPTIONS = {"control_horizon_minutes": 35, "custom": [1, 2]}


def _opts(entry):
    """Options without the backup marker and the add-only 2.9, 2.17 and 2.18 keys."""
    return {
        k: v
        for k, v in entry.options.items()
        if k
        not in (
            "migration_backup",
            "value_origin",
            "ev_control_stage",
            "inverter_ac_max_kw",
            "inverter_model",
            "boiler_comfort_c",
        )
        and not k.startswith("permit_")
    }


def _after(options):
    """Options as the 2.13 step leaves them: the horizon key under retired."""
    out = dict(options)
    if "control_horizon_minutes" in out:
        retired = dict(out.get("_retired_options") or {})
        retired.setdefault(
            "control_horizon_minutes", out.pop("control_horizon_minutes")
        )
        out["_retired_options"] = retired
    return out


def _entry(hass, *, version=2, minor=1, data=None, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=version,
        minor_version=minor,
        data=dict(DATA if data is None else data),
        options=dict(OPTIONS if options is None else options),
    )
    entry.add_to_hass(hass)
    return entry


def test_versions_are_declared() -> None:
    assert CONFIG_ENTRY_VERSION == 2
    assert CONFIG_ENTRY_MINOR_VERSION == 18
    # A constant bump without a migration step (or a step without a bump) fails.
    assert max(minor for _, minor in _MINOR_STEPS) + 1 == CONFIG_ENTRY_MINOR_VERSION
    assert AlphaEmsConfigFlow.VERSION == 2
    assert AlphaEmsConfigFlow.MINOR_VERSION == CONFIG_ENTRY_MINOR_VERSION


async def test_2_1_migrates_to_2_4_and_preserves_everything(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert dict(entry.data) == DATA
    assert _opts(entry) == _after({**OPTIONS, CONF_STEERING: STEERING_EMS_LP, **OWN})
    assert DEFAULT_STEERING == STEERING_EMS_LP


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("legacy_dp", STEERING_EMS_LP),
        (STEERING_EMS_LP, STEERING_EMS_LP),
        (STEERING_ALPHAESS_OWN, STEERING_ALPHAESS_OWN),
        ("nonsense", "nonsense"),
    ],
)
async def test_2_2_steering_table(
    hass: HomeAssistant, stored: str, expected: str
) -> None:
    entry = _entry(hass, minor=2, options={**OPTIONS, CONF_STEERING: stored})
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert dict(entry.data) == DATA
    assert _opts(entry) == _after({**OPTIONS, CONF_STEERING: expected, **OWN})
    # A second pass changes nothing.
    assert await async_migrate_entry(hass, entry) is True
    assert _opts(entry) == _after({**OPTIONS, CONF_STEERING: expected, **OWN})


async def test_2_2_without_steering_stays_without_it(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=2)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert _opts(entry) == _after({**OPTIONS, **OWN})


async def test_existing_steering_is_kept(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={CONF_STEERING: STEERING_EMS_LP})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert entry.options[CONF_STEERING] == STEERING_EMS_LP


async def test_migration_is_idempotent(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    assert await async_migrate_entry(hass, entry) is True
    snapshot = (dict(entry.data), _opts(entry), entry.minor_version)
    assert await async_migrate_entry(hass, entry) is True
    assert (dict(entry.data), _opts(entry), entry.minor_version) == snapshot


async def test_v1_is_still_refused(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry(hass, version=1, minor=1)
    with caplog.at_level(logging.ERROR):
        assert await async_migrate_entry(hass, entry) is False
    assert "cannot be converted to the version 2 model" in caplog.text
    assert CONF_STEERING not in entry.options
    assert entry.minor_version == 1


async def test_newer_major_returns_false(hass: HomeAssistant) -> None:
    entry = _entry(hass, version=3, minor=1)
    assert await async_migrate_entry(hass, entry) is False
    assert CONF_STEERING not in entry.options


async def test_newer_minor_is_left_unchanged(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=13)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.data) == DATA
    assert _opts(entry) == OPTIONS


async def test_migration_never_touches_the_stores(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    boom = AssertionError("store accessed during migration")
    with (
        patch.object(LearningStore, "__init__", side_effect=boom),
        patch.object(ForecastHistoryStore, "__init__", side_effect=boom),
        patch.object(LearningStore, "async_load", side_effect=boom, create=True),
        patch.object(LearningStore, "async_save", side_effect=boom, create=True),
        patch.object(ForecastHistoryStore, "async_load", side_effect=boom, create=True),
        patch.object(ForecastHistoryStore, "async_save", side_effect=boom, create=True),
    ):
        assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION


# --- (2, 3) -> (2, 4): FQP setup onto the own engine and the Frank profile ---

FQP_KEYS = {
    CONF_SUPPLIER_ID: "frank-energie",
    CONF_CONTRACT_ID: "dynamic",
}


def _beta59(hass, *, data=None, options=None, minor=3):
    return _entry(
        hass,
        minor=minor,
        data=beta59.DATA_WITH_FRANK if data is None else data,
        options=beta59.OPTIONS if options is None else options,
    )


def _issue(hass):
    return ir.async_get(hass).async_get_issue(DOMAIN, "fqp_no_longer_needed")


async def test_2_3_fqp_entry_migrates_losslessly_to_the_own_engine(
    hass: HomeAssistant,
) -> None:
    entry = _beta59(hass)
    unique_id, entry_id = entry.unique_id, entry.entry_id
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert dict(entry.data) == beta59.DATA_WITH_FRANK
    assert entry.data[CONF_FRANK_ENTRY_ID] == beta59.FRANK_ENTRY_ID
    assert _opts(entry) == _after({**beta59.OPTIONS, **FQP_KEYS})
    assert (entry.unique_id, entry.entry_id) == (unique_id, entry_id)


async def test_2_3_without_frank_adds_only_the_own_engine_and_no_issue(
    hass: HomeAssistant,
) -> None:
    entry = _beta59(hass, data=beta59.DATA_WITHOUT_FRANK)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert _opts(entry) == _after({**beta59.OPTIONS, **OWN})
    assert _issue(hass) is None


async def test_user_set_keys_are_never_overwritten(hass: HomeAssistant) -> None:
    mine = {
        CONF_SUPPLIER_ID: "tibber",
        CONF_CONTRACT_ID: "fixed",
    }
    entry = _beta59(hass, options={**beta59.OPTIONS, **mine})
    assert await async_migrate_entry(hass, entry) is True
    assert _opts(entry) == _after({**beta59.OPTIONS, **mine})


async def test_a_user_supplier_without_contract_gets_no_frank_contract(
    hass: HomeAssistant,
) -> None:
    entry = _beta59(hass, options={**beta59.OPTIONS, CONF_SUPPLIER_ID: "tibber"})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options[CONF_SUPPLIER_ID] == "tibber"
    assert CONF_CONTRACT_ID not in entry.options


async def test_migration_raises_the_fqp_repairs_issue(hass: HomeAssistant) -> None:
    entry = _beta59(hass)
    assert await async_migrate_entry(hass, entry) is True
    issue = _issue(hass)
    assert issue is not None
    assert issue.is_fixable is False
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == "fqp_no_longer_needed"


async def test_2_6_entry_is_untouched_and_raises_no_issue(
    hass: HomeAssistant,
) -> None:
    entry = _beta59(hass, minor=6)
    before = (dict(entry.data), _after(_opts(entry)))
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert (dict(entry.data), _opts(entry)) == before
    assert _issue(hass) is None


async def test_issue_is_deleted_on_setup_when_no_fqp_entry_remains(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import async_setup_entry

    entry = _beta59(
        hass, minor=4, data={**beta59.DATA_WITH_FRANK, "house_load_entity": ""}
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        "fqp_no_longer_needed",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="fqp_no_longer_needed",
    )
    # An FQP entry exists: the notice stays (setup then fails on the empty source).
    MockConfigEntry(domain=DOMAIN_FRANK).add_to_hass(hass)
    with pytest.raises(ConfigEntryError):
        await async_setup_entry(hass, entry)
    assert _issue(hass) is not None
    # The user removed FQP: the next setup clears it.
    for frank in hass.config_entries.async_entries(DOMAIN_FRANK):
        await hass.config_entries.async_remove(frank.entry_id)
    with pytest.raises(ConfigEntryError):
        await async_setup_entry(hass, entry)
    assert _issue(hass) is None


def _create_fqp_issue(hass: HomeAssistant) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        "fqp_no_longer_needed",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="fqp_no_longer_needed",
    )


async def test_dismissed_issue_is_deleted_on_setup_with_fqp_entry(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import async_setup_entry

    entry = _beta59(
        hass, minor=4, data={**beta59.DATA_WITH_FRANK, "house_load_entity": ""}
    )
    _create_fqp_issue(hass)
    MockConfigEntry(domain=DOMAIN_FRANK).add_to_hass(hass)
    ir.async_ignore_issue(hass, DOMAIN, "fqp_no_longer_needed", True)
    assert _issue(hass).dismissed_version is not None
    with pytest.raises(ConfigEntryError):
        await async_setup_entry(hass, entry)
    assert _issue(hass) is None


async def test_not_dismissed_issue_stays_on_setup_with_fqp_entry(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import async_setup_entry

    entry = _beta59(
        hass, minor=4, data={**beta59.DATA_WITH_FRANK, "house_load_entity": ""}
    )
    _create_fqp_issue(hass)
    MockConfigEntry(domain=DOMAIN_FRANK).add_to_hass(hass)
    with pytest.raises(ConfigEntryError):
        await async_setup_entry(hass, entry)
    assert _issue(hass) is not None


async def test_dismissed_issue_without_fqp_entry_is_deleted_and_other_issue_kept(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import _clear_fqp_notice

    _create_fqp_issue(hass)
    ir.async_create_issue(
        hass,
        DOMAIN,
        "dashboard_modified",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="dashboard_modified",
    )
    ir.async_ignore_issue(hass, DOMAIN, "fqp_no_longer_needed", True)
    _clear_fqp_notice(hass)
    assert _issue(hass) is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, "dashboard_modified")


async def test_clear_fqp_notice_without_issue_does_not_fail(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import _clear_fqp_notice

    MockConfigEntry(domain=DOMAIN_FRANK).add_to_hass(hass)
    _clear_fqp_notice(hass)
    assert _issue(hass) is None


async def test_issue_is_deleted_on_entry_removal_when_no_fqp_entry_remains(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import async_remove_entry

    entry = _beta59(hass, minor=4)
    ir.async_create_issue(
        hass,
        DOMAIN,
        "fqp_no_longer_needed",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="fqp_no_longer_needed",
    )
    frank = MockConfigEntry(domain=DOMAIN_FRANK)
    frank.add_to_hass(hass)
    await async_remove_entry(hass, entry)
    assert _issue(hass) is not None
    await hass.config_entries.async_remove(frank.entry_id)
    await async_remove_entry(hass, entry)
    assert _issue(hass) is None


# --- (2, 4) -> (2, 5): retired DP-tied sensors leave the registry (#637) ---


def _register(hass, entry, suffix, *, prefix=None, domain="sensor", platform=DOMAIN):
    registry = er.async_get(hass)
    unique_id = f"{entry.entry_id if prefix is None else prefix}_{suffix}"
    return registry.async_get_or_create(
        domain,
        platform,
        unique_id,
        config_entry=entry,
        suggested_object_id=f"invented_{suffix}",
    )


async def test_2_4_removes_only_the_three_retired_sensors(hass: HomeAssistant) -> None:
    """#637 (2.4 to 2.5): exact match; economic_value and planned power stay."""
    entry = _entry(hass, minor=4)
    other = _entry(hass, minor=4)
    retired = [
        _register(hass, entry, key)
        for key in (
            "battery_recommendation",
            "current_campaign",
            "last_campaign_result",
        )
    ]
    kept = [
        _register(hass, entry, key)
        for key in ("economic_value", "battery_planned_power")
    ]
    # Another config entry with the same suffix, and another platform.
    foreign = _register(hass, other, "current_campaign")
    other_platform = _register(hass, entry, "last_campaign_result", platform="other")

    assert await async_migrate_entry(hass, entry) is True

    registry = er.async_get(hass)
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    for registered in retired:
        assert registry.async_get(registered.entity_id) is None
    for registered in (*kept, foreign, other_platform):
        assert registry.async_get(registered.entity_id) is not None
    # A second pass is a no-op.
    assert await async_migrate_entry(hass, entry) is True
    for registered in kept:
        assert registry.async_get(registered.entity_id) is not None


async def test_2_4_cleanup_matches_the_unique_id_exactly(
    hass: HomeAssistant,
) -> None:
    """Only ``<entry_id>_<key>`` is removed; an id ending in it stays (#2075)."""
    entry = _entry(hass, minor=4)
    exact = _register(hass, entry, "current_campaign")
    registered = _register(hass, entry, "current_campaign", prefix="legacy")
    assert await async_migrate_entry(hass, entry) is True
    assert er.async_get(hass).async_get(exact.entity_id) is None
    assert er.async_get(hass).async_get(registered.entity_id) is not None


async def test_2_6_moves_retired_options_into_retired_options(
    hass: HomeAssistant,
) -> None:
    entry = _entry(
        hass,
        minor=6,
        options={**OPTIONS, "ev_label": "Car", "boiler_control_confirmed": True},
    )
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert dict(entry.data) == DATA
    assert _opts(entry) == _after(
        {
            **OPTIONS,
            "_retired_options": {"ev_label": "Car", "boiler_control_confirmed": True},
        }
    )
    # A second pass is a no-op.
    snapshot = _opts(entry)
    assert await async_migrate_entry(hass, entry) is True
    assert _opts(entry) == snapshot


async def test_2_6_without_retired_options_is_unchanged(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=6)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert _opts(entry) == _after(OPTIONS)
    assert set(entry.options["_retired_options"]) == {"control_horizon_minutes"}


async def test_2_6_never_overwrites_existing_retired_entry(
    hass: HomeAssistant,
) -> None:
    entry = _entry(
        hass,
        minor=6,
        options={
            **OPTIONS,
            "ev_label": "New",
            "_retired_options": {"ev_label": "Old", "other": 1},
        },
    )
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options["_retired_options"] == {
        "ev_label": "Old",
        "other": 1,
        "control_horizon_minutes": 35,
    }
    assert "ev_label" not in entry.options


async def test_newer_minor_version_is_left_untouched(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=13, options={**OPTIONS, "ev_label": "Car"})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert entry.options["ev_label"] == "Car"


async def test_migration_adds_no_investment_amounts(hass: HomeAssistant) -> None:
    """Add-only: old keys stay, none of the per-device amounts is written."""
    options = {**OPTIONS, "battery_investment_eur": 5000.0}
    entry = _entry(hass, options=options)
    assert await async_migrate_entry(hass, entry) is True
    for key, value in _after(OPTIONS).items():
        assert entry.options[key] == value
    assert entry.options["battery_investment_eur"] == 5000.0
    for key in (
        "boiler_investment_eur",
        "pv_investment_eur",
        "heat_pump_investment_eur",
    ):
        assert key not in entry.options
        assert key not in entry.data


async def test_2_13_moves_the_unread_horizon_key_into_retired_options(
    hass: HomeAssistant,
) -> None:
    """AC-1: the value is kept under ``_retired_options``; others untouched."""
    entry = _entry(hass, minor=12, options={**OPTIONS, "unknown": {"a": 1}})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert _opts(entry) == {
        "custom": [1, 2],
        "unknown": {"a": 1},
        "_retired_options": {"control_horizon_minutes": 35},
    }


async def test_2_13_without_the_key_creates_no_container(hass: HomeAssistant) -> None:
    """AC-2: nothing to move, nothing invented."""
    entry = _entry(hass, minor=12, options={"custom": [1, 2]})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert _opts(entry) == {"custom": [1, 2]}


async def test_2_13_keeps_an_existing_retired_value(hass: HomeAssistant) -> None:
    """AC-2: an existing ``_retired_options`` entry is never overwritten."""
    entry = _entry(
        hass,
        minor=12,
        options={
            "control_horizon_minutes": 35,
            "_retired_options": {"control_horizon_minutes": 10, "ev_label": "Car"},
        },
    )
    assert await async_migrate_entry(hass, entry) is True
    assert _opts(entry) == {
        "_retired_options": {"control_horizon_minutes": 10, "ev_label": "Car"}
    }
