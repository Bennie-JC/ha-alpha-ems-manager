"""Generic EV charger adapter behind the four write gates (opt-in, default off).

Home Assistant adapter, kept outside the pure ``ems/`` core. It actuates the
configured charger entities (a switch, a current or power number, a mode select)
through a fixed service table: ``switch`` turn on/off, ``number`` set value and
``select`` select option. The service domain must equal the entity domain, else
the action is refused before any call. The control style comes from
:func:`choose_control` (current, power or switch only).

Nothing is sent unless ALL of these hold:

* the release constant ``EV_CONTROL_EXECUTION_AVAILABLE`` is true (shipped false);
* the option ``ev_control_enabled`` is true (default false);
* the control mode is ``active``;
* the battery owner is ``automatic`` (an unknown owner state does not block).

In addition: a reported conflict is never written over, the min-on and min-off
times hold, a value is written only when it differs from the last written one,
an external change of the charger yields for ``EV_YIELD_FOR`` (4 h) and an
unreadable read-back fails closed. A failing or timed-out call is logged,
recorded, never retried and never raised out of the cycle.

The last written state is kept in memory only. After a restart the first intent
is written once more at most. This module holds the single service call site of
the generic path (``_call_service``); the legacy brand path stays in
``easee_write.py``.
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .const import (
    BATTERY_OWNER_AUTOMATIC,
    CONF_EV_CONTROL_ENABLED,
    CONF_EV_MAX_CURRENT_A,
    CONF_EV_POWER_MAX_W,
    CONTROL_MODE_ACTIVE,
    DEFAULT_EV_MAX_CURRENT_A,
    DEFAULT_EV_POWER_MAX_W,
    EV_CONTROL_EXECUTION_AVAILABLE,
    EV_WRITE_REFUSED_OWNER_NOT_AUTOMATIC,
)
from .ems.ev.capabilities import (
    ChargerCapabilities,
    choose_control,
    derive_capabilities,
)
from .ems.ev.const import (
    CONF_EV_CHARGE_SWITCH_ENTITY,
    CONF_EV_CURRENT_NUMBER_ENTITY,
    CONF_EV_MODE_SELECT_ENTITY,
    CONF_EV_POWER_NUMBER_ENTITY,
    CONFLICT_NONE,
    CONTROL_CURRENT,
    CONTROL_NONE,
    CONTROL_POWER,
    CONTROL_SWITCH_ONLY,
    DEFAULT_MIN_OFF_S,
    DEFAULT_MIN_ON_S,
)
from .ems.execution.ev import EvIntent
from .ems.execution.ownership import Decision, OwnershipState, decide
from .own_context import OwnContextRegistry

_LOGGER = logging.getLogger(__name__)

#: Seconds a single service call may take.
WRITE_TIMEOUT_S = 10

SKIPPED = "skipped"
INVALID = "invalid"
UNCHANGED = "unchanged"
WRITTEN = "written"
FAILED = "failed"
TIMEOUT = "timeout"

#: How long the EMS leaves the charger alone after an external change.
EV_YIELD_FOR = timedelta(hours=4)

#: Option keys of the select option names that start and stop charging.
CONF_EV_SELECT_ON_OPTION = "ev_mode_select_on_option"
CONF_EV_SELECT_OFF_OPTION = "ev_mode_select_off_option"

#: action -> (entity domain, service, payload key for the value or None).
_SERVICES: dict[str, tuple[str, str, str | None]] = {
    "turn_on": ("switch", "turn_on", None),
    "turn_off": ("switch", "turn_off", None),
    "set_value": ("number", "set_value", "value"),
    "select_option": ("select", "select_option", "option"),
}

#: Read-back tolerance per control style (A, W, on/off flag).
_TOLERANCE = {CONTROL_CURRENT: 0.5, CONTROL_POWER: 50.0, CONTROL_SWITCH_ONLY: 0.5}


@dataclass(frozen=True)
class EvWriteResult:
    """What one call of :func:`async_write_ev` did."""

    status: str
    detail: str | None = None
    payloads: tuple[dict[str, Any], ...] = ()


@dataclass
class EvAdapterState:
    """The last written value and start/stop; owned by the runner, in memory."""

    #: Last written limit (A or W), ``None`` when none yet.
    last_value: float | None = None
    #: Last commanded charging state, ``None`` when none yet.
    last_on: bool | None = None
    written_at: datetime | None = None
    last_result: EvWriteResult | None = None
    ownership: OwnershipState = field(default_factory=OwnershipState)

    def own_last_write(self) -> tuple[bool, datetime] | None:
        """``(commanded charging, when)`` for the conflict check, or ``None``."""
        if self.last_on is None or self.written_at is None:
            return None
        return self.last_on, self.written_at


def ev_capabilities(options: Any) -> ChargerCapabilities:
    """The charger capabilities derived from the configured entities."""
    current = _entity(options, CONF_EV_CURRENT_NUMBER_ENTITY)
    power = _entity(options, CONF_EV_POWER_NUMBER_ENTITY)
    try:
        phases = int(options.get("ev_phases", 1))
    except (TypeError, ValueError):
        phases = 1
    return derive_capabilities(
        switch=_entity(options, CONF_EV_CHARGE_SWITCH_ENTITY),
        number=current or power,
        number_unit="A" if current else "W",
        select=_entity(options, CONF_EV_MODE_SELECT_ENTITY),
        phases=phases,
    )


def _entity(options: Any, key: str) -> str | None:
    value = options.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _result(state: EvAdapterState, result: EvWriteResult) -> EvWriteResult:
    state.last_result = result
    return result


def _plan_actions(
    control: str, intent: EvIntent, options: Any, state: EvAdapterState
) -> tuple[list[tuple[str, str, Any]], float | None, bool] | str:
    """The ``(action, entity, value)`` steps, the value to remember and on/off.

    Returns an error code instead when the intent or the options are unusable.
    """
    switch = _entity(options, CONF_EV_CHARGE_SWITCH_ENTITY)
    select = _entity(options, CONF_EV_MODE_SELECT_ENTITY)
    on = bool(intent.on)
    value: float | None = None
    steps: list[tuple[str, str, Any]] = []
    if control in (CONTROL_CURRENT, CONTROL_POWER):
        if control == CONTROL_CURRENT:
            entity = _entity(options, CONF_EV_CURRENT_NUMBER_ENTITY)
            raw, ceiling = (
                intent.limit_a,
                options.get(CONF_EV_MAX_CURRENT_A, DEFAULT_EV_MAX_CURRENT_A),
            )
        else:
            entity = _entity(options, CONF_EV_POWER_NUMBER_ENTITY)
            raw, ceiling = (
                intent.limit_w,
                options.get(CONF_EV_POWER_MAX_W, DEFAULT_EV_POWER_MAX_W),
            )
        try:
            ceiling = float(ceiling)
            raw = float(raw) if on else 0.0
        except (TypeError, ValueError):
            return "bad_limit"
        if not math.isfinite(raw) or raw < 0 or not math.isfinite(ceiling):
            return "bad_limit"
        if ceiling <= 0:
            return "bad_limit"
        value = round(min(raw, ceiling), 1)
        if entity is None:
            return "no_entity"
        if on:
            steps.append(("set_value", entity, value))
            if switch and state.last_on is not True:
                steps.append(("turn_on", switch, None))
        elif switch:
            steps.append(("turn_off", switch, None))
        else:
            steps.append(("set_value", entity, 0.0))
            value = 0.0
    elif control == CONTROL_SWITCH_ONLY:
        if switch:
            steps.append(("turn_on" if on else "turn_off", switch, None))
        elif select:
            option = options.get(
                CONF_EV_SELECT_ON_OPTION if on else CONF_EV_SELECT_OFF_OPTION
            )
            if not isinstance(option, str) or not option.strip():
                return "no_select_option"
            steps.append(("select_option", select, option.strip()))
        else:
            return "no_entity"
    else:
        return "no_control"
    return steps, value, on


def _unchanged(state: EvAdapterState, value: float | None, on: bool) -> bool:
    return state.last_on is on and (value is None or state.last_value == value)


def _read_state(hass: Any, entity_id: str | None) -> str | None:
    if entity_id is None:
        return None
    state = hass.states.get(entity_id)
    raw = getattr(state, "state", None)
    if not isinstance(raw, str) or raw in ("unknown", "unavailable", ""):
        return None
    return raw


def _read_back(hass: Any, control: str, options: Any) -> float | None:
    """The charger's present value (A, W or 1/0 for on/off); ``None`` if unreadable."""
    if control == CONTROL_SWITCH_ONLY:
        raw = _read_state(hass, _entity(options, CONF_EV_CHARGE_SWITCH_ENTITY))
        if raw not in ("on", "off"):
            return None
        return 1.0 if raw == "on" else 0.0
    key = (
        CONF_EV_CURRENT_NUMBER_ENTITY
        if control == CONTROL_CURRENT
        else CONF_EV_POWER_NUMBER_ENTITY
    )
    raw = _read_state(hass, _entity(options, key))
    try:
        value = float(raw) if raw is not None else None
    except ValueError:
        return None
    return value if value is not None and math.isfinite(value) else None


