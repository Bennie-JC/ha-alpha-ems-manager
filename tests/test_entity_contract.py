"""The exact entity surface Alpha EMS Manager is allowed to create.

Thirteen entities and nothing else: four from Phase 1, two from Phase 2, three
from Phase 3, one sensor and one select from Phase 4, one from Phase 7 and one
from Phase 8. This module freezes that promise, so an accidental extra entity, a
changed unique id or a lost unit fails here rather than surprising a user whose
dashboard silently gained a row.

The two Phase-2 sensors deliberately break the Phase-1 pattern in one respect
and follow it in another. They carry a state class, because a measurement of
error that has already happened belongs in long-term statistics; they carry no
energy device class, because the yesterday figure is signed and an energy class
would offer a difference to the Energy dashboard as if it were consumption.
"""

from __future__ import annotations

import pytest
from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.ev.plan_view import (
    DECISION_REASONS as EV_DECISION_REASONS,
)
from custom_components.alpha_ems_manager.ems.ev.plan_view import (
    STATUS_STATES as EV_STATUS_STATES,
)
from custom_components.alpha_ems_manager.steering_status import (
    STATE_OPTIONS as STEERING_STATE_OPTIONS,
)

from .entity_ids import EXPECTATION_ENTITIES
from .insight_entities import INSIGHT_ENTITIES

pytestmark = pytest.mark.usefixtures("setup_integration")

