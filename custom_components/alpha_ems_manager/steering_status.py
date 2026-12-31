"""Steering status: facts from the coordinator, blockers with translated text.

One place builds :class:`SteeringFacts` from the coordinator and the entry options,
so the sensor and diagnostics read the same facts. It only reads: no gate, mode or
option is changed here. The battery's mode/enabled ordering is not re-derived; the
facts are handed to the pure model in ``ems.status.steering_blockers``.

Everything here is total: a coordinator without data yields the facts of a
coordinator that is not steering, never an exception.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    BATTERY_OWNER_AUTOMATIC,
    CONF_AIRCO_CONTROL_ENABLED,
    CONF_PERMIT_BOILER,
    CONF_PERMIT_PV_CURTAIL,
    CONTROL_MODE_OFF,
    DEFAULT_AIRCO_CONTROL_ENABLED,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_CURTAIL,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
)
from .ems.execution.airco_devices import read_airco_devices
from .ems.outage.validation_gate import required_shadow_days, shadow_day_count
from .ems.planner.fallback import RECOVERY_CYCLES
from .ems.status.device_blockers import (
    NO_BLOCKER,
    DeviceFacts,
    device_blocker,
    device_codes,
)
from .ems.status.steering_blockers import (
    BLOCKER_CAPABILITY_NOT_AVAILABLE,
    BLOCKER_CAPABILITY_UNKNOWN,
    BLOCKER_CONFLICT,
    BLOCKER_COOLDOWN,
    BLOCKER_FOREIGN_DISPATCH,
    BLOCKER_VERIFY_FAILED,
    COMPONENT_AIRCO,
    COMPONENT_BATTERY,
    COMPONENT_BOILER,
    COMPONENT_EV,
    COMPONENT_PV,
    Blocker,
    SteeringFacts,
    blocking,
    informational,
    primary,
    steering_blockers,
)
from .ems_bridge import entry_options
from .ems_runner import BLOCKED_UNCONFIRMED_TARIFFS
from .ev_adapter import ev_permit, ev_write_allowed

_COMMAND_ACTIONS = (
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_CURTAIL,
)
#: Fallback reasons that show as "recovering" (a gate still pending counts too).
_RECOVERING_REASONS = ("lp_recovering", "lp_gate_pending")
#: Longest time after arming that a pending gate still reads as the normal
#: start check; a gate pending longer shows "recovering" so a stuck gate stays
#: visible. An own choice, not a measured value.
STARTUP_CHECK_MAX_SECONDS = 120
#: Fallback reason once the recovery expired; shown as "timed out".
_RECOVERY_TIMEOUT_REASON = "recovery_timeout"
#: State shown when nothing blocks steering.
STATE_STEERING = "steering"
#: Every code the sensor can show, for the enum options and their translations.
#: A test checks that the model can only produce codes from this list.
ALL_CODES = (
    "battery.tariffs_unconfirmed",
    "battery.not_planned",
    "battery.recovering",
    "battery.startup_check",
    "battery.execution_unavailable",
    "battery.mode_not_active",
    "battery.execution_not_enabled",
    "battery.dry_run",
    "battery.owner_not_automatic",
    "battery.action_not_executable",
    "battery.start_refused",
    "ev.not_planned",
    "ev.recovering",
    "ev.mode_not_active",
    "ev.control_disabled",
    "ev.owner_not_automatic",
    "ev.shadow",
    "boiler.not_planned",
    "boiler.recovering",
    "boiler.control_disabled",
    "airco.not_planned",
    "airco.recovering",
    "airco.control_disabled",
    "outage.shadow_forced",
    "outage.no_shadow_export",
    "outage.simulation_not_approved",
    "outage.shadow_period",
    "battery.recovery_timed_out",
    "ev.recovery_timed_out",
    "boiler.recovery_timed_out",
    "airco.recovery_timed_out",
)
#: The per-device codes (``devices`` attribute) that no steering blocker already
#: shows; they are sensor state options too, so every code has a translation.
ALL_CODES += tuple(c for c in device_codes() if c not in ALL_CODES)
STATE_OPTIONS = (STATE_STEERING, *(c.replace(".", "_") for c in ALL_CODES))
#: Domain translation namespace for the texts (``exceptions`` category).
TEXT_PREFIX = "steering_status_"
#: ``hass.data`` key under which the sensor setup stores the loaded texts.
STEERING_TEXTS_KEY = "alpha_ems_manager_steering_texts"


def text_key(key: str) -> str:
    """Return the flat translation key for a ``steering.*`` model key."""
    return TEXT_PREFIX + key.removeprefix("steering.").replace(".", "_")


def state_for(blockers: tuple[Blocker, ...]) -> str:
    """Return the primary blocker code, or ``steering`` when none blocks."""
    first = primary(blockers)
    return STATE_STEERING if first is None else first.code


def _executable_action(coordinator: Any) -> bool:
    """Return whether the step in progress is one that sends a command."""
    # Late import: ``sensor`` imports this module for the sensor itself.
    from .sensor import _economic_action_value, _live_target

    if _live_target(coordinator) is not None:
        return True
    return _economic_action_value(coordinator) in _COMMAND_ACTIONS


def _start_refusal(coordinator: Any) -> str | None:
    """Return the refusal of the newest start in the open quarter, else ``None``.

    Only while the current LP row asks for a command (``economic_action`` stays
    ``idle`` during a refusal, so it cannot say that). Reads the control event
    trail, newest first; only the newest ``branch == "start"`` event counts, and
    its ``at`` must floor to the current quarter (#4807).
    """
    from .ems_plan_view import quarter_floor
    from .sensor import _lp_current_row_action

    try:
        if _lp_current_row_action(coordinator) not in _COMMAND_ACTIONS:
            return None
    except Exception:  # a missing plan row never blanks the other facts
        return None
    for event in getattr(coordinator, "_control_events", None) or ():
        if event.get("branch") != "start":
            continue
        refusal = event.get("refusal")
        at = dt_util.parse_datetime(str(event.get("at")))
        if not refusal or at is None:
            return None
        if quarter_floor(at) != quarter_floor(dt_util.utcnow()):
            return None
        return str(refusal)
    return None


def _flag(options: dict[str, Any], key: str, default: bool) -> bool:
    return options.get(key, default) is True


def _cause_params(live: Any) -> tuple[tuple[str, int | str], ...]:
    """Return the cause placeholders of the open recovery, or ``()`` if unknown.

    All three fields must be present: a half-known cause shows the generic text.
    """
    cause = getattr(live, "recovery_cause", None)
    solves = getattr(cause, "ok_solves", None)
    reloads = getattr(cause, "reloads", None)
    failure = getattr(cause, "last_failure", None)
    if (
        not isinstance(solves, int)
        or isinstance(solves, bool)
        or not isinstance(reloads, int)
        or isinstance(reloads, bool)
        or not isinstance(failure, str)
        or not failure.strip()
    ):
        return ()
    return (
        ("ok_solves", solves),
        ("reloads", reloads),
        ("last_failure", failure.strip()),
    )


def _startup_check(live: Any, own_reason: Any) -> bool:
    """True only for the normal start check of a valid-marker restart."""
    if own_reason != "lp_gate_pending":
        return False
    if getattr(live, "marker_honoured", None) is not True:
        return False
    chain = getattr(live, "chain", None)
    if getattr(chain, "recovery_started_at", None) is not None:
        return False
    streak = getattr(chain, "ok_streak", None)
    if not isinstance(streak, int) or streak < RECOVERY_CYCLES:
        return False
    armed_at = getattr(live, "armed_at", None)
    if not isinstance(armed_at, datetime):
        return False
    try:
        age = (dt_util.utcnow() - armed_at).total_seconds()
    except TypeError:
        return False
    return 0 <= age <= STARTUP_CHECK_MAX_SECONDS


def build_facts(coordinator: Any) -> SteeringFacts:
    """Build the facts from the coordinator and options; never raises."""
    try:
        options = entry_options(coordinator)
        config = getattr(coordinator, "config", None)
        owner = getattr(getattr(coordinator, "battery_owner", None), "state", None)
        plan_view = getattr(coordinator, "lp_plan_view", None)
        approval = getattr(coordinator, "outage_approval", None)
        approval = approval if isinstance(approval, dict) else {}
        shadow = getattr(coordinator, "outage_shadow", None)
        plan = plan_view() if callable(plan_view) else None
        live = getattr(coordinator, "ems_live", None)
        own_reason = (
            getattr(live, "reason", None)
            if getattr(live, "own_mode_active", False) is True
            else None
        )
        return SteeringFacts(
            mode=getattr(coordinator, "control_mode", CONTROL_MODE_OFF),
            execution_enabled=getattr(config, "control_execution_enabled", False)
            is True,
            dry_run=getattr(config, "dry_run", True) is not False,
            lp_plan_exists=plan is not None,
            lp_recovering=own_reason in _RECOVERING_REASONS,
            lp_startup_check=_startup_check(live, own_reason),
            lp_recovery_timed_out=own_reason == _RECOVERY_TIMEOUT_REASON,
            recovery_cause=(
                _cause_params(live) if own_reason == _RECOVERY_TIMEOUT_REASON else ()
            ),
            blocked_unconfirmed_tariffs=getattr(
                getattr(coordinator, "ems_live", None), "blocked_reason", None
            )
            == BLOCKED_UNCONFIRMED_TARIFFS,
            battery_owner_automatic=owner == BATTERY_OWNER_AUTOMATIC,
            battery_action_executable=plan is not None
            and _executable_action(coordinator),
            battery_start_refusal=_start_refusal(coordinator)
            if plan is not None
            else None,
            ev_control_enabled=ev_permit(options),
            # The EV has no ownership state of its own; only the mode and the
            # option gate it, so this fact is not a blocker.
            ev_owner_automatic=True,
            ev_shadow_gate=not ev_write_allowed(options),
            boiler_control_enabled=_flag(options, CONF_PERMIT_BOILER, False),
            airco_control_enabled=_flag(
                options, CONF_AIRCO_CONTROL_ENABLED, DEFAULT_AIRCO_CONTROL_ENABLED
            ),
            outage_shadow_export_present=getattr(shadow, "decision", None) is not None,
            outage_simulation_approved=approval.get("simulation_approved") is True,
            outage_shadow_forced=approval.get("shadow_forced") is True,
            outage_shadow_days=shadow_day_count(approval),
            outage_required_days=required_shadow_days(options),
        )
    except Exception:
        return SteeringFacts()


def blockers_for(coordinator: Any) -> tuple[Blocker, ...]:
    """Return every blocker for the coordinator, primary first."""
    return steering_blockers(build_facts(coordinator))


def _fill(text: str, blocker: Blocker) -> str:
    """Fill the blocker's ``{name}`` placeholders; a broken text stays as is."""
    if not blocker.params:
        return text
    try:
        return text.format(**dict(blocker.params))
    except (KeyError, IndexError, ValueError):
        return text


def status_report(
    coordinator: Any, texts: dict[str, str] | None = None
) -> dict[str, Any]:
    """Return ``state`` plus every blocker with reason and step.

    ``texts`` maps the flat translation key to the translated text; a missing
    entry falls back to the model's translation key, so nothing is ever blank.
    """
    texts = texts or {}
    blockers = blockers_for(coordinator)

    def items(chosen: tuple[Blocker, ...]) -> list[dict[str, str]]:
        return [
            {
                "code": b.code,
                "component": b.component,
                "reason": _fill(texts.get(text_key(b.reason_key), b.reason_key), b),
                "step": texts.get(text_key(b.step_key), b.step_key),
            }
            for b in chosen
        ]

    return {
        "state": state_for(blockers),
        "blockers": items(blocking(blockers)),
        "informational": items(informational(blockers)),
        "devices": device_report(coordinator, texts),
    }


#: Outcomes of the last write that name a cause on their own.
_LAST_CODES = (
    BLOCKER_VERIFY_FAILED,
    BLOCKER_CONFLICT,
    BLOCKER_COOLDOWN,
    BLOCKER_CAPABILITY_UNKNOWN,
    BLOCKER_CAPABILITY_NOT_AVAILABLE,
)


def _last_code(result: Any) -> str | None:
    """Return the cause a last write outcome names, or None when it was fine."""
    if result is None:
        return None
    if getattr(result, "status", None) == "yield":
        return BLOCKER_FOREIGN_DISPATCH
    for field in ("detail", "reason"):
        value = getattr(result, field, None)
        if value in _LAST_CODES:
            return value
    if getattr(result, "status", None) == BLOCKER_VERIFY_FAILED:
        return BLOCKER_VERIFY_FAILED
    return None


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


def _device_entries(
    coordinator: Any, facts: SteeringFacts
) -> list[tuple[str, DeviceFacts, Any, str]]:
    """Return ``(key, facts, write time, ledger key)`` per device."""
    options = entry_options(coordinator)
    runner = getattr(coordinator, "ems_shadow", None)
    tariffs_ok = not facts.blocked_unconfirmed_tariffs

    def build(
        component: str, permit: bool, owner: str, written_at: Any, result: Any
    ) -> DeviceFacts:
        return DeviceFacts(
            component=component,
            mode=facts.mode,
            permit=permit,
            owner=owner,
            lp_plan_exists=facts.lp_plan_exists,
            lp_recovering=facts.lp_recovering,
            lp_recovery_timed_out=facts.lp_recovery_timed_out,
            recovery_cause=facts.recovery_cause,
            tariffs_confirmed=tariffs_ok if component == COMPONENT_BATTERY else True,
            last_code=_last_code(result),
            written=written_at is not None,
            shadow_gate=component == COMPONENT_EV and not ev_write_allowed(options),
        )

    entries: list[tuple[str, DeviceFacts, Any, str]] = []
    battery_owner = getattr(getattr(coordinator, "battery_owner", None), "state", None)
    last = getattr(coordinator, "_last_control_write", None)
    entries.append(
        (
            COMPONENT_BATTERY,
            build(
                COMPONENT_BATTERY,
                facts.execution_enabled and not facts.dry_run,
                battery_owner if isinstance(battery_owner, str) else "unknown",
                last,
                None,
            ),
            last,
            COMPONENT_BATTERY,
        )
    )
    ev = getattr(runner, "ev_write", None)
    entries.append(
        (
            COMPONENT_EV,
            build(
                COMPONENT_EV,
                facts.ev_control_enabled,
                battery_owner if isinstance(battery_owner, str) else "automatic",
                getattr(ev, "written_at", None),
                getattr(ev, "last_result", None),
            ),
            getattr(ev, "written_at", None),
            COMPONENT_EV,
        )
    )
    boiler = getattr(runner, "boiler_write", None)
    entries.append(
        (
            COMPONENT_BOILER,
            build(
                COMPONENT_BOILER,
                facts.boiler_control_enabled,
                "automatic",
                getattr(boiler, "last_written_at", None),
                getattr(boiler, "last_result", None),
            ),
            getattr(boiler, "last_written_at", None),
            COMPONENT_BOILER,
        )
    )
    units = getattr(runner, "airco_units", None)
    units = units if isinstance(units, dict) else {}
    for index, device in enumerate(read_airco_devices(options) or [None], start=1):
        state = units.get(device)
        written_at = getattr(state, "last_written_at", None)
        entries.append(
            (
                f"{COMPONENT_AIRCO}_{index}",
                build(
                    COMPONENT_AIRCO,
                    facts.airco_control_enabled,
                    "automatic",
                    written_at,
                    getattr(state, "last_result", None),
                ),
                written_at,
                device or f"{COMPONENT_AIRCO}_{index}",
            )
        )
    entries.append(
        (
            COMPONENT_PV,
            build(
                COMPONENT_PV,
                _flag(options, CONF_PERMIT_PV_CURTAIL, False),
                battery_owner if isinstance(battery_owner, str) else "unknown",
                None,
                None,
            ),
            None,
            COMPONENT_PV,
        )
    )
    return entries


def _boiler_ownership(coordinator: Any) -> dict[str, Any]:
    """Return who owns the boiler setpoint and the state of its last write.

    ``owner`` is ``external`` while the yield window is in the future, else
    ``ems``. Read-only; never raises and falls back to the defaults.
    """
    out: dict[str, Any] = {
        "owner": "ems",
        "yield_until": None,
        "last_status": None,
        "last_reason": None,
    }
    try:
        runner = getattr(coordinator, "ems_shadow", None)
        until = getattr(getattr(runner, "boiler_ownership", None), "yield_until", None)
        if isinstance(until, datetime):
            out["yield_until"] = _iso(until)
            if until > dt_util.utcnow():
                out["owner"] = "external"
        last = getattr(getattr(runner, "boiler_write", None), "last_result", None)
        status = getattr(last, "status", None)
        reason = getattr(last, "detail", None)
        out["last_status"] = status if isinstance(status, str) else None
        out["last_reason"] = reason if isinstance(reason, str) else None
    except Exception:
        pass
    return out


def device_report(
    coordinator: Any, texts: dict[str, str] | None = None
) -> dict[str, dict[str, Any]]:
    """Return per device kind the blocker, the last write and the permission.

    Keys: ``battery``, ``ev``, ``boiler``, ``airco_1`` (one per air conditioner)
    and ``pv``. ``last_verified`` is the write time when the actuator ledger holds
    a read-back for that device, else None. Never raises.
    """
    texts = texts or {}
    try:
        facts = build_facts(coordinator)
        ledger = getattr(coordinator, "actuator_ledger", None)
        out: dict[str, dict[str, Any]] = {}
        for key, device, written_at, ledger_key in _device_entries(coordinator, facts):
            blocker = device_blocker(device)
            result = None if ledger is None else ledger.last(ledger_key)
            out[key] = {
                "blocker_code": NO_BLOCKER if blocker is None else blocker.code,
                "blocker_text": (
                    ""
                    if blocker is None
                    else _fill(
                        texts.get(text_key(blocker.reason_key), blocker.reason_key),
                        blocker,
                    )
                ),
                "next_step": (
                    ""
                    if blocker is None
                    else texts.get(text_key(blocker.step_key), blocker.step_key)
                ),
                "last_write": _iso(written_at),
                "last_verified": (
                    _iso(written_at)
                    if getattr(result, "verified", False) is True
                    else None
                ),
                "mode": device.mode,
                "permit": device.permit,
            }
            if key == COMPONENT_BOILER:
                out[key]["ownership"] = _boiler_ownership(coordinator)
        return out
    except Exception:
        return {}
