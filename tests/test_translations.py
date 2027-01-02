"""Translations, checked through Home Assistant's own translation loader.

The tests never read the JSON files directly. They drive the real flows, take
the field list from the schema Home Assistant actually renders, and resolve every
key through ``async_get_translations`` -- so a field added to a form without a
matching translation fails here rather than showing a raw key to the user.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.config_flow import (
    _supplier_terms_placeholders,
    _supplier_terms_schema,
)
from custom_components.alpha_ems_manager.const import (
    BATTERY_SIGN_OPTIONS,
    DOMAIN,
    GRID_SIGN_OPTIONS,
    STEERING_OPTIONS,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Source,
    load_bundled,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import UserTerms

LANGUAGES = ("en", "nl")

#: The options flow is a menu of three pages. All are checked, in order.
EXPECTED_OPTIONS_MENU = (
    "grid",
    "solar",
    "battery",
    "ev",
    "boiler",
    "airco",
    "climate_automation",
    "outage_priorities",
    "emergency",
    "supplier",
    "supplier_advanced",
    "economics",
    "preferences",
    "control_mode",
    "control",
    "energy",
    "advanced",
    "control_targets",
    "dashboard_rebuild",
    "rooms",
)
#: Pages behind the advanced menu entry rather than the top menu.
TOP_MENU_HIDDEN = frozenset(
    {
        "supplier_advanced",
        "control",
        "energy",
        "advanced",
        "control_targets",
        "dashboard_rebuild",
        "rooms",
    }
)

EMERGENCY_CLEAR_OPTIONS = (
    "emergency_knmi_api_key",
    "emergency_postcode",
    "emergency_critical_load_kw",
    "emergency_calendar_entity",
    "outage_areas",
    "outage_devices",
    "outage_entities",
)

ROOM_FIELDS = [
    "name",
    "airco_entity",
    "temperature_sensor",
    "internal_sensor",
    "presence_sensor",
    "energy_meter",
    "comfort_temperature_c",
    "away_temperature_c",
    "day_profile",
    "night_profile",
    "mode",
    "stage",
]
ROOM_CLEARABLE = (
    "temperature_sensor",
    "internal_sensor",
    "presence_sensor",
    "energy_meter",
    "day_profile",
    "night_profile",
)
#: One stored room so the pick steps (edit, remove) render a form.
SEED_ROOMS = [{"id": "test_room", "name": "Test room", "airco_entity": "climate.test"}]

EXPECTED_OPTIONS_FIELDS: dict[str, list[str]] = {
    # #4036: the central climate switch and the rooms in automatic control.
    "climate_automation": ["central_on", "auto_rooms"],
    # The consent page: central mode, one permit per device, airco device list.
    "control_mode": [
        "control_mode",
        "permit_battery",
        "permit_ev",
        "permit_boiler",
        "permit_airco",
        "permit_pv_curtail",
        "execution_single_authority",
        "execution_stop_on_live_hold",
        "execution_stop_wait_dispatch_inactive",
        "dispatch_readback_settle",
        "execution_post_stop_peak_shadow",
        "execution_hold_after_charge_stop",
        "execution_open_row_refresh",
        "open_row_for_published_grid_charge",
        "open_row_after_campaign_boundary",
        "execution_carry_within_soc_step",
        "plan_rows_suppress_charge_near_full",
        "start_cooldown_after_stage_a_hold_exempt",
        "export_running_quarter_row",
        "deadman_review_after_stop_guard",
        "execution_safe_start_order",
        "boiler_release_on_gate_close",
        "plan_quarter_start_soc_anchor",
        "plan_charge_keep_min_price_advantage",
        "airco_devices",
    ],
    "energy": ["energy_prefill_sources"],
    "dashboard_rebuild": ["confirm"],
    # Climate rooms: a menu (no fields), add, pick, edit (with clear boxes), remove.
    "rooms": [],
    "room_add": ROOM_FIELDS,
    "room_edit": ["room"],
    "room_edit_details": [*ROOM_FIELDS, *(f"clear_{k}" for k in ROOM_CLEARABLE)],
    "room_remove": ["room"],
    "room_settings": ["room_override_minutes"],
    # Write targets, auto-filled from discovery; the keys are the old ones.
    "control_targets": [
        "ev_charger_entity",
        "ev_limit_readback_entity",
        "ev_charger_device",
        "ev_charge_switch_entity",
        "ev_current_number_entity",
        "ev_power_number_entity",
        "ev_mode_select_entity",
        "boiler_device",
        "airco_device",
    ],
    # Overrides of learned values; the learned figure itself is a placeholder.
    "advanced": [
        "battery_efficiency_override",
        "boiler_kwh_day_override",
        "ev_kwh_day_override",
        "netting_ytd_balance_kwh",
        "netting_baseline_kwh",
        "netting_baseline_date",
        "netting_period_start_month",
        "netting_period_start_day",
        "grid_power_alt_entity",
        "grid_source_override",
        "pv_power_alt_entity",
        "pv_source_override",
        # Technical economics and price-source settings.
        "minimum_trade_gain_eur",
        "grid_charge_margin_eur_per_kwh",
        "min_charge_net_benefit_eur",
        "battery_throughput_cost_eur_per_kwh",
        "battery_export_margin_eur_per_kwh",
        "battery_hold_threshold_eur_per_kwh",
        "export_uncertainty_cap_eur_per_kwh",
        "own_price_source_order",
        "entsoe_token",
        "price_retention_days",
        # Technical optional meters, moved here from the grid page.
        "daily_house_load_entity",
        "grid_import_energy_entity",
        "grid_export_energy_entity",
        "inverter_grid_import_energy_entity",
        "inverter_grid_export_energy_entity",
        "battery_charge_energy_entity",
        "battery_discharge_energy_entity",
        "probe_hub",
        "probe_unit",
        "probe_interval",
        "managed_backup_reserve",
        "inverter_guards_reserve",
        "hold_value_worthy",
        "hold_value_cumulative",
        "terminal_outlook_net_load",
        "terminal_daytype_shadow",
        "estimated_price_cap",
        "tolerate_role_gaps",
        "financial_hold_hysteresis",
        "grid_margin_single_count",
        "pv_charge_surplus_only",
        "release_last_slot_without_night_charge",
        "reserve_slot_requires_grid_charge",
        "holiday_period_day_type",
        "export_campaign_min_kwh",
        "write_budget_constraint",
        "planner_cap_rows_on_achievable_power",
        "quarter_handover_continues",
        "planned_action_follows_model",
        "quarter_start_same_tick",
        "serialize_control_writes",
        "boiler_draw_lp_consistent",
        "evening_hold_probe",
        "planner_variant_shadow",
        "regret_gap_tolerant_issued",
        "regret_issued_min_coverage",
        "learned_base_subtract_airco",
        "learning_skip_infeasible_plan_days",
        "learning_skip_external",
        "clear_daily_house_load_entity",
        "clear_grid_import_energy_entity",
        "clear_grid_export_energy_entity",
        "clear_inverter_grid_import_energy_entity",
        "clear_inverter_grid_export_energy_entity",
        "clear_battery_charge_energy_entity",
        "clear_battery_discharge_energy_entity",
        "clear_battery_efficiency_override",
        "clear_boiler_kwh_day_override",
        "clear_ev_kwh_day_override",
        "clear_netting_ytd_balance_kwh",
        "clear_netting_baseline_kwh",
        "clear_netting_baseline_date",
        "clear_netting_period_start_month",
        "clear_netting_period_start_day",
        "clear_grid_power_alt_entity",
        "clear_pv_power_alt_entity",
    ],
    "emergency": [
        "emergency_reserve_enabled",
        "emergency_reserve_override_percent",
        "emergency_reserve_allow_load_below_target",
        "emergency_critical_load_kw",
        "emergency_latitude",
        "emergency_longitude",
        "emergency_postcode",
        "emergency_dso",
        "emergency_knmi_api_key",
        "emergency_calendar_entity",
        "emergency_clear_fields",
        "emergency_target_normal",
        "emergency_target_winter",
        "emergency_target_elevated",
        "emergency_target_storm",
        "emergency_target_announced",
        "emergency_winter_start_month",
        "emergency_winter_end_month",
        "outage_areas",
        "outage_devices",
        "outage_entities",
        "outage_automatic_control",
        "outage_private_simulation_approved",
        "outage_work_mode_bad_values",
        "outage_numeric_ups_code_enabled",
    ],
    "outage_priorities": [
        "outage_balance_profile",
        "outage_phase_limit_kw",
        "outage_voltage_threshold_v",
        "outage_duration_p50_hours",
        "outage_duration_p90_hours",
        "outage_min_dwell_minutes",
        "outage_protected_extra",
        "outage_phase_voltage_1",
        "outage_phase_voltage_2",
        "outage_phase_voltage_3",
    ],
    "grid": [
        "house_load_entity",
        "grid_power_entity",
        "grid_power_sign",
        "frank_entry_id",
        "clear_frank_entry_id",
    ],
    "solar": [
        "has_pv",
        "pv_power_entity",
        "use_pv_forecast",
        "solcast_entry_id",
        "clear_pv_power_entity",
        "clear_solcast_entry_id",
    ],
    "battery": [
        "battery_soc_entity",
        "battery_power_entity",
        "battery_power_sign",
        # Optional here, unlike in the config flow: an installation upgrading
        # from an earlier release has none of the three hardware figures, and
        # forcing all three before a minimum state of charge could be changed
        # would be a worse form than one that lets them be filled in later.
        "battery_capacity_kwh",
        "battery_min_soc_percent",
        "battery_max_charge_kw",
        "battery_max_discharge_kw",
        "inverter_ac_max_kw",
        "inverter_model",
        "clear_battery_capacity_kwh",
        "clear_battery_max_charge_kw",
        "clear_battery_max_discharge_kw",
        "clear_inverter_ac_max_kw",
        "clear_inverter_model",
    ],
    # Phase 4. Two fields, both with defaults. The execution-enable key is
    # deliberately absent: while the release barrier makes it unable to change
    # anything, offering it would promise a capability that does not exist.
    # MIGRATE-006. ``control_horizon_minutes`` was withdrawn in beta.33: it was
    # shown as "Command duration" and governed nothing a Live run did, because the
    # Dispatch dead-man is the internal alternating twenty/twenty-five. Its
    # absence from this list is what keeps the schema and both translation files
    # from drifting apart -- an orphaned label is exactly how a withdrawn setting
    # comes back looking configurable.
    # Advanced control. Airco, boiler and weather moved to `heating`, steering
    # to `preferences`.
    "control": [
        "control_export_margin_percent",
        "grid_charge_budget_kwh",
        "control_execution_enabled",
        "dry_run",
        # Managed dashboard install and update (default on).
        "auto_dashboard",
        "alphaess_extended_allowlist",
        "horizon_extended_enabled",
        "pv_curtail_supported",
        "schedule_enabled",
        "schedule_charge_start",
        "schedule_charge_stop",
        "schedule_discharge_start",
        "schedule_discharge_stop",
        # Older per-device flags; the permits on `control_mode` replace them.
        "airco_control_enabled",
        "ev_control_enabled",
        "clear_schedule_charge_start",
        "clear_schedule_charge_stop",
        "clear_schedule_discharge_start",
        "clear_schedule_discharge_stop",
    ],
    # Phase 8. Three fields, all with defaults. The two opt-ins *are* offered,
    # unlike the execution enable, and the difference is that they change the
    # published plan: turning grid charging on moves the economic action, the
    # value forgone and the per-run diagnostics without a command being sent.
    # EV planning and charger. Departure and energy moved to `preferences`,
    # the boiler fields to `heating`.
    # One EV page: planning, charger limits, sensors and the vehicle. The
    # write targets are on `control_targets`.
    "ev": [
        "ev_power_entity",
        "ev_planning_enabled",
        "ev_shadow_joint_enabled",
        "ev_hold_when_idle_enabled",
        "ev_write_without_readback",
        "ev_require_exit_checks",
        "ev_departure_time",
        "ev_required_energy_kwh",
        "ev_power_min_w",
        "ev_power_max_w",
        "ev_max_current_a",
        "ev_soc_entity",
        "ev_state_entity",
        "ev_soc_age_entity",
        "ev_charge_limit_entity",
        "ev_plug_entity",
        "ev_energy_added_entity",
        "ev_control_stage",
        "ev_soc_max_age_min",
        "ev_battery_kwh",
        "ev_min_soc",
        "ev_target_soc",
        "ev_target_soc_override",
        "ev_charge_efficiency",
        "ev_phases",
        "ev_departure_mon",
        "ev_departure_tue",
        "ev_departure_wed",
        "ev_departure_thu",
        "ev_departure_fri",
        "ev_departure_sat",
        "ev_departure_sun",
        "ev_window_start",
        "ev_window_end",
        "ev_charge_stop_enabled",
        "ev_charge_stop_time",
        "ev_manual_kwh",
        "ev_manual_km",
        "ev_kwh_per_100km",
        "ev_grid_import_limit_kw",
        "ev_unknown_soc_min_target",
        "ev_unknown_soc_wait_min",
        "clear_ev_power_entity",
        "clear_ev_charge_stop_time",
        "clear_ev_departure_mon",
        "clear_ev_departure_tue",
        "clear_ev_departure_wed",
        "clear_ev_departure_thu",
        "clear_ev_departure_fri",
        "clear_ev_departure_sat",
        "clear_ev_departure_sun",
        "clear_ev_window_start",
        "clear_ev_window_end",
        "clear_ev_manual_kwh",
        "clear_ev_manual_km",
        "clear_ev_kwh_per_100km",
        "clear_ev_grid_import_limit_kw",
        "clear_ev_unknown_soc_min_target",
        "clear_ev_unknown_soc_wait_min",
    ],
    # Trading and battery economics; the supplier and tariff fields are on `supplier`.
    "economics": [
        "max_export_kw",
        "grid_connection_a_per_phase",
        "grid_phase_power_entity_l1",
        "grid_phase_power_entity_l2",
        "grid_phase_power_entity_l3",
        "allow_grid_charging",
        "allow_battery_export",
        "dwell_run_shift",
        "financial_hold_between_charges",
        "financial_hold_slot_protection",
        "financial_raise_min_benefit_floor",
        "financial_keep_adjacent_hold",
        "financial_cap_reserve_at_soc",
        "named_refusal_no_open_quarter",
        "battery_investment_eur",
        "battery_subsidy_eur",
        "battery_expected_life_cycles",
        "battery_warranty_cycles",
        "battery_residual_value_percent",
        "calendar_life_years",
        "marginal_wear_floor",
        "battery_wear_basis",
        "other_one_time_credit_eur",
        "battery_investment_date",
        "boiler_investment_eur",
        "pv_investment_eur",
        "heat_pump_investment_eur",
        "battery_investment_require_configured",
        "clear_max_export_kw",
        "clear_grid_connection_a_per_phase",
        "clear_grid_phase_power_entity_l1",
        "clear_grid_phase_power_entity_l2",
        "clear_grid_phase_power_entity_l3",
        "clear_battery_investment_eur",
        "clear_battery_subsidy_eur",
        "clear_other_one_time_credit_eur",
        "clear_battery_investment_date",
        "clear_boiler_investment_eur",
        "clear_pv_investment_eur",
        "clear_heat_pump_investment_eur",
    ],
    # Boiler and airco: one page each, planning inputs only.
    "boiler": [
        "boiler_planning_enabled",
        "boiler_power_max_kw",
        "boiler_volume_l",
        "boiler_temperature_entity",
        "boiler_energy_entity",
        "boiler_power_entity",
        "boiler_t_min_c",
        "boiler_t_max_c",
        "boiler_comfort_c",
        "clear_boiler_temperature_entity",
        "clear_boiler_energy_entity",
        "clear_boiler_power_entity",
    ],
    "airco": [
        "airco_planning_enabled",
        "airco_outdoor_temperature_entity",
        "airco_indoor_temperature_entity",
        "airco_power_max_kw",
        "airco_heat_below_c",
        "airco_cool_above_c",
        "weather_load_enabled",
        "weather_load_add_back_flex",
        "weather_entity",
        "weather_fallback_entity",
        "clear_airco_outdoor_temperature_entity",
        "clear_airco_indoor_temperature_entity",
        "clear_weather_entity",
        "clear_weather_fallback_entity",
    ],
    # Only the shared schema helper's savings choice; devices have their pages.
    "preferences": ["savings_vs_comfort"],
    # Supplier, tariff and price-source fields.
    "supplier": [
        "supplier_id",
        "contract_id",
        "clear_supplier_id",
        "clear_contract_id",
    ],
    # Statutory values and fees; empty means automatic.
    "supplier_advanced": [
        "energy_tax_eur_kwh",
        "export_tax_refund_eur_kwh",
        "export_floor_eur_kwh",
        "feed_in_fee_eur_kwh",
        "energy_tax_table",
        "tax_reduction_eur_year",
        "tax_reduction_from",
        "registry_remote_update",
        "clear_energy_tax_eur_kwh",
        "clear_export_tax_refund_eur_kwh",
        "clear_feed_in_fee_eur_kwh",
        "clear_export_floor_eur_kwh",
    ],
}

# Lower bound only: tests/test_flow_error_keys.py collects the real key set from
# the source with ast, and these lists must stay inside it.
CONFIG_ERRORS = (
    "entity_not_found",
    "invalid_power_entity",
    "entity_not_numeric",
    "min_soc_not_below_max",
)

OPTIONS_ERRORS = (
    *CONFIG_ERRORS,
    "room_name_required",
    "invalid_energy_entity",
    "invalid_percentage_entity",
    "pv_entity_required",
    "solcast_entry_required",
    "invalid_tax_table",
    "invalid_price_source_order",
    "invalid_postcode",
    "invalid_emergency_targets",
    "auto_control_gate_closed",
    "invalid_outage_selection",
    "invalid_outage_policy",
    "invalid_outage_assumption",
    "ev_min_soc_above_target",
    "ev_consumption_required",
    "ev_power_min_above_max",
)


async def bundle(hass: HomeAssistant, language: str, category: str) -> dict[str, str]:
    """Return the flattened translations Home Assistant would serve."""
    return await async_get_translations(hass, language, category, {DOMAIN})


def own_keys(payload: dict[str, str]) -> set[str]:
    """Return only this integration's keys."""
    return {key for key in payload if key.startswith(f"component.{DOMAIN}.")}