#: entity_id -> expected registry and state contract.
CONTRACT: dict[str, dict[str, object]] = {
    "sensor.alpha_ems_expected_house_load_today": {
        "unique_id_suffix": "expected_house_load_today",
        "name": "Alpha EMS Expected House Load Today (incl. EV)",
        "unit": "kWh",
        "device_class": "energy",
        "state_class": None,
        "icon": "mdi:home-lightning-bolt",
    },
    "sensor.alpha_ems_expected_house_load_tomorrow": {
        "unique_id_suffix": "expected_house_load_tomorrow",
        "name": "Alpha EMS Expected House Load Tomorrow (incl. EV)",
        "unit": "kWh",
        "device_class": "energy",
        "state_class": None,
        "icon": "mdi:home-clock",
    },
    # Phase 3. The recommendation is an enum, so it carries a device class and
    # deliberately no state class; the other two are measurements of a plan.
    "sensor.alpha_ems_battery_owner": {
        "unique_id_suffix": "battery_owner",
        "name": "Alpha EMS Battery Owner",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "icon": "mdi:account-switch",
        "entity_category": "diagnostic",
    },
    # #5484: today's grid- and PV-charged battery energy (estimated).
    "sensor.alpha_ems_battery_grid_charged_today": {
        "unique_id_suffix": "battery_grid_charged_today",
        "name": "Alpha EMS Battery Grid Charged Today",
        "unit": "kWh",
        "device_class": "energy",
        "state_class": None,
        "icon": "mdi:transmission-tower-import",
        "entity_category": "diagnostic",
    },
    "sensor.alpha_ems_battery_pv_charged_today": {
        "unique_id_suffix": "battery_pv_charged_today",
        "name": "Alpha EMS Battery PV Charged Today",
        "unit": "kWh",
        "device_class": "energy",
        "state_class": None,
        "icon": "mdi:solar-power",
        "entity_category": "diagnostic",
    },
    # #780: charge campaigns started today.
    "sensor.alpha_ems_campaign_starts_today": {
        "unique_id_suffix": "campaign_starts_today",
        "name": "Alpha EMS Campaign Starts Today",
        "unit": None,
        "device_class": None,
        "state_class": None,
        "icon": "mdi:counter",
        "entity_category": "diagnostic",
    },
    # #1007: the EV dashboard sensors.
    "sensor.alpha_ems_ev_decision_reason": {
        "unique_id_suffix": "ev_decision_reason",
        "name": "Alpha EMS EV Decision Reason",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "icon": "mdi:help-circle-outline",
    },
    # #3952: the combined EV status.
    "sensor.alpha_ems_ev_status": {
        "unique_id_suffix": "ev_status",
        "name": "Alpha EMS EV Status",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "icon": "mdi:ev-station",
    },
    "sensor.alpha_ems_planned_battery_power": {
        "unique_id_suffix": "battery_planned_power",
        "name": "Alpha EMS Planned Battery Power",
        "unit": "kW",
        "device_class": None,
        "state_class": "measurement",
        "icon": "mdi:transmission-tower",
    },
    "sensor.alpha_ems_steering_status": {
        "unique_id_suffix": "steering_status",
        "name": "Alpha EMS Steering status",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "icon": "mdi:steering",
        "entity_category": "diagnostic",
    },
    "sensor.alpha_ems_usable_battery_energy": {
        "unique_id_suffix": "battery_usable_energy",
        "name": "Alpha EMS Usable Battery Energy",
        "unit": "kWh",
        "device_class": "energy_storage",
        "state_class": "measurement",
        "icon": "mdi:battery-charging-medium",
    },
    # Phase 8. An enum like the recommendation and the control state, and for the
    # same reason: it is categorical, so a long-term statistic over it means
    # nothing.
    "sensor.alpha_ems_economic_value": {
        "unique_id_suffix": "economic_value",
        "name": "Alpha EMS Economic Value",
        # The HA currency (``hass.config.currency``, ISO code), the same rule the
        # price sensors use; the test instance runs on the default ``EUR``. The
        # attribute names still carry ``_eur``.
        "unit": "EUR",
        "device_class": "monetary",
        # **No state class**, deliberately. ``MONETARY`` pairs with ``TOTAL`` in
        # Home Assistant, and this is neither a total nor a measurement: it is a
        # forecast over a rolling horizon that shortens through the day, so a
        # long-term statistic over it would average a moving definition.
        "state_class": None,
        "icon": "mdi:cash-clock",
    },
    # beta.42. One row for the investment return, and its state is a **percentage**
    # rather than euros: Economic Value stays the integration's only EUR-valued
    # state, whose own comment reasons that a second monetary state could disagree
    # with it. This one is admissible beside it because its numerator is
    # realised-only and so cannot disagree with a forecast.
    "sensor.alpha_ems_battery_return": {
        "unique_id_suffix": "battery_roi",
        "name": "Alpha EMS Battery Return",
        "unit": "%",
        "device_class": None,
        # No state class. The figure rises only while the battery earns, falls on a
        # day it did not, and its denominator moves the instant an operator corrects
        # a subsidy -- none of which a long-term statistic describes usefully.
        "state_class": None,
        "icon": "mdi:cash-refund",
    },
    # Realised savings (#1811): euros over the sealed days of the measured ledger.
    # No state class: the oldest sealed day can age out, so the sum can fall.
    "sensor.alpha_ems_savings_versus_no_battery": {
        "unique_id_suffix": "savings_vs_no_battery",
        "name": "Alpha EMS Savings versus no battery (gross, before wear)",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": None,
        "icon": "mdi:piggy-bank",
    },
    # #1814: net return after wear and the total payback are always created.
    "sensor.alpha_ems_net_return_after_wear": {
        "unique_id_suffix": "net_return_after_wear",
        "name": "Alpha EMS Net return after wear",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": None,
        "icon": "mdi:cash-check",
    },
    # The battery payback exists by default (net investment default, #2818).
    "sensor.alpha_ems_payback_battery": {
        "unique_id_suffix": "payback_battery",
        "name": "Alpha EMS Payback battery",
        "unit": "y",
        "device_class": None,
        "state_class": None,
        "icon": "mdi:battery-clock",
    },
    "sensor.alpha_ems_savings_versus_self_consumption": {
        "unique_id_suffix": "savings_vs_self_consumption",
        "name": "Alpha EMS Savings versus self-consumption",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": None,
        "icon": "mdi:piggy-bank-outline",
    },
    # beta.42. Two rows for the campaign lifecycle, and two is the whole of it: the
    # log the operator reads is the **event**, and these publish only what a
    # dashboard and an automation need to see without subscribing to a bus.
    #
    # ``Current Campaign`` has three states and not four. ``stopped`` is absent
    # deliberately: on the ordinary path a campaign-scoped stop calls
    # ``_close_campaign`` in the same call, so a stopped state would exist for less
    # than one coordinator tick and no consumer could observe it. A state almost
    # nobody can see is a state an automation is written against and never fires on.
    "sensor.alpha_ems_economic_action": {
        "unique_id_suffix": "economic_action",
        "name": "Alpha EMS Economic Action",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "icon": "mdi:cash-clock",
    },
    # beta.34. The other half of the split: ``economic_action`` answers what is
    # happening now, this answers what is planned next and prints full instants
    # for it -- the run it describes is routinely on the following day.
    "sensor.alpha_ems_next_planned_action": {
        "unique_id_suffix": "next_planned_action",
        "name": "Alpha EMS Next Planned Action",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "icon": "mdi:calendar-clock",
    },
    # #529: the instant the plan reaches the configured minimum SoC.
    "sensor.alpha_ems_minimum_soc_forecast": {
        "unique_id_suffix": "minimum_soc_forecast",
        "name": "Alpha EMS Minimum SoC Forecast",
        "unit": None,
        "device_class": "timestamp",
        "state_class": None,
        "icon": "mdi:battery-arrow-down",
    },
    # #530: the per-quarter LP plan for charts; the series is unrecorded.
    "sensor.alpha_ems_lp_plan_series": {
        "unique_id_suffix": "lp_plan_series",
        "name": "Alpha EMS LP Plan Series",
        "unit": None,
        "device_class": None,
        "state_class": None,
        "icon": "mdi:chart-timeline-variant",
    },
    # #551: the all-in price of the current quarter; the series is unrecorded.
    "sensor.alpha_ems_import_price": {
        "unique_id_suffix": "import_price",
        "name": "Alpha EMS Import Price",
        "unit": "EUR/kWh",
        "device_class": None,
        "state_class": "measurement",
        "icon": "mdi:transmission-tower-import",
    },
    "sensor.alpha_ems_export_price": {
        "unique_id_suffix": "export_price",
        "name": "Alpha EMS Export Price",
        "unit": "EUR/kWh",
        "device_class": None,
        "state_class": "measurement",
        "icon": "mdi:transmission-tower-export",
    },
    "sensor.alpha_ems_house_load_power": {
        "unique_id_suffix": "house_load_power",
        "name": "Alpha EMS House Load Power",
        "unit": "kW",
        "device_class": "power",
        "state_class": "measurement",
        "icon": "mdi:home-lightning-bolt",
    },
    "sensor.alpha_ems_solar_power": {
        "unique_id_suffix": "solar_power",
        "name": "Alpha EMS Solar Power",
        "unit": "kW",
        "device_class": "power",
        "state_class": "measurement",
        "icon": "mdi:solar-power",
    },
    "sensor.alpha_ems_grid_power": {
        "unique_id_suffix": "grid_power",
        "name": "Alpha EMS Grid Power",
        "unit": "kW",
        "device_class": "power",
        "state_class": "measurement",
        "icon": "mdi:transmission-tower",
    },
    "sensor.alpha_ems_battery_power": {
        "unique_id_suffix": "battery_power",
        "name": "Alpha EMS Battery Power",
        "unit": "kW",
        "device_class": "power",
        "state_class": "measurement",
        "icon": "mdi:battery-charging",
    },
    "sensor.alpha_ems_battery_soc": {
        "unique_id_suffix": "battery_soc",
        "name": "Alpha EMS Battery SoC",
        "unit": "%",
        "device_class": "battery",
        "state_class": "measurement",
        "icon": None,
    },
    # #556: DC throughput without an energy device_class or a state_class.
    "sensor.alpha_ems_battery_throughput": {
        "unique_id_suffix": "battery_throughput",
        "name": "Alpha EMS Battery Throughput",
        "unit": "kWh",
        "device_class": None,
        "state_class": None,
        "icon": "mdi:battery-sync",
        "entity_category": "diagnostic",
    },
    # #553: the five measured mirror sensors are the five rows above.
    "sensor.alpha_ems_control_state": {
        "unique_id_suffix": "control_state",
        "name": "Alpha EMS Control State",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "icon": "mdi:shield-check-outline",
        "entity_category": "diagnostic",
    },
    "select.alpha_ems_control_mode": {
        "unique_id_suffix": "control_mode",
        "name": "Alpha EMS Control Mode",
        "unit": None,
        "device_class": None,
        "state_class": None,
        "icon": "mdi:tune-variant",
    },
    "binary_sensor.alpha_ems_problem": {
        "unique_id_suffix": "problem",
        "name": "Alpha EMS Problem",
        "unit": None,
        "device_class": "problem",
        "state_class": None,
        "icon": None,
    },
    # #2806: always present, unknown while no outage source is found.
    "binary_sensor.alpha_ems_grid_outage": {
        "unique_id_suffix": "grid_outage",
        "entity_category": "diagnostic",
        "name": "Alpha EMS Grid outage",
        "unit": None,
        "device_class": "problem",
        "state_class": None,
        "icon": None,
    },
    # #1009: the manual EV charge-now switch (a new platform).
    "switch.alpha_ems_ev_charge_now": {
        "unique_id_suffix": "ev_charge_now",
        "name": "Alpha EMS EV charge now",
        "unit": None,
        "device_class": None,
        "state_class": None,
        "icon": None,
    },
}


