"""The one reviewed write path for the EV charger (opt-in, default off).

Home Assistant adapter, kept outside the pure ``ems/`` core. It turns an
:class:`EvIntent` into exactly one service call, ``easee.set_circuit_dynamic_limit``,
and only when ALL of these hold:

* the option ``ev_control_stage`` is exactly ``live`` (default ``shadow``: the
  hard shadow gate, nothing is sent, the result is ``skipped``/``ev_shadow``);
* the option ``ev_control_enabled`` is true (default false);
* the control mode is ``active``;
* the battery owner is ``automatic`` (an unknown owner state does not block).

In every other case nothing is sent. A limit is written only when it differs from
the last successfully written one (no re-send every cycle, no retry loop). A
failing or timed-out call is logged and recorded, leaves the last-written state
unchanged and never raises out of the cycle.

Every write carries ``time_to_live`` (``EV_WRITE_TIME_TO_LIVE_MINUTES``), so a
limit expires on the charger when the integration stops. The last write (value
and time) is persisted by the runner and restored after a restart; a restored
entry past its time to live is expired (the charger dropped it), so an off
intent sends nothing and the entry is cleared. Restoring never writes: every
write, a clear included, still needs all three gates.

The service contract (circuit rather than charger limit, payload keys) is the
open point that the owner confirms before any live use; the target device and the
current ceiling are options with safe defaults. This module is the only place
that may name the service, and it names it with string literals so that
``tests/test_ev_write_site.py`` can check the call site by AST.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.helpers import device_registry as dr

from .const import (
    CONF_EV_CHARGER_DEVICE,
    CONF_EV_MAX_CURRENT_A,
    DEFAULT_EV_MAX_CURRENT_A,
    EV_WRITE_TIME_TO_LIVE_MINUTES,
)
from .ems.execution.actuator import Capabilities, Command
from .ems.execution.ev import EvIntent
from .ems.execution.ownership import Decision, OwnershipState, decide
from .ev_adapter import (
    ChargerActuator,
    actuation_outcome,
    async_actuate,
    ev_permission,
    ev_permit,
    ev_write_allowed,
)
from .log_throttle import ThrottledLogger
from .own_context import OwnContextRegistry
from .write_targets import resolve_step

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

#: A read-back further than this (A, any phase) from the last write is external.
EV_LIMIT_TOLERANCE_A = 0.5
#: How long the EMS leaves the charger alone after an external change.
EV_YIELD_FOR = timedelta(hours=4)

_PHASE_KEYS = ("current_p1", "current_p2", "current_p3")


@dataclass(frozen=True)
class WriteResult:
    """What one call of :func:`async_write_ev_limit` did."""

    status: str
    detail: str | None = None
    payload: dict[str, Any] | None = None


_TTL = timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES)

#: Values of ``EvWriteState.session_decision`` (shown in diagnostics).
SESSION_NONE = "none"
SESSION_LEFT_RUNNING = "left_running"
SESSION_ADOPTED = "adopted"


@dataclass
class EvWriteState:
    """The last successfully written payload; owned by the runner."""

    last_written: tuple[float, float, float] | None = None
    last_result: WriteResult | None = None
    #: When ``last_written`` was written; ``None`` when unknown.
    written_at: datetime | None = None
    #: Write time of the entry restored after a restart, for diagnostics.
    restored_at: datetime | None = None
    #: Ownership (yield window); in memory only, not persisted.
    ownership: OwnershipState = field(default_factory=OwnershipState)
    #: What the EMS does with a session that was already running when it first
    #: saw it: ``none``, ``left_running`` or ``adopted``; in memory only.
    session_decision: str = SESSION_NONE
    #: When ``session_decision`` last changed to a non-``none`` value.
    session_since: datetime | None = None

    def snapshot(self) -> dict[str, Any]:
        """The persisted form: the last written limit and when it was written."""
        if self.last_written is None or self.written_at is None:
            return {}
        return {
            "last_written": list(self.last_written),
            "written_at": self.written_at.isoformat(),
        }

    def restore(self, data: Any, now: datetime) -> bool:
        """Restore a persisted entry that has not expired; never writes.

        Returns whether an entry is now held. Anything malformed or expired
        leaves the state empty.
        """
        try:
            written_at = datetime.fromisoformat(data["written_at"])
            currents = tuple(float(v) for v in data["last_written"])
        except (KeyError, TypeError, ValueError):
            return False
        if written_at.tzinfo is None:
            written_at = written_at.replace(tzinfo=UTC)
        if len(currents) != 3 or not all(
            math.isfinite(v) and v >= 0.0 for v in currents
        ):
            return False
        if now - written_at >= _TTL:
            return False
        self.last_written = (currents[0], currents[1], currents[2])
        self.written_at = written_at
        self.restored_at = written_at
        return True


def _result(state: EvWriteState, result: WriteResult) -> WriteResult:
    state.last_result = result
    return result


def _currents(intent: EvIntent, max_a: float) -> tuple[float, float, float] | None:
    """The per-phase currents of ``intent`` clamped to [0, max_a], or ``None``."""
    raw = intent.limit_a if intent.on else 0.0
    if not isinstance(raw, int | float) or isinstance(raw, bool):
        return None
    if not math.isfinite(raw) or raw < 0.0:
        return None
    value = round(min(float(raw), max_a), 1)
    return (value, value, value)


#: Reads the charger's present per-phase limit (A); ``None`` when unknown.
ReadLimit = Callable[[], Awaitable[tuple[float, float, float] | None]]


async def _read_scalar(read_limit: ReadLimit, written: float) -> float | None:
    """The read-back limit furthest from ``written``, or ``None`` (fail closed)."""
    try:
        read = await read_limit()
        if read is None or len(read) != 3:
            return None
        values = [float(v) for v in read]
    except Exception:
        return None
    if not all(math.isfinite(v) for v in values):
        return None
    return max(values, key=lambda v: abs(v - written))


async def async_write_ev_limit(
    hass: Any,
    intent: EvIntent | None,
    options: Any,
    *,
    control_mode: str,
    state: EvWriteState,
    context_registry: OwnContextRegistry | None = None,
    owner_state: str | None = None,
    read_limit: ReadLimit,
    now: datetime,
) -> WriteResult:
    """Send ``intent`` to the configured charger device when every gate allows."""
    if not ev_write_allowed(options):
        return _result(state, WriteResult(SKIPPED, "ev_shadow"))
    permit = ev_permit(options)
    permission = ev_permission(control_mode, permit, owner_state)
    if not permission.allowed:
        return _result(state, WriteResult(SKIPPED, permission.blocker_code))
    device_id = options.get(CONF_EV_CHARGER_DEVICE)
    if not isinstance(device_id, str) or not device_id.strip():
        return _result(state, WriteResult(INVALID, "no_device"))
    if intent is None:
        return _result(state, WriteResult(INVALID, "no_intent"))
    try:
        max_a = float(options.get(CONF_EV_MAX_CURRENT_A, DEFAULT_EV_MAX_CURRENT_A))
    except (TypeError, ValueError):
        return _result(state, WriteResult(INVALID, "bad_max_current"))
    if not math.isfinite(max_a) or max_a <= 0.0:
        return _result(state, WriteResult(INVALID, "bad_max_current"))
    currents = _currents(intent, max_a)
    if currents is None:
        return _result(state, WriteResult(INVALID, "bad_current"))
    renew = False
    if state.last_written is not None and state.written_at is not None:
        age = now - state.written_at
        if age >= _TTL:
            # The charger dropped the limit: nothing is left to keep or clear.
            state.last_written = None
            state.written_at = None
        else:
            renew = age >= _TTL / 2
    if currents == state.last_written and not renew:
        return _result(state, WriteResult(UNCHANGED))
    if state.last_written is None and not intent.on:
        # Nothing (live) was written: an off intent leaves the charger alone.
        return _result(state, WriteResult(UNCHANGED, "never_written"))
    written = None if state.last_written is None else state.last_written[0]
    read = None
    if written is not None and state.ownership.yield_until is None:
        read = await _read_scalar(read_limit, written)
        if read is None:
            return _result(state, WriteResult(SKIPPED, "read_failed"))
    decision, state.ownership = decide(
        state.ownership,
        written,
        read,
        now,
        EV_YIELD_FOR,
        tolerance=EV_LIMIT_TOLERANCE_A,
    )
    if decision is Decision.YIELD:
        return _result(state, WriteResult(SKIPPED, "yield_external"))
    data: dict[str, Any] = {"device_id": device_id.strip()}
    data.update(zip(_PHASE_KEYS, currents, strict=True))
    data["time_to_live"] = EV_WRITE_TIME_TO_LIVE_MINUTES

    clamped = [0.0, 0.0, 0.0]

    async def call(index: int, command: Command) -> None:
        # One service call carries all three phases: it is sent with the
        # (clamped) values once the last phase command arrives.
        clamped[index] = command.value
        if index < len(_PHASE_KEYS) - 1:
            return
        body = dict(data)
        body.update(zip(_PHASE_KEYS, clamped, strict=True))
        extra: dict[str, Any] = (
            {}
            if context_registry is None
            else {"context": context_registry.new_context()}
        )
        # Test-only seam: identity in production.
        domain, service, _ = resolve_step("easee", "set_circuit_dynamic_limit", None)
        try:
            async with asyncio.timeout(WRITE_TIMEOUT_S):
                await hass.services.async_call(
                    domain, service, body, blocking=True, **extra
                )
            if _WRITE_LOG.clear("limit_write"):
                _LOGGER.info("EV charger limit write works again")
        except TimeoutError:
            _WRITE_LOG.warning("limit_write", "EV charger limit write timed out")
            raise
        except Exception as err:  # never raise out of the cycle
            _WRITE_LOG.warning(
                "limit_write",
                "EV charger limit write failed: %s",
                type(err).__name__,
            )
            raise

    async def read_all() -> tuple[float, float, float]:
        read = await read_limit()
        if read is None or len(read) != 3:
            raise ValueError("charger limit unreadable")
        return read

    def observe(_: Any, observed: Any) -> list[float]:
        values = [float(v) for v in observed]
        if not all(math.isfinite(v) for v in values):
            raise ValueError("charger limit not finite")
        return values

    commands_sent = [
        Command(key, c) for key, c in zip(_PHASE_KEYS, currents, strict=True)
    ]
    actuator = ChargerActuator(
        loop=asyncio.get_running_loop(),
        capabilities_=Capabilities(0.0, max_a),
        commands=commands_sent,
        call=call,
        read=read_all,
        observe=observe,
    )
    result = await async_actuate(actuator, intent, permission, EV_LIMIT_TOLERANCE_A)
    status, detail = actuation_outcome(result, actuator)
    if status == WRITTEN:
        state.last_written = currents
        state.written_at = now
    return _result(state, WriteResult(status, detail, data))


def _schema_keys(entry: Any) -> set[str] | None:
    """Field names of one service description, or None when unreadable."""
    if isinstance(entry, dict) and isinstance(entry.get("fields"), dict):
        return {str(k) for k in entry["fields"]}
    schema = getattr(entry, "schema", None)
    schema = getattr(schema, "schema", schema)
    if isinstance(schema, dict):
        return {str(getattr(k, "schema", k)) for k in schema}
    return None


def easee_contract_report(hass: Any, options: Any) -> dict[str, Any]:
    """Read-only check of the Easee service contract and the target device.

    Never calls a service, writes nothing and never raises: an internal error
    gives ``checked: false`` with the exception type name.
    """
    try:
        found = bool(hass.services.has_service("easee", "set_circuit_dynamic_limit"))
        keys: set[str] | None = None
        if found:
            entry = (hass.services.async_services() or {}).get("easee", {})
            keys = _schema_keys(entry.get("set_circuit_dynamic_limit"))
        needed = ("device_id", *_PHASE_KEYS, "time_to_live")
        missing = [] if keys is None else [k for k in needed if k not in keys]
        device_id = (options or {}).get(CONF_EV_CHARGER_DEVICE)
        device = None
        if isinstance(device_id, str) and device_id.strip():
            device = dr.async_get(hass).async_get(device_id.strip())
        is_easee = None
        if device is not None:
            is_easee = any(i[0] == "easee" for i in (device.identifiers or ()))
            if not is_easee:
                entries = getattr(hass, "config_entries", None)
                for entry_id in device.config_entries or ():
                    cfg = entries.async_get_entry(entry_id) if entries else None
                    if cfg is not None and cfg.domain == "easee":
                        is_easee = True
        return {
            "checked": True,
            "service_found": found,
            "payload_keys_ok": (not missing) if found and keys is not None else None,
            "missing_keys": missing,
            "device_found": device is not None,
            "device_is_easee": is_easee,
        }
    except Exception as err:  # diagnostics must never raise
        return {"checked": False, "error": type(err).__name__}
