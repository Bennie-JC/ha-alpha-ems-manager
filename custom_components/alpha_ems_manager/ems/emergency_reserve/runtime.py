"""Emergency reserve in the planning cycle (sources, risk, sizing, cost).

Home Assistant is only imported lazily, for the shared HTTP session. Every
failure here is contained, so a broken source or a sizing error never breaks the
planning cycle: the cycle then simply plans without an emergency floor.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from ...const import (
    CONF_EMERGENCY_CALENDAR_ENTITY,
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_EMERGENCY_DSO,
    CONF_EMERGENCY_KNMI_API_KEY,
    CONF_EMERGENCY_LATITUDE,
    CONF_EMERGENCY_LONGITUDE,
    CONF_EMERGENCY_POSTCODE,
    CONF_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT,
    CONF_EMERGENCY_TARGET_ANNOUNCED,
    CONF_EMERGENCY_TARGET_ELEVATED,
    CONF_EMERGENCY_TARGET_NORMAL,
    CONF_EMERGENCY_TARGET_STORM,
    CONF_EMERGENCY_TARGET_WINTER,
    CONF_EMERGENCY_WINTER_END_MONTH,
    CONF_EMERGENCY_WINTER_START_MONTH,
    CONF_MANAGED_BACKUP_RESERVE,
    CONTROL_CUTOFF_MIN_PERCENT,
    DEFAULT_EMERGENCY_CRITICAL_LOAD_KW,
    DEFAULT_EMERGENCY_RESERVE_ENABLED,
    DEFAULT_EMERGENCY_TARGET_ANNOUNCED,
    DEFAULT_EMERGENCY_TARGET_ELEVATED,
    DEFAULT_EMERGENCY_TARGET_NORMAL,
    DEFAULT_EMERGENCY_TARGET_STORM,
    DEFAULT_EMERGENCY_TARGET_WINTER,
    DEFAULT_EMERGENCY_WINTER_END_MONTH,
    DEFAULT_EMERGENCY_WINTER_START_MONTH,
    DEFAULT_MANAGED_BACKUP_RESERVE,
    EMERGENCY_LAST_GOOD_TTL_HOURS,
    OWNER_PROTECTION_FLOOR_PERCENT,
)
from ...discharge_cutoff_read import read_discharge_cutoff_percent
from ..optimizer.model import Problem, build_and_solve, recovery_shortfall_kwh
from ..planner.loop import PlannerInputs, PlannerOutcome
from ..reserve_model import EmergencyState, build_reserve_snapshot
from .cost import reserve_cost
from .duration import backup_hours, expected_backup_load_kw
from .risk import RiskConfig, assess_risk, season_levels_per_step
from .sizing import _target_for, size_reserve_with_basis
from .sources.calendar import CalendarSource
from .sources.outages import GridOutageSource
from .sources.weather_warnings import WeatherWarningsSource
from .types import (
    EmergencyReserveSource,
    ReserveDecision,
    ReserveShortfall,
    ReserveTargets,
    RiskLevel,
    SourceReport,
    SourceStatus,
)

_LOGGER = logging.getLogger(__name__)

#: Seconds one source may take per cycle before its call is abandoned.
SOURCE_TIMEOUT_S = 10.0
#: Quarter-hour LP step, in minutes.
_STEP_MIN = 15
#: Solve budget the cost's second solve is measured against (as the loop's).
_SOLVE_BUDGET_S = 10.0
#: Reason-code prefixes that label source health, not the cause of the percentage.
_SOURCE_STATUS_REASON_PREFIXES = ("source_unavailable:", "stale_source:")
_UNHEALTHY_STATUSES = frozenset(
    {SourceStatus.STALE, SourceStatus.UNAVAILABLE, SourceStatus.ERROR}
)
_EPOCH_ORIGIN = datetime(1970, 1, 1)


def emergency_enabled(options: Mapping[str, Any] | None) -> bool:
    """True when the emergency reserve feature is switched on."""
    if not options:
        return False
    return (
        options.get(CONF_EMERGENCY_RESERVE_ENABLED, DEFAULT_EMERGENCY_RESERVE_ENABLED)
        is True
    )


#: Floor sources. ``inverter_register`` only when the read inverter cutoff is
#: the binding value; ``configured_minimum`` when the EMS option binds;
#: ``hard_minimum`` when the protection default binds; ``default`` when the
#: cutoff could not be read.
FLOOR_SOURCE_INVERTER_REGISTER = "inverter_register"
FLOOR_SOURCE_CONFIGURED_MINIMUM = "configured_minimum"
FLOOR_SOURCE_HARD_MINIMUM = "hard_minimum"
FLOOR_SOURCE_DEFAULT = "default"

#: Which value is the binding one.
BINDING_CONFIGURED_MIN = "configured_min"
BINDING_INVERTER_CUTOFF = "inverter_cutoff"
BINDING_HARD_MINIMUM = "hard_minimum"


@dataclasses.dataclass(frozen=True)
class PhysicalFloor:
    """The physical floor with where it came from."""

    percent: float
    #: ``inverter_register``, ``configured_minimum``, ``hard_minimum`` or
    #: ``default``.
    source: str
    #: False when the device limit could not be read (source ``default``).
    confirmed: bool
    #: ``configured_min``, ``inverter_cutoff`` or ``hard_minimum``.
    binding: str = BINDING_CONFIGURED_MIN


def managed_reserve_enabled(options: Mapping[str, Any] | None) -> bool:
    """True when the managed backup reserve writer is switched on."""
    if not options:
        return False
    return (
        options.get(CONF_MANAGED_BACKUP_RESERVE, DEFAULT_MANAGED_BACKUP_RESERVE) is True
    )


def _managed_cutoff_view(
    options: Mapping[str, Any] | None, device_limit_percent: float | None
) -> float | None:
    """The cutoff read-back as a physical-floor input.

    With the managed backup reserve on, the reserve register is written by the EMS
    itself and the discharge cutoff follows it, so the read-back is the EMS's
    own reserve, not the inverter's permanent protection. Counting it as the
    floor would add the reserve on top of itself (a feedback loop). A readable
    cutoff is then reduced to the owner's fixed minimum
    (``OWNER_PROTECTION_FLOOR_PERCENT``); an unreadable one stays ``None``.
    """
    if device_limit_percent is None or not managed_reserve_enabled(options):
        return device_limit_percent
    return float(OWNER_PROTECTION_FLOOR_PERCENT)


def _reserve_on_protection(device_limit_percent: float | None) -> float:
    """Reserve ON protection floor: max(read-back cutoff, protection default).

    The manual minimum SoC does not feed it. The cutoff is only read, never
    written.
    """
    values = [float(CONTROL_CUTOFF_MIN_PERCENT)]
    if isinstance(device_limit_percent, (int, float)) and not isinstance(
        device_limit_percent, bool
    ):
        values.append(float(device_limit_percent))
    return max(values)


def _cutoff_floor(percent: float, cutoff: float) -> PhysicalFloor:
    """A confirmed floor whose value is the max of the cutoff and the hard minimum."""
    if cutoff >= float(CONTROL_CUTOFF_MIN_PERCENT):
        return PhysicalFloor(
            percent, FLOOR_SOURCE_INVERTER_REGISTER, True, BINDING_INVERTER_CUTOFF
        )
    return PhysicalFloor(percent, FLOOR_SOURCE_HARD_MINIMUM, True, BINDING_HARD_MINIMUM)


def physical_floor(
    configured_min_soc_percent: float,
    options: Mapping[str, Any] | None,
    device_limit_percent: float | None = None,
) -> PhysicalFloor:
    """The physical SoC floor in percent that the LP and the inverter use.

    One rule. Reserve OFF: the manual minimum, raised to the inverter's own
    discharge cutoff when that is readable (never below
    ``CONTROL_CUTOFF_MIN_PERCENT``). Reserve ON: the same lower bound,
    max(read-back inverter cutoff, protection floor); the manual minimum
    is ignored. The automatic level floors sit above it and the higher floor
    wins. An unreadable device limit (``None``) gives source ``default``,
    unconfirmed. ``source`` and ``binding`` say which value is the binding
    one; ties go to the configured minimum. The cutoff is only read, never
    written.
    """
    device_limit_percent = _managed_cutoff_view(options, device_limit_percent)
    if emergency_enabled(options):
        # Reserve ON: max(read-back cutoff, protection); manual min ignored.
        # The read-back is the inverter's own cutoff entity; the enforced
        # level floor is written to the dispatch helper, never to it.
        snapshot = build_reserve_snapshot(
            manual_min_percent=None,
            emergency_state=EmergencyState.ON_NOT_RAISED,
            protection_floor_percent=_reserve_on_protection(device_limit_percent),
        )
        percent = float(snapshot.physical.floor_percent)
        if device_limit_percent is None:
            return PhysicalFloor(
                percent, FLOOR_SOURCE_DEFAULT, False, BINDING_HARD_MINIMUM
            )
        return _cutoff_floor(percent, float(device_limit_percent))
    configured = configured_min_soc_percent
    if device_limit_percent is None:
        return PhysicalFloor(
            configured, FLOOR_SOURCE_DEFAULT, False, BINDING_CONFIGURED_MIN
        )
    cutoff = float(device_limit_percent)
    device = max(cutoff, float(CONTROL_CUTOFF_MIN_PERCENT))
    if device <= configured:
        return PhysicalFloor(
            configured, FLOOR_SOURCE_CONFIGURED_MINIMUM, True, BINDING_CONFIGURED_MIN
        )
    return _cutoff_floor(device, cutoff)


def physical_floor_percent(
    configured_min_soc_percent: float,
    options: Mapping[str, Any] | None,
    device_limit_percent: float | None = None,
) -> float:
    """The physical SoC floor in percent (see :func:`physical_floor`)."""
    return physical_floor(
        configured_min_soc_percent, options, device_limit_percent
    ).percent


def effective_discharge_floor_percent(
    protection_percent: float,
    reserve_percent_now: float | None,
    outage_confirmed: bool = False,
) -> float:
    """The discharge floor written to the inverter: max(protection, reserve).

    A confirmed grid outage releases the reserve to the house: the protection
    floor only, never below it.

    No reserve (``None``: no decision, or the feature is off) leaves the
    protection floor unchanged.
    """
    if outage_confirmed or reserve_percent_now is None:
        return protection_percent
    return max(protection_percent, reserve_percent_now)


def _number(value: Any, default: float | None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def targets_from_options(options: Mapping[str, Any]) -> ReserveTargets:
    """The reserve targets (0..1); invalid values fall back to the defaults."""
    defaults = ReserveTargets(
        DEFAULT_EMERGENCY_TARGET_NORMAL,
        DEFAULT_EMERGENCY_TARGET_WINTER,
        DEFAULT_EMERGENCY_TARGET_ELEVATED,
        DEFAULT_EMERGENCY_TARGET_STORM,
        DEFAULT_EMERGENCY_TARGET_ANNOUNCED,
    )
    keys = (
        CONF_EMERGENCY_TARGET_NORMAL,
        CONF_EMERGENCY_TARGET_WINTER,
        CONF_EMERGENCY_TARGET_ELEVATED,
        CONF_EMERGENCY_TARGET_STORM,
        CONF_EMERGENCY_TARGET_ANNOUNCED,
    )
    values = [
        _number(options.get(k), getattr(defaults, f.name))
        for k, f in zip(keys, dataclasses.fields(defaults), strict=True)
    ]
    targets = ReserveTargets(*values)
    try:
        targets.validate()
    except ValueError:
        return defaults
    return targets


def _month(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if value != int(value) or not 1 <= value <= 12:
        return default
    return int(value)


def risk_config_from_options(options: Mapping[str, Any]) -> RiskConfig:
    """The risk config with the configured winter window months.

    A missing, non-numeric or out-of-range month falls back to its default.
    """
    return RiskConfig(
        winter_start_month=_month(
            options.get(CONF_EMERGENCY_WINTER_START_MONTH),
            DEFAULT_EMERGENCY_WINTER_START_MONTH,
        ),
        winter_end_month=_month(
            options.get(CONF_EMERGENCY_WINTER_END_MONTH),
            DEFAULT_EMERGENCY_WINTER_END_MONTH,
        ),
    )


#: Confidence from which the learned suggestion replaces the configured target.
LEARNED_CONFIDENCE_MIN = 0.5


@dataclasses.dataclass(frozen=True)
class NormalReserve:
    """The resolved everyday reserve: fraction, origin and confidence."""

    frac: float
    source: str  # "override", "learned" or "default"
    confidence: float | None


def resolve_normal_reserve(
    configured_normal: float,
    override_percent: float | None,
    suggestion: Any,
    *,
    physical_floor_frac: float,
    user_cap_frac: float,
) -> NormalReserve:
    """Override beats a confident learned suggestion beats the configured value.

    The result lies between the physical floor and the user cap (the floor wins
    when the cap is below it), so no source can break either bound.
    """
    confidence = getattr(suggestion, "confidence", None)
    if override_percent is not None and 0.0 <= override_percent <= 100.0:
        frac, source = override_percent / 100.0, "override"
    elif (
        getattr(suggestion, "source", None) == "learned"
        and isinstance(confidence, (int, float))
        and confidence >= LEARNED_CONFIDENCE_MIN
    ):
        frac, source = float(suggestion.frac), "learned"
    else:
        frac, source = configured_normal, "default"
    frac = max(physical_floor_frac, min(frac, user_cap_frac))
    return NormalReserve(frac, source, confidence if source != "override" else None)


def targets_with_normal(
    configured: ReserveTargets, normal: NormalReserve
) -> ReserveTargets:
    """Replace only ``normal``; a non-monotonic result keeps the configured ones."""
    candidate = dataclasses.replace(configured, normal=normal.frac)
    try:
        candidate.validate()
    except ValueError:
        return configured
    return candidate


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _location(hass: Any, options: Mapping[str, Any]) -> tuple[float, float] | None:
    """Latitude and longitude: the options, else the Home Assistant home."""
    config = getattr(hass, "config", None)
    lat = _number(options.get(CONF_EMERGENCY_LATITUDE), None)
    lon = _number(options.get(CONF_EMERGENCY_LONGITUDE), None)
    if lat is None:
        lat = _number(getattr(config, "latitude", None), None)
    if lon is None:
        lon = _number(getattr(config, "longitude", None), None)
    if lat is None or lon is None:
        return None
    return lat, lon


def build_sources(
    hass: Any, options: Mapping[str, Any], session: Any
) -> list[EmergencyReserveSource]:
    """The configured sources: calendar, weather warnings and grid outages.

    ``session`` is Home Assistant's shared aiohttp session. Without one the
    network sources are left out. The weather source works without a KNMI key;
    the outage source reports not_configured without a postcode and DSO.
    """
    sources: list[EmergencyReserveSource] = []
    entity = options.get(CONF_EMERGENCY_CALENDAR_ENTITY)
    if isinstance(entity, str) and entity.strip():
        sources.append(CalendarSource(hass, entity))
    if session is None:
        return sources
    place = _location(hass, options)
    if place is not None:
        sources.append(
            WeatherWarningsSource(
                session,
                place[0],
                place[1],
                _text(options.get(CONF_EMERGENCY_KNMI_API_KEY)),
            )
        )
    sources.append(
        GridOutageSource(
            session,
            _text(options.get(CONF_EMERGENCY_DSO)),
            _text(options.get(CONF_EMERGENCY_POSTCODE)),
        )
    )
    return sources


def _shared_session(hass: Any) -> Any:
    """Home Assistant's shared aiohttp session, or None when unavailable."""
    try:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        return async_get_clientsession(hass)
    except Exception:
        _LOGGER.debug("Emergency reserve: no shared HTTP session", exc_info=True)
        return None