def test_no_entity_is_missing_or_extra(hass: HomeAssistant) -> None:
    """Exactly the eighteen documented entities and the eleven insight ones exist.

    Covers both platforms, so the select is held to the same table as the
    sensors rather than being checked somewhere looser.
    """
    registry = er.async_get(hass)
    created = {
        entity.entity_id
        for entity in registry.entities.values()
        if entity.platform == DOMAIN
    }
    assert (
        created
        == set(CONTRACT) | INSIGHT_ENTITIES | TREND_ENTITIES | EXPECTATION_ENTITIES
    )
    # 31 -> 32 with the minimum-SoC forecast sensor (#529), 32 -> 33 with the
    # LP plan series sensor (#530), 33 -> 35 with the import and export price sensors
    # (#551), 35 -> 40 with the five measured mirror sensors (#553), 40 -> 41 with the
    # problem binary sensor (#554), 41 -> 42 with the battery throughput sensor (#556).
    # 42 -> 39 with the three retired DP-tied sensors (#637), 39 -> 40 with the
    # campaign starts counter (#780), 40 -> 43 with the three forecast error trend
    # sensors (#910; named in ``TREND_ENTITIES``, outside the phase tables),
    # 43 -> 46 with the three EV dashboard sensors (#1007), 46 -> 47 with the
    # EV charge-now switch (#1009), 47 -> 49 with the two always-on expectation
    # sensors (#1017), 49 -> 55 with six more (#1018; both in
    # ``EXPECTATION_ENTITIES``), 55 -> 53 with the two retired forecast-quality
    # sensors (#1019), 53 -> 51 with the retired throughput-today sensor and the
    # COP trend sensor, which needs airco planning (#1179).
    # 51 -> 52 with the measured load so far sensor (#1176) and 52 -> 53 with the
    # decision explanation insight sensor (#1190), 53 -> 54 with the steering
    # status sensor (#1119), 54 -> 55 with the system status sensor (#1095) and
    # 55 -> 56 with the battery efficiency sensor (#1138); the central climate
    # switch (#3932) and the EV number and time entities (#3880) sit in CONTRACT.
    assert len(created) == (
        len(CONTRACT)
        + len(INSIGHT_ENTITIES)
        + len(TREND_ENTITIES)
        + len(EXPECTATION_ENTITIES)
    )
    # 56 -> 58 with the two plan-independent base load sensors (#1364).
    # 58 -> 59 with the tariffs updated sensor (#1540).
    # 59 -> 57 with the retired learning days and forecast error yesterday
    # sensors (#1502), 57 -> 56 with the retired dynamic battery reserve sensor.
    # 56 -> 58 with the two realised savings sensors (#1811), 58 -> 60 with the
    # net return after wear and total payback sensors (#1814).
    # 60 -> 59 with the start advice sensor, which needs a deferrable device (#2060).
    # 59 -> 57 with the two EV plan sensors, created only while EV planning is on.
    # 57 -> 56: the total payback sensor needs two devices with an amount.
    # 56 -> 55: the tariffs updated sensor needs a contract that can auto-confirm.
    # 55 -> 56 with the grid outage binary sensor (#2806), 56 -> 57 with the
    # default battery payback sensor (#2818), 57 -> 60 with the EV target SoC
    # number, the departure time (#3880) and the central climate switch (#3932),
    # 60 -> 61 with the EV status sensor (#3952), 61 -> 60 without the EV target
    # number (#4264), 60 -> 62 with the net return week and year sensors (#4876),
    # 62 -> 60 without the climate switch and departure time config entities (#5304).
    # 60 -> 62 with the grid- and PV-charged battery energy sensors (#5484).
    assert len(created) == 62