async def rendered_options_pages(
    hass: HomeAssistant, entry_id: str
) -> dict[str, list[str]]:
    """Walk both options pages and record the fields each renders."""
    pages: dict[str, list[str]] = {}
    for page in EXPECTED_OPTIONS_MENU:
        result = await hass.config_entries.options.async_init(entry_id)
        assert result["type"] is FlowResultType.MENU, result
        assert set(result["menu_options"]) == (
            set(EXPECTED_OPTIONS_MENU) - TOP_MENU_HIDDEN | {"advanced_menu"}
        )
        if page in TOP_MENU_HIDDEN:
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "advanced_menu"}
            )
            assert result["type"] is FlowResultType.MENU, result
            assert set(result["menu_options"]) == TOP_MENU_HIDDEN
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
        if result["type"] is FlowResultType.MENU:
            pages[result["step_id"]] = []
            await _walk_sub_menu(hass, entry_id, page, result["menu_options"], pages)
            continue
        assert result["type"] is FlowResultType.FORM, result
        pages[result["step_id"]] = [
            str(marker) for marker in result["data_schema"].schema
        ]
    return pages


async def _walk_sub_menu(
    hass: HomeAssistant,
    entry_id: str,
    page: str,
    sub_pages: list[str],
    pages: dict[str, list[str]],
) -> None:
    """Record the form of every entry of a sub menu (the rooms page)."""
    entry = hass.config_entries.async_get_entry(entry_id)
    assert entry is not None
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "rooms": SEED_ROOMS}
    )
    for sub in sub_pages:
        result = await hass.config_entries.options.async_init(entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "advanced_menu"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": page}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": sub}
        )
        assert result["type"] is FlowResultType.FORM, result
        pages[result["step_id"]] = [
            str(marker) for marker in result["data_schema"].schema
        ]
        if sub == "room_edit":
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"room": "test_room"}
            )
            assert result["type"] is FlowResultType.FORM, result
            pages[result["step_id"]] = [
                str(marker) for marker in result["data_schema"].schema
            ]


