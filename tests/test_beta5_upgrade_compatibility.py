"""Upgrading a live v1.0.0-beta.5 installation to v1.0.0-beta.6.

The rule this project will not bend: an update must never cost a day of learned
history, an entity id, or a stored prediction. beta.6 changes a matching rule
and adds one optional field to the summary rows, so the whole upgrade surface is
here -- read the documents beta.5 wrote, keep them, and re-derive only the
verdicts the corrected rule actually changes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_VERSION,
    FLAG_DEFINITION_CHANGED,
    FORECAST_STORAGE_MINOR_VERSION,
    FORECAST_STORAGE_VERSION,
    STORAGE_VERSION,
)
from custom_components.alpha_ems_manager.history_store import (
    ForecastHistoryStore,
    month_key,
)
from custom_components.alpha_ems_manager.metrics import matcher_version
from custom_components.alpha_ems_manager.storage import LearningStore

from .forecast_helpers import NORMAL

DAY_ONE = NORMAL
DAY_TWO = NORMAL + timedelta(days=1)


def index_key(entry: MockConfigEntry) -> str:
    """Return the storage key of the forecast index document."""
    return f"alpha_ems_manager.{entry.entry_id}.forecast_index"


def month_store_key(entry: MockConfigEntry, day: date) -> str:
    """Return the storage key of the partition holding ``day``."""
    return f"alpha_ems_manager.{entry.entry_id}.forecast.{month_key(day)}"


def learning_key(entry: MockConfigEntry) -> str:
    """Return the storage key of the learning history document."""
    return f"alpha_ems_manager.{entry.entry_id}.learning"


def beta5_index() -> dict:
    """Return an index document exactly as v1.0.0-beta.5 wrote one.

    Note what is *absent*: the summary rows carry no ``mr`` field, because the
    field did not exist. That absence is the signal beta.6 reads.
    """
    return {
        "months": ["2026-08"],
        "days": {
            DAY_ONE.isoformat(): {
                "n": 96,
                "fp": ["0123456789abcdef"],
                "fin": "2026-08-20T00:05:00+00:00",
                "sum": {
                    "n": 96,
                    "c": 0,
                    "fg": [FLAG_DEFINITION_CHANGED],
                },
            },
            DAY_TWO.isoformat(): {"n": 96, "fp": ["fedcba9876543210"]},
        },
    }


def beta5_partition() -> dict:
    """Return a month partition exactly as v1.0.0-beta.5 wrote one."""
    return {
        "days": {
            DAY_ONE.isoformat(): {
                "s": [
                    {
                        "iat": "2026-08-19T10:05:00+00:00",
                        "tz": "Europe/Amsterdam",
                        "n": 96,
                        "h": 0,
                        "av": True,
                        "ur": None,
                        "fp": "0123456789abcdef",
                        "mv": 1,
                        "mp": "aaaaaaaaaaaaaaaa",
                        "bd": "ev:sensor.ev_charger_power",
                        "ctx": {
                            "load_model": {
                                "v": 1,
                                "model_days": 4,
                                "usable_days": 6,
                                "learned_days": 2,
                                "day_type": "weekday",
                                "day_type_pooled": False,
                                "windows_used": [7, 30, 90, 180, 365],
                                "modelled_intervals": 96,
                                "filled_intervals": 0,
                                "confidence_percent": 5.4,
                                "confidence": None,
                            }
                        },
                        "p": [0.125] * 96,
                        "f": "0" * 96,
                    }
                ],
                "o": {
                    "fin": "2026-08-20T00:05:00+00:00",
                    "tz": "Europe/Amsterdam",
                    "n": 96,
                    "a": [0.1] * 94 + [None, None],
                    "s": "0" * 94 + "11",
                    "ev": 0.0,
                    "fl": [FLAG_DEFINITION_CHANGED],
                },
            },
            DAY_TWO.isoformat(): {
                "s": [
                    {
                        "iat": "2026-08-20T00:05:00+00:00",
                        "tz": "Europe/Amsterdam",
                        "n": 96,
                        "h": 0,
                        "av": True,
                        "ur": None,
                        "fp": "fedcba9876543210",
                        "mv": 1,
                        "mp": "aaaaaaaaaaaaaaaa",
                        "bd": "ev:sensor.ev_charger_power",
                        "ctx": {},
                        "p": [0.12] * 96,
                        "f": "0" * 96,
                    }
                ]
            },
        }
    }


def plant_beta5_documents(hass_storage: dict, entry: MockConfigEntry) -> None:
    """Write beta.5 documents into the storage layer under its own versions."""
    hass_storage[index_key(entry)] = {
        "version": FORECAST_STORAGE_VERSION,
        # The minor version beta.5 wrote, which is one behind this release.
        "minor_version": 1,
        "key": index_key(entry),
        "data": beta5_index(),
    }
    hass_storage[month_store_key(entry, DAY_ONE)] = {
        "version": FORECAST_STORAGE_VERSION,
        "minor_version": 1,
        "key": month_store_key(entry, DAY_ONE),
        "data": beta5_partition(),
    }


async def test_a_beta5_forecast_document_is_read_not_discarded(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    """A minor-version bump must never cost a stored prediction.

    The major version is what decides readability. beta.6 raises only the minor,
    so every snapshot, every actual and every summary row comes back exactly as
    written -- and ``reset_by_schema_migration`` stays false, because nothing was
    reset.
    """
    plant_beta5_documents(hass_storage, setup_integration)

    store = ForecastHistoryStore(hass, setup_integration.entry_id)
    await store.async_load()
    await store.async_ensure_days([DAY_ONE, DAY_TWO])

    assert store.corrupt is False
    assert store.reset_by_migration is False
    assert sorted(store.days) == [DAY_ONE, DAY_TWO]
    assert store.months == {"2026-08"}

    snapshot = store.snapshots(DAY_ONE)[0]
    assert snapshot.fingerprint == "0123456789abcdef"
    assert snapshot.predicted == (0.125,) * 96
    assert snapshot.issued_at == datetime(2026, 8, 19, 10, 5, tzinfo=UTC)
    assert snapshot.baseline_definition == "ev:sensor.ev_charger_power"
    assert snapshot.context["load_model"]["model_days"] == 4

    outcome = store.outcome(DAY_ONE)
    assert outcome is not None
    assert outcome.actual[:94] == (0.1,) * 94
    assert outcome.actual[94:] == (None, None)
    assert outcome.flags == (FLAG_DEFINITION_CHANGED,)

    # The rows beta.5 wrote are recognised as first-generation matches.
    assert matcher_version(store.days[DAY_ONE].summary) == 1

    # A beta.5 document carries no photovoltaic, price, reserve or economic
    # evidence, and reading it must not invent any of them. The minor version has
    # moved on six times since -- it is pinned here so a *major* bump, which
    # would decide the document is unreadable, cannot slip in as a minor one.
    assert FORECAST_STORAGE_VERSION == 1
    assert FORECAST_STORAGE_MINOR_VERSION == 8
    assert store.days[DAY_ONE].pv_fingerprints == []
    assert store.days[DAY_ONE].price_fingerprints == []
    assert store.price_snapshots(DAY_ONE) == []
    assert store.days[DAY_ONE].reserve_fingerprints == []
    assert store.reserve_snapshots(DAY_ONE) == []
    assert store.days[DAY_ONE].economic_fingerprints == []
    assert store.economic_snapshots(DAY_ONE) == []


async def test_a_beta5_installation_keeps_every_entity_and_unique_id(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """No remove-and-re-add, no renamed entity, no new one."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    entities = {
        entity.entity_id: entity.unique_id
        for entity in registry.entities.values()
        if entity.platform == "alpha_ems_manager"
    }
    entry_id = setup_integration.entry_id
    assert entities == {
        "sensor.alpha_ems_expected_house_load_today": (
            f"{entry_id}_expected_house_load_today"
        ),
        "sensor.alpha_ems_expected_house_load_tomorrow": (
            f"{entry_id}_expected_house_load_tomorrow"
        ),
        "sensor.alpha_ems_planned_battery_power": f"{entry_id}_battery_planned_power",
        "sensor.alpha_ems_usable_battery_energy": (f"{entry_id}_battery_usable_energy"),
        "sensor.alpha_ems_economic_action": f"{entry_id}_economic_action",
        "sensor.alpha_ems_next_planned_action": (f"{entry_id}_next_planned_action"),
        "sensor.alpha_ems_minimum_soc_forecast": f"{entry_id}_minimum_soc_forecast",
        "sensor.alpha_ems_lp_plan_series": f"{entry_id}_lp_plan_series",
        "sensor.alpha_ems_import_price": f"{entry_id}_import_price",
        "sensor.alpha_ems_export_price": f"{entry_id}_export_price",
        "sensor.alpha_ems_house_load_power": f"{entry_id}_house_load_power",
        "sensor.alpha_ems_solar_power": f"{entry_id}_solar_power",
        "sensor.alpha_ems_grid_power": f"{entry_id}_grid_power",
        "sensor.alpha_ems_battery_power": f"{entry_id}_battery_power",
        "sensor.alpha_ems_battery_soc": f"{entry_id}_battery_soc",
        "sensor.alpha_ems_battery_throughput": f"{entry_id}_battery_throughput",
        "sensor.alpha_ems_economic_value": f"{entry_id}_economic_value",
        "sensor.alpha_ems_control_state": f"{entry_id}_control_state",
        # beta.42's three. **Unique ids matter more here than names**: this file
        # exists to prove a beta.5 installation keeps every entity it had, and a
        # unique id is what an entity keeps across a rename. The return sensor is
        # named "Battery Return" and keyed ``battery_roi`` deliberately -- the key
        # is the identity and is frozen; the name is presentation.
        "sensor.alpha_ems_battery_return": f"{entry_id}_battery_roi",
        "sensor.alpha_ems_battery_owner": f"{entry_id}_battery_owner",
        # #5484: added after beta.5; the comparison covers the whole set.
        "sensor.alpha_ems_battery_grid_charged_today": (
            f"{entry_id}_battery_grid_charged_today"
        ),
        "sensor.alpha_ems_battery_pv_charged_today": (
            f"{entry_id}_battery_pv_charged_today"
        ),
        "sensor.alpha_ems_net_return_after_wear": f"{entry_id}_net_return_after_wear",
        "sensor.alpha_ems_payback_battery": f"{entry_id}_payback_battery",
        "sensor.alpha_ems_savings_versus_no_battery": (
            f"{entry_id}_savings_vs_no_battery"
        ),
        "sensor.alpha_ems_savings_versus_self_consumption": (
            f"{entry_id}_savings_vs_self_consumption"
        ),
        "sensor.alpha_ems_campaign_starts_today": f"{entry_id}_campaign_starts_today",
        "switch.alpha_ems_ev_charge_now": f"{entry_id}_ev_charge_now",
        "sensor.alpha_ems_ev_decision_reason": f"{entry_id}_ev_decision_reason",
        "sensor.alpha_ems_ev_status": f"{entry_id}_ev_status",  # #3952
        "sensor.alpha_ems_expected_base_load": f"{entry_id}_expected_base_load",
        "sensor.alpha_ems_expected_base_load_today_without_ev": (
            f"{entry_id}_expected_base_load_today"
        ),
        "sensor.alpha_ems_expected_base_load_tomorrow_without_ev": (
            f"{entry_id}_expected_base_load_tomorrow"
        ),
        "sensor.alpha_ems_expected_pv": f"{entry_id}_expected_pv",
        # Renamed to "Base load so far" (#1176): the unique id is unchanged.
        "sensor.alpha_ems_base_load_so_far": f"{entry_id}_actual_load_so_far",
        "sensor.alpha_ems_measured_load_so_far": f"{entry_id}_measured_load_so_far",
        "sensor.alpha_ems_expected_energy_cost": f"{entry_id}_expected_energy_cost",
        "sensor.alpha_ems_expected_net_export": f"{entry_id}_expected_net_export",
        "sensor.alpha_ems_expected_net_import": f"{entry_id}_expected_net_import",
        "sensor.alpha_ems_expected_remaining_load": (
            f"{entry_id}_expected_remaining_load"
        ),
        "sensor.alpha_ems_forecast_reliability": f"{entry_id}_forecast_reliability",
        # The insight sensors (EMS next generation) are additive.
        "sensor.alpha_ems_next_action": f"{entry_id}_ng_next_action",
        "sensor.alpha_ems_decision_reason": f"{entry_id}_ng_decision_reason",
        "sensor.alpha_ems_decision_explanation": f"{entry_id}_ng_decision_explanation",
        "sensor.alpha_ems_plan_horizon": f"{entry_id}_ng_plan_horizon",
        "sensor.alpha_ems_plan_net_cost": f"{entry_id}_ng_plan_net_cost",
        "sensor.alpha_ems_solve_time": f"{entry_id}_ng_solve_time",
        "sensor.alpha_ems_active_strategy": f"{entry_id}_ng_active_strategy",
        "sensor.alpha_ems_fallback_reason": f"{entry_id}_ng_fallback_reason",
        "sensor.alpha_ems_system_status": f"{entry_id}_system_status",
        "sensor.alpha_ems_battery_efficiency": f"{entry_id}_battery_efficiency",
        "sensor.alpha_ems_steering_status": f"{entry_id}_steering_status",  # #1119
        "sensor.alpha_ems_net_return_today": f"{entry_id}_ng_net_return_today",
        "sensor.alpha_ems_net_return_this_month": f"{entry_id}_ng_net_return_month",
        "sensor.alpha_ems_net_return_this_week": f"{entry_id}_ng_net_return_week",
        "sensor.alpha_ems_net_return_this_year": f"{entry_id}_ng_net_return_year",
        "sensor.alpha_ems_equivalent_cycles_today": (
            f"{entry_id}_ng_equivalent_cycles_today"
        ),
        # Forecast error trend sensors (#910), additive.
        "sensor.alpha_ems_load_forecast_error_trend": (
            f"{entry_id}_forecast_error_trend_load"
        ),
        "sensor.alpha_ems_pv_forecast_error_trend": (
            f"{entry_id}_forecast_error_trend_pv"
        ),
        "binary_sensor.alpha_ems_problem": f"{entry_id}_problem",
        "binary_sensor.alpha_ems_grid_outage": f"{entry_id}_grid_outage",
        "select.alpha_ems_control_mode": f"{entry_id}_control_mode",
    }


