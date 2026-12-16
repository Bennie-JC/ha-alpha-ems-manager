"""Achievable charge and discharge power per SoC band (pure, no HA imports).

State, status and the diagnostics block. The limits only ever lower the
configured power; nothing here writes to the inverter.
"""

from __future__ import annotations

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


@dataclass
class AchievablePowerState:
    """Learned limit per band; round-trips through the runtime section."""

    bands: dict[str, BandEntry] = field(default_factory=dict)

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
        return {"min_quarters": MIN_QUARTERS, "bands": out}
