"""User-facing view of the EV plan: next charge block, expected SoC, reason.

Pure standard-library code. Unknown is ``None``, never 0: an expected SoC needs
a known SoC and a positive battery size.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

#: Decision-reason states of the ``ev_decision_reason`` sensor (a fixed catalogue; the
#: raw reason code stays available as the ``detail`` attribute).
REASON_CHARGING = "charging"
REASON_WAITING = "waiting"
REASON_AFTER_DEPARTURE = "after_departure"
REASON_NOT_CONNECTED = "not_connected"
REASON_AWAITING_AUTHORIZATION = "awaiting_authorization"
REASON_DISABLED = "disabled"
REASON_AT_TARGET = "at_target"
REASON_CAPPED = "capped"
REASON_INPUT_PROBLEM = "input_problem"
DECISION_REASONS: tuple[str, ...] = (
    REASON_CHARGING,
    REASON_WAITING,
    REASON_AFTER_DEPARTURE,
    REASON_NOT_CONNECTED,
    REASON_AWAITING_AUTHORIZATION,
    REASON_DISABLED,
    REASON_AT_TARGET,
    REASON_CAPPED,
    REASON_INPUT_PROBLEM,
)
_BY_CODE = {
    "below_min": REASON_WAITING,
    "after_departure": REASON_AFTER_DEPARTURE,
    "not_connected": REASON_NOT_CONNECTED,
    "awaiting_authorization": REASON_AWAITING_AUTHORIZATION,
    "disabled": REASON_DISABLED,
    "already_at_target": REASON_AT_TARGET,
    "capped": REASON_CAPPED,
    "capped_by_import_limit": REASON_CAPPED,
}


@dataclass(frozen=True)
class EvPlanView:
    """What the EV sensors show; ``None`` fields are unknown."""

    #: Start of the next charge block at or after now, and its grid energy.
    next_start: datetime | None
    next_kwh: float | None
    #: Grid energy of the whole plan until departure.
    total_kwh: float
    #: Expected SoC at departure in percent, ``None`` when it cannot be known.
    expected_soc_percent: float | None
    reason: str | None
    #: The raw reason code behind ``reason`` (an attribute of the sensor).
    detail: str | None = None
    #: Age of the SoC the plan rests on, in minutes; ``None`` when unknown.
    soc_age_min: float | None = None
    #: Expected grid cost of the plan in EUR: sum of kWh times price per quarter;
    #: ``None`` when a planned quarter has no known price.
    expected_cost_eur: float | None = None
    #: Since when the charger reports a running session; ``None`` when not charging.
    running_since: datetime | None = None
    #: End of the last planned charge quarter before departure; ``None`` when
    #: nothing is planned.
    plan_end: datetime | None = None
    #: Where the target SoC comes from (``car_limit``, ``option``, ``override``);
    #: ``None`` when unknown.
    target_source: str | None = None
    #: Where the energy need comes from: an ``EvInputs.source`` value, or
    #: ``energy_option`` for the legacy ``ev_required_energy_kwh`` path; ``None``
    #: without an EV spec.
    need_source: str | None = None
    #: Minutes since the SoC entity last changed (always ``last_changed``);
    #: ``None`` when unknown.
    soc_unchanged_min: float | None = None
    #: ``measured``, ``estimated_from_session`` or ``None`` (SoC unknown), and
    #: why the SoC is not used or how the estimate came about.
    soc_source: str | None = None
    soc_reason: str | None = None
    #: The car's own charge limit and the target the plan uses, both percent;
    #: ``None`` when unknown.
    car_limit_pct: float | None = None
    planned_target_pct: float | None = None
    #: The car limit and target source the current plan was made with.
    plan_car_limit_pct: float | None = None
    plan_target_source: str | None = None


#: Largest difference (percentage points) that still counts as equal.
TARGET_MISMATCH_TOLERANCE_PCT = 0.5
REASON_CAR_LIMIT_ABOVE_PLAN = "car_limit_above_plan"
REASON_CAR_LIMIT_BELOW_PLAN = "car_limit_below_plan"


def target_mismatch(
    car_limit_pct: float | None, planned_target_pct: float | None
) -> tuple[bool, str | None]:
    """Whether the car's charge limit differs from the planned target.

    Unknown on either side is no mismatch.
    """
    if car_limit_pct is None or planned_target_pct is None:
        return False, None
    diff = car_limit_pct - planned_target_pct
    if abs(diff) <= TARGET_MISMATCH_TOLERANCE_PCT:
        return False, None
    return (
        True,
        REASON_CAR_LIMIT_ABOVE_PLAN if diff > 0 else REASON_CAR_LIMIT_BELOW_PLAN,
    )


#: Need source of the legacy path: a spec without ``EvInputs.source`` is the
#: ``ev_required_energy_kwh`` option.
NEED_SOURCE_ENERGY_OPTION = "energy_option"

#: States of the combined ``ev_status`` sensor (#3952).
STATUS_NO_CAR = "no_car"
STATUS_WAITING = "waiting"
STATUS_PLANNED = "planned"
STATUS_CHARGING = "charging"
STATUS_TARGET_REACHED = "target_reached"
STATUS_FAULT = "fault"
#: The charger waits for authorization (RFID or app): a state of its own, no fault.
STATUS_AWAITING_AUTHORIZATION = "awaiting_authorization"
#: EV planning is off (no EV or charger configured): a defined state, never
#: ``unknown``; the sensor sets it, ``derive_status`` stays view based.
STATUS_NOT_CONFIGURED = "not_configured"
#: EV planning is on but this cycle has no plan view yet (the first cycle after
#: a restart, or an EV shadow cycle that failed): also never ``unknown``.
STATUS_NO_PLAN = "no_plan"
STATUS_STATES: tuple[str, ...] = (
    STATUS_NO_CAR,
    STATUS_WAITING,
    STATUS_PLANNED,
    STATUS_CHARGING,
    STATUS_TARGET_REACHED,
    STATUS_FAULT,
    STATUS_AWAITING_AUTHORIZATION,
    STATUS_NOT_CONFIGURED,
    STATUS_NO_PLAN,
)
#: Raw reason codes that mean the plan rests on the minimum-target fallback
#: because the car's SoC is stale, missing or implausible.
SOC_FALLBACK_CODES = frozenset(
    {
        "soc_stale",
        "soc_unavailable",
        "soc_implausible",
        "soc_fallback_min_target",
        "unknown_soc_min_target",
        "invalid_soc",
    }
)
#: Write-result statuses (``easee_write``) that make the status a fault.
_WRITE_FAULTS = frozenset({"failed", "invalid"})
_NO_CAR_REASONS = frozenset({REASON_NOT_CONNECTED, REASON_AFTER_DEPARTURE})


def derive_status(
    view: EvPlanView | None,
    write_status: str | None = None,
    write_detail: str | None = None,
) -> tuple[str | None, str | None]:
    """The combined state and its reason code; ``(None, None)`` without a view.

    ``charging`` only while the charger reports a running session. An intent to
    charge that the charger has not started yet is ``planned``. A ``waiting``
    decision is ``waiting`` (for a cheap moment). Waiting for charger authorization is
    ``awaiting_authorization``. Blocks (caps, missing or invalid input, planning off)
    and a failed or invalid write are ``fault`` with the reason code; the SoC
    fallback codes stay visible as the reason of any state. Pure: reads the view
    and the last write result only.
    """
    if view is None:
        return None, None
    code = view.detail
    if write_status in _WRITE_FAULTS:
        return STATUS_FAULT, write_detail or write_status
    if view.running_since is not None:
        return STATUS_CHARGING, code
    reason = view.reason
    if reason == REASON_AWAITING_AUTHORIZATION:
        return STATUS_AWAITING_AUTHORIZATION, code or reason
    if reason == REASON_CHARGING:
        return STATUS_PLANNED, code
    if reason == REASON_WAITING:
        return STATUS_WAITING, code
    if reason in _NO_CAR_REASONS:
        return STATUS_NO_CAR, reason
    if reason == REASON_AT_TARGET:
        return STATUS_TARGET_REACHED, code
    return STATUS_FAULT, (code or reason) if reason == REASON_INPUT_PROBLEM else reason


def _positive(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def expected_cost_eur(
    plan_kw: Sequence[float],
    prices: Sequence[float | None],
    step_hours: float,
    departure_step: int | None = None,
) -> float | None:
    """Sum of planned kWh times price (EUR/kWh) over the planned quarters.

    Quarters without planned energy need no price. ``None`` when a planned
    quarter has no finite price (unknown, never 0).
    """
    total = 0.0
    limit = len(plan_kw) if departure_step is None else max(0, departure_step)
    for i, kw in enumerate(plan_kw[:limit]):
        if not kw > 0:
            continue
        price = prices[i] if i < len(prices) else None
        if (
            isinstance(price, bool)
            or not isinstance(price, int | float)
            or not math.isfinite(price)
        ):
            return None
        total += float(kw) * step_hours * float(price)
    return round(total, 4)


def decision_reason(
    charging: bool, reason_off: str | None, plan_reason: str | None
) -> tuple[str, str | None]:
    """The enum state and raw code from the shadow: why the charger is on or off.

    An unrecognised or missing code is an input problem, never a silent "waiting".
    """
    code = plan_reason or reason_off
    if charging:
        return REASON_CHARGING, code
    return _BY_CODE.get(code or "", REASON_INPUT_PROBLEM), code


def expected_soc_percent(
    plan_kw: Sequence[float],
    step_hours: float,
    efficiency: float,
    battery_kwh: object,
    soc: float | None,
) -> float | None:
    """SoC (percent) after the planned charging; ``soc`` is a fraction 0..1."""
    capacity = _positive(battery_kwh)
    if capacity is None or soc is None or not math.isfinite(soc):
        return None
    if not 0.0 <= soc <= 1.0 or step_hours <= 0 or efficiency <= 0:
        return None
    delivered = sum(max(0.0, kw) for kw in plan_kw) * step_hours * efficiency
    return round(min(1.0, soc + delivered / capacity) * 100.0, 1)


def _floor_to_step(moment: datetime, step_hours: float) -> datetime:
    """The start of the step (quarter) containing ``moment``; zero seconds."""
    step_minutes = round(step_hours * 60)
    if step_minutes <= 0 or step_minutes > 60 or 60 % step_minutes:
        return moment.replace(second=0, microsecond=0)
    minute = moment.minute - moment.minute % step_minutes
    return moment.replace(minute=minute, second=0, microsecond=0)


def build_view(
    plan_kw: Sequence[float],
    start: datetime,
    step_hours: float,
    departure_step: int,
    efficiency: float,
    battery_kwh: object,
    soc: float | None,
    reason: str | None,
    detail: str | None = None,
    *,
    charging: bool = False,
    running_since: datetime | None = None,
) -> EvPlanView:
    """The view for a plan series starting at ``start`` (this quarter).

    While the charger reports a running session there is no next start to show:
    the reason is ``charging`` and the plan covers the remaining energy only.
    """
    start = _floor_to_step(start, step_hours)
    series = [max(0.0, float(v)) for v in plan_kw[: max(0, departure_step)]]
    first = next((i for i, kw in enumerate(series) if kw > 0), None)
    next_start = next_kwh = plan_end = None
    last = next((i for i in range(len(series) - 1, -1, -1) if series[i] > 0), None)
    if last is not None:
        plan_end = start + timedelta(hours=step_hours * (last + 1))
    if first is not None:
        end = first
        while end < len(series) and series[end] > 0:
            end += 1
        next_start = start + timedelta(hours=step_hours * first)
        next_kwh = round(sum(series[first:end]) * step_hours, 3)
    if charging:
        next_start = next_kwh = None
        reason = REASON_CHARGING
    return EvPlanView(
        next_start,
        next_kwh,
        round(sum(series) * step_hours, 3),
        expected_soc_percent(series, step_hours, efficiency, battery_kwh, soc),
        reason,
        detail,
        running_since=running_since if charging else None,
        plan_end=plan_end,
    )
