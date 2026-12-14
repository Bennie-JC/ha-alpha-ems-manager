"""Battery capacity resolution with provenance. Pure; no Home Assistant imports.

Order: a confirmed configured value, then a register (capacity sensor) or an
attribute, then a verified model table row, then a learned value, else
``unconfirmed`` with a reason. There is never a default capacity. A learned value
is only ``likely`` and never overrides a confirmed one.
"""

from __future__ import annotations

from dataclasses import dataclass

from .confidence import Confidence

SOURCE_CONFIGURED = "configured"
SOURCE_REGISTER = "register"
SOURCE_ATTRIBUTE = "attribute"
SOURCE_MODEL_TABLE = "model_table"
SOURCE_LEARNED = "learned"
SOURCE_UNCONFIRMED = "unconfirmed"

CAPACITY_SOURCE_LEARNED = SOURCE_LEARNED
CAPACITY_CONFIDENCE_LEARNED = Confidence.LIKELY.value

REASON_NO_CAPACITY = (
    "no capacity configured, reported by a register or attribute, in a verified "
    "model table or learned from history"
)


@dataclass(frozen=True)
class CapacityResolution:
    value_kwh: float | None
    source: str
    confidence: Confidence | None
    reason: str | None = None


def _usable(value: float | None) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == value
        and 0 < value < float("inf")
    )


def resolve_capacity(
    configured_kwh: float | None = None,
    discovered_kwh: float | None = None,
    discovered_source: str | None = None,
    discovered_confidence: Confidence | None = None,
    learned_kwh: float | None = None,
) -> CapacityResolution:
    """Pick the capacity with its source and confidence; never invent a value.

    ``discovered_source`` is ``register``, ``attribute`` or ``model_table``.
    """
    if _usable(configured_kwh):
        return CapacityResolution(
            float(configured_kwh), SOURCE_CONFIGURED, Confidence.CERTAIN
        )
    if _usable(discovered_kwh) and discovered_source in (
        SOURCE_REGISTER,
        SOURCE_ATTRIBUTE,
        SOURCE_MODEL_TABLE,
    ):
        return CapacityResolution(
            float(discovered_kwh),
            discovered_source,
            discovered_confidence or Confidence.UNCERTAIN,
        )
    if _usable(learned_kwh):
        return CapacityResolution(float(learned_kwh), SOURCE_LEARNED, Confidence.LIKELY)
    return CapacityResolution(None, SOURCE_UNCONFIRMED, None, REASON_NO_CAPACITY)
