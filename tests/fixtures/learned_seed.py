"""Synthetic learned data for every learned store of one config entry.

Standard library plus the integration's own key templates. Every number is
invented and round; no household data. The payloads are shaped so that each
store's own loader accepts them (a malformed document would be read-only and
left untouched, which would make the upgrade test pass for the wrong reason).
"""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any

from custom_components.alpha_ems_manager import storage_migration as sm
from custom_components.alpha_ems_manager.const import (
    DECISION_DAY_STORAGE_KEY,
    EMS_STORAGE_KEY,
    FORECAST_INDEX_KEY_TEMPLATE,
    FORECAST_MONTH_KEY_TEMPLATE,
    FORECAST_STORAGE_MINOR_VERSION,
    LEDGER_STORAGE_KEY,
    PRICE_STORAGE_KEY,
    QUARTER_STORAGE_KEY,
    RUNTIME_STORAGE_KEY,
    STORAGE_KEY_TEMPLATE,
)
from custom_components.alpha_ems_manager.ems.outage.store import OUTAGE_STORAGE_KEY
from custom_components.alpha_ems_manager.ems_flow_store import NET_RETURN_STORAGE_KEY
from custom_components.alpha_ems_manager.ems_runtime import load_models

#: Month of the seeded quarter, forecast and price data; the test freezes time
#: inside it so the retention windows keep the seeded days.
MONTH = "2026-08"
DAY = "2026-08-18"


def _envelope(
    key: str, version: int, data: dict[str, Any], minor: int = 1
) -> dict[str, Any]:
    return {"version": version, "minor_version": minor, "key": key, "data": data}


def learned_documents(entry_id: str) -> dict[str, dict[str, Any]]:
    """Return ``{store key: envelope}`` for every learned store of the entry."""
    k = {"entry_id": entry_id}
    docs: dict[str, dict[str, Any]] = {}

    def add(key: str, version: int, data: dict[str, Any], minor: int = 1) -> None:
        docs[key] = _envelope(key, version, data, minor)

    add(
        EMS_STORAGE_KEY.format(**k),
        1,
        {
            "load": {
                "ratio": [1.25] + [1.0] * 47,
                "count": [4] * 48,
                "errors": [0.25, 0.5],
                "resets": 1,
            },
            "pv": {"scale": 0.9, "samples": 40},
            "battery": {"round_trip": 0.9, "samples": 30},
            # Bias evidence: 96 invented ``[actual, forecast]`` quarters per
            # component, enough to leave the neutral band.
            "component_bias": {
                "base": [[1.5, 1.0]] * 96,
                "heating": [[0.5, 0.5]] * 96,
                "boiler": [[1.25, 1.0]] * 96,
            },
            load_models.DEVICE_DEMAND_KEY: {
                "heat_pump": {
                    "kwh_per_day": 8.0,
                    "share_of_house_load": 0.25,
                    "confidence": 0.5,
                },
                "ev": {
                    "kwh_per_day": 4.0,
                    "share_of_house_load": 0.125,
                    "confidence": 0.75,
                },
            },
        },
    )
    add(
        QUARTER_STORAGE_KEY.format(month=MONTH, **k),
        1,
        {"days": {DAY: {"load_kwh": [0.25, 0.5, 0.75, 1.0], "pv_kwh": [0.0, 0.5]}}},
    )
    add(
        FORECAST_INDEX_KEY_TEMPLATE.format(**k),
        1,
        {
            "months": [MONTH],
            "days": {DAY: {"n": 96, "fp": ["aaaa", "bbbb"], "fin": f"{DAY}T23:59:00"}},
        },
        FORECAST_STORAGE_MINOR_VERSION,
    )
    add(
        FORECAST_MONTH_KEY_TEMPLATE.format(month=MONTH, **k),
        1,
        {"days": {}},
        FORECAST_STORAGE_MINOR_VERSION,
    )
    add(
        LEDGER_STORAGE_KEY.format(**k),
        1,
        {
            "version": 1,
            "weeks": {"lp": [[2026, 33, 1.0, 2.0, 3.0, 4.0, 5.0, 96]]},
            "last_slot_start": {"lp": f"{DAY}T10:00:00+00:00"},
            "netting_ytd": {
                "year": 2026,
                "import_kwh": 100.0,
                "export_kwh": 50.0,
                "partial_year": False,
            },
        },
    )
    add(
        PRICE_STORAGE_KEY.format(**k),
        1,
        {
            "days": {
                DAY: {
                    "source": "test_source",
                    "prices": {f"{DAY}T00:00:00+00:00": 0.25},
                    "complete": False,
                    "reason": None,
                    "quarter_count": 1,
                    "fetched_at": f"{DAY}T06:00:00+00:00",
                }
            }
        },
    )
    add(
        RUNTIME_STORAGE_KEY.format(**k),
        1,
        {
            "balance": {"eur": 2.5},
            "cursor": {"lp": f"{DAY}T10:00:00+00:00"},
        },
    )
    add(
        NET_RETURN_STORAGE_KEY.format(**k),
        1,
        {"version": 1, "daily": {DAY: 0.5}},
    )
    add(
        OUTAGE_STORAGE_KEY.format(**k),
        1,
        {"version": 1, "policy": {"targets": []}, "register": []},
    )
    add(
        STORAGE_KEY_TEMPLATE.format(**k),
        2,
        {
            "days": {
                DAY: {"tz": "Europe/Amsterdam", "n": 4, "m": [0.25, 0.5, 0.75, 1.0]}
            },
            "balance": {"ok": 50, "total": 60},
            "last_finalized": DAY,
        },
    )
    # The beta.60 carry keys: no beta.61/63/64 fixture carries them.
    add(
        sm.S1_PARTITION_KEY.format(month=MONTH, **k),
        2,
        {"days": {DAY: {"load_kwh": [0.5, 1.0]}}},
    )
    add(sm.LEARNED_CARRY_KEY.format(**k), 1, {"carried": {"load_bias": 0.5}})
    # A schema-4 decision-day row of a previous release: no gap_counts, no
    # error_register. Invented values.
    add(
        DECISION_DAY_STORAGE_KEY.format(**k),
        1,
        {
            "days": {
                DAY: {
                    "date": DAY,
                    "schema": 4,
                    "cycles": 2.0,
                    "reasons": {"a": "b"},
                }
            }
        },
    )
    return docs


def seed_learned(
    hass_storage: MutableMapping[str, Any], entry_id: str
) -> dict[str, dict[str, Any]]:
    """Write the seeds into ``hass_storage`` and return the seeded envelopes."""
    docs = learned_documents(entry_id)
    for key, envelope in docs.items():
        hass_storage[key] = envelope
    return docs
