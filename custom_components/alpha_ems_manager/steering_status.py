"""Steering status: facts from the coordinator, blockers with translated text.

One place builds :class:`SteeringFacts` from the coordinator and the entry options,
so the sensor and diagnostics read the same facts. It only reads: no gate, mode or
option is changed here. The battery's mode/enabled ordering is not re-derived; the
facts are handed to the pure model in ``ems.status.steering_blockers``.

Everything here is total: a coordinator without data yields the facts of a
coordinator that is not steering, never an exception.
"""

from __future__ import annotations

from typing import Any

from .const import (
    BATTERY_OWNER_AUTOMATIC,
    CONF_AIRCO_CONTROL_ENABLED,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_EV_CONTROL_ENABLED,
    CONTROL_MODE_OFF,
    DEFAULT_AIRCO_CONTROL_ENABLED,
    DEFAULT_BOILER_CONTROL_ENABLED,
    DEFAULT_EV_CONTROL_ENABLED,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_CURTAIL,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
)
from .ems.outage.validation_gate import required_shadow_days, shadow_day_count
from .ems.status.steering_blockers import (
    Blocker,
    SteeringFacts,
    primary,
    steering_blockers,
)
from .ems_bridge import entry_options
from .ems_runner import BLOCKED_UNCONFIRMED_TARIFFS

_COMMAND_ACTIONS = (
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_CURTAIL,
)
#: State shown when nothing blocks steering.
STATE_STEERING = "steering"
#: Every code the sensor can show, for the enum options and their translations.
#: A test checks that the model can only produce codes from this list.
ALL_CODES = (
    "battery.tariffs_unconfirmed",
    "battery.not_planned",
    "battery.recovering",
    "battery.execution_unavailable",
    "battery.mode_not_active",
    "battery.execution_not_enabled",
    "battery.dry_run",
    "battery.owner_not_automatic",
    "battery.action_not_executable",
    "ev.not_planned",
    "ev.recovering",
    "ev.execution_unavailable",
    "ev.mode_not_active",
    "ev.control_disabled",
    "ev.owner_not_automatic",
    "boiler.not_planned",
    "boiler.recovering",
    "boiler.execution_unavailable",
    "boiler.control_disabled",
    "airco.not_planned",
    "airco.recovering",
    "airco.execution_unavailable",
    "airco.control_disabled",
    "outage.shadow_forced",
    "outage.no_shadow_export",
    "outage.simulation_not_approved",
    "outage.shadow_period",
)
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
    from .sensor import _economic_action_value

    return _economic_action_value(coordinator) in _COMMAND_ACTIONS


def _flag(options: dict[str, Any], key: str, default: bool) -> bool:
    return options.get(key, default) is True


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
        return SteeringFacts(
            mode=getattr(coordinator, "control_mode", CONTROL_MODE_OFF),
            execution_enabled=getattr(config, "control_execution_enabled", False)
            is True,
            dry_run=getattr(config, "dry_run", True) is not False,
            lp_plan_exists=plan is not None,
            lp_recovering=getattr(
                getattr(coordinator, "ems_live", None), "own_mode_active", False
            )
            is True
            and getattr(getattr(coordinator, "ems_live", None), "reason", None)
            in ("lp_recovering", "lp_gate_pending"),
            blocked_unconfirmed_tariffs=getattr(
                getattr(coordinator, "ems_live", None), "blocked_reason", None
            )
            == BLOCKED_UNCONFIRMED_TARIFFS,
            battery_owner_automatic=owner == BATTERY_OWNER_AUTOMATIC,
            battery_action_executable=plan is not None
            and _executable_action(coordinator),
            ev_control_enabled=_flag(
                options, CONF_EV_CONTROL_ENABLED, DEFAULT_EV_CONTROL_ENABLED
            ),
            # The EV has no ownership state of its own; only the mode and the
            # option gate it, so this fact is not a blocker.
            ev_owner_automatic=True,
            boiler_control_enabled=_flag(
                options, CONF_BOILER_CONTROL_ENABLED, DEFAULT_BOILER_CONTROL_ENABLED
            ),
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
    items = [
        {
            "code": b.code,
            "component": b.component,
            "reason": _fill(texts.get(text_key(b.reason_key), b.reason_key), b),
            "step": texts.get(text_key(b.step_key), b.step_key),
        }
        for b in blockers
    ]
    return {"state": state_for(blockers), "blockers": items}