def test_trend_sensors_registry_metadata(hass: HomeAssistant) -> None:
    """The three forecast error trend sensors: kWh measurement, diagnostic."""
    registry = er.async_get(hass)
    for entity_id in sorted(TREND_ENTITIES):
        entry = registry.async_get(entity_id)
        assert entry is not None, entity_id
        assert entry.unit_of_measurement == "kWh"
        assert entry.original_device_class is None
        assert entry.entity_category == "diagnostic"
        # Load and PV trend sensors are disabled by default (#5322).
        assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entity_id) is None


#: Forecast error trend sensors (#910): load and PV; COP only with airco planning.
TREND_ENTITIES = {
    "sensor.alpha_ems_load_forecast_error_trend",
    "sensor.alpha_ems_pv_forecast_error_trend",
}

#: The entity surface, phase by phase. Named rather than counted, so a new
#: entity cannot be waved through by adjusting a single number -- and so it is
#: visible which phase each one belongs to.
PHASE_ONE_ENTITIES = {
    "sensor.alpha_ems_expected_house_load_today",
    "sensor.alpha_ems_expected_house_load_tomorrow",
}
PHASE_THREE_ENTITIES = {
    "sensor.alpha_ems_planned_battery_power",
    "sensor.alpha_ems_usable_battery_energy",
}
#: Phase 4 adds one sensor here and one select on its own platform. Every gate
#: condition, capability finding, read-back value and planned command step stays
#: in attributes and diagnostics: a pipeline with twenty-five ways to refuse must
#: not become twenty-five rows on a dashboard.
PHASE_FOUR_ENTITIES = {
    "sensor.alpha_ems_control_state",
    "select.alpha_ems_control_mode",
}
#: The select half of that, kept separate because it is the first writable
#: entity this integration has ever had.
PHASE_FOUR_SELECTS = {
    "select.alpha_ems_control_mode",
}
#: Phase 8 adds exactly one. Both counterfactual plans, every planned run, the
#: solver figures, the reserve-protection cost and the provenance the calculation
#: does not consult are diagnostics-only: an optimizer with six ways of being
#: wrong must not become six rows.
#: beta.37 adds exactly one, and it is the integration's first monetary entity.
#: Every counterfactual figure, the whole value curve, the per-day decomposition and
#: the persisted decision evidence are attributes or diagnostics of that one entity:
#: an optimiser whose reasoning has fifteen readable quantities must not become
#: fifteen rows on a dashboard, and two economic sensors could disagree.
BETA_THIRTY_SEVEN_ENTITIES = {
    "sensor.alpha_ems_economic_value",
}
#: beta.42 adds exactly two, and both are lifecycle. The classification breakdown,
#: the stop reason, the frozen objective, the tolerance and the restart provenance
#: are attributes of these two rather than rows of their own -- the campaign log is
#: an event stream, and a stream does not become clearer by being made into entities.
BETA_FORTY_TWO_ENTITIES = {
    "sensor.alpha_ems_battery_return",
}
PHASE_EIGHT_ENTITIES = {
    # #5484: today's grid- and PV-charged battery energy.
    "sensor.alpha_ems_battery_grid_charged_today",
    "sensor.alpha_ems_battery_pv_charged_today",
    "sensor.alpha_ems_economic_action",
    # #1119: why control is not steering; diagnostic, state is a blocker code.
    "sensor.alpha_ems_steering_status",
    # #1811: realised savings over the sealed days.
    "sensor.alpha_ems_savings_versus_no_battery",
    "sensor.alpha_ems_savings_versus_self_consumption",
    # #1814: always-created return and total payback sensors.
    "sensor.alpha_ems_net_return_after_wear",
    "sensor.alpha_ems_payback_battery",  # #2818
    *BETA_FORTY_TWO_ENTITIES,
    # beta.34, and it is one entity rather than a second attribute because the
    # two answer different questions. A single value publishing "current run or
    # next run" announced tomorrow evening's sale as though it were happening,
    # with a dateless ``HH:MM-HH:MM`` window as the only clue.
    "sensor.alpha_ems_next_planned_action",
    # #529: the minimum-SoC forecast timestamp.
    "sensor.alpha_ems_minimum_soc_forecast",
    # #530: the per-quarter LP plan series.
    "sensor.alpha_ems_lp_plan_series",
    # #551: the own import and export prices.
    "sensor.alpha_ems_import_price",
    "sensor.alpha_ems_export_price",
    # #553: the five measured mirror sensors.
    "sensor.alpha_ems_house_load_power",
    "sensor.alpha_ems_solar_power",
    "sensor.alpha_ems_grid_power",
    "sensor.alpha_ems_battery_power",
    "sensor.alpha_ems_battery_soc",
    "sensor.alpha_ems_battery_throughput",  # #556
    # #554: the problem binary sensor.
    "binary_sensor.alpha_ems_problem",
    "binary_sensor.alpha_ems_grid_outage",  # #2806
    # The battery owner (who controls the battery) is one enum sensor.
    "sensor.alpha_ems_battery_owner",
    "sensor.alpha_ems_campaign_starts_today",  # #780
    "switch.alpha_ems_ev_charge_now",  # #1009
    "sensor.alpha_ems_ev_decision_reason",  # #1007
    "sensor.alpha_ems_ev_status",  # #3952
    *BETA_THIRTY_SEVEN_ENTITIES,
}


