"""Planner inputs for the EV: options and charger state to an ``EvCharger``.

Pure standard-library code (no Home Assistant). The function never raises on
missing or unknown input: an unknown charger state means "no EV load", which is
not the same as a zero reading, and is reported through ``reason``.

``reason`` is one of ``disabled``, ``state_unknown``, ``not_connected``,
``capped``, ``capped_by_import_limit``, ``charge_now_partial``, ``soc_stale``,
``soc_implausible``, ``soc_unavailable``, a need reason of ``ems.ev.need`` or
``None``. The capped reasons and ``soc_*`` with a manual fallback still return a spec.

With a SoC entity or a manual need (``ev_manual_kwh`` / ``ev_manual_km``) the
need follows ``ems.ev.need``: a hard minimum (min SoC) and a soft target (target
SoC). Without them the legacy fixed ``ev_required_energy_kwh`` is used.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from typing import Any

from ..assets.ev import EvCharger
from ..ev import const as ev_c
from ..ev.limits import max_deliverable_kwh
from ..ev.need import required_energy_kwh

REASON_DISABLED = "disabled"
REASON_STATE_UNKNOWN = "state_unknown"
REASON_NOT_CONNECTED = "not_connected"
REASON_AWAITING_AUTHORIZATION = "awaiting_authorization"
REASON_CAPPED = "capped"
REASON_CHARGE_NOW_PARTIAL = "charge_now_partial"

#: Shortest charge-now horizon in steps; the target is planned as early as it fits.
CHARGE_NOW_MIN_HORIZON_STEPS = 1
_TOL_KWH = 1e-6

# Option keys (same strings as ``const.CONF_EV_*``; tests pin the equality).
KEY_ENABLED = "ev_planning_enabled"
KEY_DEPARTURE = "ev_departure_time"
KEY_REQUIRED_KWH = "ev_required_energy_kwh"
KEY_POWER_MIN_W = "ev_power_min_w"
KEY_POWER_MAX_W = "ev_power_max_w"
POWER_CAP_OPTION = "option"
POWER_CAP_MEASURED = "measured"
KEY_IMPORT_LIMIT_KW = ev_c.CONF_EV_GRID_IMPORT_LIMIT_KW

_STEP = timedelta(minutes=15)

#: Charger minimum current (A), mains voltage (V) and phase count assumed when
#: nothing is configured (6 A x 3 phases at 230 V is about 4.14 kW).
DEFAULT_MIN_CURRENT_A = 6.0
DEFAULT_VOLTS = 230.0
DEFAULT_PHASES = 3
DEFAULT_MAX_CURRENT_A = 16.0

#: The plan horizon starts at plug-in and lasts this long unless a departure
#: time shortens it.
PLAN_HORIZON = timedelta(hours=24)


def charger_power_kw(
    current_a: float = DEFAULT_MIN_CURRENT_A,
    phases: int = DEFAULT_PHASES,
    volts: float = DEFAULT_VOLTS,
) -> float:
    """Power (kW) a charger draws at ``current_a`` on ``phases`` phases."""
    return current_a * phases * volts / 1000.0


@dataclass(frozen=True)
class EvState:
    """Plain charger state: ``connected`` is None when unknown."""

    connected: bool | None
    #: State of charge in percent and the health of that reading.
    soc: float | None = None
    soc_health: str | None = None
    #: Charge power (kW) and energy counter (kWh) with their health.
    power_kw: float | None = None
    power_health: str | None = None
    #: Median of the recent measured car power (kW) while a session runs.
    power_median_kw: float | None = None
    #: The EMS itself wrote a charger limit below the configured maximum, so the
    #: measured power says nothing about what the car can take.
    limit_lowered_by_ems: bool = False
    energy_kwh: float | None = None
    energy_health: str | None = None
    #: Manual "charge now": reach the target as soon as possible (see below).
    charge_now: bool = False
    #: Option key that decided ``connected`` (diagnostics), else None.
    connected_source: str | None = None
    #: The status word is ``awaiting_authorization``: plugged in, not charging.
    awaiting_authorization: bool = False
    #: Age of the SoC reading in minutes (from ``last_changed``), else None.
    soc_age_min: float | None = None
    #: Where ``soc_age_min`` came from: ``car`` (the age entity) or
    #: ``last_changed`` (the SoC entity's state age), else None.
    soc_age_source: str | None = None
    #: Minutes since the SoC entity last changed (always ``last_changed``, also
    #: when the car age entity supplies ``soc_age_min``); None when unknown.
    soc_unchanged_min: float | None = None
    #: The SoC value kept when its health is ``stale`` (plausible, only old).
    soc_raw: float | None = None
    #: ``last_changed`` of the SoC entity and of the energy counter entity.
    soc_changed_at: datetime | None = None
    energy_changed_at: datetime | None = None
    #: SoC (percent) estimated from the session energy while the car SoC is
    #: frozen (plan input only), and the estimator's reason.
    soc_estimated_pct: float | None = None
    soc_reason: str | None = None
    #: The car's own plug state from ``ev_plug_entity`` (informational only; it
    #: decides ``connected`` only when the charger is unknown), None when unset
    #: or unknown.
    plug_connected: bool | None = None
    #: Charger and car plug state are both known and differ (the charger wins).
    connection_disagree: bool = False
    #: The charger status says the car is charging right now (not the manual
    #: ``charge_now`` request) and since when (``last_changed`` of that entity).
    charging_now: bool = False
    running_since: datetime | None = None
    #: Grid kWh delivered by the running session since the SoC reading.
    delivered_kwh: float = 0.0
    #: When the car was first seen connected in this plug-in (runner), else None.
    connected_since: datetime | None = None
    #: The car's own charge limit in percent (0-100, normalised by the runner)
    #: from ``ev_charge_limit_entity``; None when unset or unreadable.
    car_limit: float | None = None


@dataclass(frozen=True)
class EvInputs:
    spec: EvCharger | None
    reason: str | None
    #: Where the need came from (``ems.ev.const.SOURCE_*``) or ``None`` (legacy).
    source: str | None = None
    #: Which maximum the plan uses (``option`` or ``measured``) and its watts.
    power_cap_source: str | None = None
    power_cap_w: float | None = None
    #: ``option`` when a charger window restricted the plan, else ``none``.
    window_source: str = ev_c.WINDOW_SOURCE_NONE
    #: Grid kWh per SoC point behind a SoC need (learned or modelled), else ``None``.
    need_kwh_per_pct: float | None = None
    #: Where the target SoC came from (``ems.ev.const.TARGET_SOURCE_*``).
    target_source: str | None = None
    #: The charger waits for authorization (only set when the spec was built
    #: with ``plan_while_awaiting_authorization``); ``reason`` keeps its meaning.
    awaiting_authorization: bool = False
    #: The car's own charge limit (percent) and the target the plan finally uses,
    #: the resolved target (percent); ``None`` when unknown or no
    #: soft mode. Read-only: they only feed the ``target_mismatch`` diagnostics.
    car_limit_pct: float | None = None
    planned_target_pct: float | None = None


def resolve_target_soc(
    options: Mapping[str, Any], state: EvState
) -> tuple[Any, str, str | None]:
    """The target SoC (fraction), its source and the reason it fell back.

    ``ev_target_soc_override`` true: the stored ``ev_target_soc``. Else a
    readable car limit (``ev_charge_limit_entity``). Else the stored target; a
    configured but unreadable entity then gives ``car_limit_unavailable``. Nothing
    caps the target afterwards: the car limit is the only target when readable,
    the stored ``ev_target_soc`` the uncapped fallback.
    """
    stored = options.get(ev_c.CONF_EV_TARGET_SOC, ev_c.DEFAULT_EV_TARGET_SOC)
    if options.get(ev_c.CONF_EV_TARGET_SOC_OVERRIDE) is True:
        return stored, ev_c.TARGET_SOURCE_OVERRIDE, None
    if not options.get(ev_c.CONF_EV_CHARGE_LIMIT_ENTITY):
        return stored, ev_c.TARGET_SOURCE_OPTION, None
    limit = _number(state.car_limit)
    if limit is None or not 0.0 < limit <= 100.0:
        return stored, ev_c.TARGET_SOURCE_OPTION, ev_c.REASON_CAR_LIMIT_UNAVAILABLE
    return limit / 100.0, ev_c.TARGET_SOURCE_CAR_LIMIT, None


def _car_limit_pct(value: Any) -> float | None:
    limit = _number(value)
    return limit if limit is not None and 0.0 < limit <= 100.0 else None


def _planned_target_pct(target: Any) -> float | None:
    """The planned target (a fraction) in percent, as the need uses it."""
    t = _number(target)
    return None if t is None else t * 100.0


def effective_power_max_w(
    options_max_w: float,
    min_w: float,
    median_kw: float | None,
    limit_lowered_by_ems: bool = False,
) -> tuple[float, str]:
    """Per-step maximum (W) and its source: ``option`` or ``measured``.

    A usable median caps the option but never goes below ``min_w``; the option
    is never exceeded. When the EMS lowered the charger limit itself the median
    is ignored (it would only reflect our own limit): the option applies.
    """
    if (
        limit_lowered_by_ems
        or median_kw is None
        or isinstance(median_kw, bool)
        or not math.isfinite(median_kw)
        or median_kw <= 0
    ):
        return options_max_w, POWER_CAP_OPTION
    measured = max(min_w, median_kw * 1000.0)
    if measured < options_max_w:
        return measured, POWER_CAP_MEASURED
    return options_max_w, POWER_CAP_OPTION


def _departure_time(value: Any) -> time | None:
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        try:
            return time.fromisoformat(value)
        except ValueError:
            return None
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def departure_step(
    now: datetime, departure: time, steps: int, step: timedelta = _STEP
) -> int:
    """Steps from the quarter containing ``now`` to the next local ``departure``.

    ``now`` is timezone-aware; the next occurrence of the local wall-clock time
    is resolved in its zone and the distance is measured in UTC, so a DST change
    in between shifts the result by the real elapsed time.
    """
    local = datetime.combine(now.date(), departure, tzinfo=now.tzinfo)
    if local <= now:
        local = datetime.combine(
            now.date() + timedelta(days=1), departure, tzinfo=now.tzinfo
        )
    now_utc = now.astimezone(UTC)
    first = now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % step
    delta = local.astimezone(UTC) - first
    return max(0, min(steps, math.ceil(delta / step)))


def horizon_steps(
    now: datetime,
    connected_since: datetime | None,
    departure_steps: int | None,
    steps: int,
    step: timedelta = _STEP,
) -> int:
    """Plan horizon in steps: 24 h from plug-in, shortened by a departure.

    ``connected_since`` unknown means the first observed cycle (``now``). The
    result is at least one step (a car plugged in for over 24 h keeps a
    one-step plan) and never longer than ``steps``; a departure only shortens.
    """
    start = connected_since if connected_since is not None else now
    now_utc = now.astimezone(UTC)
    first = now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % step
    end = (start.astimezone(UTC) + PLAN_HORIZON - first) / step
    horizon = max(1, min(steps, math.ceil(end - 1e-9)))
    if departure_steps is not None:
        horizon = min(horizon, max(1, departure_steps))
    return horizon


def window_mask(
    now: datetime,
    options: Mapping[str, Any],
    steps: int,
    step: timedelta,
) -> tuple[bool, ...] | None:
    """Per-step charger-window mask, or ``None`` unless both bounds are valid.

    Each step is judged by the local wall time of its start (resolved from UTC,
    so a DST change day shifts nothing but the real elapsed time). A window past
    midnight (start after end) is allowed; equal bounds are no window.
    """
    start = _departure_time(options.get(ev_c.CONF_EV_WINDOW_START))
    end = _departure_time(options.get(ev_c.CONF_EV_WINDOW_END))
    if start is None or end is None or start == end or now.tzinfo is None:
        return None
    now_utc = now.astimezone(UTC)
    first = now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % step
    mask = []
    for i in range(steps):
        local = (first + i * step).astimezone(now.tzinfo).time().replace(tzinfo=None)
        start_t, end_t = start.replace(tzinfo=None), end.replace(tzinfo=None)
        if start_t < end_t:
            mask.append(start_t <= local < end_t)
        else:
            mask.append(local >= start_t or local < end_t)
    return tuple(mask)


def charge_stop_time(options: Mapping[str, Any]) -> time | None:
    """The charge stop time (local), the default when unset, ``None`` when off.

    The bound is OFF unless ``ev_charge_stop_enabled`` is true, so a default
    configuration plans exactly as before. Once enabled, a missing key means
    the default; an empty value (``None`` or ``""``) switches the bound off.
    An unparsable value is ignored (no bound).
    """
    if options.get(ev_c.CONF_EV_CHARGE_STOP_ENABLED) is not True:
        return None
    if ev_c.CONF_EV_CHARGE_STOP_TIME not in options:
        raw: Any = ev_c.DEFAULT_EV_CHARGE_STOP_TIME
    else:
        raw = options[ev_c.CONF_EV_CHARGE_STOP_TIME]
    parsed = _departure_time(raw)
    return parsed.replace(tzinfo=None) if parsed is not None else None


def _next_boundary(after: datetime, at: time) -> datetime:
    """First local instant at wall time ``at`` strictly after ``after``."""
    cand = datetime.combine(after.date(), at, tzinfo=after.tzinfo)
    if cand.astimezone(UTC) <= after.astimezone(UTC):
        cand = datetime.combine(
            after.date() + timedelta(days=1), at, tzinfo=after.tzinfo
        )
    return cand


def stop_mask(
    now: datetime,
    options: Mapping[str, Any],
    steps: int,
    step: timedelta,
    departure_time: time | None = None,
) -> tuple[bool, ...] | None:
    """Per-step mask of the charge stop time (``False`` = blocked), or ``None``.

    A step is blocked from the latest stop instant at or before its start until
    the blocked-window end: the configured charger window start when a valid
    window is set, else the next occurrence of the departure wall time. Without
    either the block runs from the first stop instant in the horizon to its end.
    Quarters before the stop (a daytime plan) stay allowed. Local time is
    resolved from UTC per step, so a DST change day is safe.
    """
    stop = charge_stop_time(options)
    if stop is None or now.tzinfo is None:
        return None
    window_on = window_mask(now, options, 1, step) is not None
    end_at: time | None = None
    if window_on:
        end_at = _departure_time(options.get(ev_c.CONF_EV_WINDOW_START))
        end_at = end_at.replace(tzinfo=None) if end_at else None
    elif departure_time is not None:
        end_at = departure_time.replace(tzinfo=None)
    now_utc = now.astimezone(UTC)
    first = now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % step
    mask = []
    tz = now.tzinfo

    def blocked_after(stop_at: datetime) -> bool:
        if end_at is not None:
            return at < _next_boundary(stop_at, end_at).astimezone(UTC)
        return stop_at.astimezone(UTC) >= first

    for i in range(steps):
        at = first + i * step
        local = at.astimezone(tz)
        # The latest stop instant at or before the step (real time: the repeated
        # hour of an autumn change stays blocked) ...
        stop_at = datetime.combine(local.date(), stop, tzinfo=tz)
        if stop_at.astimezone(UTC) > at:
            stop_at = datetime.combine(
                local.date() - timedelta(days=1), stop, tzinfo=tz
            )
        blocked = blocked_after(stop_at)
        # ... and the wall clock: a stop time that falls in a spring-forward gap
        # blocks from the gap on, because the wall time is already past it.
        if not blocked and local.time().replace(tzinfo=None) >= stop:
            blocked = blocked_after(datetime.combine(local.date(), stop, tzinfo=tz))
        mask.append(not blocked)
    return tuple(mask)


def combined_mask(
    window: tuple[bool, ...] | None, stop: tuple[bool, ...] | None
) -> tuple[bool, ...] | None:
    """Intersection of the charger-window mask and the stop mask."""
    if window is None or stop is None:
        return window if stop is None else stop
    return tuple(a and b for a, b in zip(window, stop, strict=True))


def stop_shortfall_kwh(
    options: Mapping[str, Any], spec: EvCharger, now: datetime
) -> float | None:
    """kWh the stop time costs: need reachable with the window only minus with both.

    ``None`` while the bound is off.
    """
    if charge_stop_time(options) is None or now.tzinfo is None:
        return None
    step = timedelta(hours=spec.step_hours)
    window = window_mask(now, options, spec.steps, step)
    without = replace(spec, window_mask=window)
    return round(max(0.0, without.target_kwh - spec.target_kwh), 4)


def _next_departure_time(now: datetime, options: Mapping[str, Any]) -> time | None:
    """Wall time of the next weekday departure after ``now``, or ``None``."""
    if now.tzinfo is None:
        return None
    times = _weekday_times(options)
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        t = times.get(day.weekday())
        if t is not None and datetime.combine(day, t, tzinfo=now.tzinfo) > now:
            return t
    return None


def import_limit_kw(options: Mapping[str, Any]) -> float | None:
    """The optional grid import limit in kW; ``None`` when unset or invalid."""
    value = _number(options.get(KEY_IMPORT_LIMIT_KW))
    return value if value is not None and value >= 0 else None


def _weekday_times(options: Mapping[str, Any]) -> dict[int, time | None]:
    """Weekday departure, else the legacy default departure, per weekday."""
    legacy = _departure_time(options.get(KEY_DEPARTURE))
    return {
        day: _departure_time(options.get(key)) or legacy
        for day, key in enumerate(ev_c.EV_DEPARTURE_DAY_KEYS)
    }


def _soc_fraction(
    options: Mapping[str, Any], state: EvState
) -> tuple[float | None, str | None]:
    """The SoC as a fraction and the reason a configured SoC is not used."""
    if not options.get(ev_c.CONF_EV_SOC_ENTITY):
        return None, None
    if state.soc_estimated_pct is not None:
        return state.soc_estimated_pct / 100.0, None
    if state.soc_health == ev_c.HEALTH_STALE:
        return None, ev_c.REASON_SOC_STALE
    if state.soc_health == ev_c.HEALTH_IMPLAUSIBLE:
        return None, ev_c.REASON_SOC_IMPLAUSIBLE
    if state.soc is None or state.soc_health not in (None, ev_c.HEALTH_OK):
        return None, ev_c.REASON_SOC_UNAVAILABLE
    return state.soc / 100.0, None


def soc_source_of(options: Mapping[str, Any], state: EvState) -> str | None:
    """``measured``, ``estimated_from_session`` or ``None`` when the SoC is unknown."""
    fraction = _soc_fraction(options, state)[0]
    if fraction is None:
        return None
    if state.soc_estimated_pct is not None:
        return ev_c.SOC_SOURCE_ESTIMATED
    return ev_c.SOC_SOURCE_MEASURED


def soc_reason_of(options: Mapping[str, Any], state: EvState) -> str | None:
    """Why the SoC is not used, else the estimator's reason (``None`` if unset)."""
    fraction, reason = _soc_fraction(options, state)
    if fraction is None:
        return reason
    return state.soc_reason