async def test_no_version_a_user_upgrades_through_changes(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The config entry and the learning document are untouched by beta.6.

    Only the forecast history's *minor* version moves. The config-entry version
    deciding whether an entry can be loaded at all, and the learning history's
    own schema version, are both frozen -- so an upgrade cannot ask a user to
    remove and re-add, and cannot discard a day of measurements.
    """
    assert CONFIG_ENTRY_VERSION == 2
    assert STORAGE_VERSION == 2
    assert FORECAST_STORAGE_VERSION == 1
    assert setup_integration.version == CONFIG_ENTRY_VERSION


async def test_learned_history_written_by_beta5_survives(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    """The irreplaceable half, read back interval for interval."""
    entry = setup_integration
    hass_storage[learning_key(entry)] = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": learning_key(entry),
        "data": {
            "days": {
                DAY_ONE.isoformat(): {
                    "tz": "Europe/Amsterdam",
                    "n": 96,
                    "m": [0.1] * 96,
                    "e": [0.0] * 96,
                    "x": [1] * 96,
                }
            },
            "balance": {"ok": 374, "total": 378},
            "last_finalized": "2026-08-19T21:45:00+00:00",
        },
    }

    store = LearningStore(hass, entry.entry_id)
    await store.async_load("Europe/Amsterdam")

    record = store.days[DAY_ONE]
    assert record.interval_count == 96
    assert record.measured == [0.1] * 96
    assert record.ev_expected == [True] * 96
    assert record.baseline_total_kwh == 9.6
    assert store.balance.ok_samples == 374
    assert store.balance.total_samples == 378
