"""Built-in inverter class table and the pure profile selection.

The inverter efficiency ``eta_i`` and the side the learned battery flows are
measured on are picked automatically, never from a user setting. Order:

1. registry: ``f"{manufacturer} {model}"`` of the battery source device, matched
   case-insensitively against the patterns below (first row in table order wins);
2. voltage class: only without a model or a pattern match, from the pack voltage
   (never ``ac_coupled``);
3. ``generic_default``.

Adding or changing a pattern is a code change that needs a public source (the
manufacturer's datasheet or product page stating the battery voltage class or
the AC coupling); it is never a user setting. Pure: no Home Assistant imports.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

SOURCE_REGISTRY = "registry"
SOURCE_VOLTAGE_CLASS = "voltage_class"
SOURCE_DEFAULT = "default"

SIDE_DC = "dc"
SIDE_AC = "ac"

KEY_HV = "hv_hybrid"
KEY_LV48 = "lv48_hybrid"
KEY_AC = "ac_coupled"
KEY_DEFAULT = "generic_default"

#: Voltage class boundaries (volts). 60-140 V maps to no class.
HV_MIN_V = 140.0
LV48_MIN_V = 40.0
LV48_MAX_V = 60.0

CONFIDENCE_REGISTRY = "high"
CONFIDENCE_VOLTAGE_CLASS = "medium"
CONFIDENCE_DEFAULT = "low"


@dataclass(frozen=True)
class InverterClass:
    """One table row."""

    key: str
    patterns: tuple[str, ...]
    measuring_side: str
    eta_i: float
    source: str


@dataclass(frozen=True)
class InverterProfile:
    """The selected row with how it was chosen."""

    eta_i: float
    measuring_side: str
    source: str
    key: str
    confidence: str


# Source per row: the public manufacturer datasheets / product pages of each
# family state its battery voltage class or AC coupling. A pattern whose public
# source cannot be confirmed must be dropped.
INVERTER_CLASSES: tuple[InverterClass, ...] = (
    InverterClass(
        KEY_HV,
        (
            # Huawei SUN2000 KTL / MB series with LUNA2000 (high-voltage battery).
            r"sun2000.*(ktl|mb)",
            # Sungrow SH-RT hybrid series (high-voltage battery).
            r"\bsh\d+(\.\d+)?rt\b",
            # Solax X1/X3 hybrid HV variants.
            r"x[13]-hybrid.*hv|x3-.*hv",
            # Deye HP series (high-voltage battery).
            r"sg0\d+hp\d",
        ),
        SIDE_DC,
        0.968,
        # European-weighted efficiency of current HV hybrid datasheets (96.8-97.6 %).
        "hv_hybrid_datasheets",
    ),
    InverterClass(
        KEY_LV48,
        (
            # Victron MultiPlus / Quattro / Multi RS (48 V battery).
            r"multiplus|quattro|multi rs",
            # Growatt SPF off-grid series (48 V battery).
            r"\bspf\b|\bspf\d",
            # Deye LP series (low-voltage battery).
            r"sg0\d+lp\d",
        ),
        SIDE_DC,
        0.96,
        # European-weighted efficiency of 48 V hybrid datasheets (about 95.5-96.5 %).
        "lv48_hybrid_datasheets",
    ),
    InverterClass(
        KEY_AC,
        (
            # SMA Sunny Boy Storage, Tesla Powerwall, Enphase IQ Battery: AC-coupled.
            r"sunny boy storage|\bsbs\d",
            r"powerwall",
            r"iq battery",
        ),
        SIDE_AC,
        # The learned flows are measured on the AC side and already contain the
        # inverter, so no further inverter loss is applied.
        1.0,
        "ac_side_measurement",
    ),
    InverterClass(
        KEY_DEFAULT,
        (),
        SIDE_DC,
        # Conservative lower end of hybrid datasheets.
        0.95,
        "conservative_default",
    ),
)

_BY_KEY = {row.key: row for row in INVERTER_CLASSES}
_COMPILED = tuple(
    (row, tuple(re.compile(p, re.IGNORECASE) for p in row.patterns))
    for row in INVERTER_CLASSES
)


def _profile(key: str, source: str, confidence: str) -> InverterProfile:
    row = _BY_KEY[key]
    return InverterProfile(
        eta_i=row.eta_i,
        measuring_side=row.measuring_side,
        source=source,
        key=key,
        confidence=confidence,
    )


def _clean(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def select_inverter_profile(
    manufacturer: str | None,
    model: str | None,
    battery_voltage_v: float | None,
) -> InverterProfile:
    """Pick the inverter profile: registry, else voltage class, else default."""
    text = f"{_clean(manufacturer)} {_clean(model)}".strip()
    if _clean(model) and text:
        for row, patterns in _COMPILED:
            if any(p.search(text) for p in patterns):
                return _profile(row.key, SOURCE_REGISTRY, CONFIDENCE_REGISTRY)
    volt = battery_voltage_v
    if (
        isinstance(volt, (int, float))
        and not isinstance(volt, bool)
        and math.isfinite(volt)
    ):
        if volt > HV_MIN_V:
            return _profile(KEY_HV, SOURCE_VOLTAGE_CLASS, CONFIDENCE_VOLTAGE_CLASS)
        if LV48_MIN_V <= volt <= LV48_MAX_V:
            return _profile(KEY_LV48, SOURCE_VOLTAGE_CLASS, CONFIDENCE_VOLTAGE_CLASS)
    return _profile(KEY_DEFAULT, SOURCE_DEFAULT, CONFIDENCE_DEFAULT)