class SourceRefresher:
    """Calls every source with a timeout and caches its last report."""

    def __init__(
        self,
        sources: Sequence[EmergencyReserveSource],
        timeout_s: float | None = None,
    ) -> None:
        self._sources = list(sources)
        self._timeout_s = SOURCE_TIMEOUT_S if timeout_s is None else timeout_s
        self._cache: dict[str, SourceReport] = {}

    async def async_refresh(self, now: datetime) -> tuple[SourceReport, ...]:
        """One report per source; a failing source never raises."""
        reports: list[SourceReport] = []
        for source in self._sources:
            sid = getattr(source, "source_id", "unknown")
            # A source may carry its own, larger budget (``timeout_s``).
            budget = getattr(source, "timeout_s", None)
            if not isinstance(budget, int | float) or budget <= 0:
                budget = self._timeout_s
            try:
                report = await asyncio.wait_for(source.async_fetch(now), timeout=budget)
                if not isinstance(report, SourceReport):
                    raise TypeError("source returned no report")
            except TimeoutError:
                report = self._failed(sid, "timeout")
            except Exception as err:  # a source must never break the cycle
                report = self._failed(sid, type(err).__name__)
            else:
                self._cache[sid] = report
            reports.append(report)
        return tuple(reports)

    def _failed(self, sid: str, detail: str) -> SourceReport:
        _LOGGER.debug("Emergency reserve source %s failed: %s", sid, detail)
        cached = self._cache.get(sid)
        if cached is not None:
            # Kept as fetched, but no longer reported as healthy: the risk model
            # ages it out by its own max_age.
            status = (
                SourceStatus.STALE
                if cached.status is SourceStatus.OK
                else cached.status
            )
            return dataclasses.replace(cached, status=status, detail=detail)
        return SourceReport(
            source_id=sid,
            status=SourceStatus.ERROR,
            fetched_at=None,
            max_age=timedelta(hours=1),
            detail=detail,
        )


