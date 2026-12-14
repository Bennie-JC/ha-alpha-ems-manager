"""Pure reserve model: one per-step snapshot of every floor that matters.

Exports the single rounding rule for the discharge cutoff and the
``ReserveSnapshot`` builder. No Home Assistant imports and no I/O.
"""

from .rounding import rounded_cutoff_percent
from .snapshot import (
    EconomicLayer,
    EmergencyState,
    OutageLayer,
    PhysicalLayer,
    ReserveSnapshot,
    build_reserve_snapshot,
)

__all__ = [
    "EconomicLayer",
    "EmergencyState",
    "OutageLayer",
    "PhysicalLayer",
    "ReserveSnapshot",
    "build_reserve_snapshot",
    "rounded_cutoff_percent",
]
