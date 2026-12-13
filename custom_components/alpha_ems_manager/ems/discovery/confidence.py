"""Confidence levels, the ``Discovered`` wrapper and the safety rules."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Confidence(StrEnum):
    """How sure discovery is about a value (ordered: uncertain < likely < certain)."""

    UNCERTAIN = "uncertain"
    LIKELY = "likely"
    CERTAIN = "certain"

    @property
    def rank(self) -> int:
        return _RANK[self.value]


_RANK = {"uncertain": 0, "likely": 1, "certain": 2}

# Profile paths (section.field) that are never accepted automatically
# below ``certain``.
SAFETY_CRITICAL_FIELDS: frozenset[str] = frozenset(
    {
        "batteries.capacity_kwh_net",
        "batteries.max_charge_kw",
        "batteries.max_discharge_kw",
        "batteries.sign_convention",
        "grid_meter.connection_limit_kw",
        "grid_meter.sign_convention",
    }
)


def combine(*confidences: Confidence) -> Confidence:
    """Return the lowest confidence of the inputs (``certain`` when empty)."""
    if not confidences:
        return Confidence.CERTAIN
    return min(confidences, key=lambda c: c.rank)


@dataclass(frozen=True)
class Source:
    """Where a value came from: a kind plus a reference to the entity/device."""

    kind: str
    ref: str | None = None


@dataclass(frozen=True)
class Discovered[T]:
    """A discovered value with its confidence and provenance."""

    value: T
    confidence: Confidence
    source: Source
    needs_confirmation: bool = False
    safety_critical: bool = False

    def __post_init__(self) -> None:
        if self.safety_critical and self.confidence is not Confidence.CERTAIN:
            object.__setattr__(self, "needs_confirmation", True)


def discovered[T](
    value: T,
    confidence: Confidence,
    source: Source,
    *,
    safety_critical: bool = False,
    needs_confirmation: bool = False,
) -> Discovered[T]:
    """Build a ``Discovered``; safety-critical below certain needs confirmation."""
    return Discovered(
        value=value,
        confidence=confidence,
        source=source,
        needs_confirmation=needs_confirmation,
        safety_critical=safety_critical,
    )


def is_auto_accepted(item: Discovered[object]) -> bool:
    """True when the value may be used without asking the user."""
    if item.needs_confirmation:
        return False
    if item.safety_critical:
        return item.confidence is Confidence.CERTAIN
    return True