def test_phase_three_added_exactly_three_entities(hass: HomeAssistant) -> None:
    """The decision layer is worth three rows, and no more.

    The simulated trajectory, the per-band split, the binding-constraint tally,
    the what-if comparison and the PV-blind projected state of charge are all
    diagnostics-only. A ninety-six-interval plan has no place in an attribute,
    and a projection the simulator cannot honestly make has no place in an
    entity.
    """
    assert (
        set(CONTRACT) - PHASE_ONE_ENTITIES - PHASE_FOUR_ENTITIES - PHASE_EIGHT_ENTITIES
        == PHASE_THREE_ENTITIES
    )
    # 3 -> 2 with the retired battery recommendation sensor (#637).
    assert len(PHASE_THREE_ENTITIES) == 2


def test_phase_four_added_exactly_one_sensor_and_one_select(
    hass: HomeAssistant,
) -> None:
    """The control layer is worth one control and one state, and no more.

    Everything the pipeline computes -- which parts of the control surface were
    found, what the inverter is doing, the intent, the quantised command, the
    exact ordered command list, the safety verdict, the authorization refusal and
    the event trail -- is in attributes and diagnostics.
    """
    assert (
        set(CONTRACT) - PHASE_ONE_ENTITIES - PHASE_THREE_ENTITIES - PHASE_EIGHT_ENTITIES
        == PHASE_FOUR_ENTITIES
    )
    assert len(PHASE_FOUR_ENTITIES) == 2

    registry = er.async_get(hass)
    selects = {
        entry.entity_id
        for entry in registry.entities.values()
        if entry.platform == DOMAIN and entry.domain == "select"
    }
    assert selects == PHASE_FOUR_SELECTS