def _unknown_soc_fallback_kwh(
    options: Mapping[str, Any],
    state: EvState,
    now: datetime,
    soc_reason: str | None,
    target_soc: Any,
) -> float | None:
    """Energy (kWh) of the minimum-target fallback, or ``None`` when not active.

    Active only when the option is set, the SoC is stale or missing, the battery
    size is known and the wait after plug-in has passed. The car is then assumed
    empty and planned up to the minimum target (an upper bound on the need).
    """
    if soc_reason not in (ev_c.REASON_SOC_STALE, ev_c.REASON_SOC_UNAVAILABLE):
        return None
    target = _number(options.get(ev_c.CONF_EV_UNKNOWN_SOC_MIN_TARGET))
    battery = _number(options.get(ev_c.CONF_EV_BATTERY_KWH))
    if target is None or not 0 < target <= 1 or battery is None or battery <= 0:
        return None
    wait = _number(options.get(ev_c.CONF_EV_UNKNOWN_SOC_WAIT_MIN))
    if wait is None or wait < 0:
        wait = ev_c.DEFAULT_EV_UNKNOWN_SOC_WAIT_MIN
    since = state.connected_since
    if since is None or (now - since).total_seconds() < wait * 60.0:
        return None
    limit = _number(target_soc)
    if limit is None:
        limit = ev_c.DEFAULT_EV_TARGET_SOC
    return min(target, limit) * battery


