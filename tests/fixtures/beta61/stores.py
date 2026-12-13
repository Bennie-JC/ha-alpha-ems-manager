"""Invented beta.61 Store payloads, one function per Store key.

Standard library only. Round numbers and made-up values; the shapes are only
as deep as the migration tests need (the migration must not touch them).
Each function returns a fresh ``{version, minor_version, key, data}`` envelope
for ``key``, as Home Assistant keeps it in ``hass_storage``.
"""

from __future__ import annotations

from typing import Any


def _envelope(key: str, version: int, data: dict[str, Any]) -> dict[str, Any]:
    return {"version": version, "minor_version": 1, "key": key, "data": data}


def learning(key: str) -> dict[str, Any]:
    return _envelope(
        key,
        2,
        {
            "load_model": {"slots": [0.5, 0.75, 1.0, 1.25], "samples": 400},
            "thermal": {"cop": [3.0, 3.5, 4.0], "samples": 120},
        },
    )


def ems(key: str) -> dict[str, Any]:
    return _envelope(
        key, 1, {"learned": {"load_bias": 0.02, "pv_scale": 0.95, "days": 60}}
    )


def forecast_index(key: str) -> dict[str, Any]:
    return _envelope(key, 1, {"months": ["2026-10", "2026-11"], "mae_kwh": 0.31})


def outage(key: str) -> dict[str, Any]:
    return _envelope(key, 1, {"events": [{"day": "2026-09-01", "minutes": 20}]})


def ledger(key: str) -> dict[str, Any]:
    return _envelope(key, 1, {"weeks": [{"week": "2026-W40", "saved_eur": 1.5}]})


def prices(key: str) -> dict[str, Any]:
    return _envelope(key, 1, {"days": {"2026-12-10": [0.1, 0.2, 0.3, 0.4]}})


def runtime(key: str) -> dict[str, Any]:
    return _envelope(key, 1, {"balance_eur": 2.5, "cursor": "2026-12-10T10:00:00"})