def test_the_earlier_phase_entities_are_untouched_by_phase_four(
    hass: HomeAssistant,
) -> None:
    """Phase 4 is additive. The nine existing rows keep their exact contract.

    A second literal table, for the reason the first one exists: editing
    ``CONTRACT`` to accommodate a Phase-4 change must not be able to relax an
    earlier entity at the same time.
    """
    existing = {
        "sensor.alpha_ems_expected_house_load_today": ("kWh", "energy", None),
        "sensor.alpha_ems_expected_house_load_tomorrow": ("kWh", "energy", None),
        "sensor.alpha_ems_battery_owner": (None, "enum", None),
        "sensor.alpha_ems_campaign_starts_today": (None, None, None),
        "sensor.alpha_ems_ev_decision_reason": (None, "enum", None),
        "sensor.alpha_ems_ev_status": (None, "enum", None),
        "sensor.alpha_ems_planned_battery_power": ("kW", None, "measurement"),
        "sensor.alpha_ems_usable_battery_energy": (
            "kWh",
            "energy_storage",
            "measurement",
        ),
    }
    registry = er.async_get(hass)
    for entity_id, (unit, device_class, state_class) in existing.items():
        entry = registry.async_get(entity_id)
        assert entry is not None, entity_id
        assert entry.unit_of_measurement == unit, entity_id
        assert entry.original_device_class == device_class, entity_id
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.attributes.get("state_class") == state_class, entity_id


def test_the_phase_one_and_two_entities_are_untouched_by_phase_three(
    hass: HomeAssistant,
) -> None:
    """Phase 3 is additive. The six existing rows keep their exact contract.

    Asserted against the literal table rather than against ``CONTRACT``, so
    editing the table to accommodate a Phase-3 change cannot silently relax a
    Phase-1 or Phase-2 entity at the same time.
    """
    existing = {
        "sensor.alpha_ems_expected_house_load_today": ("kWh", "energy", None),
        "sensor.alpha_ems_expected_house_load_tomorrow": ("kWh", "energy", None),
    }
    registry = er.async_get(hass)
    for entity_id, (unit, device_class, state_class) in existing.items():
        entry = registry.async_get(entity_id)
        assert entry is not None, entity_id
        assert entry.unit_of_measurement == unit, entity_id
        assert entry.original_device_class == device_class, entity_id
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.attributes.get("state_class") == state_class, entity_id


def test_no_binary_sensors_or_other_platforms(hass: HomeAssistant) -> None:
    """Phase 1 ships sensors only; no binary sensor or switch sneaks in."""
    registry = er.async_get(hass)
    domains = {
        entity.entity_id.split(".")[0]
        for entity in registry.entities.values()
        if entity.platform == DOMAIN
    }
    # Widened for Phase 4, not relaxed: ``select`` is named explicitly, so a
    # third platform appearing still fails. The control mode has to be a runtime
    # control rather than a configuration field -- a user stopping the
    # integration should not have to open a dialog to do it.
    # ``time`` and ``number`` have no entity left (#4264, #5304).
    assert domains == {
        "sensor",
        "select",
        "binary_sensor",
        "switch",
    }


#: Contract rows disabled by default as duplicates (#5314): kept in the registry
#: with ``disabled_by=INTEGRATION`` and without a state.
DISABLED_DUPLICATES = {"sensor.alpha_ems_economic_value"}


@pytest.mark.parametrize("entity_id", sorted(CONTRACT))
def test_registry_metadata(hass: HomeAssistant, entity_id: str) -> None:
    """Registry metadata matches the frozen contract."""
    expected = CONTRACT[entity_id]
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    assert entry is not None

    assert entry.unique_id.endswith(f"_{expected['unique_id_suffix']}")
    assert entry.unique_id == f"{entry.config_entry_id}_{expected['unique_id_suffix']}"
    assert entry.unit_of_measurement == expected["unit"]
    assert entry.original_device_class == expected["device_class"]
    assert entry.original_icon == expected["icon"]
    expected_category = expected.get("entity_category")
    assert entry.entity_category == expected_category
    if entity_id in DISABLED_DUPLICATES:
        assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION
    else:
        assert entry.disabled_by is None
    assert entry.hidden_by is None


