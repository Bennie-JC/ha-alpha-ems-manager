"""Size the emergency reserve per LP step (pure Python, no I/O)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from .types import ReserveTargets, RiskAssessment, RiskLevel

DEFAULT_COVERED_HOURS = 4.0
_DEFAULT_STEP = timedelta(hours=1)


def _target_for(level: RiskLevel, targets: ReserveTargets) -> float:
    return {
        RiskLevel.NORMAL: targets.normal,
        RiskLevel.WINTER: targets.winter,
        RiskLevel.ELEVATED: targets.elevated,
        RiskLevel.STORM: targets.storm,
        RiskLevel.ANNOUNCED: targets.announced,
    }[level]


def _step_ends(step_starts: Sequence[datetime]) -> list[datetime]:
    """End of every step; the last step repeats the previous step length."""
    ends = list(step_starts[1:])
    last_len = (
        step_starts[-1] - step_starts[-2] if len(step_starts) > 1 else _DEFAULT_STEP
    )
    ends.append(step_starts[-1] + last_len)
    return ends


def _expected_load_kwh(
    step_starts: Sequence[datetime],
    step_ends: Sequence[datetime],
    load_kwh_per_step: Sequence[float],
    start: datetime,
    end: datetime,
) -> float:
    """Expected load in ``[start, end)``.

    Time outside the horizon is an estimate: it uses the mean load rate of the
    horizon.
    """
    total_h = (step_ends[-1] - step_starts[0]).total_seconds() / 3600.0
    mean_rate = sum(load_kwh_per_step) / total_h if total_h > 0 else 0.0
    kwh = 0.0
    covered_h = 0.0
    for s, e, load in zip(step_starts, step_ends, load_kwh_per_step, strict=True):
        lo, hi = max(s, start), min(e, end)
        if hi <= lo:
            continue
        step_h = (e - s).total_seconds() / 3600.0
        part_h = (hi - lo).total_seconds() / 3600.0
        covered_h += part_h
        if step_h > 0:
            kwh += load * part_h / step_h
    window_h = (end - start).total_seconds() / 3600.0
    return kwh + max(0.0, window_h - covered_h) * mean_rate


def _needed_frac(
    needed_kwh: float,
    hours: float,
    *,
    capacity_kwh: float,
    physical_floor_frac: float,
    backup_max_kw: float | None,
    critical_load_kw: float | None,
    discharge_efficiency: float,
) -> float:
    """Reserve fraction needed to cover ``needed_kwh`` over ``hours``."""
    if critical_load_kw is not None and critical_load_kw > 0:
        needed_kwh = min(needed_kwh, critical_load_kw * hours)
    if backup_max_kw is not None and backup_max_kw > 0:
        needed_kwh = min(needed_kwh, backup_max_kw * hours)
    if capacity_kwh <= 0:
        return physical_floor_frac
    eff = discharge_efficiency if discharge_efficiency > 0 else 1.0
    return physical_floor_frac + max(0.0, needed_kwh) / eff / capacity_kwh


def size_reserve_with_basis(
    assessment: RiskAssessment,
    targets: ReserveTargets,
    *,
    step_starts: Sequence[datetime],
    load_kwh_per_step: Sequence[float],
    capacity_kwh: float,
    physical_floor_frac: float,
    max_soc_frac: float,
    backup_max_kw: float | None,
    critical_load_kw: float | None,
    discharge_efficiency: float,
    covered_hours: float = DEFAULT_COVERED_HOURS,
    season_level: RiskLevel | Sequence[RiskLevel] = RiskLevel.NORMAL,
    allow_load_below_target: bool = False,
) -> tuple[tuple[float, ...], str | None]:
    """Return the floor fraction per LP step and the basis of the first step.

    The reserve is the level target, raised when the expected load over the
    risk window needs more (the load never lowers it), never below
    ``physical_floor_frac`` and never above ``max_soc_frac``. Inside the window
    the assessed level applies;
    before and after it the season level (normal or winter) applies, so the LP
    picks the cheapest moments to pre-charge. ``season_level`` is one level for
    the whole horizon or a sequence aligned with ``step_starts``; with a
    sequence each step uses its own season, and inside the window the higher
    floor of the assessed level and the step season applies. Load beyond the
    horizon is an estimate (mean of the horizon).

    With ``allow_load_below_target`` (an explicit owner option, default off)
    the reserve is ``min(target, needed)`` instead: the load may lower it
    below the level target, still clamped to the physical floor.

    The basis (``target``, ``load``, ``floor`` or ``cap``) says why the first
    step has its value; the clamp decides first. It is ``None`` for no steps.
    """
    n = len(step_starts)
    if n == 0:
        return (), None
    if len(load_kwh_per_step) != n:
        raise ValueError("load_kwh_per_step must match step_starts")

    ends = _step_ends(step_starts)
    horizon_start = step_starts[0]

    def clamp(value: float) -> float:
        return max(physical_floor_frac, min(value, max_soc_frac))

    def fraction(level: RiskLevel, start: datetime, hours: float) -> tuple[float, str]:
        end = start + timedelta(hours=hours)
        needed_kwh = _expected_load_kwh(
            step_starts, ends, load_kwh_per_step, start, end
        )
        needed = _needed_frac(
            needed_kwh,
            hours,
            capacity_kwh=capacity_kwh,
            physical_floor_frac=physical_floor_frac,
            backup_max_kw=backup_max_kw,
            critical_load_kw=critical_load_kw,
            discharge_efficiency=discharge_efficiency,
        )
        target = _target_for(level, targets)
        raw = min(target, needed) if allow_load_below_target else max(target, needed)
        if target < physical_floor_frac and needed <= physical_floor_frac:
            basis = "floor"
        elif raw > max_soc_frac:
            basis = "cap"
        else:
            # The basis names the term that decided the value.
            if allow_load_below_target:
                basis = "target" if target <= needed + 1e-9 else "load"
            else:
                basis = "target" if target >= needed - 1e-9 else "load"
        return clamp(raw), basis

    per_step = not isinstance(season_level, RiskLevel)
    if per_step:
        seasons = list(season_level)
        if len(seasons) != n:
            raise ValueError("season_level must match step_starts")
    else:
        seasons = [season_level] * n
    scalar_season = (
        assessment.level
        if assessment.level in (RiskLevel.NORMAL, RiskLevel.WINTER)
        else season_level
    )
    season_fracs: dict[RiskLevel, tuple[float, str]] = {}

    def season_at(i: int) -> tuple[float, str]:
        level = seasons[i] if per_step else scalar_season
        if level not in season_fracs:
            season_fracs[level] = fraction(level, horizon_start, covered_hours)
        return season_fracs[level]

    season_frac, season_basis = season_at(0)

    if assessment.level in (RiskLevel.NORMAL, RiskLevel.WINTER):
        return tuple(season_at(i)[0] for i in range(n)), season_basis

    win_start = assessment.window_start or horizon_start
    win_end = assessment.window_end
    if win_end is None and assessment.expected_duration is not None:
        win_end = win_start + assessment.expected_duration
    hours = (
        (win_end - win_start).total_seconds() / 3600.0
        if win_end is not None
        else covered_hours
    )
    if hours <= 0:
        return tuple(season_at(i)[0] for i in range(n)), season_basis
    window_frac, window_basis = fraction(assessment.level, win_start, hours)

    result = []
    in_window_flags = []
    for i, (s, e) in enumerate(zip(step_starts, ends, strict=True)):
        in_window = e > win_start and (win_end is None or s < win_end)
        in_window_flags.append(in_window)
        step_frac = season_at(i)[0]
        if in_window:
            # A per-step season can lift the floor above the assessed level.
            step_frac = max(window_frac, step_frac) if per_step else window_frac
        result.append(step_frac)
    first_in_window = in_window_flags[0]
    if first_in_window and per_step and season_frac > window_frac:
        return tuple(result), season_basis
    return tuple(result), window_basis if first_in_window else season_basis


def size_reserve(
    assessment: RiskAssessment,
    targets: ReserveTargets,
    *,
    step_starts: Sequence[datetime],
    load_kwh_per_step: Sequence[float],
    capacity_kwh: float,
    physical_floor_frac: float,
    max_soc_frac: float,
    backup_max_kw: float | None,
    critical_load_kw: float | None,
    discharge_efficiency: float,
    covered_hours: float = DEFAULT_COVERED_HOURS,
    season_level: RiskLevel | Sequence[RiskLevel] = RiskLevel.NORMAL,
) -> tuple[float, ...]:
    """Return the emergency floor fraction per LP step (see the basis variant)."""
    return size_reserve_with_basis(
        assessment,
        targets,
        step_starts=step_starts,
        load_kwh_per_step=load_kwh_per_step,
        capacity_kwh=capacity_kwh,
        physical_floor_frac=physical_floor_frac,
        max_soc_frac=max_soc_frac,
        backup_max_kw=backup_max_kw,
        critical_load_kw=critical_load_kw,
        discharge_efficiency=discharge_efficiency,
        covered_hours=covered_hours,
        season_level=season_level,
    )[0]
