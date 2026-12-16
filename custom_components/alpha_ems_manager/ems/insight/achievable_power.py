"""Achievable charge and discharge power per SoC band (pure, no HA imports).

State, status and the diagnostics block. The limits only ever lower the
configured power; nothing here writes to the inverter.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ..forecast.power_learn import (
    MIN_QUARTERS,
    BandEntry,
    all_band_keys,
    band_key,
    effective_limit,
    observe,
    status,
)

INSUFFICIENT = "insufficient_evidence"
APPLIED_CONFIGURED = "configured"
APPLIED_LEARNED = "learned"
NOT_COMPUTED = "not computed"
NO_PLAN_YET = "no_plan_yet"
NOT_APPLICABLE = "not applicable"


def effective_power_limits(
    configured: float | None, learned: float | None
) -> float | None:
    """``min(configured, learned)`` over the finite terms; never above configured.

    ``None`` (or a non-finite or negative value) is ignored. The learned limit
    only ever lowers the configured one.
    """
    terms = [
        float(x)
        for x in (configured, learned)
        if isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(x)
        and x >= 0
    ]
    return min(terms) if terms else None


def applied_direction(
    configured: float | None, learned: float | None
) -> tuple[float | None, dict[str, Any]]:
    """The bound to use and how it came about (``applied_by`` entry)."""
    value = effective_power_limits(configured, learned)
    if learned is None or value is None:
        reason = INSUFFICIENT if learned is None else None
        return configured, {"source": APPLIED_CONFIGURED, "reason": reason}
    if configured is not None and value >= float(configured):
        return configured, {"source": APPLIED_CONFIGURED, "reason": None}
    return value, {"source": APPLIED_LEARNED, "reason": None}


@dataclass
class AchievablePowerState:
    """Learned limit per band; round-trips through the runtime section."""

    bands: dict[str, BandEntry] = field(default_factory=dict)
    #: Last bounds handed to the planner (memory only, never stored).
    last_applied: dict[str, Any] | None = field(default=None, repr=False, compare=False)

    def apply_limits(
        self,
        soc_percent: float | None,
        configured_charge_kw: float | None,
        configured_discharge_kw: float | None,
        now: datetime | None = None,
    ) -> tuple[float | None, float | None]:
        """Planner power bounds: ``min(configured, active learned)`` per direction.

        Only ``active`` learned limits count. Without a SoC the configured
        values stay. Records ``applied_by`` for the diagnostics.
        """
        now = now or datetime.now(UTC)
        learned = {"charge": None, "discharge": None}
        if soc_percent is not None:
            for direction in learned:
                learned[direction] = self.limit_kw(direction, soc_percent, now)
        charge, by_charge = applied_direction(configured_charge_kw, learned["charge"])
        discharge, by_discharge = applied_direction(
            configured_discharge_kw, learned["discharge"]
        )
        if soc_percent is None:
            by_charge["reason"] = by_discharge["reason"] = "soc_unknown"
        self.last_applied = {
            "charge": by_charge,
            "discharge": by_discharge,
            "bms_limit": NOT_APPLICABLE,
        }
        return charge, discharge

    def record_quarter(
        self,
        soc_percent: float | None,
        commanded_kw: float | None,
        measured_kw: float | None,
        configured_charge_kw: float | None,
        configured_discharge_kw: float | None,
        now: datetime,
    ) -> bool:
        """Feed a closed quarter (charge positive); return whether state changed."""
        if soc_percent is None or commanded_kw is None or measured_kw is None:
            return False
        if commanded_kw == 0:
            return False
        direction = "charge" if commanded_kw > 0 else "discharge"
        configured = (
            configured_charge_kw if direction == "charge" else configured_discharge_kw
        )
        key = band_key(direction, soc_percent)
        if key is None or configured is None:
            return False
        sign = 1.0 if direction == "charge" else -1.0
        entry = self.bands.setdefault(key, BandEntry())
        return observe(
            entry, abs(commanded_kw), measured_kw * sign, float(configured), now
        )

    def limit_kw(
        self, direction: str, soc_percent: float, now: datetime | None = None
    ) -> float | None:
        """The limit in force for the band of ``soc_percent``, or None."""
        key = band_key(direction, soc_percent)
        entry = self.bands.get(key) if key else None
        if entry is None:
            return None
        return effective_limit(entry, now or datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {"bands": {k: e.to_dict() for k, e in self.bands.items()}}

    @classmethod
    def from_dict(cls, raw: Any) -> AchievablePowerState:
        """Restore; anything malformed resets (never raises)."""
        state = cls()
        bands = raw.get("bands") if isinstance(raw, dict) else None
        if not isinstance(bands, dict):
            return state
        valid = set(all_band_keys())
        for key, value in bands.items():
            entry = BandEntry.from_dict(value) if key in valid else None
            if entry is not None:
                state.bands[key] = entry
        return state

    def diagnostics(self, now: datetime | None = None) -> dict[str, Any]:
        """Per band ``limit_kw``, ``status``, ``confirmations``; no other data."""
        now = now or datetime.now(UTC)
        out: dict[str, Any] = {}
        for key in all_band_keys():
            entry = self.bands.get(key)
            if entry is None or status(entry, now) == "not computed":
                out[key] = {
                    "limit_kw": None,
                    "status": "not computed",
                    "reason": INSUFFICIENT,
                    "confirmations": 0,
                }
                continue
            out[key] = {
                "limit_kw": entry.limit_kw,
                "status": status(entry, now),
                "reason": None,
                "confirmations": entry.confirmations,
            }
        applied = self.last_applied or {
            "charge": {"source": NOT_COMPUTED, "reason": NO_PLAN_YET},
            "discharge": {"source": NOT_COMPUTED, "reason": NO_PLAN_YET},
            "bms_limit": NOT_APPLICABLE,
        }
        return {"min_quarters": MIN_QUARTERS, "bands": out, "applied_by": applied}
