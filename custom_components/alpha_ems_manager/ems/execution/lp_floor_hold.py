"""Decide whether an LP-steered hold step needs a volatile floor hold.

Pure: no Home Assistant import, no I/O, no clock. The caller maps live state
to plain values. While the LP steers and the plan idles the battery (a hold
step), the inverter runs natively; the hold is written only when the SoC has
reached the wanted floor, so the native mode cannot drain below the reserve.
A step nothing executes (below the minimum delivery, a charge whose start was
refused) is a hold too: nothing commands the battery during it. What executes
is the read-back of a running own dispatch, never the planned decision alone.
The wanted floor is never computed here (the caller passes the larger of the
plan floor and the read-back inverter cutoff).
"""

from __future__ import annotations

from dataclasses import dataclass

# A step whose commanded battery power satisfies abs(kW) <= this is a hold.
HOLD_EPSILON_KW = 0.01

REASON_WRITE = "write_hold"
REASON_WRITE_UNKNOWN_COMMAND = "write_hold_unknown_command"
REASON_NOT_STEERING = "lp_not_steering"
REASON_RUN_IN_PROGRESS = "run_in_progress"
REASON_DISPATCH_FOREIGN = "dispatch_foreign"
REASON_NO_COMMAND = "no_commanded_power"
REASON_STEP_NOT_HOLD = "step_not_hold"
REASON_NO_FLOOR = "no_floor_or_readback"
REASON_NO_SOC = "no_soc"
REASON_ABOVE_FLOOR = "above_floor"


@dataclass(frozen=True)
class LpHoldDecision:
    write: bool
    reason: str


def decide_lp_floor_hold(
    *,
    lp_steering: bool,
    commanded_battery_kw: float | None,
    executed_battery_kw: float | None = None,
    soc_percent: float | None,
    wanted_floor_percent: int | None,
    run_in_progress: bool,
    dispatch_foreign: bool,
    rearm_margin_percent: float = 0.0,
) -> LpHoldDecision:
    """Return whether the volatile floor hold must be written this tick.

    ``executed_battery_kw`` is the power a running own dispatch reads back
    (``0.0`` when nothing own runs, ``None`` when unknown). Only a running own
    charge or discharge (above the epsilon) blocks the hold; a planned step
    whose start was refused does not (#2113). When it is unknown, a raw LP step
    above the epsilon blocks the hold as before.

    When the command is unknown (``None``: outside the plan horizon, after a
    discard or a reset) or a known hold step (``abs(kW) <= HOLD_EPSILON_KW``)
    nothing commands the battery and the inverter runs natively, so the hold
    is written once SoC <= floor + ``rearm_margin_percent`` (the margin covers
    the discharge between two ticks). A known planned charge or discharge keeps
    the plain SoC <= floor threshold: the margin never suppresses it.
    """
    if not lp_steering:
        return LpHoldDecision(False, REASON_NOT_STEERING)
    if run_in_progress:
        return LpHoldDecision(False, REASON_RUN_IN_PROGRESS)
    if dispatch_foreign:
        return LpHoldDecision(False, REASON_DISPATCH_FOREIGN)
    unknown_command = commanded_battery_kw is None
    if unknown_command:
        if executed_battery_kw is not None and (
            abs(executed_battery_kw) > HOLD_EPSILON_KW
        ):
            return LpHoldDecision(False, REASON_STEP_NOT_HOLD)
    elif executed_battery_kw is None:
        if abs(commanded_battery_kw) > HOLD_EPSILON_KW:
            return LpHoldDecision(False, REASON_STEP_NOT_HOLD)
    elif abs(executed_battery_kw) > HOLD_EPSILON_KW:
        return LpHoldDecision(False, REASON_STEP_NOT_HOLD)
    if wanted_floor_percent is None:
        return LpHoldDecision(False, REASON_NO_FLOOR)
    if soc_percent is None:
        return LpHoldDecision(False, REASON_NO_SOC)
    threshold = wanted_floor_percent
    known_hold = not unknown_command and abs(commanded_battery_kw) <= HOLD_EPSILON_KW
    if unknown_command or known_hold:
        threshold += max(0.0, rearm_margin_percent)
    if soc_percent > threshold:
        return LpHoldDecision(False, REASON_ABOVE_FLOOR)
    if unknown_command:
        return LpHoldDecision(True, REASON_WRITE_UNKNOWN_COMMAND)
    return LpHoldDecision(True, REASON_WRITE)


# Hysteresis of the own power-0 floor hold (percent points above the wanted
# floor). Above ``floor + RELEASE`` nothing of ours may block the battery: the
# hold is released and the inverter runs natively. At or below ``floor + REARM``
# the hold is written again. REARM < RELEASE, so SoC jitter around one threshold
# cannot flap the dispatch; in between the current state is kept.
FLOOR_HOLD_REARM_MARGIN_PERCENT = 2.0
FLOOR_HOLD_RELEASE_MARGIN_PERCENT = 5.0


def floor_hold_rearm_margin(
    *,
    capacity_kwh: float | None,
    max_discharge_kw: float | None,
    tick_hours: float,
) -> float:
    """Return the rearm margin (percent points above the wanted floor).

    Between ticks the inverter runs natively, so the margin covers what the
    battery can discharge in one tick: ``max_discharge_kw * tick_hours /
    capacity_kwh * 100``, never below :data:`FLOOR_HOLD_REARM_MARGIN_PERCENT`
    and capped one point under the release margin so the hold cannot flap.
    Unknown or non-positive inputs keep the base margin.
    """
    margin = FLOOR_HOLD_REARM_MARGIN_PERCENT
    if (
        capacity_kwh is not None
        and max_discharge_kw is not None
        and capacity_kwh > 0
        and max_discharge_kw > 0
        and tick_hours > 0
    ):
        margin = max(margin, max_discharge_kw * tick_hours / capacity_kwh * 100.0)
    return min(margin, FLOOR_HOLD_RELEASE_MARGIN_PERCENT - 1.0)


def floor_hold_needed(
    *,
    soc_percent: float | None,
    floor_percent: int,
    holding: bool,
    rearm_margin_percent: float = FLOOR_HOLD_REARM_MARGIN_PERCENT,
    commanded_battery_kw: float | None = None,
    capacity_kwh: float | None = None,
    horizon_hours: float = 0.25,
) -> bool:
    """Return whether a power-0 floor hold may be in place at this SoC.

    ``holding`` says whether our hold exists now. An unknown SoC keeps the
    protection (``True``): a hold is never dropped blind. A hold that is kept
    is released when the known commanded step is a discharge (charge positive)
    whose end SoC over ``horizon_hours`` stays at or above the floor, so a hold
    written on an unknown command cannot freeze the plan's discharge.
    """
    if soc_percent is None:
        return True
    if (
        holding
        and commanded_battery_kw is not None
        and commanded_battery_kw < -HOLD_EPSILON_KW
        and capacity_kwh is not None
        and capacity_kwh > 0
    ):
        end_soc = (
            soc_percent + commanded_battery_kw * horizon_hours / capacity_kwh * 100.0
        )
        if end_soc >= floor_percent:
            return False
    if soc_percent <= floor_percent + rearm_margin_percent:
        return True
    if soc_percent > floor_percent + FLOOR_HOLD_RELEASE_MARGIN_PERCENT:
        return False
    return holding
