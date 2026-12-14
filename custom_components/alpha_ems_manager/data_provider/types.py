"""Plan-independent reading types shared by the data providers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any


class Kind(StrEnum):
    """What a reading represents."""

    MEASURED = "measured"
    FORECAST = "forecast"
    PLANNED = "planned"
    REALISED = "realised"


@dataclass(frozen=True)
class Reading:
    """One quantity: either a value, or no value with a reason."""

    quantity: str
    kind: Kind
    value: float | None
    unit: str | None = None
    period: str | None = None
    as_of: datetime | None = None
    source: str | None = None
    reason: str | None = None
    basis: Any = None


def reading(
    quantity: str,
    kind: Kind,
    value: float | None,
    unit: str | None = None,
    *,
    period: str | None = None,
    as_of: datetime | None = None,
    source: str | None = None,
    reason: str | None = None,
    basis: Any = None,
) -> Reading:
    """Build a Reading; no value needs a reason, a value must not have one."""
    if value is None and reason is None:
        raise ValueError("a reading without a value needs a reason")
    if value is not None and reason is not None:
        raise ValueError("a reading with a value must not carry a reason")
    return Reading(quantity, kind, value, unit, period, as_of, source, reason, basis)
