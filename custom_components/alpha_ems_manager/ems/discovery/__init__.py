"""Pure installation discovery: snapshot types, profile model, confidence rules.

No Home Assistant import. Public API (stable, see ``docs/en/discovery.md``):

* snapshot input: ``ConfigEntrySnap``, ``DeviceSnap``, ``EntitySnap``,
  ``StateSnap``, ``RegistrySnapshot``
* output: ``InstallationProfile`` (``confirmations_needed()``, ``to_dict()``),
  ``PROFILE_SCHEMA_VERSION`` and the per-section ``*Info`` dataclasses
* confidence: ``Confidence``, ``Source``, ``Discovered``, ``discovered``,
  ``combine``, ``is_auto_accepted``, ``SAFETY_CRITICAL_FIELDS``
* history evidence: ``detect_grid_sign``, ``detect_battery_sign``,
  ``detect_unit``, ``apply_sign_detection`` (see ``signs.py``)
"""

from __future__ import annotations

from .confidence import (
    SAFETY_CRITICAL_FIELDS,
    Confidence,
    Discovered,
    Source,
    combine,
    discovered,
    is_auto_accepted,
)
from .profile import (
    PROFILE_SCHEMA_VERSION,
    BatteryInfo,
    BoilerInfo,
    ChargerInfo,
    ClimateInfo,
    EvInfo,
    GridMeterInfo,
    HistoryInfo,
    HouseLoadInfo,
    InstallationProfile,
    InverterInfo,
    NetworkInfo,
    PriceSourceInfo,
    PvBalanceReady,
    PvForecastInfo,
    PvInfo,
    TemperatureInfo,
    UpsInfo,
)
from .signs import (
    SignDetection,
    SignResult,
    UnitResult,
    apply_sign_detection,
    convert_samples,
    detect_battery_sign,
    detect_grid_sign,
    detect_unit,
    unit_factor,
)
from .snapshot import (
    AreaSnap,
    ConfigEntrySnap,
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
    StateSnap,
)

__all__ = [
    "PROFILE_SCHEMA_VERSION",
    "SAFETY_CRITICAL_FIELDS",
    "AreaSnap",
    "BatteryInfo",
    "BoilerInfo",
    "ChargerInfo",
    "ClimateInfo",
    "Confidence",
    "ConfigEntrySnap",
    "DeviceSnap",
    "Discovered",
    "EntitySnap",
    "EvInfo",
    "GridMeterInfo",
    "HistoryInfo",
    "HouseLoadInfo",
    "InstallationProfile",
    "InverterInfo",
    "NetworkInfo",
    "PriceSourceInfo",
    "PvBalanceReady",
    "PvForecastInfo",
    "PvInfo",
    "RegistrySnapshot",
    "SignDetection",
    "SignResult",
    "Source",
    "StateSnap",
    "TemperatureInfo",
    "UnitResult",
    "UpsInfo",
    "apply_sign_detection",
    "combine",
    "convert_samples",
    "detect_battery_sign",
    "detect_grid_sign",
    "detect_unit",
    "discovered",
    "is_auto_accepted",
    "unit_factor",
]