async def test_the_options_form_renders_the_documented_fields(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Both options pages match the documented field lists, in order."""
    pages = await rendered_options_pages(hass, setup_integration.entry_id)

    assert pages == EXPECTED_OPTIONS_FIELDS


@pytest.mark.parametrize("language", LANGUAGES)
async def test_every_options_field_has_a_label_and_a_description(
    hass: HomeAssistant, language: str
) -> None:
    """The options form is translated as completely as the config flow."""
    payload = await bundle(hass, language, "options")

    menu_prefix = f"component.{DOMAIN}.options.step.init"
    assert f"{menu_prefix}.title" in payload
    for page in EXPECTED_OPTIONS_MENU:
        owner = "advanced_menu" if page in TOP_MENU_HIDDEN else "init"
        entry = payload.get(
            f"component.{DOMAIN}.options.step.{owner}.menu_options.{page}"
        )
        assert entry, f"menu option {page} has no label in {language}"
        assert entry != page
    assert payload.get(f"{menu_prefix}.menu_options.advanced_menu")

    for step, fields in EXPECTED_OPTIONS_FIELDS.items():
        prefix = f"component.{DOMAIN}.options.step.{step}"
        assert f"{prefix}.title" in payload, f"{step} has no title in {language}"
        for field in fields:
            label = payload.get(f"{prefix}.data.{field}")
            assert label, f"{step}.{field} has no label in {language}"
            assert label != field

            description = payload.get(f"{prefix}.data_description.{field}")
            assert description, f"{step}.{field} has no description in {language}"


@pytest.mark.parametrize("language", LANGUAGES)
async def test_every_error_and_abort_is_translated(
    hass: HomeAssistant, language: str
) -> None:
    """A validation failure never shows the user an internal key."""
    config = await bundle(hass, language, "config")
    options = await bundle(hass, language, "options")

    for key in CONFIG_ERRORS:
        message = config.get(f"component.{DOMAIN}.config.error.{key}")
        assert message, f"config error {key} missing in {language}"
        assert message != key

    for key in OPTIONS_ERRORS:
        message = options.get(f"component.{DOMAIN}.options.error.{key}")
        assert message, f"options error {key} missing in {language}"
        assert message != key


@pytest.mark.parametrize("language", LANGUAGES)
async def test_the_outage_dropdown_choices_are_translated(
    hass: HomeAssistant, language: str
) -> None:
    """Every outage dropdown choice shows prose, not its internal value."""
    from custom_components.alpha_ems_manager.ems.outage.const import (
        OUTAGE_BALANCE_PROFILES,
        OUTAGE_PROTECTED_BASE,
        OUTAGE_PROTECTED_OPTIONAL,
    )

    selectors = await bundle(hass, language, "selector")
    expected = {
        "outage_balance_profile": OUTAGE_BALANCE_PROFILES,
        "outage_protected_extra": (*OUTAGE_PROTECTED_BASE, *OUTAGE_PROTECTED_OPTIONAL),
    }
    for key, values in expected.items():
        for value in values:
            text = selectors.get(f"component.{DOMAIN}.selector.{key}.options.{value}")
            assert text, f"{key}.{value} missing in {language}"
            assert text != value


@pytest.mark.parametrize("language", LANGUAGES)
async def test_the_sign_convention_options_are_translated(
    hass: HomeAssistant, language: str
) -> None:
    """The sign dropdowns show prose, not ``negative_is_charge``.

    Getting a sign convention wrong silently corrupts every learned figure, so
    these two dropdowns are the most safety-relevant text in the integration.
    """
    payload = await bundle(hass, language, "selector")

    for selector_key, options in (
        ("battery_power_sign", BATTERY_SIGN_OPTIONS),
        ("grid_power_sign", GRID_SIGN_OPTIONS),
        ("steering", STEERING_OPTIONS),
        ("emergency_clear_fields", EMERGENCY_CLEAR_OPTIONS),
    ):
        for option in options:
            key = f"component.{DOMAIN}.selector.{selector_key}.options.{option}"
            label = payload.get(key)
            assert label, f"{selector_key}.{option} missing in {language}"
            assert label != option


async def test_the_setup_failure_message_is_translated_in_both_languages(
    hass: HomeAssistant,
) -> None:
    """``ConfigEntryError`` resolves through the ``exceptions`` category.

    ``async_setup_entry`` raises it with ``translation_key`` when no house-load
    source is configured, so a missing entry leaves the user with a raw key
    instead of a sentence. The category was covered by nothing.
    """
    for language in ("en", "nl"):
        payload = await bundle(hass, language, "exceptions")
        key = f"component.{DOMAIN}.exceptions.house_load_source_missing.message"
        message = payload.get(key)
        assert message, f"house_load_source_missing missing in {language}"
        assert len(message) > 20


async def test_both_languages_expose_the_same_keys(hass: HomeAssistant) -> None:
    """Dutch and English never drift apart.

    ``entity`` joined the list in beta.19. It was absent before because the
    integration had no ``entity`` block at all -- so every enum state rendered as
    its raw value -- and a category nobody declares is a category this guard
    silently does not cover.
    """
    for category in ("config", "options", "selector", "exceptions", "entity"):
        english = own_keys(await bundle(hass, "en", category))
        dutch = own_keys(await bundle(hass, "nl", category))
        assert dutch == english, f"{category} differs between en and nl"


async def test_the_control_mode_reads_live_while_its_value_stays_active(
    hass: HomeAssistant,
) -> None:
    """The label moved to "Live". The stored value did not.

    Two different things, and conflating them would rename a value that a
    restored entity, every stored document and every test already use. The
    caption is the part that should be clear; the value is the part that must be
    stable.
    """
    from custom_components.alpha_ems_manager.const import (
        CONTROL_MODE_ACTIVE,
        CONTROL_MODE_OPTIONS,
    )

    assert CONTROL_MODE_ACTIVE == "active"
    assert CONTROL_MODE_OPTIONS == ("off", "trial", "active")

    for language, expected in (("en", "Live"), ("nl", "Live")):
        states = await bundle(hass, language, "entity")
        key = "component.alpha_ems_manager.entity.select.control_mode.state.active"
        assert states.get(key) == expected, states
    english = await bundle(hass, "en", "entity")
    assert (
        english["component.alpha_ems_manager.entity.select.control_mode.state.trial"]
        == "Trial"
    )


async def test_dutch_is_actually_translated(hass: HomeAssistant) -> None:
    """The Dutch bundle is a translation, not a copy of the English one."""
    english = await bundle(hass, "en", "config")
    dutch = await bundle(hass, "nl", "config")

    shared = own_keys(english) & own_keys(dutch)
    identical = [key for key in shared if english[key] == dutch[key]]

    # A handful of proper nouns legitimately match; most strings must differ.
    assert len(identical) < len(shared) * 0.2, (
        f"{len(identical)} of {len(shared)} Dutch strings are identical to English"
    )


def test_weather_texts_are_not_stale() -> None:
    """The weather entities are used: no 'not used yet' text may remain."""
    for lang in ("en", "nl"):
        raw = (
            Path(__file__).parent.parent
            / "custom_components/alpha_ems_manager/translations"
            / f"{lang}.json"
        ).read_text()
        assert "Not used yet" not in raw
        assert "Wordt nog niet gebruikt" not in raw
        data = json.loads(raw)
        text = data["issues"]["weather_degraded"]["description"]
        assert "3 h" in text or "3 uur" in text
        assert "12 h" in text or "12 uur" in text


def test_plan_net_cost_text_states_sign_and_terminal_value_in_both_languages() -> None:
    from custom_components.alpha_ems_manager.const import SENSOR_NG_PLAN_NET_COST
    from custom_components.alpha_ems_manager.sensor import SENSORS

    description = next(d for d in SENSORS if d.key == SENSOR_NG_PLAN_NET_COST)
    assert description.translation_key == SENSOR_NG_PLAN_NET_COST
    attrs = description.attributes_fn(None)
    for lang, sign_word, excl_word in (
        ("en", "net cost", "terminal value"),
        ("nl", "netto kosten", "eindwaarde"),
    ):
        data = json.loads(
            (
                Path(__file__).parent.parent
                / "custom_components/alpha_ems_manager/translations"
                / f"{lang}.json"
            ).read_text()
        )
        block = data["entity"]["sensor"][SENSOR_NG_PLAN_NET_COST]["state_attributes"]
        assert sign_word in block["sign"]["state"][attrs["sign"]].lower()
        assert excl_word in block["excludes"]["state"][attrs["excludes"]].lower()


def _translations(lang: str) -> dict:
    return json.loads(
        (
            Path(__file__).parent.parent
            / "custom_components/alpha_ems_manager/translations"
            / f"{lang}.json"
        ).read_text()
    )


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_outage_entities_have_a_name_in_every_language(lang: str) -> None:
    """Every outage sensor translation_key has a non-empty name (en and nl)."""
    from custom_components.alpha_ems_manager.ems.outage.const import (
        OUTAGE_SENSOR_KEYS,
    )
    from custom_components.alpha_ems_manager.sensor import OUTAGE_SENSORS

    described = {d.key: d for d in OUTAGE_SENSORS}
    assert set(OUTAGE_SENSOR_KEYS) <= set(described)
    sensors = _translations(lang)["entity"]["sensor"]
    for key, description in described.items():
        if key not in OUTAGE_SENSOR_KEYS and description.translation_key is None:
            continue  # legacy entity with a fixed name, not translated
        assert description.translation_key == key
        assert sensors.get(key, {}).get("name", "").strip(), (lang, key)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_service_has_texts_in_every_language(lang: str) -> None:
    """Every service in services.yaml, the outage override included, is translated."""
    import yaml

    from custom_components.alpha_ems_manager.const import (
        SERVICE_OUTAGE_PRIORITY_OVERRIDE,
    )

    root = Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    services = yaml.safe_load((root / "services.yaml").read_text())
    assert SERVICE_OUTAGE_PRIORITY_OVERRIDE in services
    translated = _translations(lang)["services"]
    for name, spec in services.items():
        block = translated.get(name, {})
        assert block.get("name", "").strip(), (lang, name)
        assert block.get("description", "").strip(), (lang, name)
        for field in (spec or {}).get("fields", {}):
            text = block.get("fields", {}).get(field, {})
            assert text.get("name", "").strip(), (lang, name, field)
            assert text.get("description", "").strip(), (lang, name, field)


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_every_sensor_translation_key_exists_in_every_language(lang: str) -> None:
    """Every sensor description has a translation_key with a name in en and nl."""
    from custom_components.alpha_ems_manager import sensor as sensor_module

    descriptions = [
        d
        for value in vars(sensor_module).values()
        if isinstance(value, tuple)
        for d in value
        if isinstance(d, sensor_module.AlphaEmsSensorDescription)
    ]
    assert len(descriptions) > 60
    blocks = _translations(lang)["entity"]["sensor"]
    for description in descriptions:
        assert description.translation_key, (lang, description.key)
        block = blocks.get(description.translation_key)
        assert block is not None, (lang, description.key)
        assert str(block.get("name", "")).strip(), (lang, description.key)
    assert blocks["control_state"]["state"]


def test_price_supplier_issue_text_exists_in_en_and_nl():
    for lang in ("en", "nl"):
        data = json.loads(
            (
                Path(__file__).parent.parent
                / "custom_components/alpha_ems_manager/translations"
                / f"{lang}.json"
            ).read_text("utf-8")
        )
        issue = data["issues"]["price_supplier_unresolved"]
        assert issue["title"] and "{supplier}" in issue["description"]
        options = data["selector"]["unavailable_reason"]["options"]
        assert options["no_supplier"] and options["supplier_unresolved"]
        assert options["supplier_unconfirmed"]
        assert options["tariffs_unconfirmed"]
        assert options["comparison_disabled"]
        # D-0314: the supplier-profile repair issues are retired.
        assert "supplier_profile" not in data["issues"]
        assert "supplier_profile_unconfirmed" not in data["issues"]
        assert not any(k.startswith("tariffs_unconfirmed") for k in data["issues"])


pytestmark = pytest.mark.usefixtures("full_profile")


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_outage_shadow_progress_placeholders_are_in_every_language(lang: str) -> None:
    """The emergency-power step and its gate error carry the day counters."""
    data = _translations(lang)
    step = data["options"]["step"]["emergency"]["description"]
    error = data["options"]["error"]["auto_control_gate_closed"]
    for text in (step, error):
        assert "{shadow_days}" in text
        assert "{required_days}" in text
    status = data["exceptions"]["steering_status_blocker_outage_shadow_period"]
    assert "{days}" in status["message"]
    assert "{required}" in status["message"]


def test_all_prices_unavailable_issue_exists_in_both_languages() -> None:
    import json
    from pathlib import Path

    for lang in ("en", "nl"):
        data = json.loads(
            (
                Path(__file__).resolve().parent.parent
                / "custom_components/alpha_ems_manager/translations"
                / f"{lang}.json"
            ).read_text()
        )
        issue = data["issues"]["all_prices_unavailable"]
        assert issue["title"] and issue["description"]


_TRANSLATIONS_DIR = (
    Path(__file__).parent.parent / "custom_components/alpha_ems_manager/translations"
)


def _supplier_terms_texts(lang: str, step: str = "supplier_terms") -> dict:
    data = json.loads((_TRANSLATIONS_DIR / f"{lang}.json").read_text("utf-8"))
    return data["options"]["step"][step]


def _all_profiles():
    return load_bundled().profiles


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_supplier_terms_has_a_name_and_description_for_every_schema_key(
    lang: str,
) -> None:
    texts = _supplier_terms_texts(lang)
    for profile in _all_profiles():
        for marker in _supplier_terms_schema(profile, UserTerms()).schema:
            key = str(marker)
            assert texts["data"].get(key), (lang, profile.supplier_id, key)
            assert texts["data_description"].get(key), (lang, profile.supplier_id, key)
            if key.startswith(("confirm_", "override_")) and key != "confirm_profile":
                assert "EUR" in texts["data"][key] or "%" in texts["data"][key]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_supplier_terms_next_covers_every_schema_key_and_matches_the_other_step(
    lang: str,
) -> None:
    texts = _supplier_terms_texts(lang, "supplier_terms_next")
    assert texts["title"] and texts["description"]
    for profile in _all_profiles():
        for marker in _supplier_terms_schema(profile, UserTerms()).schema:
            key = str(marker)
            assert texts["data"].get(key), (lang, profile.supplier_id, key)
            assert texts["data_description"].get(key), (lang, profile.supplier_id, key)
    current = _supplier_terms_texts(lang)
    assert set(texts["data"]) == set(current["data"])
    assert set(texts["data_description"]) == set(current["data_description"])


def _synthetic_terms_profile() -> Profile:
    def comp(kind: str, unit: str) -> Component:
        return Component(kind, 0.01, unit, True, None, True, None, "confirmed")

    return Profile(
        "synthetic",
        "synthetic_contract",
        date(2027, 1, 1),
        None,
        1,
        Source("https://example.invalid", date(2027, 1, 1), None),
        "hour",
        "unknown",
        (
            comp("purchase_markup", "eur_per_kwh"),
            comp("feed_in_markup", "eur_per_kwh"),
            comp("feed_in_fee_per_kwh", "eur_per_kwh"),
            comp("fixed_monthly", "eur"),
            comp("feed_in_fee_fixed_month", "eur"),
        ),
    )


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_supplier_terms_override_unit_matches_the_component_and_label(
    lang: str,
) -> None:
    profile = _synthetic_terms_profile()
    schema = _supplier_terms_schema(profile, UserTerms()).schema
    units = {
        str(m): v.config["unit_of_measurement"]
        for m, v in schema.items()
        if str(m).startswith("override_") and not str(m).endswith("_incl_vat")
    }
    assert units == {
        "override_purchase_markup": "EUR/kWh",
        "override_feed_in_markup": "EUR/kWh",
        "override_feed_in_fee_per_kwh": "EUR/kWh",
        "override_fixed_monthly": "EUR/month",
        "override_feed_in_fee_fixed_month": "EUR/month",
    }
    month = {"en": "month", "nl": "maand"}[lang]
    labels = _supplier_terms_texts(lang)["data"]
    for key, unit in units.items():
        assert unit.replace("month", month) in labels[key], (lang, key)


@pytest.mark.parametrize(
    ("language", "word"),
    [("nl", "maand"), ("en", "month"), ("xx", "month")],
)
def test_supplier_terms_override_unit_follows_the_language(
    language: str, word: str
) -> None:
    profile = _synthetic_terms_profile()
    schema = _supplier_terms_schema(profile, UserTerms(), language).schema
    units = {
        str(m): v.config["unit_of_measurement"]
        for m, v in schema.items()
        if str(m).startswith("override_") and not str(m).endswith("_incl_vat")
    }
    assert units["override_fixed_monthly"] == f"EUR/{word}"
    assert units["override_feed_in_fee_fixed_month"] == f"EUR/{word}"
    if language == "nl":
        assert not any("month" in unit for unit in units.values())


def test_supplier_terms_en_and_nl_have_the_same_keys() -> None:
    en, nl = _supplier_terms_texts("en"), _supplier_terms_texts("nl")
    assert set(en) == set(nl)
    assert set(en["data"]) == set(nl["data"])
    assert set(en["data_description"]) == set(nl["data_description"])


def _strings(node) -> list[str]:
    if isinstance(node, str):
        return [node]
    values = node.values() if isinstance(node, dict) else node
    return [s for v in values for s in _strings(v)]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_supplier_terms_never_shows_the_word_unconfirmed(lang: str) -> None:
    for text in _strings(_supplier_terms_texts(lang)):
        assert "unconfirmed" not in text.lower()
    for profile in _all_profiles():
        summary = _supplier_terms_placeholders(profile, UserTerms(), lang)[
            "components_summary"
        ]
        assert "unconfirmed" not in summary.lower()


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_supplier_terms_description_renders_with_real_placeholders(lang: str) -> None:
    import re

    description = _supplier_terms_texts(lang)["description"]
    used = set(re.findall(r"\{(\w+)\}", description))
    assert "components_summary" in used
    for profile in _all_profiles():
        provided = {
            **_supplier_terms_placeholders(profile, UserTerms(), lang),
            "origins": "-",
        }
        assert used <= set(provided), (profile.supplier_id, used - set(provided))
        rendered = description.format(**provided)
        assert not re.search(r"\{\w+\}", rendered)
        # Every component line shows its unit and VAT basis (or says no value).
        vat = ("incl. VAT", "excl. VAT") if lang == "en" else ("incl. btw", "excl. btw")
        for line in provided["components_summary"].splitlines():
            assert (
                any(v in line for v in vat)
                or "no catalogue" in line
                or ("geen waarde" in line)
            ), line
            assert (
                "EUR" in line
                or "%" in line
                or "geen waarde" in line
                or ("no catalogue" in line)
            ), line


def test_supplier_terms_summary_follows_the_language_and_status() -> None:
    profile = next(
        p for p in _all_profiles() if any(not c.confirmed for c in p.components)
    )
    nl = _supplier_terms_placeholders(profile, UserTerms(), "nl-NL")[
        "components_summary"
    ]
    en = _supplier_terms_placeholders(profile, UserTerms(), "en")["components_summary"]
    assert "graag bevestigen" in nl and "please confirm" in en
    kind = next(c.kind for c in profile.components if not c.confirmed)
    corrected = UserTerms().with_overrides(profile, ((kind, 0.01),))
    assert (
        "door jou aangepast"
        in _supplier_terms_placeholders(profile, corrected, "nl")["components_summary"]
    )


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_future_period_issue_has_title_and_placeholders(lang: str) -> None:
    issue = _translations(lang)["issues"]["tariff_missing_future_period"]
    assert issue["title"]
    for token in ("{from}", "{to}", "{supplier}"):
        assert token in issue["description"]


def test_pinned_error_lists_stay_inside_the_ast_set() -> None:
    """The pinned lists are a lower bound; the ast pass is the real check."""
    from tests.test_flow_error_keys import _sources, collect

    found = {(k, f) for k, _, flows, _ in collect(*_sources()) for f in flows}
    for key in CONFIG_ERRORS:
        assert (key, "config") in found, f"{key} is pinned but no flow sets it"
    for key in OPTIONS_ERRORS:
        assert (key, "options") in found, f"{key} is pinned but no flow sets it"


@pytest.mark.parametrize("language", LANGUAGES)
async def test_menu_labels_stay_short(hass: HomeAssistant, language: str) -> None:
    """Every options menu label is at most 40 characters."""
    payload = await bundle(hass, language, "options")
    prefix = f"component.{DOMAIN}.options.step.init.menu_options."
    labels = {k: v for k, v in payload.items() if k.startswith(prefix)}
    sub = f"component.{DOMAIN}.options.step.advanced_menu.menu_options."
    labels |= {k: v for k, v in payload.items() if k.startswith(sub)}
    expected = {
        (sub if page in TOP_MENU_HIDDEN else prefix) + page
        for page in EXPECTED_OPTIONS_MENU
    }
    assert set(labels) == expected | {prefix + "advanced_menu"}
    for key, label in labels.items():
        assert len(label) <= 40, f"{key} is {len(label)} characters in {language}"


BASIS_PAGES = ("battery", "grid", "solar")
BASIS_DESCRIPTION_LIMIT = 120


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("page", BASIS_PAGES)
def test_basis_descriptions_are_at_most_120_characters(
    language: str, page: str
) -> None:
    """The battery, grid and solar page texts stay short in en and nl."""
    path = (
        Path(__file__).parent.parent
        / "custom_components"
        / DOMAIN
        / "translations"
        / f"{language}.json"
    )
    step = json.loads(path.read_text(encoding="utf-8"))["options"]["step"][page]
    texts = {"description": step["description"], **step["data_description"]}
    too_long = {k: len(v) for k, v in texts.items() if len(v) > BASIS_DESCRIPTION_LIMIT}
    assert not too_long, f"{language}/{page}: {too_long}"


_TR = Path(__file__).parent.parent / "custom_components/alpha_ems_manager/translations"


def test_every_options_page_with_fields_shows_origins_and_labels():
    for lang in ("en", "nl"):
        data = json.loads((_TR / f"{lang}.json").read_text("utf-8"))
        for step, body in data["options"]["step"].items():
            if body.get("data"):
                assert "{origins}" in body["description"], (lang, step)
        labels = data["selector"]["value_origin"]["options"]
        assert set(labels) == {"auto", "learned", "unconfirmed", "user"}
        assert all(labels.values())


# --- Length guard and raw key identity ------------------------------------

LABEL_LIMIT = 40
ADVANCED_DESCRIPTION_LIMIT = 200
#: Option steps on the Advanced pages (``TOP_MENU_HIDDEN`` plus its own menu).
ADVANCED_STEPS = TOP_MENU_HIDDEN | {"advanced_menu"}


def _translation_file(language: str) -> dict:
    return json.loads((_TR / f"{language}.json").read_text(encoding="utf-8"))


def _leaf_keys(node: object, prefix: str = "") -> set[str]:
    if isinstance(node, dict):
        return {k for key, v in node.items() for k in _leaf_keys(v, f"{prefix}{key}.")}
    return {prefix.rstrip(".")}


@pytest.mark.parametrize("language", LANGUAGES)
def test_option_texts_stay_inside_the_length_limits(language: str) -> None:
    """Labels at most 40, basis descriptions 120, advanced descriptions 200."""
    too_long: dict[str, str] = {}
    for step_id, step in _translation_file(language)["options"]["step"].items():
        limit = (
            ADVANCED_DESCRIPTION_LIMIT
            if step_id in ADVANCED_STEPS
            else BASIS_DESCRIPTION_LIMIT
        )
        for section, max_len in (
            ("menu_options", LABEL_LIMIT),
            ("data", LABEL_LIMIT),
            ("data_description", limit),
        ):
            for key, text in step.get(section, {}).items():
                if len(text) > max_len:
                    too_long[f"{step_id}.{section}.{key}"] = f"{len(text)}>{max_len}"
    assert not too_long, f"{language}: {too_long}"


def test_the_length_guard_classifies_every_option_step() -> None:
    """Every step is either basis or advanced, and the advanced set is real."""
    steps = set(_translation_file("en")["options"]["step"])
    assert steps >= ADVANCED_STEPS
    assert set(BASIS_PAGES) <= steps - ADVANCED_STEPS


def test_en_and_nl_json_have_identical_key_sets() -> None:
    """Every key of the raw files exists in both languages, in all categories."""
    english = _leaf_keys(_translation_file("en"))
    dutch = _leaf_keys(_translation_file("nl"))
    assert english - dutch == set(), "missing in nl"
    assert dutch - english == set(), "missing in en"


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_detected_step_explains_that_certain_roles_are_not_asked(lang: str) -> None:
    import json
    import pathlib

    from custom_components.alpha_ems_manager.setup_profile import ORIGIN_LABELS

    root = pathlib.Path(__file__).parents[1] / "custom_components/alpha_ems_manager"
    step = json.loads((root / f"translations/{lang}.json").read_text())["config"][
        "step"
    ]["detected"]
    assert "{detected}" in step["description"]
    assert ORIGIN_LABELS[lang]["asked"] in step["description"]
    assert set(ORIGIN_LABELS["en"]) == set(ORIGIN_LABELS["nl"])


def test_reserve_enforcement_repair_text_exists_in_both_languages() -> None:
    """The repair notice of the reserve floor names the cause via {reason}."""
    for lang in ("en", "nl"):
        issue = _translation_file(lang)["issues"]["reserve_enforcement_failed"]
        assert issue["title"].strip()
        assert "{reason}" in issue["description"]
        assert "fix_flow" not in issue


@pytest.mark.parametrize(
    ("language", "default_text"), [("en", "default 0.02"), ("nl", "standaard 0,02")]
)
def test_export_margin_description_names_the_shipped_default(
    language: str, default_text: str
) -> None:
    """The margin's description exists in en and nl and states the 0.02 default."""
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    )

    assert DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH == 0.02
    path = (
        Path(__file__).parent.parent
        / "custom_components"
        / "alpha_ems_manager"
        / "translations"
        / f"{language}.json"
    )
    step = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]["advanced"]
    assert step["data"]["battery_export_margin_eur_per_kwh"]
    assert default_text in step["data_description"]["battery_export_margin_eur_per_kwh"]


