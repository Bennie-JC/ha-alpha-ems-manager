"""Pure reader for Home Assistant energy dashboard preferences.

Maps the energy flows and per-device sub-meters to a typed, frozen proposal.
Unknown or malformed entries are skipped, never raised. No Home Assistant
imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EnergyFlowMapping:
    """One flow: a cumulative energy statistic and an optional power sensor."""

    energy: str
    power: str | None = None


@dataclass(frozen=True)
class DeviceConsumption:
    """One per-device consumption entry."""

    stat_consumption: str
    stat_rate: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class EnergyPrefsProposal:
    """Typed mapping proposal; every absent part is ``None`` or empty."""

    grid_import: EnergyFlowMapping | None = None
    grid_export: EnergyFlowMapping | None = None
    pv: EnergyFlowMapping | None = None
    battery_charge: EnergyFlowMapping | None = None
    battery_discharge: EnergyFlowMapping | None = None
    devices: tuple[DeviceConsumption, ...] = ()


def _text(value: Any) -> str | None:
    """Return a non-empty string, else ``None``."""
    if isinstance(value, str) and value.strip():
        return value
    return None


def _power(entry: Mapping[str, Any]) -> str | None:
    """Read the power sensor from ``stat_rate`` or ``power_config``."""
    direct = _text(entry.get("stat_rate"))
    if direct is not None:
        return direct
    config = entry.get("power_config")
    if isinstance(config, Mapping):
        return _text(config.get("stat_rate"))
    return None


def _flow(
    entry: Any, energy_key: str, power: str | None = None
) -> EnergyFlowMapping | None:
    if not isinstance(entry, Mapping):
        return None
    energy = _text(entry.get(energy_key))
    if energy is None:
        return None
    return EnergyFlowMapping(energy, _power(entry) or power)


def _first_flow(
    source: Mapping[str, Any], list_key: str, energy_key: str, power: str | None
) -> EnergyFlowMapping | None:
    entries = source.get(list_key)
    if not isinstance(entries, (list, tuple)):
        return None
    for entry in entries:
        flow = _flow(entry, energy_key, power)
        if flow is not None:
            return flow
    return None


def _grid_power(source: Mapping[str, Any]) -> str | None:
    """Grid power may sit in a top-level ``power`` list or ``power_config``."""
    power = source.get("power")
    if isinstance(power, (list, tuple)):
        for entry in power:
            if isinstance(entry, Mapping):
                found = _text(entry.get("stat_rate"))
                if found is not None:
                    return found
    return _power(source)


def parse_energy_prefs(prefs: Mapping[str, Any] | None) -> EnergyPrefsProposal:
    """Turn an energy preferences dict into a proposal; first valid entry wins."""
    if not isinstance(prefs, Mapping):
        return EnergyPrefsProposal()

    grid_import = grid_export = pv = charge = discharge = None
    sources = prefs.get("energy_sources")
    for source in sources if isinstance(sources, (list, tuple)) else ():
        if not isinstance(source, Mapping):
            continue
        kind = source.get("type")
        if kind == "grid":
            shared = _grid_power(source)
            grid_import = grid_import or _first_flow(
                source, "flow_from", "stat_energy_from", shared
            )
            grid_export = grid_export or _first_flow(
                source, "flow_to", "stat_energy_to", None
            )
        elif kind == "solar":
            pv = pv or _flow(source, "stat_energy_from")
        elif kind == "battery":
            power = _power(source)
            discharge = discharge or _flow(source, "stat_energy_from", power)
            charge = charge or _flow(source, "stat_energy_to", power)

    devices: list[DeviceConsumption] = []
    raw_devices = prefs.get("device_consumption")
    for entry in raw_devices if isinstance(raw_devices, (list, tuple)) else ():
        if not isinstance(entry, Mapping):
            continue
        stat = _text(entry.get("stat_consumption"))
        if stat is None:
            continue
        devices.append(
            DeviceConsumption(
                stat, _text(entry.get("stat_rate")), _text(entry.get("name"))
            )
        )

    return EnergyPrefsProposal(
        grid_import, grid_export, pv, charge, discharge, tuple(devices)
    )
