"""The one reviewed write path for the EV charger (opt-in, default off).

Home Assistant adapter, kept outside the pure ``ems/`` core. It turns an
:class:`EvIntent` into one limit call, ``easee.set_charger_dynamic_limit``
(``_call_limit``), preceded by at most one
``easee.action_command`` (``_send_release``): ``resume`` for the manual switch
when the charger is paused or awaiting start, ``start`` (both paths, once per
off->on write cycle) when it awaits authorization. Both calls need ALL of these:

* the option ``ev_control_stage`` is exactly ``live`` (default ``shadow``: the
  hard shadow gate, nothing is sent, the result is ``skipped``/``ev_shadow``);
* the option ``ev_control_enabled`` is true (default false);
* the control mode is ``active``;
* the battery owner is ``automatic`` (an unknown owner state does not block).

One exception to "never written means untouched": with the default-off option
``ev_hold_when_idle_enabled`` an off intent for a charger that reports
``charging`` sends one limit write of 0 although nothing was written yet.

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

The service is the charger-level dynamic limit (the circuit limit that Easee load
balancing uses is never written). One value is sent: the maximum of the planned
phase currents, capped at the current ceiling; a value below ``EV_MIN_CHARGE_A``
becomes 0 (hold). The service contract (payload keys ``device_id``, ``current``,
``time_to_live``) is the open point that the owner confirms before any live use;
the target device and the current ceiling are options with safe defaults. This
module is the only place that may name the service, and it names it with string
literals so that ``tests/test_ev_write_site.py`` can check the call site by AST.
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
    CONF_EV_HOLD_WHEN_IDLE_ENABLED,
    CONF_EV_MAX_CURRENT_A,
    DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED,
    DEFAULT_EV_MAX_CURRENT_A,
    EV_WRITE_TIME_TO_LIVE_MINUTES,
)
from .easee_status import (
    STATUS_CHARGING,
    STATUS_DISCONNECTED,
    STATUS_RELEASABLE,
    STATUS_RESUMABLE,
    read_easee_status,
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

#: A read-back further than this (A) from the last write is external.
EV_LIMIT_TOLERANCE_A = 0.5
#: How long the EMS leaves the charger alone after an external change.
EV_YIELD_FOR = timedelta(hours=4)

#: Seconds after a manual switch-on within which the charger must really charge.
EV_TAKEOVER_CONFIRM_S = 300

#: Below this current (A) the charger pauses: a smaller planned value is sent as 0.
EV_MIN_CHARGE_A = 6.0


@dataclass(frozen=True)
class WriteResult:
    """What one call of :func:`async_write_ev_limit` did."""

    status: str
    detail: str | None = None
    payload: dict[str, Any] | None = None


_TTL = timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES)

#: Writes above this current (A) are counted in the diagnostics evidence; with
#: the default ``ev_max_current_a`` (16 A) the count must stay 0.
EV_EVIDENCE_LIMIT_A = 16.0

#: Values of ``EvWriteState.session_decision`` (shown in diagnostics).
SESSION_NONE = "none"
SESSION_LEFT_RUNNING = "left_running"
SESSION_ADOPTED = "adopted"


@dataclass
class EvWriteState:
    """The last successfully written payload; owned by the runner."""

    last_written: float | None = None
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
    #: Evidence counters (read-only diagnostics); persisted.
    max_written: float | None = None
    writes_over_limit: int = 0
    #: The last limit read back from the charger and when; memory only.
    last_readback: float | None = None
    readback_at: datetime | None = None
    #: Whether the charger limit read back matched the written (live) or planned
    #: (shadow read test) limit; ``None`` until a verdict exists. Persisted.
    readback_matches_write: bool | None = None
    #: A resume command was sent for the manual switch-on and no stop (limit 0)
    #: has been written since; memory only.
    resume_sent: bool = False
    #: The last write ran without any read-back source (diagnostics); memory only.
    readback_none: bool = False

    def record_write(self, current: float, now: datetime) -> None:
        """Count one successful write in the evidence counters."""
        if self.max_written is None or current > self.max_written:
            self.max_written = current
        if current > EV_EVIDENCE_LIMIT_A:
            self.writes_over_limit += 1

    def snapshot(self) -> dict[str, Any]:
        """The persisted form: the last written limit, its time and the counters."""
        data: dict[str, Any] = {}
        if self.max_written is not None or self.writes_over_limit:
            data["max_written"] = self.max_written
            data["writes_over_limit"] = self.writes_over_limit
        if self.readback_matches_write is not None:
            data["readback_matches_write"] = self.readback_matches_write
        if self.last_written is None or self.written_at is None:
            return data
        data["last_written"] = [self.last_written]
        data["written_at"] = self.written_at.isoformat()
        return data

    def _restore_counters(self, data: Any) -> None:
        """Restore the evidence counters; malformed values are ignored."""
        if not isinstance(data, dict):
            return
        try:
            over = int(data.get("writes_over_limit", 0))
            peak = data.get("max_written")
            peak = None if peak is None else float(peak)
        except (TypeError, ValueError):
            return
        if over < 0 or (peak is not None and (not math.isfinite(peak) or peak < 0.0)):
            return
        self.writes_over_limit = over
        self.max_written = peak

    def restore(self, data: Any, now: datetime) -> bool:
        """Restore a persisted entry that has not expired; never writes.

        Returns whether an entry is now held. Anything malformed or expired
        leaves the state empty. The evidence counters are restored regardless.
        """
        self._restore_counters(data)
        verdict = data.get("readback_matches_write") if isinstance(data, dict) else None
        self.readback_matches_write = verdict if isinstance(verdict, bool) else None
        try:
            written_at = datetime.fromisoformat(data["written_at"])
            raw = data["last_written"]
            # An old three-phase entry has no known single value: nothing is held.
            if not isinstance(raw, list | tuple) or len(raw) != 1:
                return False
            current = float(raw[0])
        except (KeyError, TypeError, ValueError):
            return False
        if written_at.tzinfo is None:
            written_at = written_at.replace(tzinfo=UTC)
        if not math.isfinite(current) or current < 0.0:
            return False
        if now - written_at >= _TTL:
            return False
        self.last_written = current
        self.written_at = written_at
        self.restored_at = written_at
        return True


async def _call_limit(hass: Any, body: dict[str, Any], extra: dict[str, Any]) -> None:
    """The one ``set_charger_dynamic_limit`` write site."""
    # Test-only seam: identity in production.
    domain, service, _ = resolve_step("easee", "set_charger_dynamic_limit", None)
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


#: The ``action_command`` values this writer may send (one named place).
EASEE_ACTIONS = frozenset({"resume", "start"})


async def _send_release(
    hass: Any, device_id: str, action: str, extra: dict[str, Any]
) -> None:
    """Send one literal ``start`` or ``resume`` action (never a built value)."""
    if action == "start":
        await _call_action(
            hass, {"device_id": device_id, "action_command": "start"}, extra
        )
    else:
        await _call_action(
            hass, {"device_id": device_id, "action_command": "resume"}, extra
        )


async def _call_action(hass: Any, body: dict[str, Any], extra: dict[str, Any]) -> None:
    """The one ``action_command`` write site (callers pass only ``resume``)."""
    # Test-only seam: identity in production.
    domain, service, _ = resolve_step("easee", "action_command", None)
    try:
        async with asyncio.timeout(WRITE_TIMEOUT_S):
            await hass.services.async_call(
                domain, service, body, blocking=True, **extra
            )
        if _WRITE_LOG.clear("resume_write"):
            _LOGGER.info("EV charger resume command works again")
    except TimeoutError:
        _WRITE_LOG.warning("resume_write", "EV charger resume command timed out")
        raise
    except Exception as err:  # never raise out of the cycle
        _WRITE_LOG.warning(
            "resume_write",
            "EV charger resume command failed: %s",
            type(err).__name__,
        )
        raise


def _context(registry: OwnContextRegistry | None) -> dict[str, Any]:
    return {} if registry is None else {"context": registry.new_context()}


def _result(state: EvWriteState, result: WriteResult) -> WriteResult:
    state.last_result = result
    return result


def _charger_current(intent: EvIntent, max_a: float) -> float | None:
    """The one charger-level current for ``intent``, or ``None`` when invalid.

    Clamped to [0, max_a]; a value in (0, ``EV_MIN_CHARGE_A``) is sent as 0.
    """
    raw = intent.limit_a if intent.on else 0.0
    if not isinstance(raw, int | float) or isinstance(raw, bool):
        return None
    if not math.isfinite(raw) or raw < 0.0:
        return None
    value = round(min(float(raw), max_a), 1)
    if 0.0 < value < EV_MIN_CHARGE_A:
        return 0.0
    return value


#: Reads the charger's present dynamic limit (A); ``None`` when unknown.
ReadLimit = Callable[[], Awaitable[float | None]]


async def _read_scalar(read_limit: ReadLimit) -> float | None:
    """The read-back limit (A), or ``None`` (fail closed)."""
    try:
        read = await read_limit()
        if read is None:
            return None
        value = float(read)
    except Exception:
        return None
    return value if math.isfinite(value) else None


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
    manual: bool = False,
    exit_blocker: str | None = None,
    readback_none: bool = False,
) -> WriteResult:
    """Send ``intent`` to the configured charger device when every gate allows.

    ``manual=True`` skips only the ``ev_control_stage`` check; it is passed by
    the runner's manual "charge now" branch alone (pinned by an AST test).

    ``exit_blocker`` is the name of the first shadow-exit check that is not green
    (the runner passes it only with the default-off option
    ``ev_require_exit_checks``). While it is set, the first live write of a cycle
    series is refused (``skipped``/``exit_check_blocked``); once the EMS holds a
    written limit, a release or off write is never refused.

    ``readback_none=True`` (the runner passes it when no limit read-back source
    exists at all) skips the pre-read and the ownership check and does not read
    the charger after the write: a write whose blocking service call succeeded
    ends as ``written`` with ``readback_matches_write`` left ``None``.
    """
    state.readback_none = readback_none
    if not manual and not ev_write_allowed(options):
        return _result(state, WriteResult(SKIPPED, "ev_shadow"))
    permit = ev_permit(options)
    permission = ev_permission(control_mode, permit, owner_state)
    if not permission.allowed:
        return _result(state, WriteResult(SKIPPED, permission.blocker_code))
    if exit_blocker and not manual and state.last_written is None:
        return _result(state, WriteResult(SKIPPED, "exit_check_blocked"))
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
    current = _charger_current(intent, max_a)
    if current is None:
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
            if (
                renew
                and current == 0.0
                and state.last_written == 0.0
                and read_easee_status(hass, options) == STATUS_DISCONNECTED
            ):
                # An unplugged charger needs no keep-alive of its hold.
                renew = False
    if current == state.last_written and not renew:
        return _result(state, WriteResult(UNCHANGED))
    # Nothing (live) was written: an off intent leaves an idle charger alone.
    # Only an explicit charging status falls through to the normal limit write
    # of 0 (hold), and only with the default-off option ``ev_hold_when_idle_enabled``;
    # the status is read here, after every gate.
    if (
        state.last_written is None
        and not intent.on
        and not state.resume_sent
        and not (
            options.get(
                CONF_EV_HOLD_WHEN_IDLE_ENABLED, DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED
            )
            and read_easee_status(hass, options) == STATUS_CHARGING
        )
    ):
        return _result(state, WriteResult(UNCHANGED, "never_written"))
    written = state.last_written
    read = None
    if not readback_none:
        if written is not None and state.ownership.yield_until is None:
            read = await _read_scalar(read_limit)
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
    data: dict[str, Any] = {
        "device_id": device_id.strip(),
        "current": current,
        "time_to_live": EV_WRITE_TIME_TO_LIVE_MINUTES,
    }

    if intent.on:
        # Release the charger first; the limit write follows. The status is read
        # only here, after every gate and skip check has passed.
        status = read_easee_status(hass, options)
        action: str | None = None
        if status in STATUS_RELEASABLE:
            # Once per off->on write cycle (``resume_sent`` is reset by a
            # written off intent).
            if not state.resume_sent:
                action = "start"
        elif manual and status in STATUS_RESUMABLE:
            action = "resume"
        if action is not None:
            if not hass.services.has_service("easee", "action_command"):
                return _result(state, WriteResult(SKIPPED, "resume_unavailable"))
            try:
                await _send_release(
                    hass, data["device_id"], action, _context(context_registry)
                )
            except Exception:
                return _result(state, WriteResult(FAILED, "resume_failed"))
            state.resume_sent = True

    async def call(_index: int, command: Command) -> None:
        body = dict(data)
        body["current"] = command.value
        await _call_limit(hass, body, _context(context_registry))

    async def read_one() -> float:
        if readback_none:
            # No read-back source exists: the succeeded blocking service call is
            # the only evidence, so the actuator's read confirms the command.
            return current
        read = await read_limit()
        if read is None:
            raise ValueError("charger limit unreadable")
        state.last_readback = float(read)
        state.readback_at = now
        compared.append(float(read))
        return read

    def observe(_: Any, observed: Any) -> list[float]:
        value = float(observed)
        if not math.isfinite(value):
            raise ValueError("charger limit not finite")
        return [value]

    compared: list[float] = []
    commands_sent = [Command("current", current)]
    actuator = ChargerActuator(
        loop=asyncio.get_running_loop(),
        capabilities_=Capabilities(0.0, max_a),
        commands=commands_sent,
        call=call,
        read=read_one,
        observe=observe,
    )
    result = await async_actuate(actuator, intent, permission, EV_LIMIT_TOLERANCE_A)
    status, detail = actuation_outcome(result, actuator)
    if readback_none and result.wrote:
        state.readback_matches_write = None
    elif result.wrote and compared:
        # The verdict of the read-back that followed this live write.
        state.readback_matches_write = (
            math.isfinite(compared[-1])
            and abs(compared[-1] - current) <= EV_LIMIT_TOLERANCE_A
        )
    if status == WRITTEN:
        state.last_written = current
        state.written_at = now
        state.record_write(current, now)
        if not intent.on:
            state.resume_sent = False
    return _result(state, WriteResult(status, detail, data))


def record_shadow_readback(
    state: EvWriteState, intent: EvIntent | None, options: Any, read: float | None
) -> bool:
    """Shadow read test: compare the charger limit with the planned one.

    Read-only: no service call. Returns whether the verdict changed; an
    unreadable limit or an invalid plan leaves the verdict as it was.
    """
    if intent is None or read is None:
        return False
    try:
        max_a = float(options.get(CONF_EV_MAX_CURRENT_A, DEFAULT_EV_MAX_CURRENT_A))
        planned = _charger_current(intent, max_a)
        observed = float(read)
    except (TypeError, ValueError, AttributeError):
        return False
    if planned is None or not math.isfinite(max_a) or not math.isfinite(observed):
        return False
    verdict = abs(observed - planned) <= EV_LIMIT_TOLERANCE_A
    changed = state.readback_matches_write is not verdict
    state.readback_matches_write = verdict
    state.last_readback = observed
    return changed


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
        found = bool(hass.services.has_service("easee", "set_charger_dynamic_limit"))
        keys: set[str] | None = None
        if found:
            entry = (hass.services.async_services() or {}).get("easee", {})
            keys = _schema_keys(entry.get("set_charger_dynamic_limit"))
        needed = ("device_id", "current", "time_to_live")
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
