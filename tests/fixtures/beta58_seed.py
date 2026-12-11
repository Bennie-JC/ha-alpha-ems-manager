"""Invented beta.58 seed shared by the entry-startup test and the CI smoke.

Pytest-free on purpose: ``scripts/ha_integration_smoke.py`` imports it inside the
Home Assistant image, where neither pytest nor the test helpers exist. It uses
only the standard library. Everything here is invented (``sensor.test_*`` ids,
round numbers); it holds no household data.
"""

from __future__ import annotations

from datetime import date, timedelta

#: The local day the planted forecast history is anchored to. A literal, equal to
#: ``tests.forecast_helpers.NORMAL`` (pinned by the entry-startup test).
DAY_ONE = date(2026, 8, 19)

#: Time zone the planted days were recorded in.
SEED_TIMEZONE = "Europe/Amsterdam"

#: The Frank Quarter Prices entry the beta.58 entry references: its domain,
#: unique id and data, as ``tests/conftest.py`` registers it.
FRANK_DOMAIN = "frank_quarter_prices"
FRANK_TITLE = "Frank Quarter Prices (NL)"
FRANK_UNIQUE_ID = "NL"
FRANK_DATA = {"country": "NL"}

#: A beta.58 entry as a user who configured everything would have it. Invented
#: values; deliberately NOT built from ``BETA58_OPTION_KEYS``. The Frank entry id
#: is replaced with the id of the registered Frank entry when the entry is built.
BETA58_OPTIONS_FIXTURE = {
    "name": "Test EMS",
    "house_load_entity": "sensor.test_house_load",
    "daily_house_load_entity": "sensor.test_house_load_today",
    "ev_power_entity": "sensor.test_ev_power",
    "has_pv": True,
    "pv_power_entity": "sensor.test_pv_power",
    "battery_soc_entity": "sensor.test_battery_soc",
    "battery_power_entity": "sensor.test_battery_power",
    "battery_power_sign": "negative_is_charge",
    "grid_power_entity": "sensor.test_grid_power",
    "grid_power_sign": "positive_is_import",
    "grid_export_energy_entity": "sensor.test_grid_export_energy",
    "frank_entry_id": "<replaced by the registered Frank entry id>",
    "use_pv_forecast": False,
    "solcast_entry_id": "test-solcast-entry",
    "selected_solcast_site_ids": ["site_a", "site_b"],
    "battery_capacity_kwh": 12.5,
    "battery_min_soc_percent": 12.0,
    "battery_max_charge_kw": 4.5,
    "battery_max_discharge_kw": 4.0,
    "battery_round_trip_efficiency_percent": 88.0,
    "control_horizon_minutes": 35,
    "control_export_margin_percent": 7,
    "control_execution_enabled": False,
    "grid_charge_budget_kwh": 6.5,
    "minimum_trade_gain_eur": 0.08,
    "grid_charge_margin_eur_per_kwh": 0.03,
    "battery_throughput_cost_eur_per_kwh": 0.012,
    "battery_investment_eur": 5400.0,
    "battery_subsidy_eur": 400.0,
    "other_one_time_credit_eur": 50.0,
    "battery_investment_date": "2025-03-14",
    "allow_grid_charging": True,
    "allow_battery_export": False,
}

#: What beta.58's config flow stores in ``data`` (the source and battery steps);
#: every other key lives in ``options``.
DATA_KEYS = frozenset(
    {
        "name",
        "house_load_entity",
        "daily_house_load_entity",
        "ev_power_entity",
        "has_pv",
        "pv_power_entity",
        "battery_soc_entity",
        "battery_power_entity",
        "battery_power_sign",
        "grid_power_entity",
        "grid_power_sign",
        "grid_export_energy_entity",
        "frank_entry_id",
        "use_pv_forecast",
        "solcast_entry_id",
    }
)


# Storage versions beta.58 wrote, as explicit literals (not the current constants).
BETA58_LEARNING_VERSION = (2, 9)
BETA58_FORECAST_VERSION = (1, 8)

