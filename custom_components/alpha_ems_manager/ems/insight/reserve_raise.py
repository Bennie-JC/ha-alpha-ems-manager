"""Bounded automatic raise of the enforced reserve floor (pure).

The raise is added to the plan's write floor inside the volatile floor hold only
(``coordinator._floor_hold_percent``); the inverter discharge cutoff is never
written, lowered or raised, and the hold is never below the read-back cutoff.

Evidence (read from the same sources as the reserve advice): at least
``MIN_DAYS`` days of computed regret split, at least ``MIN_FINDING_DAYS`` listed
day findings dominated by the forecast (share at least ``FORECAST_SHARE_MIN``)
and a modelled threshold loss below the advice's loss limit, so the floor is not
what costs money. The raise is in percentage points, only upward, capped at
``CAP_PERCENT``, steps at most once per day after ``CONFIRMATIONS`` different
evidence days, and expires ``TTL`` after the last confirming day. Lowering is
advice only (``advice.py``). Never applied below the minimum evidence.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from .advice import (
    CONFIRMATIONS,
    MIN_DAYS,
    MIN_FINDING_DAYS,
    MODEL_LOSS_MIN_EUR_PER_DAY,
    TTL,
)
from .regret_ladder import COMPONENT_FORECAST, COMPONENT_MODEL, SPLIT_COMPUTED

#: Largest raise in SoC percent points.
CAP_PERCENT: Final = 3
#: One step in percent points (at most one step per day).
STEP_PERCENT: Final = 1
#: Share of listed day findings the forecast must dominate.
FORECAST_SHARE_MIN: Final = 0.5
NOTE: Final = (
    "Volatile floor hold only: the inverter discharge cutoff is never written."
)

_DOMINANT_FORECAST: Final = f"dominant_{COMPONENT_FORECAST}"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def evidence(
    regret_days: Iterable[Any], finding_days: Iterable[Any]
) -> tuple[bool, int]:
    """Return ``(raise_warranted, regret_days_counted)`` for today."""
    losses: list[float] = []
    for sec in regret_days:
        if not isinstance(sec, Mapping) or sec.get("split") != SPLIT_COMPUTED:
            continue
        comps = sec.get("components")
        cell = comps.get(COMPONENT_MODEL) if isinstance(comps, Mapping) else None
        loss = _num(cell.get("value")) if isinstance(cell, Mapping) else None
        if loss is not None:
            losses.append(loss)
    days = len(losses)
    if days < MIN_DAYS:
        return False, days
    listed = forecast = 0
    for sec in finding_days:
        day = sec.get("day") if isinstance(sec, Mapping) else None
        if isinstance(day, Mapping) and "regret_eur" in day:
            listed += 1
            forecast += day.get("reason") == _DOMINANT_FORECAST
    if listed < MIN_FINDING_DAYS or forecast / listed < FORECAST_SHARE_MIN:
        return False, days
    mean_loss = math.fsum(losses) / days
    return mean_loss < MODEL_LOSS_MIN_EUR_PER_DAY, days


@dataclass
class ReserveRaiseState:
    """The learned raise; round-trips through the runtime section."""

    raise_percent: int = 0
    streak: int = 0
    last_day: str | None = None
    last_step_day: str | None = None
    evidence_days: int = 0
    expires: str | None = None

    def update(
        self, warranted: bool, evidence_days: int, day: str, now: datetime
    ) -> bool:
        """Feed one day; return whether the state changed (save it)."""
        if self.last_day == day:
            return False
        before = self.to_dict()
        self.last_day = day
        self.evidence_days = int(evidence_days)
        if self.expired(now):
            self.raise_percent, self.expires = 0, None
        if not warranted or evidence_days < MIN_DAYS:
            self.streak = 0
            return self.to_dict() != before
        self.streak += 1
        if self.streak >= CONFIRMATIONS:
            if self.raise_percent < CAP_PERCENT and self.last_step_day != day:
                self.raise_percent = min(CAP_PERCENT, self.raise_percent + STEP_PERCENT)
                self.last_step_day = day
            self.expires = (now + TTL).isoformat()
        return self.to_dict() != before

    def expired(self, now: datetime) -> bool:
        if not self.raise_percent:
            return False
        try:
            return now >= datetime.fromisoformat(str(self.expires))
        except (TypeError, ValueError):
            return True

    def active_percent(self, now: datetime) -> int:
        """The raise to apply now: 0 below the minimum evidence or once expired."""
        if self.evidence_days < MIN_DAYS or self.expired(now):
            return 0
        return max(0, min(CAP_PERCENT, self.raise_percent))

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": 1,
            "raise_percent": self.raise_percent,
            "streak": self.streak,
            "last_day": self.last_day,
            "last_step_day": self.last_step_day,
            "evidence_days": self.evidence_days,
            "expires": self.expires,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> ReserveRaiseState:
        if not isinstance(raw, Mapping):
            return cls()

        def _int(key: str) -> int:
            val = raw.get(key)
            return val if isinstance(val, int) and not isinstance(val, bool) else 0

        def _txt(key: str) -> str | None:
            val = raw.get(key)
            return val if isinstance(val, str) else None

        return cls(
            max(0, min(CAP_PERCENT, _int("raise_percent"))),
            max(0, _int("streak")),
            _txt("last_day"),
            _txt("last_step_day"),
            max(0, _int("evidence_days")),
            _txt("expires"),
        )

    def diagnostics(self, now: datetime) -> dict[str, Any]:
        """The ``reserve_raise`` block of the diagnostics."""
        return {
            "note": NOTE,
            "source": "reserve_raise",
            "applied_percent": self.active_percent(now),
            "learned_percent": self.raise_percent,
            "cap_percent": CAP_PERCENT,
            "evidence_days": self.evidence_days,
            "min_days": MIN_DAYS,
            "streak": self.streak,
            "last_step_day": self.last_step_day,
            "expires": self.expires,
        }
