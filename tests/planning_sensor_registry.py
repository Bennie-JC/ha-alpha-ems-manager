"""Registry of the planning sensors and the fields each must (not) publish.

Under ``ems_lp`` every planning sensor is sourced from the LP plan or the LP
ledger and never mixes in a DP-derived field. ``lp_attributes`` must be present
in the sensor's attributes; ``dp_only_attributes`` must be absent. The registry
is names only, so it keeps working while the DP code is deleted.
"""

from __future__ import annotations

PLANNING_SENSORS: dict[str, dict[str, tuple[str, ...]]] = {
    "next_planned_action": {
        "lp_attributes": ("plan_source", "basis", "starts_at", "ends_at"),
        "dp_only_attributes": ("requested_mode", "policy"),
    },
    "battery_planned_power": {
        "lp_attributes": ("plan_source", "basis", "sign_convention"),
        "dp_only_attributes": ("requested_mode", "policy"),
    },
    "economic_action": {
        "lp_attributes": ("plan_source", "basis"),
        "dp_only_attributes": ("requested_mode", "policy"),
    },
    "economic_value": {
        "lp_attributes": (
            "plan_source",
            "basis",
            "realised_export_value_eur",
            "realised_self_consumption_value_eur",
            "realised_energy_value_eur",
        ),
        "dp_only_attributes": ("requested_mode",),
    },
    "battery_roi": {
        "lp_attributes": (
            "plan_source",
            "basis",
            "lp_sealed_days",
            "lp_incomplete_days",
        ),
        "dp_only_attributes": ("requested_mode", "dp_provenance"),
    },
    # The projection's ``reserve_floor_reason`` is published as ``reason``.
    "minimum_soc_forecast": {
        "lp_attributes": ("plan_source", "basis", "reason", "minutes_until"),
        "dp_only_attributes": ("requested_mode",),
    },
    "lp_plan_series": {
        "lp_attributes": ("plan_source", "basis", "quarters"),
        "dp_only_attributes": ("requested_mode",),
    },
    "expected_house_load_today": {
        "lp_attributes": (
            "plan_source",
            "basis",
            "lp_house_load_kw",
            "lp_house_load_total_kwh",
        ),
        "dp_only_attributes": ("requested_mode",),
    },
    "expected_house_load_tomorrow": {
        "lp_attributes": (
            "plan_source",
            "basis",
            "lp_house_load_kw",
            "lp_house_load_total_kwh",
        ),
        "dp_only_attributes": ("requested_mode",),
    },
    # The reserve is not plan-sourced: it publishes no plan_source at all. Unlike
    # the issue table, ``basis`` is not DP-only here: the reserve publishes its own
    # (non-LP) basis, which the guard checks separately.
    "dynamic_battery_reserve": {
        "lp_attributes": (),
        "dp_only_attributes": ("plan_source",),
    },
}

#: Sensors that deliberately publish no ``plan_source``.
NO_PLAN_SOURCE = {"dynamic_battery_reserve"}