PLANTED_DAYS = {
    (DAY_ONE - timedelta(days=offset)).isoformat(): offset for offset in range(1, 7)
}
PLANTED_BALANCE = {"ok": 374, "total": 378}
SOURCE_STATES = (
    ("sensor.test_house_load", 1800, "W", "power", "measurement"),
    ("sensor.test_house_load_today", 4.2, "kWh", "energy", "total"),
    ("sensor.test_ev_power", 0, "W", "power", "measurement"),
    ("sensor.test_pv_power", 2500, "W", "power", "measurement"),
    ("sensor.test_battery_soc", 55, "%", "battery", "measurement"),
    ("sensor.test_battery_power", -500, "W", "power", "measurement"),
    ("sensor.test_grid_power", -200, "W", "power", "measurement"),
    ("sensor.test_grid_export_energy", 12.5, "kWh", "energy", "total_increasing"),
)


def beta58_learning_document(entry_id: str) -> dict:
    """A learning document as beta.58 wrote it (2 / 9), with the optional arrays."""
    return {
        "version": BETA58_LEARNING_VERSION[0],
        "minor_version": BETA58_LEARNING_VERSION[1],
        "key": f"alpha_ems_manager.{entry_id}.learning",
        "data": {
            "days": {
                day: {
                    "tz": SEED_TIMEZONE,
                    "n": 96,
                    "m": [0.1 + offset / 100] * 96,
                    "s": [50.0 + offset] * 96,
                    "p": [0.05] * 96,
                    "gi": [0.02] * 96,
                    "gx": [0.01] * 96,
                }
                for day, offset in PLANTED_DAYS.items()
            },
            "balance": dict(PLANTED_BALANCE),
            "last_finalized": "2026-08-18T21:45:00+00:00",
        },
    }


def beta58_forecast_documents(entry_id: str) -> dict:
    """A forecast index and one month partition as beta.58 wrote them (1 / 8)."""
    index_key = f"alpha_ems_manager.{entry_id}.forecast_index"
    month_key = f"alpha_ems_manager.{entry_id}.forecast.{DAY_ONE:%Y-%m}"
    version, minor = BETA58_FORECAST_VERSION
    day = DAY_ONE.isoformat()
    return {
        index_key: {
            "version": version,
            "minor_version": minor,
            "key": index_key,
            "data": {
                "months": [f"{DAY_ONE:%Y-%m}"],
                "days": {
                    day: {
                        "n": 96,
                        "fp": ["0123456789abcdef"],
                        "fin": "2026-08-20T00:05:00+00:00",
                        "sum": {
                            "n": 96,
                            "c": 96,
                            "ps": 12.0,
                            "as": 9.6,
                            "ae": 2.4,
                            "h": 0,
                            "fg": [],
                            "mr": 2,
                        },
                    }
                },
            },
        },
        month_key: {
            "version": version,
            "minor_version": minor,
            "key": month_key,
            "data": {
                "days": {
                    day: {
                        "s": [
                            {
                                "iat": "2026-08-19T10:05:00+00:00",
                                "tz": SEED_TIMEZONE,
                                "n": 96,
                                "h": 0,
                                "av": True,
                                "ur": None,
                                "fp": "0123456789abcdef",
                                "mv": 1,
                                "mp": "aaaaaaaaaaaaaaaa",
                                "bd": "none",
                                "ctx": {},
                                "p": [0.125] * 96,
                                "f": "0" * 96,
                            }
                        ],
                        "o": {
                            "fin": "2026-08-20T00:05:00+00:00",
                            "tz": SEED_TIMEZONE,
                            "n": 96,
                            "a": [0.1] * 96,
                            "s": "0" * 96,
                            "ev": None,
                            "fl": [],
                        },
                    }
                }
            },
        },
    }


def plant_documents(entry_id: str) -> dict:
    """Every store document beta.58 left behind for ``entry_id``, keyed by store key."""
    return {
        f"alpha_ems_manager.{entry_id}.learning": beta58_learning_document(entry_id),
        **beta58_forecast_documents(entry_id),
    }
