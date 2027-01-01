"""One list of every entity id the integration registers, for the tests."""

from __future__ import annotations

#: Four from Phase 1, two from Phase 2, three from Phase 3, one from Phase 4,
#: one from Phase 7, one from Phase 8, plus the Phase-4 select. Named
#: individually so a new entity cannot slip in behind a changed count.
#: The expectation sensors (#1017). The first two are registered on every
#: installation; heating/cooling, boiler and EV only with that equipment, so a
#: bare installation holds ``EXPECTATION_ENTITIES`` and nothing of the optional set.
EXPECTATION_ENTITIES = frozenset(
    {
        "sensor.alpha_ems_expected_base_load",
        "sensor.alpha_ems_expected_base_load_today_without_ev",
        "sensor.alpha_ems_expected_base_load_tomorrow_without_ev",
        "sensor.alpha_ems_expected_pv",
        "sensor.alpha_ems_base_load_so_far",
        "sensor.alpha_ems_measured_load_so_far",
        "sensor.alpha_ems_expected_energy_cost",
        "sensor.alpha_ems_expected_net_export",
        "sensor.alpha_ems_expected_net_import",
        "sensor.alpha_ems_expected_remaining_load",
        "sensor.alpha_ems_forecast_reliability",
    }
)
EXPECTATION_OPTIONAL_ENTITIES = frozenset(
    {
        "sensor.alpha_ems_expected_heating_cooling",
        "sensor.alpha_ems_expected_boiler",
        "sensor.alpha_ems_expected_airco_consumption_today",
        "sensor.alpha_ems_expected_airco_consumption_tomorrow",
    }
)

ALL_ENTITY_IDS = (
    "sensor.alpha_ems_expected_house_load_today",
    "sensor.alpha_ems_expected_house_load_tomorrow",
    "sensor.alpha_ems_battery_owner",
    "sensor.alpha_ems_battery_grid_charged_today",  # #5484
    "sensor.alpha_ems_battery_pv_charged_today",  # #5484
    "sensor.alpha_ems_campaign_starts_today",  # #780
    "switch.alpha_ems_ev_charge_now",  # #1009
    "sensor.alpha_ems_ev_decision_reason",  # #1007
    "sensor.alpha_ems_ev_status",  # #3952
    "sensor.alpha_ems_planned_battery_power",
    "sensor.alpha_ems_usable_battery_energy",
    "sensor.alpha_ems_economic_action",
    "sensor.alpha_ems_next_planned_action",
    "sensor.alpha_ems_minimum_soc_forecast",  # #529
    "sensor.alpha_ems_lp_plan_series",  # #530
    "sensor.alpha_ems_import_price",  # #551
    "sensor.alpha_ems_export_price",  # #551
    "sensor.alpha_ems_house_load_power",  # #553
    "sensor.alpha_ems_solar_power",  # #553
    "sensor.alpha_ems_grid_power",  # #553
    "sensor.alpha_ems_battery_power",  # #553
    "sensor.alpha_ems_battery_soc",  # #553
    "sensor.alpha_ems_economic_value",
    "sensor.alpha_ems_control_state",
    # beta.42 adds three: the investment return, and the two campaign lifecycle
    # rows. Listed here rather than counted, so a *missing* one fails as loudly
    # as an extra one -- a length check alone passes on a swap.
    "sensor.alpha_ems_battery_return",
    "sensor.alpha_ems_net_return_after_wear",
    "sensor.alpha_ems_savings_versus_no_battery",
    "sensor.alpha_ems_savings_versus_self_consumption",
    # The ten insight sensors (EMS next generation).
    "sensor.alpha_ems_next_action",
    "sensor.alpha_ems_decision_reason",
    "sensor.alpha_ems_decision_explanation",
    "sensor.alpha_ems_plan_horizon",
    "sensor.alpha_ems_plan_net_cost",
    "sensor.alpha_ems_solve_time",
    "sensor.alpha_ems_active_strategy",
    "sensor.alpha_ems_fallback_reason",
    "sensor.alpha_ems_system_status",
    "sensor.alpha_ems_battery_efficiency",
    "sensor.alpha_ems_net_return_today",
    "sensor.alpha_ems_net_return_this_month",
    "sensor.alpha_ems_net_return_this_week",
    "sensor.alpha_ems_net_return_this_year",
    # Added later: throughput and equivalent cycles (#247). The start advice sensor
    # (#249) needs a deferrable device, so it is not in this default set (#2060).
    "sensor.alpha_ems_equivalent_cycles_today",
    "sensor.alpha_ems_battery_throughput",  # #556
    "binary_sensor.alpha_ems_problem",  # #554
    "binary_sensor.alpha_ems_grid_outage",  # #2806
    "sensor.alpha_ems_load_forecast_error_trend",  # #910
    "sensor.alpha_ems_pv_forecast_error_trend",  # #910
    "select.alpha_ems_control_mode",
    "sensor.alpha_ems_steering_status",  # #1119
    *sorted(EXPECTATION_ENTITIES),  # #1017
)