_URL_RE = re.compile(r"\S*://\S*|\S*\?\S*")


def _safe_detail(detail: str | None) -> str | None:
    """A short failure cause for diagnostics: no URL, query string or key."""
    if not detail:
        return None
    return _URL_RE.sub("<redacted>", detail)[:200]


def _step_starts(now: datetime, steps: int) -> list[datetime]:
    origin = _EPOCH_ORIGIN.replace(tzinfo=now.tzinfo)
    start = now - (now - origin) % timedelta(minutes=_STEP_MIN)
    return [start + timedelta(minutes=_STEP_MIN * i) for i in range(steps)]


def _next_change(
    starts: Sequence[datetime], floors: Sequence[float]
) -> tuple[datetime | None, float | None]:
    for start, frac in zip(starts[1:], floors[1:], strict=False):
        if frac != floors[0]:
            return start, frac
    return None, None


#: ``status`` values of the next-change attribute set.
NEXT_CHANGE_SCHEDULED = "scheduled"
NEXT_CHANGE_NONE_PLANNED = "no_change_planned"
NEXT_CHANGE_UNAVAILABLE = "reserve_unavailable"


def next_change_status(
    decision: ReserveDecision | None,
) -> tuple[str, str | None, datetime | None]:
    """``(status, reason, horizon_end)`` explaining the next-change state.

    A timestamp state is ``scheduled`` (no reason). Without one the reason says
    why: the reserve is off or has no decision (``reserve_disabled``), every
    source failed (``sources_unavailable``) or the floor is constant over the
    horizon (``level_constant_over_horizon``).
    """
    if decision is None or not decision.enabled:
        return NEXT_CHANGE_UNAVAILABLE, "reserve_disabled", None
    horizon_end = decision.horizon_end
    if decision.next_change_at is not None:
        return NEXT_CHANGE_SCHEDULED, None, horizon_end
    if decision.sources and not any(str(r.status) == "ok" for r in decision.sources):
        return NEXT_CHANGE_UNAVAILABLE, "sources_unavailable", horizon_end
    return NEXT_CHANGE_NONE_PLANNED, "level_constant_over_horizon", horizon_end