@pytest.mark.parametrize("entity_id", sorted(CONTRACT))
def test_state_metadata(hass: HomeAssistant, entity_id: str) -> None:
    """The live state carries the documented name, unit and state class."""
    if entity_id in DISABLED_DUPLICATES:
        assert hass.states.get(entity_id) is None
        return
    expected = CONTRACT[entity_id]
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes[ATTR_FRIENDLY_NAME] == expected["name"]
    assert state.attributes.get("unit_of_measurement") == expected["unit"]
    assert state.attributes.get("state_class") == expected["state_class"]


def test_forecast_sensors_have_no_state_class(hass: HomeAssistant) -> None:
    """A forecast must not become a long-term statistic.

    Both expected-load sensors carry ``device_class: energy`` so the UI formats
    them sensibly, but neither declares a state class. Giving a prediction one
    would put it into long-term statistics and make it eligible for the Energy
    dashboard, where it would be indistinguishable from measured consumption.
    """
    for entity_id in (
        "sensor.alpha_ems_expected_house_load_today",
        "sensor.alpha_ems_expected_house_load_tomorrow",
    ):
        state = hass.states.get(entity_id)
        assert state is not None
        assert "state_class" not in state.attributes


def test_all_entities_share_one_service_device(hass: HomeAssistant) -> None:
    """Every entity lives on a single service device."""
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)

    device_ids = {
        entity.device_id
        for entity in entity_registry.entities.values()
        if entity.platform == DOMAIN
    }
    assert len(device_ids) == 1

    device = device_registry.async_get(device_ids.pop())
    assert device is not None
    assert device.name == "Alpha EMS"
    assert device.manufacturer == "Alpha EMS"
    assert device.model == "Alpha EMS Manager"
    assert device.entry_type is dr.DeviceEntryType.SERVICE


def test_no_entity_exposes_a_large_array(hass: HomeAssistant) -> None:
    """No attribute carries a 96-slot profile or any other bulky structure.

    Recorder writes every attribute on every state change, so a quarter-hour
    profile hidden in an attribute would bloat the database indefinitely.
    """
    for entity_id in CONTRACT:
        if entity_id in DISABLED_DUPLICATES:
            continue
        state = hass.states.get(entity_id)
        assert state is not None
        for key, value in state.attributes.items():
            if entity_id == "sensor.alpha_ems_steering_status" and key in (
                "blockers",
                "options",
            ):
                # Bounded by the fixed blocker catalogue (#1119): short strings.
                assert len(value) <= len(STEERING_STATE_OPTIONS)
                continue
            if entity_id == "sensor.alpha_ems_ev_decision_reason" and key == "options":
                # The enum's own state list, bounded by the fixed catalogue.
                assert list(value) == list(EV_DECISION_REASONS)
                continue
            if entity_id == "sensor.alpha_ems_ev_status" and key == "options":
                # The enum's own state list, bounded by the fixed catalogue.
                assert list(value) == list(EV_STATUS_STATES)
                continue
            if entity_id == "sensor.alpha_ems_steering_status" and key == "devices":
                # One short entry per device kind (battery, EV, boiler, each
                # air conditioner, PV curtail): bounded, no profile data.
                assert len(value) <= 8
                # The boiler entry also carries its ownership block (#3874).
                assert all(
                    len(entry) == (8 if "ownership" in entry else 7)
                    for entry in value.values()
                )
                continue
            if entity_id == "sensor.alpha_ems_expected_net_import" and key == (
                "plan_totals"
            ):
                # Four periods x six kWh figures (#4519): bounded, no profile.
                assert len(value) <= 4
                assert all(len(entry) == 6 for entry in value.values())
                continue
            if entity_id == "sensor.alpha_ems_lp_plan_series" and key == (
                "not_executed_today"
            ):
                # Fixed-shape daily counters (#4459): scalars and two small
                # per-direction blocks, never a per-quarter profile.
                assert len(value) <= 8
                assert all(
                    not isinstance(v, (list, tuple)) and len(v) <= 5
                    for v in value.values()
                    if isinstance(v, dict)
                )
                continue
            if entity_id == "sensor.alpha_ems_lp_plan_series" and key == (
                "series_quantities"
            ):
                # Static legend of five series keys (#4498), never a profile.
                assert len(value) <= 5
                assert all(len(v) == 2 for v in value.values())
                continue
            if entity_id == "sensor.alpha_ems_lp_plan_series" and key == (
                "plan_vs_executed"
            ):
                # Bounded by the trace ring (#4459): a day plus three lists of
                # at most RING_SIZE quarters, never recorded.
                assert len(value) <= 4
                assert all(len(v) <= 96 for v in value.values() if isinstance(v, list))
                continue
            if isinstance(value, (list, tuple)):
                assert len(value) <= 8, f"{entity_id}.{key} exposes {len(value)} items"
            assert not isinstance(value, dict), f"{entity_id}.{key} exposes a mapping"


