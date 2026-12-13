"""Authoritative old -> new key table for config entry option keys.

Workstream B owns this table; workstream H (the options pages and wizard)
reads it. ``RENAMED_KEYS`` maps a stored ``old_key`` to its ``new_key`` (value
moved, never overwriting an explicit value under the new key) or to ``None``
(the value is dropped and recorded in the ``migration_backup`` marker).
``UNCHANGED_KEYS`` lists every ``CONF_*`` key in ``const.py`` that keeps its
name. ``tests/test_config_keymap.py`` requires each ``CONF_*`` value to be
listed in exactly one of the two, so a new key cannot be forgotten.

The options page layout of beta.62 regroups the keys on pages without renaming
any of them, so ``RENAMED_KEYS`` is empty. Unknown keys are never touched.
The table is pure data: no Home Assistant import.
"""

from __future__ import annotations

from typing import Final

#: ``old_key -> new_key`` (value moved) or ``old_key -> None`` (value dropped).
RENAMED_KEYS: Final[dict[str, str | None]] = {}

#: Every ``CONF_*`` key that keeps its name.
UNCHANGED_KEYS: Final[frozenset[str]] = frozenset(
    {
        "airco_control_enabled",
        "airco_cool_above_c",
        "airco_device",
        "airco_heat_below_c",
        "airco_indoor_temperature_entity",
        "airco_outdoor_temperature_entity",
        "airco_planning_enabled",
        "airco_power_max_kw",
        "allow_battery_export",
        "allow_grid_charging",
        "alphaess_extended_allowlist",
        "auto_dashboard",
        "battery_capacity_kwh",
        "battery_efficiency_override",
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
        "boiler_control_enabled",
        "boiler_device",
        "boiler_forecast_enabled",
        "boiler_kwh_day_override",
        "boiler_planning_enabled",
        "boiler_power_max_kw",
        "boiler_t_max_c",
        "boiler_t_min_c",
        "boiler_temperature_entity",
        "boiler_volume_l",
        "contract_id",
        "control_execution_enabled",
        "control_export_margin_percent",
        "control_horizon_minutes",
        "daily_house_load_entity",
        "device_power_entities",
        "device_roles",
        "dry_run",
        "emergency_backup_max_kw",
        "emergency_calendar_entity",
        "emergency_critical_load_kw",
        "emergency_dso",
        "emergency_has_backup",
        "emergency_knmi_api_key",
        "emergency_latitude",
        "emergency_longitude",
        "emergency_postcode",
        "emergency_reserve_enabled",
        "emergency_target_announced",
        "emergency_target_elevated",
        "emergency_target_normal",
        "emergency_target_storm",
        "emergency_target_winter",
        "energy_prefill_sources",
        "energy_tax_eur_kwh",
        "energy_tax_table",
        "entsoe_token",
        "ev_charger_device",
        "ev_charger_entity",
        "ev_control_enabled",
        "ev_departure_time",
        "ev_kwh_day_override",
        "ev_max_current_a",
        "ev_planning_enabled",
        "ev_power_entity",
        "ev_power_max_w",
        "ev_power_min_w",
        "ev_required_energy_kwh",
        "export_floor_eur_kwh",
        "export_tax_refund_eur_kwh",
        "feed_in_fee_eur_kwh",
        "frank_entry_id",
        "grid_charge_budget_kwh",
        "grid_charge_margin_eur_per_kwh",
        "grid_export_energy_entity",
        "grid_power_entity",
        "grid_power_sign",
        "has_pv",
        "horizon_extended_enabled",
        "house_load_entity",
        "max_export_kw",
        "minimum_trade_gain_eur",
        "name",
        "other_one_time_credit_eur",
        "own_price_source_enabled",
        "own_price_source_order",
        "price_retention_days",
        "pv_curtail_supported",
        "pv_power_entity",
        "registry_remote_update",
        "schedule_charge_start",
        "schedule_charge_stop",
        "schedule_discharge_start",
        "schedule_discharge_stop",
        "schedule_enabled",
        "selected_solcast_site_ids",
        "solcast_entry_id",
        "steering",
        "supplier_id",
        "tariff_rules_from",
        "tax_reduction_eur_year",
        "tax_reduction_from",
        "use_pv_forecast",
        "user_terms",
        "weather_entity",
        "weather_fallback_entity",
        "weather_load_enabled",
    }
)