def forecast_temperature_points(
    weather: Any, now: datetime, horizon_end: datetime
) -> list[tuple[datetime, float]]:
    """Return (time, temperature) pairs within ``now..horizon_end``.

    Uses the primary weather fetch, else the secondary one; an empty list when
    neither has points in the window.
    """
    for slot in ("primary", "secondary"):
        fetch = getattr(weather, slot, None)
        points = getattr(fetch, "points", None) or ()
        found = [
            (p.time, p.temperature_c) for p in points if now <= p.time < horizon_end
        ]
        if found:
            return found
    return []


def forecast_temperatures_with_source(
    weather: Any, now: datetime
) -> tuple[list[float], str | None]:
    """Return the 24 h forecast temperatures and the slot they came from.

    The slot is ``primary`` or ``secondary``; ``([], None)`` when neither has
    points in the window.
    """
    end = now + timedelta(hours=24)
    for slot in ("primary", "secondary"):
        fetch = getattr(weather, slot, None)
        points = getattr(fetch, "points", None) or ()
        temps = [p.temperature_c for p in points if now <= p.time < end]
        if temps:
            return temps, slot
    return [], None


def forecast_temperatures_c(weather: Any, now: datetime) -> list[float]:
    """Return the forecast outdoor temperatures of the next 24 h.

    Uses the primary weather fetch the coordinator already holds, else the
    secondary one; an empty list when neither has points in the window.
    """
    return forecast_temperatures_with_source(weather, now)[0]