#: The eleven EMS-NG sensors: key, English object id, unit, device class and
#: state class. Kept apart from ``CONTRACT`` so the phase tables above stay as
#: they were; ``INSIGHT_ENTITIES`` already pins that exactly these exist.
NG_CONTRACT: dict[str, dict[str, object]] = {
    "ng_next_action": {
        "entity_id": "sensor.alpha_ems_next_action",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
    },
    "ng_decision_reason": {
        "entity_id": "sensor.alpha_ems_decision_reason",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
    },
    "ng_decision_explanation": {
        "entity_id": "sensor.alpha_ems_decision_explanation",
        "unit": None,
        "device_class": None,
        "state_class": None,
    },
    "ng_plan_horizon": {
        "entity_id": "sensor.alpha_ems_plan_horizon",
        "unit": "h",
        "device_class": "duration",
        "state_class": None,
    },
    "ng_plan_net_cost": {
        "entity_id": "sensor.alpha_ems_plan_net_cost",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": None,
    },
    "ng_solve_time": {
        "entity_id": "sensor.alpha_ems_solve_time",
        "unit": "ms",
        "device_class": None,
        "state_class": "measurement",
    },
    "battery_efficiency": {
        "entity_id": "sensor.alpha_ems_battery_efficiency",
        "unit": "%",
        "device_class": None,
        "state_class": "measurement",
        "entity_category": "diagnostic",
    },
    "system_status": {
        "entity_id": "sensor.alpha_ems_system_status",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
        "entity_category": "diagnostic",
    },
    "ng_active_strategy": {
        "entity_id": "sensor.alpha_ems_active_strategy",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
    },
    "ng_fallback_reason": {
        "entity_id": "sensor.alpha_ems_fallback_reason",
        "unit": None,
        "device_class": "enum",
        "state_class": None,
    },
    "ng_net_return_today": {
        "entity_id": "sensor.alpha_ems_net_return_today",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": "total",
    },
    "ng_net_return_month": {
        "entity_id": "sensor.alpha_ems_net_return_this_month",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": "total",
    },
    "ng_net_return_week": {
        "entity_id": "sensor.alpha_ems_net_return_this_week",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": "total",
        "entity_category": "diagnostic",
    },
    "ng_net_return_year": {
        "entity_id": "sensor.alpha_ems_net_return_this_year",
        "unit": "EUR",
        "device_class": "monetary",
        "state_class": "total",
        "entity_category": "diagnostic",
    },
    "ng_equivalent_cycles_today": {
        "entity_id": "sensor.alpha_ems_equivalent_cycles_today",
        "unit": "cycles",
        "device_class": None,
        "state_class": "total",
    },
}


def test_ng_contract_covers_exactly_the_insight_sensors() -> None:
    """The table below pins all eleven ``ng_*`` sensors and no other."""
    assert len(NG_CONTRACT) == 15
    assert {row["entity_id"] for row in NG_CONTRACT.values()} == INSIGHT_ENTITIES


@pytest.mark.parametrize("key", sorted(NG_CONTRACT))
def test_ng_registry_metadata(hass: HomeAssistant, key: str) -> None:
    """Key, object id, unit, device class and state class of every ng sensor."""
    expected = NG_CONTRACT[key]
    entry = er.async_get(hass).async_get(str(expected["entity_id"]))
    assert entry is not None
    assert entry.unique_id == f"{entry.config_entry_id}_{key}"
    assert entry.unit_of_measurement == expected["unit"]
    assert entry.original_device_class == expected["device_class"]
    if "entity_category" in expected:
        assert entry.entity_category == expected["entity_category"]
        assert entry.disabled_by is None
    state = hass.states.get(str(expected["entity_id"]))
    if key == "ng_solve_time":
        # Disabled by default on new installs (#5322): registry row, no state.
        assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION
        assert state is None
        return
    assert state is not None
    assert state.attributes.get("state_class") == expected["state_class"]


async def test_only_control_mode_and_charge_now_are_controls_and_no_config_entities(
    hass: HomeAssistant,
) -> None:
    """#5304: Control Mode and EV charge now stay controls; no CONFIG entity remains."""
    registry = er.async_get(hass)
    for entity_id in (
        "select.alpha_ems_control_mode",
        "switch.alpha_ems_ev_charge_now",
    ):
        assert registry.async_get(entity_id).entity_category is None, entity_id
    entry_id = next(iter(hass.config_entries.async_entries(DOMAIN))).entry_id
    config = [
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry_id)
        if e.entity_category == "config"
    ]
    assert config == []
