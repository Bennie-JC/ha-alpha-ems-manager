"""Normalised UPS and network telemetry for outage decisions.

Pure code: no Home Assistant imports. The caller passes typed readings (as
produced by ``inputs.read_inputs``) and the unit each sensor reports. A
missing, unavailable or stale reading becomes ``None`` and is never 0.
Unit conversion lives in this module only. Output units: runtime in seconds,
load and network power in watts, charge in percent.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from .detection import SourceReading

KEY_UPS_RUNTIME = "ups_runtime"
KEY_UPS_LOAD = "ups_load"
KEY_UPS_CHARGE = "ups_charge"
KEY_NETWORK_POWER = "network_power"

_POWER_TO_W: dict[str, float] = {"w": 1.0, "kw": 1000.0}
_TIME_TO_S: dict[str, float] = {"s": 1.0, "min": 60.0}
DEFAULT_POWER_UNIT = "W"
DEFAULT_TIME_UNIT = "min"


@dataclass(frozen=True)
class UpsTelemetry:
    """UPS and network readings in normalised units; ``None`` is unknown."""

    runtime_s: float | None = None
    load_w: float | None = None
    charge_pct: float | None = None
    network_power_w: float | None = None


def convert(value: float, unit: str, table: Mapping[str, float]) -> float | None:
    """Scale ``value`` by ``unit`` using ``table``; ``None`` for an unknown unit."""
    factor = table.get(str(unit).strip().lower())
    return None if factor is None else value * factor


def _usable(reading: SourceReading | None) -> float | None:
    if reading is None or not reading.available:
        return None
    value = reading.value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def _scaled(
    readings: Mapping[str, SourceReading],
    units: Mapping[str, str],
    key: str,
    default_unit: str,
    table: Mapping[str, float],
    *,
    minimum: float = 0.0,
) -> float | None:
    value = _usable(readings.get(key))
    if value is None:
        return None
    out = convert(value, units.get(key) or default_unit, table)
    if out is None or out < minimum:
        return None
    return out


def build_ups_telemetry(
    readings: Mapping[str, SourceReading],
    units: Mapping[str, str] | None = None,
) -> UpsTelemetry:
    """Build telemetry from readings keyed by the ``KEY_*`` names."""
    units = units or {}
    charge = _usable(readings.get(KEY_UPS_CHARGE))
    if charge is not None and not 0.0 <= charge <= 100.0:
        charge = None
    return UpsTelemetry(
        runtime_s=_scaled(
            readings, units, KEY_UPS_RUNTIME, DEFAULT_TIME_UNIT, _TIME_TO_S
        ),
        load_w=_scaled(readings, units, KEY_UPS_LOAD, DEFAULT_POWER_UNIT, _POWER_TO_W),
        charge_pct=charge,
        network_power_w=_scaled(
            readings, units, KEY_NETWORK_POWER, DEFAULT_POWER_UNIT, _POWER_TO_W
        ),
    )