def season_step_change_points(
    starts: Sequence[datetime], levels: Sequence[RiskLevel]
) -> list[dict[str, str]]:
    """Compress per-step season levels to ``{from, level}`` change points."""
    points: list[dict[str, str]] = []
    previous: RiskLevel | None = None
    for start, level in zip(starts, levels, strict=False):
        if level != previous:
            points.append({"from": start.isoformat(), "level": level.name.lower()})
            previous = level
    return points


class _ShortfallTracker:
    """Accumulates minutes below the step floor and the level target.

    Time comes only from the tick ``now`` values handed in; a tick that does not
    move forward adds nothing.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._prev_now: datetime | None = None
        self._min_floor = 0.0
        self._min_target = 0.0
        self._last_ok: datetime | None = None

    def update(
        self,
        now: datetime,
        soc_frac: float,
        step_floor_frac: float,
        level_target_frac: float,
    ) -> ReserveShortfall:
        elapsed = 0.0
        if self._prev_now is not None and now > self._prev_now:
            elapsed = (now - self._prev_now).total_seconds() / 60.0
        below_floor = soc_frac < step_floor_frac
        below_target = soc_frac < level_target_frac
        self._min_floor = self._min_floor + elapsed if below_floor else 0.0
        self._min_target = self._min_target + elapsed if below_target else 0.0
        if not below_floor:
            self._last_ok = now
        self._prev_now = now
        return ReserveShortfall(
            below_step_floor=below_floor,
            below_level_target=below_target,
            minutes_below=round(self._min_floor, 1),
            minutes_below_level_target=round(self._min_target, 1),
            last_at_or_above_step_floor=self._last_ok,
        )


class EmergencyReserveRuntime:
    """Per-runner state of the emergency reserve: sources, last decision."""

    def __init__(self) -> None:
        self._refresher: SourceRefresher | None = None
        self._key: tuple[Any, ...] | None = None
        self._floors: tuple[float, ...] = ()
        self._starts: list[datetime] = []
        self._last_good: tuple[tuple[float, ...], datetime] | None = None
        self._shortfall = _ShortfallTracker()
        #: ``fresh | last_good | fallback``; None when no reserve is imposed.
        self.reserve_source: str | None = None
        #: True once one ``async_prepare`` attempt has completed (resolved or
        #: fallen back); the coordinator's reserve gate opens on it.
        self._reserve_attempted: bool = False

    @property
    def reserve_attempted(self) -> bool:
        """Whether one ``async_prepare`` attempt has completed since the start."""
        return self._reserve_attempted

    def _sources_for(self, hass: Any, options: Mapping[str, Any]) -> SourceRefresher:
        key = (
            options.get(CONF_EMERGENCY_CALENDAR_ENTITY),
            options.get(CONF_EMERGENCY_KNMI_API_KEY),
            options.get(CONF_EMERGENCY_LATITUDE),
            options.get(CONF_EMERGENCY_LONGITUDE),
            options.get(CONF_EMERGENCY_POSTCODE),
            options.get(CONF_EMERGENCY_DSO),
        )
        if self._refresher is None or key != self._key:
            self._refresher = SourceRefresher(
                build_sources(hass, options, _shared_session(hass))
            )
            self._key = key
        return self._refresher

    async def async_prepare(
        self,
        coordinator: Any,
        options: Mapping[str, Any],
        now: datetime,
        inputs: PlannerInputs,
    ) -> PlannerInputs:
        """Set the emergency floor on the problem(s); never raises.

        Feature off: the inputs come back untouched and the coordinator's
        decision is cleared.
        """
        try:
            return await self._async_prepare_once(coordinator, options, now, inputs)
        finally:
            self._reserve_attempted = True

    async def _async_prepare_once(
        self,
        coordinator: Any,
        options: Mapping[str, Any],
        now: datetime,
        inputs: PlannerInputs,
    ) -> PlannerInputs:
        """One attempt of :meth:`async_prepare`; the caller marks it attempted."""
        if not emergency_enabled(options):
            self._floors = ()
            self._last_good = None
            self._shortfall.reset()
            self.reserve_source = None
            if getattr(coordinator, "emergency_reserve", None) is not None:
                coordinator.emergency_reserve = None
            return self._with_min_soc_recovery(inputs)
        try:
            out = await self._prepare(coordinator, options, now, inputs)
            self.reserve_source = "fresh"
            return out
        except Exception:
            _LOGGER.warning("Emergency reserve skipped for this cycle", exc_info=True)
            self._floors = ()
            self.reserve_source = None
            try:
                return self._degraded(options, now, inputs)
            except Exception:
                _LOGGER.warning("Emergency reserve fallback failed", exc_info=True)
                return self._safe_min_soc_recovery(inputs)

    def _safe_min_soc_recovery(self, inputs: PlannerInputs) -> PlannerInputs:
        """Min-SoC recovery on an error exit; the inputs unchanged on any failure."""
        try:
            return self._with_min_soc_recovery(inputs)
        except Exception:
            _LOGGER.warning("Min-SoC recovery skipped for this cycle", exc_info=True)
            return inputs

    def _degraded(
        self, options: Mapping[str, Any], now: datetime, inputs: PlannerInputs
    ) -> PlannerInputs:
        """Floors for a failed cycle: last good, else a flat normal."""
        problem = inputs.problem
        battery = problem.battery
        steps = problem.steps
        last = self._last_good
        if (
            last is not None
            and last[0]
            and (
                timedelta(0)
                <= now - last[1]
                < timedelta(hours=EMERGENCY_LAST_GOOD_TTL_HOURS)
            )
        ):
            kept = last[0][:steps]
            floors = kept + (kept[-1],) * (steps - len(kept))
            source = "last_good"
        else:
            frac = max(
                battery.min_soc_frac,
                min(targets_from_options(options).normal, battery.max_soc_frac),
            )
            floors = (frac,) * steps
            source = "fallback"
        self._floors = floors
        self.reserve_source = source
        return self._with_floors(inputs, floors)

    @staticmethod
    def _with_min_soc_recovery(inputs: PlannerInputs) -> PlannerInputs:
        """Size the recovery budget from the configured minimum SoC.

        Used where no reserve floor is applied: reserve off, on but not raised,
        or a failed cycle without a usable floor.

        Sets only ``recovery_floor_frac`` (never an LP floor) and the budget,
        which stays 0.0 unless the tariff block, grid charging and a proven
        write path allow recovery.
        """

        def apply(p: Any) -> Any:
            p = dataclasses.replace(
                p, recovery_floor_frac=(p.battery.min_soc_frac,) * p.steps
            )
            return dataclasses.replace(
                p, recovery_grid_charge_kwh=recovery_shortfall_kwh(p)
            )

        fallback = inputs.fallback_problem
        return dataclasses.replace(
            inputs,
            problem=apply(inputs.problem),
            fallback_problem=None if fallback is None else apply(fallback),
        )

    @staticmethod
    def _with_floors(inputs: PlannerInputs, floors: Sequence[float]) -> PlannerInputs:
        problem = inputs.problem
        fallback = inputs.fallback_problem

        def apply(p: Any, frac: tuple[float, ...]) -> Any:
            # The higher of the minimum SoC and the reserve floor wins.
            p = dataclasses.replace(
                p,
                emergency_floor_frac=frac,
                recovery_floor_frac=tuple(max(p.battery.min_soc_frac, f) for f in frac),
            )
            # Under the tariff block a reserve shortfall may be recovered from
            # the grid, capped at the shortfall; 0.0 when the block is off.
            return dataclasses.replace(
                p, recovery_grid_charge_kwh=recovery_shortfall_kwh(p)
            )

        return dataclasses.replace(
            inputs,
            problem=apply(problem, tuple(floors)),
            fallback_problem=(
                None
                if fallback is None
                else apply(fallback, tuple(floors[: fallback.steps]))
            ),
        )

    async def _prepare(
        self,
        coordinator: Any,
        options: Mapping[str, Any],
        now: datetime,
        inputs: PlannerInputs,
    ) -> PlannerInputs:
        problem = inputs.problem
        battery = problem.battery
        # The backup and UPS options are retired: no power cap is applied.
        backup_max = None
        critical = _number(
            options.get(CONF_EMERGENCY_CRITICAL_LOAD_KW),
            DEFAULT_EMERGENCY_CRITICAL_LOAD_KW,
        )
        reports = await self._sources_for(coordinator.hass, options).async_refresh(now)
        previous = getattr(coordinator, "emergency_reserve", None)
        risk_config = risk_config_from_options(options)
        # The winter window is a local-date rule: season calls get local time.
        temps, weather_source = forecast_temperatures_with_source(
            getattr(coordinator, "weather", None), now
        )
        assessment = assess_risk(
            dt_util.as_local(now),
            reports,
            temps,
            None if previous is None else previous.risk,
            config=risk_config,
        )
        starts = _step_starts(now, problem.steps)
        local_starts = [dt_util.as_local(s) for s in starts]
        step_end = starts[-1] + timedelta(minutes=_STEP_MIN) if starts else now
        step_seasons, _ = season_levels_per_step(
            local_starts,
            forecast_temperature_points(
                getattr(coordinator, "weather", None),
                now,
                step_end + timedelta(hours=24),
            ),
            config=risk_config,
        )
        eta = battery.bands[0].eta_discharge
        configured = targets_from_options(options)
        normal = resolve_normal_reserve(
            configured.normal,
            _number(options.get(CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT), None),
            getattr(coordinator, "learned_reserve", None),
            physical_floor_frac=battery.min_soc_frac,
            user_cap_frac=battery.max_soc_frac,
        )
        load_below_target = (
            options.get(CONF_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET) is True
        )
        floors, percent_basis = size_reserve_with_basis(
            assessment,
            targets_with_normal(configured, normal),
            step_starts=starts,
            load_kwh_per_step=list(problem.load_kwh),
            capacity_kwh=battery.capacity_kwh,
            physical_floor_frac=battery.min_soc_frac,
            max_soc_frac=battery.max_soc_frac,
            backup_max_kw=backup_max,
            critical_load_kw=critical,
            discharge_efficiency=eta,
            season_level=step_seasons,
            allow_load_below_target=load_below_target,
        )
        self._floors, self._starts = floors, starts
        self._last_good = (tuple(floors), now)
        raised = any(f > battery.min_soc_frac for f in floors)
        soc_frac = inputs.soc_kwh / battery.capacity_kwh
        load_kw = expected_backup_load_kw(
            problem.load_kwh, 60.0 * problem.step_h, critical
        )
        hours = backup_hours(
            soc_frac=soc_frac,
            capacity_kwh=battery.capacity_kwh,
            physical_floor_frac=battery.min_soc_frac,
            backup_load_kw=load_kw,
            discharge_efficiency=eta,
            backup_max_kw=backup_max,
        )
        snapshot = build_reserve_snapshot(
            manual_min_percent=None,
            emergency_state=(
                EmergencyState.ON_RAISED if raised else EmergencyState.ON_NOT_RAISED
            ),
            level_target_percent=(floors[0] * 100.0 if floors else None),
            soc_percent=soc_frac * 100.0,
            capacity_kwh=battery.capacity_kwh,
            discharge_efficiency=eta,
            critical_load_kw=critical,
            backup_max_kw=backup_max,
            protection_floor_percent=_reserve_on_protection(
                _managed_cutoff_view(
                    options, read_discharge_cutoff_percent(coordinator.hass)
                )
            ),
        )
        change_at, change_frac = _next_change(starts, floors)
        window_end = assessment.window_end
        if change_at is None and window_end is not None and window_end > now:
            change_at = window_end
        first = floors[0] if floors else 0.0
        shortfall = self._shortfall.update(
            now,
            soc_frac,
            first,
            min(
                battery.max_soc_frac,
                _target_for(assessment.level, targets_with_normal(configured, normal)),
            ),
        )
        coordinator.emergency_reserve = ReserveDecision(
            enabled=True,
            risk=assessment,
            floor_frac_per_step=floors,
            current_reserve_frac=first,
            current_reserve_kwh=round(first * battery.capacity_kwh, 3),
            backup_hours=hours,
            next_change_at=change_at,
            next_change_frac=change_frac,
            cost_eur=None if previous is None else previous.cost_eur,
            sources=reports,
            outage_available_kwh=snapshot.outage.available_kwh,
            outage_hours=snapshot.outage.hours,
            horizon_end=(starts[-1] + timedelta(minutes=_STEP_MIN) if starts else None),
            percent_basis=percent_basis,
            shortfall=shortfall,
            current_season=step_seasons[0] if step_seasons else None,
            season_detail={
                "weather_source": weather_source,
                "load_below_target_allowed": load_below_target,
                "threshold_c": risk_config.winter_threshold_c,
                "window_start_month": risk_config.winter_start_month,
                "window_end_month": risk_config.winter_end_month,
                "step_levels": season_step_change_points(local_starts, step_seasons),
            },
        )
        if not raised:
            return self._with_min_soc_recovery(inputs)
        return self._with_floors(inputs, floors)

    async def async_finish(
        self,
        coordinator: Any,
        inputs: PlannerInputs,
        outcome: PlannerOutcome,
    ) -> None:
        """Add the cost of the reserve after a solve; never raises."""
        decision = getattr(coordinator, "emergency_reserve", None)
        if decision is None or not self._floors:
            return
        if outcome.status != "ok" or outcome.plan is None:
            return
        try:
            problem = (
                inputs.fallback_problem
                if outcome.horizon_fallback and inputs.fallback_problem is not None
                else inputs.problem
            )
            elapsed = outcome.solve_ms / 1000.0
            budget = _SOLVE_BUDGET_S
            solve: Callable[[Problem], Any] = lambda p: build_and_solve(  # noqa: E731
                p, time_limit_s=max(1.0, budget - elapsed)
            )
            cost = await coordinator.hass.async_add_executor_job(
                lambda: reserve_cost(
                    problem,
                    solve,
                    first_objective=outcome.plan.objective_eur,
                    elapsed_s=elapsed,
                    budget_s=budget,
                )
            )
            coordinator.emergency_reserve = dataclasses.replace(
                decision, cost_eur=cost.value_eur
            )
        except Exception:
            _LOGGER.warning("Emergency reserve cost skipped", exc_info=True)


def emergency_reserve_diagnostics(
    decision: ReserveDecision | None,
    now: datetime | None = None,
    *,
    reserve_source: str | None = None,
    protection_floor_percent: float | None = None,
    write_floor_percent: float | None = None,
    floor_source: str | None = None,
    floor_confirmed: bool | None = None,
    inverter_cutoff_percent: float | None = None,
    inverter_cutoff_entity_class: str | None = None,
    binding: str | None = None,
    manual_min_soc_ignored: bool | None = None,
    manual_min_soc_stored_percent: float | None = None,
    option_enabled: bool | None = None,
    gate_state: str | None = None,
) -> dict[str, Any]:
    """The diagnostics section: no postcode, key, coordinates or entity ids.

    ``manual_min_soc_ignored`` is true while the reserve option is on: the
    stored manual minimum is then no floor; ``protection_floor_percent`` is.
    """
    status, status_reason, horizon_end = next_change_status(decision)
    if decision is None:
        if option_enabled:
            # The option is on, so ``enabled`` follows it; no decision yet is
            # pending (gate closed) or unavailable, never "disabled".
            status = NEXT_CHANGE_UNAVAILABLE
            status_reason = "gate_closed" if gate_state == "closed" else "no_decision"
        return {
            "enabled": bool(option_enabled),
            "next_change_status": status,
            "next_change_status_reason": status_reason,
            "next_change_horizon_end": None,
            "manual_min_soc_ignored": manual_min_soc_ignored,
            "manual_min_soc_stored_percent": manual_min_soc_stored_percent,
        }
    risk = decision.risk
    sources = []
    for report in decision.sources:
        age = None
        if report.fetched_at is not None and now is not None:
            age = round((now - report.fetched_at).total_seconds() / 60.0, 1)
        sources.append(
            {
                "source": report.source_id,
                "status": report.status.value,
                "age_min": age,
                "detail": _safe_detail(report.detail),
            }
        )
    short = decision.shortfall
    detail = decision.season_detail or {}
    return {
        "enabled": decision.enabled,
        "soc_below_step_floor": None if short is None else short.below_step_floor,
        "soc_below_level_target": (None if short is None else short.below_level_target),
        "load_below_target_allowed": bool(detail.get("load_below_target_allowed")),
        "minutes_below": None if short is None else short.minutes_below,
        "minutes_below_level_target": (
            None if short is None else short.minutes_below_level_target
        ),
        "last_at_or_above_step_floor": (
            None
            if short is None or short.last_at_or_above_step_floor is None
            else short.last_at_or_above_step_floor.isoformat()
        ),
        "level": risk.level.name.lower(),
        "reason": risk.reason_code,
        "percent": round(decision.current_reserve_frac * 100.0, 1),
        # Why ``percent`` has its value; the reason code below can be a
        # source-health label, which never raises the level or the percentage.
        "percent_basis": decision.percent_basis,
        "reason_kind": (
            "source_status"
            if risk.reason_code.startswith(_SOURCE_STATUS_REASON_PREFIXES)
            else "risk"
        ),
        "unavailable_sources": sorted(
            report.source_id
            for report in decision.sources
            if report.status in _UNHEALTHY_STATUSES
        ),
        "kwh": decision.current_reserve_kwh,
        "backup_hours": decision.backup_hours,
        "cost_eur": decision.cost_eur,
        "next_change_at": (
            None
            if decision.next_change_at is None
            else decision.next_change_at.isoformat()
        ),
        "next_change_percent": (
            None
            if decision.next_change_frac is None
            else round(decision.next_change_frac * 100.0, 1)
        ),
        "next_change_status": status,
        "next_change_status_reason": status_reason,
        "next_change_horizon_end": (
            None if horizon_end is None else horizon_end.isoformat()
        ),
        "season": {
            "mean_temp_c": (
                None
                if risk.season_mean_temp_c is None
                else round(risk.season_mean_temp_c, 1)
            ),
            "threshold_c": detail.get("threshold_c"),
            "weather_source": detail.get("weather_source"),
            "basis": risk.season_basis,
            "step_levels": list(detail.get("step_levels") or ()),
            "window_start_month": detail.get("window_start_month"),
            "window_end_month": detail.get("window_end_month"),
        },
        "sources": sources,
        # Reserve versus protection: the reserve floor is ``percent``; the
        # protection floor is the user's minimum; the write floor is what the
        # inverter gets (max of both).
        "reserve_source": reserve_source,
        "protection_floor_percent": protection_floor_percent,
        "write_floor_percent": write_floor_percent,
        "floor_source": floor_source,
        "floor_confirmed": floor_confirmed,
        "inverter_cutoff_percent": inverter_cutoff_percent,
        "inverter_cutoff_entity_class": inverter_cutoff_entity_class,
        "binding": binding,
        "manual_min_soc_ignored": manual_min_soc_ignored,
        "manual_min_soc_stored_percent": manual_min_soc_stored_percent,
    }
