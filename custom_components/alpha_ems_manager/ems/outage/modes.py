"""Outage mode selection by energy feasibility (pure, no Home Assistant).

The mode follows from the usable energy, the expected load per mode, the
duration scenario the balance profile asks for and the live load. A fixed
time never downscales: the dwell time only prevents flapping. Moving up is
handled elsewhere; this function never returns a more comfortable mode than
the current one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import sqrt

from .budget import Budget
from .const import (
    BALANCE_INTELLIGENT,
    BALANCE_MAX_AUTONOMY,
    BALANCE_MAX_COMFORT,
    CONF_OUTAGE_DURATION_MARGIN,
    CONF_OUTAGE_MIN_DWELL_MINUTES,
    CONF_OUTAGE_SOLAR_CREDIT,
    CONF_OUTAGE_STEP_UP_MINUTES,
    DEFAULTS,
    OUTAGE_MODE_COMFORT,
    OUTAGE_MODE_NORMAL,
    OUTAGE_MODE_SAVING,
    OUTAGE_MODE_SURVIVAL,
    OUTAGE_MODE_VITAL,
)
from .context import DecisionContext
from .duration_model import OutageDuration

# Most comfortable first; VITAL is the last resort and always "fits".
MODE_ORDER: tuple[str, ...] = (
    OUTAGE_MODE_NORMAL,
    OUTAGE_MODE_COMFORT,
    OUTAGE_MODE_SAVING,
    OUTAGE_MODE_SURVIVAL,
    OUTAGE_MODE_VITAL,
)
RECHECK_MINUTES = 5.0


@dataclass(frozen=True, slots=True)
class ModeDecision:
    """The chosen mode, why, and when to look again."""

    mode: str
    reason: str
    next_check_at: datetime


def scenario_hours(profile: str, duration: OutageDuration) -> float:
    """Return the duration (hours) the balance profile must be able to cover."""
    if profile == BALANCE_MAX_COMFORT:
        return duration.p50_hours
    if profile == BALANCE_MAX_AUTONOMY:
        return duration.p90_hours
    if profile == BALANCE_INTELLIGENT:
        return sqrt(max(duration.p50_hours, 0.0) * max(duration.p90_hours, 0.0))
    raise ValueError(f"unknown balance profile: {profile!r}")


def _scaled_loads(
    loads_kw: Mapping[str, float], current_mode: str, context: DecisionContext | None
) -> dict[str, float]:
    """Scale the expected loads by measured / expected load of the current mode."""
    loads = {m: max(0.0, float(v)) for m, v in loads_kw.items()}
    measured = None if context is None else context.measured_load_kw
    expected = loads.get(current_mode)
    if measured is not None and measured >= 0 and expected and expected > 0:
        factor = measured / expected
        loads = {m: v * factor for m, v in loads.items()}
    return loads


def _fits(mode: str, loads: Mapping[str, float], hours: float, kwh: float) -> bool:
    if mode == OUTAGE_MODE_VITAL:
        return True
    load = loads.get(mode)
    if load is None:
        return False  # no expected load known: cannot prove it fits
    return load * max(0.0, hours) <= kwh


def _best_fit(
    loads: Mapping[str, float], hours: float, kwh: float, start: int = 0
) -> int:
    for idx in range(start, len(MODE_ORDER)):
        if _fits(MODE_ORDER[idx], loads, hours, kwh):
            return idx
    return len(MODE_ORDER) - 1


def select_mode(
    *,
    budget: Budget,
    duration: OutageDuration,
    loads_kw: Mapping[str, float],
    context: DecisionContext | None,
    balance_profile: str,
    current_mode: str,
    minutes_in_mode: float,
    now: datetime,
    margin: float | None = None,
    min_dwell_minutes: float | None = None,
) -> ModeDecision:
    """Choose the outage mode; never more comfortable than ``current_mode``."""
    margin = DEFAULTS[CONF_OUTAGE_DURATION_MARGIN] if margin is None else margin
    dwell = (
        DEFAULTS[CONF_OUTAGE_MIN_DWELL_MINUTES]
        if min_dwell_minutes is None
        else min_dwell_minutes
    )
    if current_mode not in MODE_ORDER:
        raise ValueError(f"unknown outage mode: {current_mode!r}")
    safety = 1.0 + max(0.0, float(margin))
    kwh = max(0.0, budget.total_kwh)
    loads = _scaled_loads(loads_kw, current_mode, context)
    recheck = now + timedelta(minutes=RECHECK_MINUTES)
    cur = MODE_ORDER.index(current_mode)
    vital = len(MODE_ORDER) - 1

    if cur == vital:
        return ModeDecision(OUTAGE_MODE_VITAL, "already in vital mode", recheck)

    # Hard limit: no usable energy, or SURVIVAL no longer fits at P90.
    if kwh <= 0.0:
        return ModeDecision(
            OUTAGE_MODE_VITAL, "no usable energy above the EMS floor", recheck
        )
    if not _fits(OUTAGE_MODE_SURVIVAL, loads, duration.p90_hours * safety, kwh):
        return ModeDecision(
            OUTAGE_MODE_VITAL,
            f"budget {kwh:.2f} kWh does not cover survival at P90"
            f" ({duration.p90_hours:.1f} h)",
            recheck,
        )

    hours = scenario_hours(balance_profile, duration) * safety
    target = max(_best_fit(loads, hours, kwh), cur)  # never move up
    if target == cur:
        return ModeDecision(
            current_mode,
            f"{current_mode} fits {balance_profile} scenario"
            f" ({hours:.1f} h with margin) in {kwh:.2f} kWh",
            recheck,
        )

    # Current mode no longer fits even P50: jump, ignoring dwell.
    p50_hours = duration.p50_hours * safety
    if not _fits(current_mode, loads, p50_hours, kwh):
        idx = max(_best_fit(loads, p50_hours, kwh, cur + 1), cur + 1)
        return ModeDecision(
            MODE_ORDER[idx],
            f"{current_mode} does not fit P50 ({p50_hours:.1f} h with margin)"
            f" in {kwh:.2f} kWh; jumping to {MODE_ORDER[idx]}",
            recheck,
        )

    if minutes_in_mode < dwell:
        return ModeDecision(
            current_mode,
            f"holding {current_mode}: minimum dwell {dwell:.0f} min not reached"
            f" (wanted {MODE_ORDER[target]} for {balance_profile})",
            now + timedelta(minutes=dwell - minutes_in_mode),
        )
    return ModeDecision(
        MODE_ORDER[cur + 1],
        f"{current_mode} does not fit {balance_profile} scenario"
        f" ({hours:.1f} h with margin) in {kwh:.2f} kWh; stepping down",
        recheck,
    )


def may_step_up(
    *,
    budget: Budget,
    duration: OutageDuration,
    loads_kw: Mapping[str, float],
    current_mode: str,
    minutes_since_change: float,
    higher_fit_minutes: float,
    now: datetime,
    solar_credit: float | None = None,
    margin: float | None = None,
    step_up_minutes: float | None = None,
) -> ModeDecision:
    """Move at most one mode up when the higher mode has proven to fit.

    The higher mode must fit the P90 scenario with the safety margin, and must
    have done so continuously for the step-up time (``higher_fit_minutes``);
    the current mode must also have been held that long. Solar only counts
    when the solar credit option is above 0.
    """
    margin = DEFAULTS[CONF_OUTAGE_DURATION_MARGIN] if margin is None else margin
    hold = (
        DEFAULTS[CONF_OUTAGE_STEP_UP_MINUTES]
        if step_up_minutes is None
        else step_up_minutes
    )
    credit = (
        DEFAULTS[CONF_OUTAGE_SOLAR_CREDIT] if solar_credit is None else solar_credit
    )
    if current_mode not in MODE_ORDER:
        raise ValueError(f"unknown outage mode: {current_mode!r}")
    recheck = now + timedelta(minutes=RECHECK_MINUTES)
    cur = MODE_ORDER.index(current_mode)
    if cur == 0:
        return ModeDecision(
            current_mode, "already in the most comfortable mode", recheck
        )
    higher = MODE_ORDER[cur - 1]
    kwh = max(0.0, budget.battery_kwh)
    if credit > 0:
        kwh += max(0.0, budget.solar_credit_kwh)
    hours = duration.p90_hours * (1.0 + max(0.0, float(margin)))
    if not _fits(higher, dict(loads_kw), hours, kwh):
        return ModeDecision(
            current_mode,
            f"{higher} does not fit P90 ({hours:.1f} h with margin) in {kwh:.2f} kWh",
            recheck,
        )
    if min(minutes_since_change, higher_fit_minutes) < hold:
        return ModeDecision(
            current_mode,
            f"{higher} fits but has not been stable for {hold:g} min yet",
            recheck,
        )
    return ModeDecision(
        higher,
        f"{higher} fits P90 ({hours:.1f} h with margin) in {kwh:.2f} kWh for"
        f" {hold:g} min; stepping up",
        recheck,
    )