#: Emergency reserve sensors the reserve view lists (#1879). They exist only
#: while the emergency reserve feature is registered, so they are not part of
#: ``ALL_ENTITY_IDS`` (the default entity set the setup and docs tests pin).
EMERGENCY_RESERVE_ENTITY_IDS = (
    "sensor.alpha_ems_emergency_reserve",
    "sensor.alpha_ems_emergency_reserve_energy",
    "sensor.alpha_ems_emergency_reserve_reason",
)

#: Per-device payback sensors (#1880). Each exists only for a device with a
#: configured investment amount, so they are not part of ``ALL_ENTITY_IDS``.
PAYBACK_DEVICE_ENTITY_IDS = (
    "sensor.alpha_ems_payback_battery",
    "sensor.alpha_ems_payback_boiler",
    "sensor.alpha_ems_payback_solar_panels",
    "sensor.alpha_ems_payback_heat_pump",
)

#: Registered only when a device has the deferrable role (#2060), so they are not
#: part of ``ALL_ENTITY_IDS``. The dashboards still show them where they exist.
DEFERRABLE_DEVICE_ENTITY_IDS = ("sensor.alpha_ems_start_advice",)

#: Created only while EV planning is enabled (#2125), so they are not part of
#: ``ALL_ENTITY_IDS``. The dashboards still show them where they exist.
EV_PLAN_ENTITY_IDS = (
    "sensor.alpha_ems_ev_charge_plan",
    "sensor.alpha_ems_ev_expected_soc_at_departure",
    "sensor.alpha_ems_ev_expected_cost",
    "sensor.alpha_ems_expected_ev_need",
    "sensor.alpha_ems_expected_ev_charging_today",
    "sensor.alpha_ems_expected_ev_charging_tomorrow",
    "sensor.alpha_ems_ev_connection_status",
)

#: Entity ids of the sample devices in the exported dashboard's devices view.
#: They belong to other integrations (the real view takes them from the discovery
#: snapshot), so they are not part of ``ALL_ENTITY_IDS``.
EXPORT_SAMPLE_DEVICE_ENTITY_IDS = (
    "sensor.washing_machine_power",
    "sensor.washing_machine_energy",
    "sensor.tumble_dryer_power",
    "sensor.water_heater_power",
)

#: Registered only when outage detection is configured, so they are not part of
#: ALL_ENTITY_IDS (which every default setup must register).
OUTAGE_ENTITY_IDS = (
    "sensor.alpha_ems_outage_state",
    "sensor.alpha_ems_outage_shadow_decision",
    "sensor.alpha_ems_outage_mode",
    "sensor.alpha_ems_outage_autonomy",
    "sensor.alpha_ems_outage_savings",
    "sensor.alpha_ems_outage_status",
)
