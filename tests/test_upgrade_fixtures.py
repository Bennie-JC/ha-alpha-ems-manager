"""The synthetic beta.63/beta.64 upgrade fixtures and their health helper."""

from __future__ import annotations

import logging

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager.const import CONFIG_ENTRY_MINOR_VERSION, DOMAIN

from . import upgrade_fixtures as uf

RETIRED_BACKUP_KEYS = (
    "emergency_has_backup",
    "emergency_backup_max_kw",
    "outage_detect_ups_bypass",
)
BUILDERS = [uf.beta63_entry, uf.beta64_entry]


@pytest.mark.parametrize("builder", BUILDERS)
async def test_fixture_migrates_and_survives_two_restarts(
    hass: HomeAssistant, builder, config_data, source_entities, caplog
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = builder(hass, config_data)
    assert entry.minor_version == 8
    # Always created, not option-gated (#2075 removes option-gated orphans).
    seeded = uf.register_sensor(hass, entry, "system_status")
    await uf.assert_healthy_after_restart(hass, entry, caplog)
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    options = dict(entry.options)
    rows = uf.registry_snapshot(hass, entry)
    for key in RETIRED_BACKUP_KEYS:
        assert key not in options
    dropped = [d["key"] for d in options["migration_backup"]["dropped"]]
    assert sorted(dropped) == sorted(RETIRED_BACKUP_KEYS)
    assert any(r[0] == seeded.entity_id for r in rows)

    await uf.assert_healthy_after_restart(hass, entry, caplog)
    assert dict(entry.options) == options
    assert uf.registry_snapshot(hass, entry) == rows


@pytest.fixture(autouse=True)
def _before_price_burst_end(freezer) -> None:
    """Run in the morning: with no price source the notice only fires after 15:00."""
    freezer.move_to("2026-08-19 07:00:00+00:00")


@pytest.fixture
async def loaded(hass, config_data, source_entities, frank):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    return uf.beta64_entry(hass, config_data)


async def test_repair_issue_fails(hass, loaded, caplog) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        "synthetic",
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="synthetic",
    )
    with pytest.raises(AssertionError, match="repair issues"):
        await uf.assert_healthy_after_restart(hass, loaded, caplog)


async def test_unavailable_sensor_fails_unless_allowed(
    hass, loaded, caplog, monkeypatch
) -> None:
    uf.register_sensor(hass, loaded, "no_such_sensor_key")
    with pytest.raises(AssertionError, match="unknown/unavailable"):
        await uf.assert_healthy_after_restart(hass, loaded, caplog)
    monkeypatch.setattr(
        uf,
        "KNOWN_OPTIONAL_SENSOR_KEYS",
        uf.KNOWN_OPTIONAL_SENSOR_KEYS | {"no_such_sensor_key"},
    )
    await uf.assert_healthy_after_restart(hass, loaded, caplog)


async def test_integration_error_log_fails(hass, loaded, caplog) -> None:
    logging.getLogger("custom_components.alpha_ems_manager.x").error("boom")
    with pytest.raises(AssertionError, match="ERROR records"):
        await uf.assert_healthy_after_restart(hass, loaded, caplog)


async def test_other_logger_errors_are_ignored(hass, loaded, caplog) -> None:
    logging.getLogger("some.other.logger").error("not ours")
    logging.getLogger("custom_components.alpha_ems_manager_other").error("not ours")
    await uf.assert_healthy_after_restart(hass, loaded, caplog)
