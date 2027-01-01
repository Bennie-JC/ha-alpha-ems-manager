"""Synthetic beta.63 and beta.64 installs plus a post-setup health helper.

Both releases store a config entry at ``version=2, minor_version=8``
(beta.64 did not change the minor version), so the two builders differ only in
the synthetic option values they carry. Everything here is invented data.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN

LOGGER_PREFIX = "custom_components.alpha_ems_manager"

#: Sensor keys that are legitimately unknown/unavailable on a synthetic install.
#: Keep it short; every key needs a one-line reason.
KNOWN_OPTIONAL_SENSOR_KEYS: frozenset[str] = frozenset(
    {
        # No solved plan after the first cycle of a synthetic install.
        "battery_planned_power",
        "economic_action",
        "next_planned_action",
        "minimum_soc_forecast",
        "lp_plan_series",
        "battery_throughput",
        "economic_value",
        "battery_roi",
        "ng_decision_explanation",
        "ng_plan_horizon",
        "ng_plan_net_cost",
        "ng_solve_time",
        "ng_net_return_today",
        "ng_net_return_month",
        "ng_net_return_week",
        "ng_net_return_year",
        "ng_start_advice_time",
        "ng_equivalent_cycles_today",
        "expected_net_import",
        "expected_net_export",
        "expected_energy_cost",
        # Finance sensors (#2025): no measured savings and no investment on a
        # synthetic install, so no net return or payback yet.
        "savings_vs_no_battery",
        "savings_vs_self_consumption",
        "net_return_after_wear",
        # Default net investment (#2818) makes the sensor exist; it stays
        # unknown until a realised benefit exists.
        "payback_battery",
        # No price data and no confirmed tariff on a synthetic install.
        "import_price",
        "export_price",
        "ng_tariffs_updated",
        # No learned load history or PV forecast, so nothing to predict.
        "expected_house_load_today",
        "expected_house_load_tomorrow",
        "expected_base_load",
        "expected_pv",
        "expected_base_load_today",
        "expected_base_load_tomorrow",
        "measured_load_so_far",
        "actual_load_so_far",
        "expected_remaining_load",
        "forecast_error_trend_load",
        "forecast_error_trend_pv",
        "forecast_reliability",
        "battery_efficiency",
        # No battery flow register day for today on a synthetic install.
        "battery_grid_charged_today",
        "battery_pv_charged_today",
        # Needs the emergency reserve, off in the synthetic installs.
        "emergency_backup_hours",
        # No EV configured.
        "ev_charge_plan",
        "ev_expected_soc_at_departure",
        "ev_expected_cost",
    }
)

#: Repair issue ids a synthetic install legitimately raises. The first cycle
#: after setup has no solved plan yet, so the runner reports ``lp_missing``.
KNOWN_SYNTHETIC_ISSUE_IDS: frozenset[str] = frozenset({"ems_fallback_lp_missing"})

_BASE_OPTIONS: dict[str, Any] = {
    "synthetic_marker": "upgrade-fixture",
    "unknown_future_key": "keep",
    # Backup/UPS settings of beta.63/64; the 2.9 migration drops them.
    "emergency_has_backup": True,
    "emergency_backup_max_kw": 5.0,
    "outage_detect_ups_bypass": "sensor.synthetic_ups",
}


def _entry(
    hass: HomeAssistant,
    title: str,
    options: Mapping[str, Any],
    data: Mapping[str, Any] | None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=title,
        version=2,
        minor_version=8,
        data=dict({"name": "Home"} if data is None else data),
        options=dict(options),
    )
    entry.add_to_hass(hass)
    return entry


def beta63_entry(
    hass: HomeAssistant, data: Mapping[str, Any] | None = None
) -> MockConfigEntry:
    """Add a beta.63-shaped entry (minor 8) to ``hass``."""
    return _entry(
        hass, "Synthetic beta.63", {**_BASE_OPTIONS, "release": "beta.63"}, data
    )


def beta64_entry(
    hass: HomeAssistant, data: Mapping[str, Any] | None = None
) -> MockConfigEntry:
    """Add a beta.64-shaped entry (minor 8) to ``hass``."""
    return _entry(
        hass,
        "Synthetic beta.64",
        {**_BASE_OPTIONS, "release": "beta.64", "synthetic_extra": {"a": [1, 2]}},
        data,
    )


def register_sensor(hass: HomeAssistant, entry: MockConfigEntry, key: str):
    """Pre-seed a sensor registry row with unique id ``<entry_id>_<key>``."""
    return er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_{key}",
        config_entry=entry,
        suggested_object_id=f"synthetic_{key}",
    )


def registry_snapshot(hass: HomeAssistant, entry: MockConfigEntry) -> list[tuple]:
    """Return the sorted registry content of ``entry`` for before/after checks."""
    registry = er.async_get(hass)
    return sorted(
        (e.entity_id, e.unique_id, e.platform, e.disabled_by, e.original_name)
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    )


def _key_of(entry: MockConfigEntry, unique_id: str) -> str:
    prefix = f"{entry.entry_id}_"
    return unique_id[len(prefix) :] if unique_id.startswith(prefix) else unique_id


async def assert_healthy_after_restart(
    hass: HomeAssistant, entry: MockConfigEntry, caplog
) -> None:
    """Set up, unload, set up again; then assert the install is healthy."""
    if entry.state is not ConfigEntryState.LOADED:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    issues = [
        i
        for i in ir.async_get(hass).issues.values()
        if i.domain == DOMAIN and i.issue_id not in KNOWN_SYNTHETIC_ISSUE_IDS
    ]
    assert not issues, f"repair issues present: {[i.issue_id for i in issues]}"

    bad = []
    registry = er.async_get(hass)
    for row in er.async_entries_for_config_entry(registry, entry.entry_id):
        if row.domain != "sensor":
            continue
        state = hass.states.get(row.entity_id)
        empty = state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE)
        if empty and _key_of(entry, row.unique_id) not in KNOWN_OPTIONAL_SENSOR_KEYS:
            bad.append(
                (_key_of(entry, row.unique_id), state.state if state else "missing")
            )
    assert not bad, f"sensors unknown/unavailable: {bad}"

    errors = [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.ERROR
        and (r.name == LOGGER_PREFIX or r.name.startswith(LOGGER_PREFIX + "."))
    ]
    assert not errors, f"ERROR records from the integration: {errors}"