def test_legacy_warranty_key_is_not_labelled_as_a_warranty() -> None:
    """The legacy key holds the technical life, so it is never named a warranty."""
    root = Path(__file__).resolve().parents[1]
    tr = root / "custom_components" / "alpha_ems_manager" / "translations"
    for lang, banned in (("en", "warranty"), ("nl", "garantie")):
        step = json.loads((tr / f"{lang}.json").read_text(encoding="utf-8"))["options"][
            "step"
        ]["economics"]
        label = step["data"]["battery_warranty_cycles"].lower()
        text = step["data_description"]["battery_warranty_cycles"].lower()
        assert banned not in label
        assert "battery_expected_life_cycles" in text


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("en", "- Feed-in bonus: 75 EUR per contract year (max) incl. VAT"),
        ("nl", "- Terugleverbonus: 75 EUR per contractjaar (max.) incl. btw"),
    ],
)
def test_contract_year_bonus_unit_is_rendered_readably(
    lang: str, expected: str
) -> None:
    profile = next(
        p
        for p in _all_profiles()
        if any(c.unit == "eur_per_contract_year_max" for c in p.components)
    )
    lines = _supplier_terms_placeholders(profile, UserTerms(), lang)[
        "components_summary"
    ].splitlines()
    bonus = [
        line
        for line in lines
        if "eur_per_contract_year_max" in line or expected in line
    ]
    assert any(line.startswith(expected) for line in bonus), lines
    assert not any("eur_per_contract_year_max" in line for line in lines)
