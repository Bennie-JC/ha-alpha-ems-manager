"""The insight sensors of the EMS next generation, named once.

Tests that pin the integration's whole entity set use this so a count and the
ids behind it cannot drift apart.
"""

INSIGHT_ENTITIES = frozenset(
    {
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
        "sensor.alpha_ems_equivalent_cycles_today",
    }
)
# 19 -> 20 with the minimum-SoC forecast (#529), 20 -> 21 with the LP plan series
# (#530), 21 -> 23 with the import and export price sensors (#551), 23 -> 28 with
# the five measured mirror sensors (#553), 28 -> 29 with the problem binary sensor
# (#554), 29 -> 30 with the battery throughput sensor (#556), 30 -> 27 with the
# three retired DP-tied sensors (#637).
# 27 -> 28 with the campaign starts counter (#780).
# 28 -> 31 with the three forecast error trend sensors (#910).
# 31 -> 34 with the three EV dashboard sensors (#1007).
# 34 -> 35 with the EV charge-now switch (#1009), 35 -> 37 with the two always-on
# expectation sensors (#1017), 37 -> 43 with the six totals/import/export/cost/
# reliability sensors (#1018), 43 -> 41 with the two retired forecast-quality
# sensors (#1019), 41 -> 40 with the COP trend sensor (airco planning only, #1179).
# 40 -> 41 with the measured load so far sensor (#1176), 41 -> 42 with the
# steering status sensor (#1119).
# 42 -> 44 with the two plan-independent base load sensors (#1364).
# 44 -> 42 with the retired learning days and forecast error yesterday sensors
# (#1502).
# 42 -> 41 with the retired dynamic battery reserve sensor.
# 41 -> 43 with the two realised savings sensors (#1811), 43 -> 45 with the net
# return after wear and total payback sensors (#1814).
# 45 -> 43 with the two EV plan sensors, created only while EV planning is on.
# 43 -> 42: the total payback sensor needs two devices with an amount.
# 42 -> 43: re-pinned to the registry count after later sensors (e.g. battery owner).
# 43 -> 44 with the always-present grid outage binary sensor (#2806).
# 44 -> 45 with the central automatic climate control switch (#3932).
# 45 -> 47 with the EV target SoC number and departure time entities (#3880).
# 47 -> 48 with the always-present EV status sensor (#3952, PR #3985); it
# shows ``not_configured`` while EV planning is off, like the decision reason.
# 48 -> 47: the EV target SoC number is removed (#4264).
# 47 -> 45 without the climate switch and departure time config entities (#5304).
# 45 -> 47 with the grid- and PV-charged battery energy sensors (#5484).
LEGACY_ENTITY_COUNT = 47
