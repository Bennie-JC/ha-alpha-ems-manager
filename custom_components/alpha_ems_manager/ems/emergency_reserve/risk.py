"""Risk-level model of the emergency reserve (pure, no I/O, injected ``now``).

Levels (highest wins): announced > storm > elevated > winter > normal.
Raising is immediate; lowering waits for the end of the risk window plus a
minimum dwell. A stale source keeps counting for ``stale_factor`` times its
``max_age`` and is then dropped with an explicit reason.

Per level (default targets), the source, the condition and the fall-back:

========= ====== ================================================ ==============
level     target source and condition                             fall-back
========= ====== ================================================ ==============
normal    30 %   default when nothing else is active              n/a
winter    40 %   mean forecast outdoor temperature of the next    when the
                 24 h below ``RiskConfig.winter_threshold_c``     condition ends,
                 (5.0 C, see ``_season``), or the local date is   after the dwell
                 in the winter window (default 1 Dec to end of
                 Feb); without either the level stays normal,
                 reason code ``no_temperature_forecast`` when
                 there is no forecast
elevated  60 %   yellow-or-higher wind, storm, thunderstorm or    window end
                 ice warning within 12 h, or an ongoing           + 2 h dwell
                 unplanned outage (``_warning_candidate``)
storm     80 %   orange or red warning of those phenomena         window end
                 within 12 h (``_warning_candidate``)             + 2 h dwell
announced 100 %  planned interruption within 48 h or running      window end
                 (``RiskConfig.lookahead``,                       + 2 h dwell
                 ``_interruption_candidate``)
========= ====== ================================================ ==============

An expired source (older than ``stale_factor`` times ``max_age``) releases its
level at once (``_apply_hysteresis``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .types import (
    Interruption,
    RiskAssessment,
    RiskLevel,
    SourceReport,
    SourceStatus,
    WarningLevel,
    WeatherWarning,
)

#: Phenomena that can take the grid down (matched as lower-case substrings).
RISK_PHENOMENA: tuple[str, ...] = ("wind", "storm", "thunderstorm", "ice")


@dataclass(frozen=True)
class RiskConfig:
    """Thresholds of the risk model (defaults, all configurable)."""

    lookahead: timedelta = timedelta(hours=48)
    warning_lookahead: timedelta = timedelta(hours=12)
    default_duration: timedelta = timedelta(hours=4)
    winter_threshold_c: float = 5.0
    #: Winter window: whole months, both inclusive; wraps the year when
    #: ``winter_start_month > winter_end_month`` (default 1 Dec to end of Feb).
    winter_start_month: int = 12
    winter_end_month: int = 2
    min_dwell: timedelta = timedelta(hours=2)
    stale_factor: float = 2.0


@dataclass(frozen=True)
class _Candidate:
    level: RiskLevel
    code: str
    reason: str
    source_id: str | None
    start: datetime | None = None
    end: datetime | None = None
    duration: timedelta | None = None
    basis: str | None = None
    mean_temp_c: float | None = None


def _fmt(moment: datetime | None) -> str:
    return "unknown" if moment is None else moment.strftime("%Y-%m-%d %H:%M")


def _is_risk_phenomenon(phenomenon: str) -> bool:
    name = phenomenon.lower()
    return any(key in name for key in RISK_PHENOMENA)


def _interruption_window(
    item: Interruption, config: RiskConfig
) -> tuple[datetime, datetime, timedelta, bool]:
    """Return start, end, duration and whether the default duration was used."""
    if item.end is not None:
        return item.start, item.end, item.end - item.start, False
    if item.expected_duration is not None:
        duration = item.expected_duration
        return item.start, item.start + duration, duration, False
    duration = config.default_duration
    return item.start, item.start + duration, duration, True


def _interruption_candidate(
    item: Interruption, now: datetime, config: RiskConfig
) -> _Candidate | None:
    start, end, duration, defaulted = _interruption_window(item, config)
    if end <= now:
        return None
    ongoing = start <= now
    if not ongoing and start - now > config.lookahead:
        return None
    if ongoing and not item.planned:
        level, code = RiskLevel.ELEVATED, "unplanned_outage"
        kind = "ongoing unplanned outage"
    else:
        level, code = RiskLevel.ANNOUNCED, "interruption"
        kind = "ongoing interruption" if ongoing else "announced interruption"
    reason = f"{kind} from {item.source_id}, window {_fmt(start)} to {_fmt(end)}"
    if defaulted:
        reason += f" (end unknown, default duration {duration} used)"
    return _Candidate(
        level, f"{code}:{item.source_id}", reason, item.source_id, start, end, duration
    )


def _warning_candidate(
    item: WeatherWarning, source_id: str, now: datetime, config: RiskConfig
) -> _Candidate | None:
    if not _is_risk_phenomenon(item.phenomenon):
        return None
    if item.valid_to is not None and item.valid_to <= now:
        return None
    if item.valid_from - now > config.warning_lookahead:
        return None
    level = RiskLevel.STORM if item.level >= WarningLevel.ORANGE else RiskLevel.ELEVATED
    colour = WarningLevel(item.level).name.lower()
    reason = (
        f"{colour} {item.phenomenon} warning from {source_id}, "
        f"window {_fmt(item.valid_from)} to {_fmt(item.valid_to)}"
    )
    duration = None if item.valid_to is None else item.valid_to - item.valid_from
    return _Candidate(
        level,
        f"warning_{colour}:{source_id}",
        reason,
        source_id,
        item.valid_from,
        item.valid_to,
        duration,
    )


def in_winter_window(day: date, config: RiskConfig) -> bool:
    """Return whether ``day`` is in the winter window (months inclusive)."""
    start, end = config.winter_start_month, config.winter_end_month
    if start <= end:
        return start <= day.month <= end
    return day.month >= start or day.month <= end


def _season(
    temps: Sequence[float] | None,
    config: RiskConfig,
    when: datetime | None = None,
) -> _Candidate:
    """Season candidate: cold forecast first, then the local-date window.

    ``when`` is used as given (the caller passes local time).
    """
    mean = sum(temps) / len(temps) if temps else None
    if mean is not None and mean < config.winter_threshold_c:
        return _Candidate(
            RiskLevel.WINTER,
            "winter",
            (
                f"mean outdoor forecast {mean:.1f} C below "
                f"{config.winter_threshold_c:.1f} C"
            ),
            None,
            basis="temperature",
            mean_temp_c=mean,
        )
    if when is not None and in_winter_window(when.date(), config):
        return _Candidate(
            RiskLevel.WINTER,
            "winter",
            (
                f"date {when.date().isoformat()} is in the winter window "
                f"(months {config.winter_start_month} to {config.winter_end_month})"
            ),
            None,
            basis="date_window",
            mean_temp_c=mean,
        )
    if mean is None:
        return _Candidate(
            RiskLevel.NORMAL,
            "no_temperature_forecast",
            "no elevated risk; no outdoor temperature forecast available",
            None,
        )
    return _Candidate(
        RiskLevel.NORMAL, "normal", "no elevated risk", None, mean_temp_c=mean
    )


def season_levels_per_step(
    step_starts: Sequence[datetime],
    points: Sequence[tuple[datetime, float]],
    config: RiskConfig | None = None,
) -> tuple[tuple[RiskLevel, ...], str]:
    """Return the season level (normal or winter) of every LP step.

    Each step uses the mean of the forecast points in the 24 h from its own
    start, with the threshold and boundary semantics of ``_season`` (strictly
    below ``winter_threshold_c`` is winter), or is winter when the step's own
    date is in the winter window. A step without a point in its window falls
    back to the mean of all points; without any point only the date rule can
    make a step winter and the reason is ``no_temperature_forecast``. The
    reason is ``per_step_forecast`` otherwise.
    """
    config = config or RiskConfig()
    if not points:
        return (
            tuple(_season(None, config, start).level for start in step_starts),
            "no_temperature_forecast",
        )
    all_temps = [t for _, t in points]
    levels = []
    for start in step_starts:
        end = start + timedelta(hours=24)
        window = [t for when, t in points if start <= when < end]
        levels.append(_season(window or all_temps, config, start).level)
    return tuple(levels), "per_step_forecast"


def _source_state(report: SourceReport, now: datetime, config: RiskConfig) -> str:
    """Return ``ignore``, ``use`` or ``expired`` for one report."""
    if report.status is SourceStatus.NOT_CONFIGURED:
        return "ignore"
    if report.status is SourceStatus.OK and report.is_fresh(now):
        return "use"
    if report.fetched_at is None:
        return "expired"
    if now - report.fetched_at <= report.max_age * config.stale_factor:
        return "use"
    return "expired"


def assess_risk(
    now: datetime,
    reports: Sequence[SourceReport],
    outdoor_temp_forecast_c: Sequence[float] | None,
    previous: RiskAssessment | None,
    config: RiskConfig | None = None,
) -> RiskAssessment:
    """Assess the outage risk at ``now``.

    ``outdoor_temp_forecast_c`` holds the forecast outdoor temperatures of the
    next 24 h. An unplanned outage that is ongoing counts as ``elevated``; a
    planned interruption, or one that starts within the look-ahead, as
    ``announced``.
    """
    config = config or RiskConfig()
    candidates: list[_Candidate] = []
    expired: list[str] = []
    never_fetched: set[str] = set()
    for report in reports:
        state = _source_state(report, now, config)
        if state == "ignore":
            continue
        if state == "expired":
            expired.append(report.source_id)
            if report.fetched_at is None:
                never_fetched.add(report.source_id)
            continue
        for interruption in report.interruptions:
            cand = _interruption_candidate(interruption, now, config)
            if cand:
                candidates.append(cand)
        for warning in report.warnings:
            cand = _warning_candidate(warning, report.source_id, now, config)
            if cand:
                candidates.append(cand)

    season = _season(outdoor_temp_forecast_c, config, now)
    best = max(candidates, key=lambda c: c.level, default=None)
    if best is None or best.level < season.level:
        best = season
    stale_note = ""
    if expired:
        names = ", ".join(sorted(expired))
        stale_note = f"; source stale or unavailable beyond grace: {names}"
        kind = "source_unavailable" if never_fetched >= set(expired) else "stale_source"
        if best is season:
            best = _Candidate(
                season.level,
                f"{kind}:{expired[0] if len(expired) == 1 else 'multiple'}",
                season.reason + stale_note,
                None,
            )
        else:
            best = _Candidate(
                best.level,
                best.code,
                best.reason + stale_note,
                best.source_id,
                best.start,
                best.end,
                best.duration,
            )

    return _apply_hysteresis(now, best, previous, expired, config, season)


def _make(
    cand: _Candidate, since: datetime, now: datetime, season: _Candidate
) -> RiskAssessment:
    return RiskAssessment(
        level=cand.level,
        reason_code=cand.code,
        reason=cand.reason,
        window_start=cand.start,
        window_end=cand.end,
        expected_duration=cand.duration,
        since=since,
        last_supported=now,
        season_level=season.level,
        season_basis=season.basis,
        season_mean_temp_c=season.mean_temp_c,
    )


def _apply_hysteresis(
    now: datetime,
    cand: _Candidate,
    previous: RiskAssessment | None,
    expired: list[str],
    config: RiskConfig,
    season: _Candidate,
) -> RiskAssessment:
    if previous is None or cand.level > previous.level:
        return _make(cand, now, now, season)
    if cand.level == previous.level:
        return _make(cand, previous.since, now, season)
    # Candidate is lower: hold unless the cause source expired, or the window
    # has ended and the level has been stable for the minimum dwell.
    cause = previous.reason_code.partition(":")[2]
    if cause and cause in expired:
        return _make(cand, now, now, season)
    window_over = previous.window_end is None or now >= previous.window_end
    # The level must also have gone unsupported for the dwell, so a source that
    # flaps on and off keeps pushing the drop back instead of toggling it.
    supported = previous.last_supported or previous.since
    dwelled = (
        now - previous.since >= config.min_dwell and now - supported >= config.min_dwell
    )
    if window_over and dwelled:
        return _make(cand, now, now, season)
    base = previous.reason.partition("; holding")[0]
    return RiskAssessment(
        level=previous.level,
        reason_code=previous.reason_code,
        reason=f"{base}; holding until window end and minimum dwell passed",
        window_start=previous.window_start,
        window_end=previous.window_end,
        expected_duration=previous.expected_duration,
        since=previous.since,
        last_supported=previous.last_supported,
        season_level=season.level,
        season_basis=season.basis,
        season_mean_temp_c=season.mean_temp_c,
    )
