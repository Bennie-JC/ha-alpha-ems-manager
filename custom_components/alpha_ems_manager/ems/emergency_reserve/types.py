"""Shared types of the emergency reserve (pure Python, no Home Assistant)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum, StrEnum
from itertools import pairwise
from typing import Any, Protocol


class SourceStatus(StrEnum):
    """Health of one information source."""

    OK = "ok"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    NOT_CONFIGURED = "not_configured"
    ERROR = "error"


class WarningLevel(IntEnum):
    """Weather warning colour, ordered by severity."""

    YELLOW = 1
    ORANGE = 2
    RED = 3


class RiskLevel(IntEnum):
    """Assessed outage risk, ordered by severity."""

    NORMAL = 0
    WINTER = 1
    ELEVATED = 2
    STORM = 3
    ANNOUNCED = 4


@dataclass(frozen=True)
class WeatherWarning:
    """One weather warning."""

    phenomenon: str
    level: WarningLevel
    valid_from: datetime
    valid_to: datetime | None
    area: str | None


@dataclass(frozen=True)
class Interruption:
    """One announced or reported grid interruption."""

    start: datetime
    end: datetime | None
    expected_duration: timedelta | None
    planned: bool
    source_id: str
    reference: str | None


@dataclass(frozen=True)
class SourceReport:
    """What one source reported in one fetch."""

    source_id: str
    status: SourceStatus
    fetched_at: datetime | None
    max_age: timedelta
    warnings: tuple[WeatherWarning, ...] = ()
    interruptions: tuple[Interruption, ...] = ()
    detail: str | None = None

    def is_fresh(self, now: datetime) -> bool:
        """True when fetched and not older than ``max_age``."""
        if self.fetched_at is None:
            return False
        return now - self.fetched_at <= self.max_age


class EmergencyReserveSource(Protocol):
    """A source of warnings or interruptions."""

    source_id: str

    async def async_fetch(self, now: datetime) -> SourceReport:
        """Fetch a report. Never raises: errors become a status."""
        ...


@dataclass(frozen=True)
class ReserveTargets:
    """Reserve fraction (0..1) per risk level."""

    normal: float = 0.30
    winter: float = 0.40
    elevated: float = 0.60
    storm: float = 0.80
    announced: float = 1.00

    def validate(self) -> None:
        """Raise ``ValueError`` on out-of-range or non-monotonic values."""
        values = (self.normal, self.winter, self.elevated, self.storm, self.announced)
        if any(not 0.0 <= v <= 1.0 for v in values):
            raise ValueError("reserve targets must be within 0..1")
        if any(a > b for a, b in pairwise(values)):
            raise ValueError("reserve targets must not decrease with risk")


@dataclass(frozen=True)
class RiskAssessment:
    """The assessed risk and why."""

    level: RiskLevel
    reason_code: str
    reason: str
    window_start: datetime | None
    window_end: datetime | None
    expected_duration: timedelta | None
    since: datetime
    #: Last assessment that still supported this level (``None``: ``since``).
    last_supported: datetime | None = None
    #: Season floor of this call (normal or winter), apart from ``level``.
    season_level: RiskLevel = RiskLevel.NORMAL
    #: Why the season is winter: ``temperature``, ``date_window`` or ``None``.
    season_basis: str | None = None
    #: Mean of the 24 h forecast used for the season (``None``: no forecast).
    season_mean_temp_c: float | None = None


@dataclass(frozen=True)
class ReserveShortfall:
    """SoC against the current step floor and the level target, for one tick.

    Diagnostics only: nothing in the plan reads it. The minutes accumulate from
    the differences between consecutive tick times, never from a wall clock.
    """

    below_step_floor: bool
    below_level_target: bool
    #: Minutes the SoC has been below the step floor / the level target.
    minutes_below: float
    minutes_below_level_target: float
    #: Tick time of the last tick at or above the step floor (``None``: never seen).
    last_at_or_above_step_floor: datetime | None


@dataclass(frozen=True)
class ReserveDecision:
    """The reserve decision handed to the planner and the sensors."""

    enabled: bool
    risk: RiskAssessment
    floor_frac_per_step: tuple[float, ...]
    current_reserve_frac: float
    current_reserve_kwh: float
    backup_hours: float | None
    next_change_at: datetime | None
    next_change_frac: float | None
    cost_eur: float | None
    sources: tuple[SourceReport, ...]
    #: Outage layer: kWh above the physical floor and hours at the critical
    #: load. ``None`` without a critical-load input.
    outage_available_kwh: float | None = None
    outage_hours: float | None = None
    #: End of the horizon the floors were computed over (``None`` when unknown).
    horizon_end: datetime | None = None
    #: Why ``current_reserve_frac`` has its value: ``target``, ``load``,
    #: ``floor`` or ``cap`` (``None`` for a decision that predates the field).
    percent_basis: str | None = None
    #: SoC against the step floor and the level target (``None``: not measured).
    shortfall: ReserveShortfall | None = None
    #: Season level of the current (first) LP step; ``None`` when not known.
    current_season: RiskLevel | None = None
    #: Diagnostics detail of the season decision (weather source, threshold,
    #: window months, per-step change points); ``None`` when not recorded.
    season_detail: Mapping[str, Any] | None = None
    #: Hours the reserve delivers above the owner protection floor.
    usable_reserve_hours: float | None = None
