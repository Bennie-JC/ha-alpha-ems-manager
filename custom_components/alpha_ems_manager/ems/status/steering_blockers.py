"""Steering blockers (pure): ordered reasons control is not steering.

No Home Assistant imports. From a plain snapshot of facts this returns, per
component, the blockers that currently keep control from steering, deepest cause
first. It only reads: no gate or safety rule is changed here. Release gates are
read from the constants in ``const`` and never copied.

``reason_key`` and ``step_key`` are translation keys. A step that cannot be taken
in this release uses :data:`STEP_NOT_AVAILABLE`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ...const import (
    CONTROL_EXECUTION_AVAILABLE,
    CONTROL_MODE_ACTIVE,
    REFUSE_EXECUTION_NOT_ENABLED,
    REFUSE_EXECUTION_UNAVAILABLE,
    REFUSE_MODE_NOT_ACTIVE,
    REFUSE_OWNER_NOT_AUTOMATIC,
)

COMPONENT_BATTERY = "battery"
COMPONENT_EV = "ev"
COMPONENT_BOILER = "boiler"
COMPONENT_AIRCO = "airco"
#: A device kind of the per-device attributes; not a steering-status component.
COMPONENT_PV = "pv"
COMPONENT_OUTAGE = "outage"
COMPONENTS = (
    COMPONENT_BATTERY,
    COMPONENT_EV,
    COMPONENT_BOILER,
    COMPONENT_AIRCO,
    COMPONENT_OUTAGE,
)

SEVERITY_BLOCKING = "blocking"
SEVERITY_INFO = "info"
#: Codes that only say a device is off by option or in an approval track, or that
#: the plan step needs no command. They are not a fault of a quiet plan.
_INFO_NAMES = frozenset(
    {
        "action_not_executable",
        "control_disabled",
        "shadow",
        "shadow_forced",
        "no_shadow_export",
        "simulation_not_approved",
        "shadow_period",
    }
)

_PREFIX = "steering.blocker."
STEP_NOT_AVAILABLE = "steering.step.not_available_in_release"

# Codes that reuse a refusal code from ``safety`` end in that constant.
BLOCKER_NOT_PLANNED = "not_planned"
BLOCKER_RECOVERING = "recovering"
#: The normal start check after a restart (battery only); not a recovery.
BLOCKER_STARTUP_CHECK = "startup_check"
#: The reserve recovery expired; takes precedence over ``recovering``.
BLOCKER_RECOVERY_TIMED_OUT = "recovery_timed_out"
BLOCKER_TARIFFS_UNCONFIRMED = "tariffs_unconfirmed"
BLOCKER_RELEASE_GATE = REFUSE_EXECUTION_UNAVAILABLE
BLOCKER_MODE_NOT_ACTIVE = REFUSE_MODE_NOT_ACTIVE
BLOCKER_EXECUTION_NOT_ENABLED = REFUSE_EXECUTION_NOT_ENABLED
BLOCKER_DRY_RUN = "dry_run"
BLOCKER_OWNER_NOT_AUTOMATIC = REFUSE_OWNER_NOT_AUTOMATIC
BLOCKER_ACTION_NOT_EXECUTABLE = "action_not_executable"
#: ``battery_start_refusal`` value with its own text (the dead-man refusal).
START_REFUSED_DEADMAN_NOT_SHORT = "deadman_not_short"
#: The plan row asks for a command but the start branch refused it (#4807).
BLOCKER_START_REFUSED = "start_refused"
BLOCKER_CONTROL_DISABLED = "control_disabled"
BLOCKER_SHADOW_FORCED = "shadow_forced"
#: EV only: permitted and Live, but ``ev_control_stage`` is not ``live``.
BLOCKER_SHADOW = "shadow"
BLOCKER_NO_SHADOW_EXPORT = "no_shadow_export"
BLOCKER_NOT_APPROVED = "simulation_not_approved"
BLOCKER_SHADOW_PERIOD = "shadow_period"

# Unified permission codes (see ``execution.permission``). Constants only: they
# are not produced by ``steering_blockers()``.
BLOCKER_MODE_OFF = "mode_off"
BLOCKER_MODE_TRIAL = "mode_trial"
BLOCKER_NOT_PERMITTED = "not_permitted"
BLOCKER_FOREIGN_DISPATCH = "foreign_dispatch"
BLOCKER_CAPABILITY_UNKNOWN = "capability_unknown"
BLOCKER_CAPABILITY_NOT_AVAILABLE = "capability_not_available"
BLOCKER_CONFLICT = "conflict"
BLOCKER_COOLDOWN = "cooldown"
BLOCKER_VERIFY_FAILED = "verify_failed"
#: Permitted, active and planned, but no command has been sent yet.
BLOCKER_NOT_WRITTEN = "not_written"
BLOCKER_SAFETY_PREFIX = "safety_"


@dataclass(frozen=True)
class SteeringFacts:
    """Plain snapshot of what the steering decision depends on."""

    mode: str = "off"
    execution_enabled: bool = False
    dry_run: bool = True
    lp_plan_exists: bool = False
    lp_recovering: bool = False
    #: The first-action gate is pending right after a valid-marker restart.
    lp_startup_check: bool = False
    #: The recovery expired (fallback reason ``recovery_timeout``).
    lp_recovery_timed_out: bool = False
    #: Cause of the expired recovery as text placeholders (``ok_solves``,
    #: ``reloads``, ``last_failure``); empty when any of them is unknown.
    recovery_cause: tuple[tuple[str, int | str], ...] = ()
    #: Trading is blocked because the tariffs are unconfirmed (own mode).
    blocked_unconfirmed_tariffs: bool = False
    battery_owner_automatic: bool = False
    battery_action_executable: bool = False
    #: Why the newest start of the open quarter was refused while the plan row
    #: asks for a command (for example ``deadman_not_short``); ``None`` otherwise.
    battery_start_refusal: str | None = None
    ev_control_enabled: bool = False
    ev_owner_automatic: bool = False
    #: The EV shadow gate is closed (``ev_control_stage`` is not ``live``).
    ev_shadow_gate: bool = False
    boiler_control_enabled: bool = False
    airco_control_enabled: bool = False
    outage_shadow_export_present: bool = False
    outage_simulation_approved: bool = False
    outage_shadow_forced: bool = False
    #: Distinct shadow days recorded and the number the gate requires; a
    #: required count of 0 means "not known" and raises no shadow-period blocker.
    outage_shadow_days: int = 0
    outage_required_days: int = 0


@dataclass(frozen=True)
class Blocker:
    """One reason a component is not steered, with the step that lifts it."""

    code: str
    component: str
    reason_key: str
    step_key: str
    #: Values for the ``{name}`` placeholders in the reason text.
    params: tuple[tuple[str, int | str], ...] = ()
    #: ``blocking`` counts for the state and the count; ``info`` is shown only.
    severity: str = SEVERITY_BLOCKING


def _b(component: str, name: str, step: str | None = None) -> Blocker:
    base = f"{_PREFIX}{component}.{name}"
    return Blocker(
        code=f"{component}.{name}",
        component=component,
        reason_key=base,
        step_key=step if step is not None else f"steering.step.{component}.{name}",
        severity=SEVERITY_INFO if name in _INFO_NAMES else SEVERITY_BLOCKING,
    )


def timed_out_blocker(
    component: str, cause: tuple[tuple[str, int | str], ...] = ()
) -> Blocker:
    """Return the expired-recovery blocker; it names the cause when it is known.

    Without a complete cause the generic text is kept, so it is never blank.
    """
    blocker = _b(component, BLOCKER_RECOVERY_TIMED_OUT)
    if not cause:
        return blocker
    return replace(blocker, reason_key=f"{blocker.reason_key}_cause", params=cause)


def _not_available(component: str, name: str) -> Blocker:
    return _b(component, name, STEP_NOT_AVAILABLE)


def _battery(f: SteeringFacts) -> list[Blocker]:
    out: list[Blocker] = []
    if f.blocked_unconfirmed_tariffs:
        # The block, not the missing plan view, is the cause.
        out.append(_b(COMPONENT_BATTERY, BLOCKER_TARIFFS_UNCONFIRMED))
    elif f.lp_recovery_timed_out:
        out.append(timed_out_blocker(COMPONENT_BATTERY, f.recovery_cause))
    elif f.lp_startup_check:
        out.append(_b(COMPONENT_BATTERY, BLOCKER_STARTUP_CHECK))
    elif f.lp_recovering:
        out.append(_b(COMPONENT_BATTERY, BLOCKER_RECOVERING))
    elif not f.lp_plan_exists:
        out.append(_b(COMPONENT_BATTERY, BLOCKER_NOT_PLANNED))
    if not CONTROL_EXECUTION_AVAILABLE:
        out.append(_not_available(COMPONENT_BATTERY, BLOCKER_RELEASE_GATE))
    if f.mode != CONTROL_MODE_ACTIVE:
        out.append(_b(COMPONENT_BATTERY, BLOCKER_MODE_NOT_ACTIVE))
    if not f.execution_enabled:
        out.append(_b(COMPONENT_BATTERY, BLOCKER_EXECUTION_NOT_ENABLED))
    if f.dry_run:
        out.append(_b(COMPONENT_BATTERY, BLOCKER_DRY_RUN))
    if not f.battery_owner_automatic:
        out.append(_b(COMPONENT_BATTERY, BLOCKER_OWNER_NOT_AUTOMATIC))
    if not f.battery_action_executable:
        if f.battery_start_refusal:
            blocker = _b(COMPONENT_BATTERY, BLOCKER_START_REFUSED)
            if f.battery_start_refusal == START_REFUSED_DEADMAN_NOT_SHORT:
                # Own text that names the unconfirmed short dead-man timer.
                blocker = replace(blocker, reason_key=f"{blocker.reason_key}_deadman")
            out.append(replace(blocker, params=(("refusal", f.battery_start_refusal),)))
        else:
            out.append(_b(COMPONENT_BATTERY, BLOCKER_ACTION_NOT_EXECUTABLE))
    return out


def _ev(f: SteeringFacts) -> list[Blocker]:
    out: list[Blocker] = []
    if f.lp_recovery_timed_out:
        out.append(timed_out_blocker(COMPONENT_EV, f.recovery_cause))
    elif f.lp_recovering:
        out.append(_b(COMPONENT_EV, BLOCKER_RECOVERING))
    elif not f.lp_plan_exists:
        out.append(_b(COMPONENT_EV, BLOCKER_NOT_PLANNED))
    if f.mode != CONTROL_MODE_ACTIVE:
        out.append(_b(COMPONENT_EV, BLOCKER_MODE_NOT_ACTIVE))
    if not f.ev_control_enabled:
        out.append(_b(COMPONENT_EV, BLOCKER_CONTROL_DISABLED))
    if not f.ev_owner_automatic:
        out.append(_b(COMPONENT_EV, BLOCKER_OWNER_NOT_AUTOMATIC))
    if f.ev_shadow_gate and f.ev_control_enabled:
        out.append(_b(COMPONENT_EV, BLOCKER_SHADOW))
    return out


def _simple(component: str, enabled: bool, f: SteeringFacts) -> list[Blocker]:
    out: list[Blocker] = []
    if f.lp_recovery_timed_out:
        out.append(timed_out_blocker(component, f.recovery_cause))
    elif f.lp_recovering:
        out.append(_b(component, BLOCKER_RECOVERING))
    elif not f.lp_plan_exists:
        out.append(_b(component, BLOCKER_NOT_PLANNED))
    if not enabled:
        out.append(_b(component, BLOCKER_CONTROL_DISABLED))
    return out


def _outage(f: SteeringFacts) -> list[Blocker]:
    out: list[Blocker] = []
    if f.outage_shadow_forced:
        out.append(_b(COMPONENT_OUTAGE, BLOCKER_SHADOW_FORCED))
    if not f.outage_shadow_export_present:
        out.append(_b(COMPONENT_OUTAGE, BLOCKER_NO_SHADOW_EXPORT))
    if not f.outage_simulation_approved:
        out.append(_b(COMPONENT_OUTAGE, BLOCKER_NOT_APPROVED))
    if f.outage_required_days > 0 and f.outage_shadow_days < f.outage_required_days:
        out.append(
            replace(
                _b(COMPONENT_OUTAGE, BLOCKER_SHADOW_PERIOD),
                params=(
                    ("days", max(f.outage_shadow_days, 0)),
                    ("required", f.outage_required_days),
                ),
            )
        )
    return out


def steering_blockers(facts: SteeringFacts) -> tuple[Blocker, ...]:
    """Return every blocker, grouped per component, deepest cause first."""
    return tuple(
        _battery(facts)
        + _ev(facts)
        + _simple(COMPONENT_BOILER, facts.boiler_control_enabled, facts)
        + _simple(COMPONENT_AIRCO, facts.airco_control_enabled, facts)
        + _outage(facts)
    )


def primary(blockers: tuple[Blocker, ...]) -> Blocker | None:
    """Return the deepest blocking blocker, or None when nothing blocks."""
    real = blocking(blockers)
    return real[0] if real else None


def blocking(blockers: tuple[Blocker, ...]) -> tuple[Blocker, ...]:
    """Return only the blockers that really keep control from steering."""
    return tuple(b for b in blockers if b.severity == SEVERITY_BLOCKING)


def informational(blockers: tuple[Blocker, ...]) -> tuple[Blocker, ...]:
    """Return the items that are shown but do not count as a blocker."""
    return tuple(b for b in blockers if b.severity == SEVERITY_INFO)