async def _call_service(
    hass: Any, domain: str, service: str, data: dict[str, Any], extra: dict[str, Any]
) -> None:
    """The single service call site of the generic EV path."""
    async with asyncio.timeout(WRITE_TIMEOUT_S):
        await hass.services.async_call(domain, service, data, blocking=True, **extra)


async def async_write_ev(
    hass: Any,
    caps: ChargerCapabilities,
    intent: EvIntent | None,
    state: EvAdapterState,
    *,
    options: Any,
    control_mode: str,
    now: datetime,
    context_registry: OwnContextRegistry | None = None,
    owner_state: str | None = None,
    conflict: str | None = None,
    min_on_s: float = DEFAULT_MIN_ON_S,
    min_off_s: float = DEFAULT_MIN_OFF_S,
) -> EvWriteResult:
    """Send ``intent`` to the configured charger entities when every gate allows."""
    if (
        not EV_CONTROL_EXECUTION_AVAILABLE
        or not options.get(CONF_EV_CONTROL_ENABLED, False)
        or control_mode != CONTROL_MODE_ACTIVE
    ):
        return _result(state, EvWriteResult(SKIPPED, "gate_closed"))
    if owner_state is not None and owner_state != BATTERY_OWNER_AUTOMATIC:
        return _result(
            state, EvWriteResult(SKIPPED, EV_WRITE_REFUSED_OWNER_NOT_AUTOMATIC)
        )
    if intent is None:
        return _result(state, EvWriteResult(INVALID, "no_intent"))
    control = choose_control(caps)
    if control == CONTROL_NONE:
        return _result(state, EvWriteResult(INVALID, "no_control"))
    plan = _plan_actions(control, intent, options, state)
    if isinstance(plan, str):
        return _result(state, EvWriteResult(INVALID, plan))
    steps, value, on = plan
    for action, entity_id, _ in steps:
        spec = _SERVICES.get(action)
        if spec is None or entity_id.partition(".")[0] != spec[0]:
            return _result(state, EvWriteResult(INVALID, "wrong_domain"))
    if conflict is not None and conflict != CONFLICT_NONE:
        return _result(state, EvWriteResult(SKIPPED, f"conflict_{conflict}"))
    if _unchanged(state, value, on):
        return _result(state, EvWriteResult(UNCHANGED))
    if state.last_on is None and not on:
        return _result(state, EvWriteResult(UNCHANGED, "never_written"))
    if (
        state.last_on is not None
        and state.written_at is not None
        and (state.last_on is not on)
    ):
        age = (now - state.written_at).total_seconds()
        if state.last_on and age < min_on_s:
            return _result(state, EvWriteResult(SKIPPED, "min_on"))
        if not state.last_on and age < min_off_s:
            return _result(state, EvWriteResult(SKIPPED, "min_off"))
    written = state.last_value
    if control == CONTROL_SWITCH_ONLY and state.last_on is not None:
        written = 1.0 if state.last_on else 0.0
    read = None
    if written is not None and state.ownership.yield_until is None:
        read = _read_back(hass, control, options)
        if read is None:
            return _result(state, EvWriteResult(SKIPPED, "read_failed"))
    decision, state.ownership = decide(
        state.ownership, written, read, now, EV_YIELD_FOR, tolerance=_TOLERANCE[control]
    )
    if decision is Decision.YIELD:
        return _result(state, EvWriteResult(SKIPPED, "yield_external"))
    payloads: list[dict[str, Any]] = []
    for action, entity_id, val in steps:
        domain, service, key = _SERVICES[action]
        data: dict[str, Any] = {"entity_id": entity_id}
        if key is not None:
            data[key] = val
        payloads.append(data)
        extra: dict[str, Any] = (
            {}
            if context_registry is None
            else {"context": context_registry.new_context()}
        )
        try:
            await _call_service(hass, domain, service, data, extra)
        except TimeoutError:
            _LOGGER.warning("EV charger write %s on %s timed out", service, entity_id)
            return _result(state, EvWriteResult(TIMEOUT, "timeout", tuple(payloads)))
        except Exception as err:  # never raise out of the cycle
            _LOGGER.warning(
                "EV charger write %s on %s failed: %s",
                service,
                entity_id,
                type(err).__name__,
            )
            return _result(
                state, EvWriteResult(FAILED, type(err).__name__, tuple(payloads))
            )
    if value is not None:
        state.last_value = value
    state.last_on = on
    state.written_at = now
    return _result(state, EvWriteResult(WRITTEN, None, tuple(payloads)))
