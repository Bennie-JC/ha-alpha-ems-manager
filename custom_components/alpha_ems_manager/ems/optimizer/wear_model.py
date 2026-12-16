"""Wear model with provenance (pure): a base value times a bounded stress factor.

Wear is one cost per DC kWh, counted once. The base is the shipped default
(``default_unconfirmed``; pack price and cycle life have no source). A
multiplicative stress factor, bounded to ``STRESS_MIN``..``STRESS_MAX``, can
scale it from exposure bands (C-rate, time at high/low SoC, temperature). The
exposure counter does not exist yet (P-1165), so no exposure is passed and the
factor is not computed: the value stays the base and the source stays
``default_unconfirmed``. An override option always wins.

Wear is never tuned on regret: nothing here reads plan outcomes or regret.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from ...const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
)
from ..insight.value_labels import not_computed
from ..provenance import SOURCE_DEFAULT_UNCONFIRMED, SOURCE_OVERRIDE

SOURCE_MODEL = "model"
STRESS_MIN = 1.0
STRESS_MAX = 2.0

#: Exposure inputs: name -> (low, high, max extra factor at/above ``high``).
#: Each input adds a linear share of its extra between ``low`` and ``high``;
#: the shares multiply and the product is clamped. Synthetic, unconfirmed bands.
EXPOSURE_BANDS: dict[str, tuple[float, float, float]] = {
    "c_rate": (0.5, 1.0, 0.25),
    "high_soc_fraction": (0.0, 1.0, 0.25),
    "low_soc_fraction": (0.0, 1.0, 0.25),
    "temperature_stress_c": (0.0, 20.0, 0.25),
}


def _known(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def _band_factor(name: str, value: float) -> float:
    low, high, extra = EXPOSURE_BANDS[name]
    share = min(1.0, max(0.0, (value - low) / (high - low)))
    return 1.0 + extra * share


def stress_factor(exposure: Mapping[str, Any] | None) -> float | None:
    """Bounded factor in 1.0-2.0, or None when any input is missing or unusable."""
    if not exposure:
        return None
    product = 1.0
    for name in EXPOSURE_BANDS:
        value = exposure.get(name)
        if not _known(value):
            return None
        product *= _band_factor(name, float(value))
    return min(STRESS_MAX, max(STRESS_MIN, product))


SOURCE_INSUFFICIENT_EVIDENCE = "insufficient_evidence"


def combined_factor(stress: float | None, capacity_raise: float | None) -> float | None:
    """Stress and capacity raise as one factor clamped to 1.0..STRESS_MAX.

    The raise is an input of the stress factor, not a second multiplier on the
    wear value, so even maximum stress with maximum capacity evidence stays at
    ``STRESS_MAX`` times the base. None when neither is known.
    """
    if stress is None and capacity_raise is None:
        return None
    return min(
        STRESS_MAX,
        max(STRESS_MIN, (1.0 if stress is None else stress) * (capacity_raise or 1.0)),
    )


def wear_model(
    options: Mapping[str, Any] | None,
    exposure: Mapping[str, Any] | None = None,
    capacity_raise: float | None = None,
    capacity_evidence: str | None = None,
) -> dict[str, Any]:
    """Wear value with source, confidence, bounds and stress factor.

    ``capacity_raise`` is the capacity-trend factor in force (None: no raise
    known); ``capacity_evidence`` is its status, and ``insufficient_evidence``
    labels the base value when the capacity trend has too little evidence.
    """
    base = float(DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH)
    bounds = {"min": base * STRESS_MIN, "max": base * STRESS_MAX}
    stored = (options or {}).get(CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH)
    if _known(stored):
        return {
            "value": float(stored),
            "source": SOURCE_OVERRIDE,
            "confidence": None,
            "bounds": bounds,
            "stress_factor": not_computed(
                "override in force; the model is not applied"
            ),
        }
    factor = combined_factor(stress_factor(exposure), capacity_raise)
    if factor is None:
        insufficient = capacity_evidence == SOURCE_INSUFFICIENT_EVIDENCE
        return {
            "value": base,
            "source": (
                SOURCE_INSUFFICIENT_EVIDENCE
                if insufficient
                else SOURCE_DEFAULT_UNCONFIRMED
            ),
            "confidence": None,
            "bounds": bounds,
            "stress_factor": not_computed(
                "exposure inputs unknown (no exposure counter yet)"
            ),
        }
    return {
        "value": base * factor,
        "source": SOURCE_MODEL,
        "confidence": None,
        "bounds": bounds,
        "stress_factor": factor,
    }