def ev_spec_from_state(
    options: Mapping[str, Any],
    state: EvState | None,
    now: datetime,
    *,
    steps: int = 96,
    step_hours: float = 0.25,
    learned_kwh_per_pct: float | None = None,
    plan_while_awaiting_authorization: bool = False,
) -> EvInputs:
    """Build the EV for this cycle, or ``None`` with the reason why not.

    ``plan_while_awaiting_authorization`` (shadow only) builds the spec for a
    connected car although the charger reports ``awaiting_authorization``.

    ``learned_kwh_per_pct`` (shadow only) replaces the battery and efficiency
    model of a SoC need.
    """
    if not options.get(KEY_ENABLED):
        return EvInputs(None, REASON_DISABLED)
    if state is None or state.connected is None or now.tzinfo is None:
        return EvInputs(None, REASON_STATE_UNKNOWN)
    if not state.connected:
        return EvInputs(None, REASON_NOT_CONNECTED)
    if state.awaiting_authorization and not plan_while_awaiting_authorization:
        return EvInputs(None, REASON_AWAITING_AUTHORIZATION)
    from ..ev.departure import next_departure

    step = timedelta(hours=step_hours)
    dep_steps = horizon_steps(
        now,
        state.connected_since,
        next_departure(now, _weekday_times(options), steps, step),
        steps,
        step,
    )
    # Power settings are optional: unset falls back to the charger default
    # (6 A x 3 phases minimum, 16 A x 3 phases maximum); a set but invalid
    # value is still an unknown state.
    p_min = _number(options.get(KEY_POWER_MIN_W))
    p_max = _number(options.get(KEY_POWER_MAX_W))
    if p_min is None and options.get(KEY_POWER_MIN_W) is None:
        p_min = charger_power_kw() * 1000.0
    if p_max is None and options.get(KEY_POWER_MAX_W) is None:
        p_max = max(charger_power_kw(DEFAULT_MAX_CURRENT_A) * 1000.0, p_min or 0.0)
    if p_min is None or p_max is None or p_min < 0 or p_max < p_min:
        return EvInputs(None, REASON_STATE_UNKNOWN)
    p_max, cap_source = effective_power_max_w(
        p_max, p_min, state.power_median_kw, state.limit_lowered_by_ems
    )
    limit = import_limit_kw(options)
    soc, soc_reason = _soc_fraction(options, state)
    manual = (
        options.get(ev_c.CONF_EV_MANUAL_KWH) is not None
        or options.get(ev_c.CONF_EV_MANUAL_KM) is not None
    )
    soft_mode = bool(options.get(ev_c.CONF_EV_SOC_ENTITY)) or manual
    eff = _number(options.get(ev_c.CONF_EV_CHARGE_EFFICIENCY))
    if eff is None:
        eff = ev_c.DEFAULT_EV_CHARGE_EFFICIENCY
    source: str | None = None
    per_pct: float | None = None
    min_kwh = 0.0
    fallback_kwh: float | None = None
    target_soc, target_source, target_reason = resolve_target_soc(options, state)
    if soft_mode:
        if soc is None and not manual:
            fallback_kwh = _unknown_soc_fallback_kwh(
                options, state, now, soc_reason, target_soc
            )
            if fallback_kwh is None:
                return EvInputs(None, soc_reason or ev_c.REASON_NO_INPUT)
        need_args: dict[str, Any] = {
            "soc": soc,
            "target_soc": target_soc,
            "battery_kwh": options.get(ev_c.CONF_EV_BATTERY_KWH),
            "efficiency": eff,
            "manual_kwh": options.get(ev_c.CONF_EV_MANUAL_KWH),
            "manual_km": options.get(ev_c.CONF_EV_MANUAL_KM),
            "kwh_per_100km": options.get(ev_c.CONF_EV_KWH_PER_100KM),
            "kwh_per_pct": learned_kwh_per_pct,
        }
        if fallback_kwh is not None:
            need = replace(
                required_energy_kwh(**{**need_args, "manual_kwh": fallback_kwh}),
                source=ev_c.SOURCE_UNKNOWN_SOC_MIN_TARGET,
            )
        else:
            need = required_energy_kwh(**need_args)
        if need.source == ev_c.SOURCE_NONE or need.reason not in (
            ev_c.REASON_OK,
            ev_c.REASON_ALREADY_AT_TARGET,
        ):
            return EvInputs(None, need.reason, need.source)
        source = need.source
        if soc is not None:
            if need.source == ev_c.SOURCE_LEARNED_EFFICIENCY:
                per_pct = learned_kwh_per_pct
            else:
                cap = _number(options.get(ev_c.CONF_EV_BATTERY_KWH))
                per_pct = cap / 100.0 / eff if cap is not None and eff > 0 else None
        # Energies of the model are delivered to the car (battery side).
        # Energy already delivered since the SoC reading is not planned again.
        remaining = max(0.0, need.kwh - max(0.0, state.delivered_kwh))
        required = remaining * eff
        if soc is not None:
            floor = required_energy_kwh(
                **{
                    **need_args,
                    "target_soc": min(
                        _number(options.get(ev_c.CONF_EV_MIN_SOC))
                        or ev_c.DEFAULT_EV_MIN_SOC,
                        _number(need_args["target_soc"]) or ev_c.DEFAULT_EV_TARGET_SOC,
                    ),
                }
            )
            min_kwh = min(required, floor.kwh * eff)
    else:
        required = _number(options.get(KEY_REQUIRED_KWH))
        if required is None or required < 0:
            return EvInputs(None, REASON_STATE_UNKNOWN)
    eff_model = eff if soft_mode else 1.0
    kw_max = p_max / 1000.0
    charge_now = bool(state.charge_now)
    partial = False
    if charge_now:
        # Departure becomes the earliest feasible step and the hard minimum the
        # target capped at what is deliverable, so the plan stays feasible.
        full = max_deliverable_kwh(kw_max, steps, step_hours, eff_model, limit)
        partial = required > full + _TOL_KWH
        required = min(required, full)
        per_step = max_deliverable_kwh(kw_max, 1, step_hours, eff_model, limit)
        needed = math.ceil(required / per_step - 1e-9) if per_step > 0 else steps
        dep_steps = max(CHARGE_NOW_MIN_HORIZON_STEPS, min(steps, needed))
        # Legacy hard row: ``required`` is deliverable, so no soft shortfall.
        min_kwh = 0.0
    deliverable = max_deliverable_kwh(kw_max, dep_steps, step_hours, eff_model, limit)
    by_limit = (
        required
        > deliverable
        < max_deliverable_kwh(kw_max, dep_steps, step_hours, eff_model)
    )
    if by_limit:
        required = deliverable
        min_kwh = min(min_kwh, deliverable)
    mask = window_mask(now, options, steps, timedelta(hours=step_hours))
    window_source = (
        ev_c.WINDOW_SOURCE_OPTION if mask is not None else ev_c.WINDOW_SOURCE_NONE
    )
    mask = combined_mask(
        mask,
        stop_mask(
            now,
            options,
            steps,
            timedelta(hours=step_hours),
            _next_departure_time(now, options),
        ),
    )
    try:
        spec = EvCharger(
            steps=steps,
            plugged_in=True,
            departure_step=dep_steps,
            required_kwh=required,
            power_min_kw=p_min / 1000.0,
            power_max_kw=p_max / 1000.0,
            efficiency=eff_model,
            step_hours=step_hours,
            min_kwh=min_kwh,
            soft_target_kwh=required if soft_mode and not charge_now else None,
            shortfall_cost_eur_per_kwh=(
                ev_c.DEFAULT_EV_SHORTFALL_EUR_PER_KWH
                if soft_mode and not charge_now
                else 0.0
            ),
            window_mask=mask,
        )
    except ValueError:
        return EvInputs(None, REASON_STATE_UNKNOWN, source, cap_source, p_max)
    if partial:
        reason = REASON_CHARGE_NOW_PARTIAL
    elif by_limit:
        reason = ev_c.REASON_CAPPED_BY_IMPORT_LIMIT
    elif fallback_kwh is not None:
        reason = ev_c.REASON_SOC_FALLBACK_MIN_TARGET
    elif soc_reason is not None:
        reason = soc_reason
    elif target_reason is not None:
        reason = target_reason
    elif spec.infeasible_reason is not None:
        reason = REASON_CAPPED
    else:
        reason = None
    return EvInputs(
        spec,
        reason,
        source,
        cap_source,
        p_max,
        window_source,
        per_pct,
        target_source if soft_mode else None,
        awaiting_authorization=state.awaiting_authorization,
        car_limit_pct=_car_limit_pct(state.car_limit) if soft_mode else None,
        planned_target_pct=_planned_target_pct(target_soc) if soft_mode else None,
    )
