"""The twelve insight sensors of the EMS next generation, named once.

Tests that pin the integration's whole entity set use this so a count and the
ids behind it cannot drift apart.
"""

INSIGHT_ENTITIES = frozenset(
    {
        "sensor.alpha_ems_next_action",
        "sensor.alpha_ems_decision_reason",
        "sensor.alpha_ems_plan_horizon",
        "sensor.alpha_ems_plan_net_cost",
        "sensor.alpha_ems_solve_time",
        "sensor.alpha_ems_active_strategy",
        "sensor.alpha_ems_fallback_reason",
        "sensor.alpha_ems_net_return_today",
        "sensor.alpha_ems_net_return_this_month",
        "sensor.alpha_ems_start_advice",
        "sensor.alpha_ems_throughput_today",
        "sensor.alpha_ems_equivalent_cycles_today",
    }
)
LEGACY_ENTITY_COUNT = 17  # 20 - 3 retired sensors (#637)
