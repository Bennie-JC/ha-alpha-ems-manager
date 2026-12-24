"""Generic EV charger adapter behind the four write gates (opt-in, default off).

Home Assistant adapter, kept outside the pure ``ems/`` core. It actuates the
configured charger entities (a switch, a current or power number, a mode select)
through a fixed service table: ``switch`` turn on/off, ``number`` set value and
``select`` select option. The service domain must equal the entity domain, else
the action is refused before any call. The control style comes from
:func:`choose_control` (current, power or switch only).

Writes run through the shared actuation layer (``ems/execution/actuator.py``):
:func:`ev_permission` (``decide_permission``) gates, :class:`ChargerActuator`
applies the planned commands, reads the charger back and, on a mismatch, retries
once and then falls back with ``verify_failed``. :func:`async_actuate` is also
used by ``easee_write.py``, which only builds the Easee command and keeps its own
service call site.

Nothing is sent unless ALL of these hold:

* the option ``ev_control_enabled`` is true (default false);
* the control mode is ``active``;
* the battery owner is ``automatic`` (an unknown owner state does not block).

In addition: a reported conflict is never written over, the min-on and min-off
times hold, a value is written only when it differs from the last written one,
an external change of the charger yields for ``EV_YIELD_FOR`` (4 h) and an
unreadable read-back fails closed. A failing or timed-out call is logged,
recorded and never raised out of the cycle; a write the read-back does not confirm
is retried once, then recorded as ``fallback`` and not remembered as written.

The last written state is kept in memory only. After a restart the first intent
is written once more at most. This module holds the single service call site of
the generic path (``_call_service``); the legacy brand path stays in
``easee_write.py``.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .const import (
    CONF_EV_CONTROL_ENABLED,
    CONF_EV_CONTROL_STAGE,
    CONF_EV_MAX_CURRENT_A,
    CONF_EV_POWER_MAX_W,
    CONF_PERMIT_EV,
    CONTROL_MODE_SHADOW,
    DEFAULT_EV_MAX_CURRENT_A,
    DEFAULT_EV_POWER_MAX_W,
    EV_CONTROL_STAGE_LIVE,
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
from .ems.execution.actuator import (
    STATUS_DENIED,
    STATUS_FALLBACK,
    STATUS_NOOP,
    STATUS_VERIFIED,
    Capabilities,
    Command,
    WriteResult,
    run_actuation,
)
from .ems.execution.ev import EvIntent
from .ems.execution.ownership import Decision, OwnershipState, decide
from .ems.execution.permission import (
    MODE_TRIAL,
    OWNER_AUTOMATIC,
    Permission,
    PermissionSafety,
    decide_permission,
)
from .log_throttle import ThrottledLogger
from .own_context import OwnContextRegistry

_LOGGER = logging.getLogger(__name__)
# A charger that stays unreachable fails the same write every cycle: log the
# first failure and one summary per throttle window, not every attempt.
_WRITE_LOG = ThrottledLogger(_LOGGER)

#: Seconds a single service call may take.
WRITE_TIMEOUT_S = 10

SKIPPED = "skipped"
INVALID = "invalid"
UNCHANGED = "unchanged"
WRITTEN = "written"
FAILED = "failed"
TIMEOUT = "timeout"
FALLBACK = "fallback"

#: Seconds between the write and its one retry after a read-back mismatch.
RETRY_INTERVAL_S = 5.0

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


def ev_phase_count(options: Any) -> int:
    """The configured ``ev_phases`` as an int (1 when missing or invalid)."""
    try:
        return int(options.get("ev_phases", 1))
    except (TypeError, ValueError):
        return 1


def ev_capabilities(options: Any) -> ChargerCapabilities:
    """The charger capabilities derived from the configured entities."""
    current = _entity(options, CONF_EV_CURRENT_NUMBER_ENTITY)
    power = _entity(options, CONF_EV_POWER_NUMBER_ENTITY)
    phases = ev_phase_count(options)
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


READBACK_OK = "readback_ok"
READBACK_UNAVAILABLE = "readback_unavailable"


def ev_readback_status(limit: tuple[float, float, float] | None) -> str:
    """``readback_ok`` when a per-phase limit was read, else unavailable."""
    return READBACK_OK if limit is not None else READBACK_UNAVAILABLE


def ev_write_allowed(options: Any, readback: str | None = None) -> bool:
    """True only when ``ev_control_stage`` is exactly ``live`` (default shadow).

    A ``readback`` of ``readback_unavailable`` (the charger limit cannot be read
    back, so a write cannot be verified) keeps the gate closed.
    """
    try:
        if readback == READBACK_UNAVAILABLE:
            return False
        return options.get(CONF_EV_CONTROL_STAGE) == EV_CONTROL_STAGE_LIVE
    except Exception:
        return False


def ev_permit(options: Any) -> bool:
    """The EV permit: ``permit_ev`` when present, else legacy ``ev_control_enabled``."""
    try:
        if CONF_PERMIT_EV in options:
            return bool(options.get(CONF_PERMIT_EV))
        return bool(options.get(CONF_EV_CONTROL_ENABLED, False))
    except Exception:
        return False


async def _call_service(
    hass: Any,
    domain: str,
    service: str,
    data: dict[str, Any],
    extra: dict[str, Any],
    *,
    options: Any = None,
) -> None:
    """The single service call site of the generic EV path (shadow gated)."""
    if not ev_write_allowed(options):
        raise PermissionError("ev_shadow")
    async with asyncio.timeout(WRITE_TIMEOUT_S):
        await hass.services.async_call(domain, service, data, blocking=True, **extra)


def ev_permission(
    control_mode: str,
    permit: bool,
    owner_state: str | None,
    *,
    conflict: bool = False,
    cooldown: bool = False,
) -> Permission:
    """Shared permission for an EV write; an unknown owner state does not block."""
    mode = MODE_TRIAL if control_mode == CONTROL_MODE_SHADOW else control_mode
    owner = OWNER_AUTOMATIC if owner_state is None else owner_state
    safety = PermissionSafety(conflict=conflict, cooldown=cooldown)
    return decide_permission(mode, permit, safety, owner)


@dataclass
class ChargerActuator:
    """EV charger behind the shared ``DeviceActuator`` protocol.

    The planned ``commands`` come from a builder (this module for the generic
    entities, ``easee_write`` for the Easee limit). ``call`` performs one command
    and ``read`` returns the charger state; ``observe`` maps that state to the value
    seen per command. ``run_actuation`` runs in a worker thread, so ``apply`` and
    ``read_state`` hand their coroutines back to ``loop`` and wait for them.
    """

    loop: asyncio.AbstractEventLoop
    capabilities_: Capabilities
    commands: Sequence[Command]
    call: Callable[[int, Command], Awaitable[None]]
    read: Callable[[], Awaitable[Any]]
    observe: Callable[[Sequence[Command], Any], Sequence[float]]
    error: Exception | None = None
    fell_back: bool = False

    def capabilities(self) -> Capabilities:
        return self.capabilities_

    def read_state(self) -> Any:
        return asyncio.run_coroutine_threadsafe(self.read(), self.loop).result()

    def plan_commands(self, intent: Any) -> Sequence[Command]:
        return self.commands

    def apply(self, commands: Sequence[Command]) -> None:
        try:
            for index, command in enumerate(commands):
                asyncio.run_coroutine_threadsafe(
                    self.call(index, command), self.loop
                ).result()
        except Exception as err:
            self.error = err
            raise

    def verify(self, commands: Sequence[Command], state: Any) -> Sequence[float]:
        return self.observe(commands, state)

    def fallback(self) -> None:
        # Nothing more is sent: the caller does not remember the value as written,
        # so the next cycle decides again from the charger's own state.
        self.fell_back = True


async def async_actuate(
    actuator: ChargerActuator, intent: Any, permission: Permission, tolerance: float
) -> WriteResult:
    """Run the shared actuation in a worker thread; never raises."""
    return await asyncio.to_thread(
        run_actuation,
        actuator,
        intent,
        permission,
        tolerance=tolerance,
        retry_interval_s=RETRY_INTERVAL_S,
        clock=time.sleep,
    )


def actuation_outcome(
    result: WriteResult, actuator: ChargerActuator
) -> tuple[str, str | None]:
    """The ``(status, detail)`` a module records for one actuation result."""
    if result.status == STATUS_VERIFIED:
        return WRITTEN, None
    if result.status == STATUS_DENIED:
        return SKIPPED, result.reason
    if result.status == STATUS_NOOP:
        return UNCHANGED, result.reason
    err = actuator.error
    if err is not None and not result.wrote:
        if isinstance(err, TimeoutError):
            return TIMEOUT, "timeout"
        return FAILED, type(err).__name__
    if result.status == STATUS_FALLBACK:
        return FALLBACK, result.reason
    return FAILED, result.reason


def _switch_value(raw: str | None) -> float:
    if raw not in ("on", "off"):
        raise ValueError("switch state unreadable")
    return 1.0 if raw == "on" else 0.0


def _entity_states(hass: Any, steps: Sequence[tuple[str, str, Any]]) -> dict[str, Any]:
    return {entity: _read_state(hass, entity) for _, entity, _ in steps}


def _observe(
    steps: Sequence[tuple[str, str, Any]], commands: Sequence[Command], state: Any
) -> list[float]:
    out: list[float] = []
    for (action, entity, val), _ in zip(steps, commands, strict=True):
        raw = state.get(entity)
        if action == "set_value":
            if raw is None:
                raise ValueError("number state unreadable")
            number = float(raw)
            if not math.isfinite(number):
                raise ValueError("number state not finite")
            out.append(number)
        elif action == "select_option":
            out.append(1.0 if raw == val else 0.0)
        else:
            out.append(_switch_value(raw))
    return out


def _commands(steps: Sequence[tuple[str, str, Any]]) -> list[Command]:
    """One command per step; a flag (1 on, 0 off, 1 option selected) or the value."""
    out: list[Command] = []
    for action, entity, val in steps:
        if action == "set_value":
            out.append(Command(entity, float(val)))
        elif action == "turn_off":
            out.append(Command(entity, 0.0))
        else:
            out.append(Command(entity, 1.0))
    return out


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
    if not ev_write_allowed(options):
        return _result(state, EvWriteResult(SKIPPED, "ev_shadow"))
    permit = ev_permit(options)
    denied = ev_permission(control_mode, permit, owner_state)
    if not denied.allowed:
        return _result(state, EvWriteResult(SKIPPED, denied.blocker_code))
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
    has_conflict = conflict is not None and conflict != CONFLICT_NONE
    denied = ev_permission(control_mode, permit, owner_state, conflict=has_conflict)
    if not denied.allowed:
        return _result(state, EvWriteResult(SKIPPED, denied.blocker_code))
    if _unchanged(state, value, on):
        return _result(state, EvWriteResult(UNCHANGED))
    if state.last_on is None and not on:
        return _result(state, EvWriteResult(UNCHANGED, "never_written"))
    cooldown = False
    if (
        state.last_on is not None
        and state.written_at is not None
        and (state.last_on is not on)
    ):
        age = (now - state.written_at).total_seconds()
        cooldown = age < (min_on_s if state.last_on else min_off_s)
    permission = ev_permission(control_mode, permit, owner_state, cooldown=cooldown)
    if not permission.allowed:
        return _result(state, EvWriteResult(SKIPPED, permission.blocker_code))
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
        data: dict[str, Any] = {"entity_id": entity_id}
        key = _SERVICES[action][2]
        if key is not None:
            data[key] = val
        payloads.append(data)

    async def call(index: int, command: Command) -> None:
        action, entity_id, _ = steps[index]
        domain, service, _ = _SERVICES[action]
        body = dict(payloads[index])
        if action == "set_value":
            body["value"] = command.value  # the clamped value
        extra: dict[str, Any] = (
            {}
            if context_registry is None
            else {"context": context_registry.new_context()}
        )
        key = f"{service}:{entity_id}"
        try:
            await _call_service(hass, domain, service, body, extra, options=options)
            if _WRITE_LOG.clear(key):
                _LOGGER.info(
                    "EV charger write %s on %s works again", service, entity_id
                )
        except TimeoutError:
            _WRITE_LOG.warning(
                key, "EV charger write %s on %s timed out", service, entity_id
            )
            raise
        except Exception as err:  # never raise out of the cycle
            _WRITE_LOG.warning(
                key,
                "EV charger write %s on %s failed: %s",
                service,
                entity_id,
                type(err).__name__,
            )
            raise

    async def read_all() -> dict[str, Any]:
        return _entity_states(hass, steps)

    ceiling = max(
        1.0,
        float(
            options.get(
                CONF_EV_MAX_CURRENT_A
                if control == CONTROL_CURRENT
                else CONF_EV_POWER_MAX_W,
                DEFAULT_EV_MAX_CURRENT_A
                if control == CONTROL_CURRENT
                else DEFAULT_EV_POWER_MAX_W,
            )
        ),
    )
    actuator = ChargerActuator(
        loop=asyncio.get_running_loop(),
        capabilities_=Capabilities(0.0, ceiling),
        commands=_commands(steps),
        call=call,
        read=read_all,
        observe=lambda commands, st: _observe(steps, commands, st),
    )
    result = await async_actuate(actuator, intent, permission, _TOLERANCE[control])
    status, detail = actuation_outcome(result, actuator)
    if status == WRITTEN:
        if value is not None:
            state.last_value = value
        state.last_on = on
        state.written_at = now
    return _result(state, EvWriteResult(status, detail, tuple(payloads)))
