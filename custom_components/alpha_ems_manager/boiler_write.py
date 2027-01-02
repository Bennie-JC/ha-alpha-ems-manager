"""Pure write gate for the boiler setpoint.

``boiler_write_decision`` is the pure gate. ``async_write_boiler_setpoint`` is the
one reviewed service call behind it: it writes on change only, and when no fresh
intent arrives for ``BOILER_WRITE_TTL_S`` it falls back to the owner's base
setpoint. The service is named with string literals so that
``tests/test_boiler_write_site.py`` can check the call site by AST.

The write goes through :class:`BoilerActuator`, the boiler adapter of the
``DeviceActuator`` contract (``ems/execution/actuator.py``): capability check
(``capability_not_available`` when the device exposes no settable
``water_heater`` temperature), clamp to the device limits, one
``water_heater.set_temperature`` call, and a read-back of the ``temperature``
attribute (``current_temperature`` is the measured water temperature, not the
setpoint, and is only a fallback when ``temperature`` is absent). The protocol
is synchronous, so the adapter plans, clamps and verifies while this module
awaits the one service call itself.

UNCONFIRMED: the real service contract is not verified on hardware. Assumed and
tested only against ``FakeBoiler``: ``water_heater.set_temperature`` with
``entity_id`` and ``temperature`` in degrees Celsius, the setpoint readable as
the ``temperature`` attribute, and a setpoint-capable entity advertising
``TARGET_TEMPERATURE`` (bit 1) in ``supported_features`` when that attribute is
present. The owner confirms this before any live use; the release gate stays
closed.

Units: setpoint in degrees Celsius.
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.helpers import entity_registry as er

from .const import (
    BOILER_SETPOINT_MAX_C,
    BOILER_SETPOINT_MIN_C,
    CONF_BOILER_DEVICE,
    CONF_PERMIT_BOILER,
    CONTROL_MODE_ACTIVE,
)
from .ems.execution.actuator import Capabilities, Command, clamp_commands
from .ems.execution.ownership import Decision
from .ems.execution.permission import (
    MODE_ACTIVE,
    OWNER_AUTOMATIC,
    PermissionSafety,
    decide_permission,
)
from .ems.status.steering_blockers import BLOCKER_CAPABILITY_NOT_AVAILABLE

#: Yield-window history: at most this many entries, none older than 7 days.
YIELD_WINDOW_CAP = 50
YIELD_WINDOW_KEEP = timedelta(days=7)

SKIPPED = "skipped"
INVALID = "invalid"
YIELD = "yield"
WRITE = "write"
UNCHANGED = "unchanged"
WRITTEN = "written"
FAILED = "failed"
TIMEOUT = "timeout"
VERIFY_FAILED = "verify_failed"

_LOGGER = logging.getLogger(__name__)

WRITE_TIMEOUT_S = 10
BOILER_WRITE_TTL_S = 3600.0
VERIFY_TOLERANCE_C = 0.5
_TARGET_TEMPERATURE = 1  # WaterHeaterEntityFeature.TARGET_TEMPERATURE
_UNAVAILABLE = ("unavailable", "unknown")


@dataclass(frozen=True)
class BoilerWriteDecision:
    status: str
    reason: str | None = None


def boiler_write_decision(
    value_c: Any,
    options: Any,
    *,
    control_mode: str,
    ownership: Decision,
    gate_close_release: bool = False,
    legionella_run: bool = False,
) -> BoilerWriteDecision:
    """Return SKIPPED, INVALID, YIELD or WRITE; the first matching rule wins.

    ``gate_close_release`` skips only the permit check. Mode, device and range
    validity and the yield window still apply. Only the edge-triggered release
    of ``boiler_release_on_gate_close`` passes it.

    ``legionella_run`` (a recognised legionella run is open) skips the write with
    reason ``legionella_run``: the boiler heats itself above max on purpose.
    """
    if not gate_close_release and options.get(CONF_PERMIT_BOILER) is not True:
        return BoilerWriteDecision(SKIPPED, "gate_closed")
    if control_mode != CONTROL_MODE_ACTIVE:
        return BoilerWriteDecision(SKIPPED, "mode_not_active")
    if legionella_run:
        return BoilerWriteDecision(SKIPPED, "legionella_run")
    device = options.get(CONF_BOILER_DEVICE)
    if not isinstance(device, str) or not device.strip():
        return BoilerWriteDecision(INVALID, "no_device")
    if (
        isinstance(value_c, bool)
        or not isinstance(value_c, int | float)
        or not math.isfinite(value_c)
        or not BOILER_SETPOINT_MIN_C <= value_c <= BOILER_SETPOINT_MAX_C
    ):
        return BoilerWriteDecision(INVALID, "bad_value")
    if ownership is Decision.YIELD:
        return BoilerWriteDecision(YIELD, "external_change")
    return BoilerWriteDecision(WRITE)


@dataclass(frozen=True)
class WriteResult:
    status: str
    detail: str | None = None
    payload: dict[str, Any] | None = None


@dataclass
class BoilerWriteState:
    """The last successfully written setpoint; owned by the runner."""

    last_written_c: float | None = None
    last_written_at: datetime | None = None
    last_result: WriteResult | None = None
    #: Yield windows (``{"open": iso, "close": iso | None}``), oldest first,
    #: bounded by ``YIELD_WINDOW_CAP`` and ``YIELD_WINDOW_KEEP``.
    yield_windows: list[dict[str, str | None]] = field(default_factory=list)

    def note_yield_open(self, now: datetime) -> None:
        """Record that another writer opened a yield window at ``now``."""
        self.yield_windows.append({"open": now.isoformat(), "close": None})
        self._prune(now)

    def note_yield_close(self, at: datetime) -> None:
        """Close the open window (the expiry moment); no-op when none is open."""
        if self.yield_windows and self.yield_windows[-1].get("close") is None:
            self.yield_windows[-1]["close"] = at.isoformat()

    def _prune(self, now: datetime) -> None:
        cutoff = now - YIELD_WINDOW_KEEP
        kept = [w for w in self.yield_windows if _window_open_at(w) >= cutoff]
        self.yield_windows = kept[-YIELD_WINDOW_CAP:]

    def yield_windows_7d(self, now: datetime) -> int:
        """Number of yield windows opened in the last 7 days."""
        cutoff = now - YIELD_WINDOW_KEEP
        return sum(1 for w in self.yield_windows if _window_open_at(w) >= cutoff)

    def snapshot(self) -> dict[str, Any]:
        """The persisted form: the last written setpoint, its time, yield windows."""
        out: dict[str, Any] = {}
        if self.last_written_c is not None and self.last_written_at is not None:
            out["last_written_c"] = self.last_written_c
            out["last_written_at"] = self.last_written_at.isoformat()
        if self.yield_windows:
            out["yield_windows"] = [dict(w) for w in self.yield_windows]
        return out

    def _restore_windows(self, data: Any, now: datetime) -> None:
        """Load the yield windows; a legacy or malformed payload gives none."""
        self.yield_windows = []
        raw = data.get("yield_windows") if isinstance(data, dict) else None
        if not isinstance(raw, list):
            return
        for item in raw:
            try:
                opened = _parse_utc(item["open"], now)
                closed = item.get("close")
                closed_dt = None if closed is None else _parse_utc(closed, now)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if opened > now:
                continue
            self.yield_windows.append(
                {
                    "open": opened.isoformat(),
                    "close": None if closed_dt is None else closed_dt.isoformat(),
                }
            )
        self._prune(now)

    def restore(self, data: Any, now: datetime) -> bool:
        """Restore a persisted write; never writes.

        The entry is kept even when stale, so the fallback can still clear it.
        Returns whether an entry is now held; anything malformed leaves the
        state empty. The yield windows are restored on their own.
        """
        self._restore_windows(data, now)
        try:
            value = float(data["last_written_c"])
            written_at = datetime.fromisoformat(data["last_written_at"])
        except (KeyError, TypeError, ValueError):
            return False
        if written_at.tzinfo is None:
            written_at = written_at.replace(tzinfo=now.tzinfo)
        if not math.isfinite(value) or written_at > now:
            return False
        self.last_written_c = value
        self.last_written_at = written_at
        return True


@dataclass(frozen=True)
class BoilerControlStatus:
    """Boiler control status derived from the writer outcome and the plan."""

    state: str
    reason: str
    detail: str | None = None


def boiler_control_status(
    write_state: Any, plan_reason: str, planning_state: str
) -> BoilerControlStatus:
    """Derive the boiler control status from the writer outcome; never raises.

    Nothing to execute (planning not active or no planned rows): the planning
    state and plan reason pass through. Otherwise a last result decides by its
    status (``written``/``unchanged`` is ``active``/``planned``, any other status
    is ``not_executed`` with that status as reason) and ``last_written_c`` is not
    consulted. Without a last result: ``writer_never_ran`` when nothing was
    written, ``restored_no_run`` when the value came from the store.
    """
    try:
        if planning_state != "active" or plan_reason != "planned":
            return BoilerControlStatus(planning_state, plan_reason, None)
        result = write_state.last_result
        if result is not None:
            status = str(result.status)
            detail = result.detail
            if status in (WRITTEN, UNCHANGED):
                return BoilerControlStatus("active", "planned", detail)
            return BoilerControlStatus("not_executed", status, detail)
        if write_state.last_written_c is None:
            return BoilerControlStatus("not_executed", "writer_never_ran", None)
        return BoilerControlStatus("not_executed", "restored_no_run", None)
    except Exception:
        return BoilerControlStatus(str(planning_state), str(plan_reason), None)


def _parse_utc(value: Any, now: datetime) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    return parsed


def _window_open_at(window: dict[str, str | None]) -> datetime:
    return datetime.fromisoformat(str(window["open"]))


def resolve_boiler_entity(hass: Any, device: str) -> str | None:
    """The ``water_heater`` entity id for the configured boiler, or None.

    The option is a device id (device selector); an entity id is accepted too.
    """
    device = device.strip()
    if device.startswith("water_heater."):
        return device
    try:
        entries = er.async_entries_for_device(er.async_get(hass), device)
    except Exception:
        return None
    for entry in entries:
        if entry.domain == "water_heater":
            return entry.entity_id
    return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


class BoilerActuator:
    """Boiler adapter of the ``DeviceActuator`` contract (see module docstring)."""

    def __init__(self, hass: Any, entity_id: str | None) -> None:
        self._hass = hass
        self.entity_id = entity_id

    def read_state(self) -> Any:
        if self.entity_id is None:
            return None
        return self._hass.states.get(self.entity_id)

    def capability_available(self) -> bool:
        """True when the entity exists, is available and has a settable temperature."""
        state = self.read_state()
        if state is None or state.state in _UNAVAILABLE:
            return False
        attrs = state.attributes
        if "temperature" not in attrs:
            return False
        features = attrs.get("supported_features")
        return not (isinstance(features, int) and not features & _TARGET_TEMPERATURE)

    def capabilities(self) -> Capabilities:
        attrs = getattr(self.read_state(), "attributes", None) or {}
        lo, hi = _num(attrs.get("min_temp")), _num(attrs.get("max_temp"))
        lo = BOILER_SETPOINT_MIN_C if lo is None else max(lo, BOILER_SETPOINT_MIN_C)
        hi = BOILER_SETPOINT_MAX_C if hi is None else min(hi, BOILER_SETPOINT_MAX_C)
        return Capabilities(lo, hi)

    def plan_commands(self, intent: float) -> list[Command]:
        return [Command(self.entity_id or "", intent)]

    def verify(self, commands: Any, state: Any) -> list[float]:
        """The observed setpoint (``temperature``, else ``current_temperature``)."""
        attrs = getattr(state, "attributes", None) or {}
        value = _num(attrs.get("temperature"))
        if value is None:
            value = _num(attrs.get("current_temperature"))
        return [] if value is None else [value for _ in commands]

    def fallback(self) -> None:
        """No-op: the base setpoint is restored by the TTL path of the caller."""


def read_setpoint_c(hass: Any, entity_id: str | None) -> float | None:
    """The device setpoint (``temperature`` attribute only), or None; never raises.

    Unlike ``BoilerActuator.verify`` there is no fallback to
    ``current_temperature`` (the tank temperature). Read only: no service call.
    """
    try:
        if entity_id is None:
            return None
        state = hass.states.get(entity_id)
        if state is None or state.state in _UNAVAILABLE:
            return None
        return _num(state.attributes.get("temperature"))
    except Exception:
        return None


def _result(state: BoilerWriteState, result: WriteResult) -> WriteResult:
    state.last_result = result
    return result


def _fallback_due(
    state: BoilerWriteState, now: datetime, base_c: Any, force: bool = False
) -> bool:
    """True when the last write is stale and differs from the base setpoint.

    ``force`` skips only the TTL check (a disabled entry never runs again).
    """
    if state.last_written_c is None or state.last_written_at is None:
        return False
    if state.last_written_c == base_c:
        return False
    if force:
        return True
    return (now - state.last_written_at).total_seconds() >= BOILER_WRITE_TTL_S


async def _call_set_temperature(
    hass: Any, data: dict[str, Any]
) -> tuple[str, str] | None:
    """The one ``water_heater.set_temperature`` call; never raises.

    Returns None on success, else ``(status, detail)``.
    """
    try:
        async with asyncio.timeout(WRITE_TIMEOUT_S):
            await hass.services.async_call(
                "water_heater", "set_temperature", data, blocking=True
            )
    except TimeoutError:
        _LOGGER.warning("Boiler setpoint write timed out")
        return TIMEOUT, "timeout"
    except Exception as err:  # never raise out of the cycle
        _LOGGER.warning("Boiler setpoint write failed: %s", type(err).__name__)
        return FAILED, type(err).__name__
    return None


async def async_send_base_setpoint(
    hass: Any, entity_id: str | None, base_c: Any
) -> WriteResult:
    """Send the base setpoint once, for a removed entry; never raises.

    Standalone (no write state: removal deletes it). The caller captured the
    permission at unload. The value is capped at ``BOILER_SETPOINT_MAX_C``; an
    unavailable or missing boiler skips the write. No read-back.
    """
    try:
        if not entity_id or _num(base_c) is None:
            return WriteResult(SKIPPED, "no_target")
        actuator = BoilerActuator(hass, entity_id)
        if not actuator.capability_available():
            return WriteResult(SKIPPED, BLOCKER_CAPABILITY_NOT_AVAILABLE)
        value = min(round(float(base_c) * 2.0) / 2.0, BOILER_SETPOINT_MAX_C)
        data: dict[str, Any] = {"entity_id": entity_id, "temperature": value}
    except Exception:
        return WriteResult(SKIPPED, BLOCKER_CAPABILITY_NOT_AVAILABLE)
    failure = await _call_set_temperature(hass, data)
    if failure is not None:
        return WriteResult(failure[0], failure[1], data)
    return WriteResult(WRITTEN, None, data)


async def async_write_boiler_setpoint(
    hass: Any,
    value_c: Any,
    options: Any,
    *,
    control_mode: str,
    ownership: Decision,
    state: BoilerWriteState,
    now: datetime,
    base_c: Any,
    violations: Any = (),
    force: bool = False,
    gate_close_release: bool = False,
    legionella_run: bool = False,
) -> WriteResult:
    """Send the boiler setpoint when every gate allows; never raises.

    ``value_c`` is ``None`` when no fresh intent arrived: the setpoint then falls
    back to ``base_c`` once ``BOILER_WRITE_TTL_S`` has passed since the last write.
    ``violations`` is the (truthy when blocking) result of ``check_boiler``.
    ``force`` (only with ``value_c=None``) skips the TTL due check, so a stored
    write above base is restored at once; every other gate is unchanged.
    ``gate_close_release`` (the one-shot release when the permit closes) skips
    only the permit check of ``boiler_write_decision``; no other caller sets it.
    """
    fallback = value_c is None
    due = fallback and _fallback_due(state, now, base_c, force)
    target = base_c if fallback else value_c
    decision = boiler_write_decision(
        target,
        options,
        control_mode=control_mode,
        ownership=ownership,
        gate_close_release=gate_close_release,
        legionella_run=legionella_run,
    )
    if decision.status != WRITE:
        return _result(state, WriteResult(decision.status, decision.reason))
    if fallback and not due:
        return _result(state, WriteResult(UNCHANGED, "no_intent"))
    if violations:
        return _result(state, WriteResult(INVALID, "not_executable"))
    rounded = round(float(target) * 2.0) / 2.0
    if rounded == state.last_written_c:
        return _result(state, WriteResult(UNCHANGED))
    try:
        actuator = BoilerActuator(
            hass, resolve_boiler_entity(hass, options[CONF_BOILER_DEVICE])
        )
        permission = decide_permission(
            MODE_ACTIVE,
            True,
            PermissionSafety(capability_available=actuator.capability_available()),
            OWNER_AUTOMATIC,
        )
        if not permission.allowed:
            return _result(state, WriteResult(SKIPPED, permission.blocker_code))
        command = clamp_commands(
            actuator.plan_commands(rounded), actuator.capabilities()
        )[0]
    except Exception as err:  # never raise out of the cycle
        _LOGGER.warning("Boiler capability check failed: %s", type(err).__name__)
        return _result(state, WriteResult(SKIPPED, BLOCKER_CAPABILITY_NOT_AVAILABLE))
    rounded = command.value
    data: dict[str, Any] = {"entity_id": command.target, "temperature": rounded}
    failure = await _call_set_temperature(hass, data)
    if failure is not None:
        return _result(state, WriteResult(failure[0], failure[1], data))
    try:
        observed = actuator.verify([command], actuator.read_state())
    except Exception:
        observed = []
    if not observed or abs(observed[0] - rounded) > VERIFY_TOLERANCE_C:
        # Not recorded as written: the next cycle sends it again.
        return _result(state, WriteResult(FAILED, VERIFY_FAILED, data))
    state.last_written_c = rounded
    state.last_written_at = now
    return _result(state, WriteResult(WRITTEN, None, data))
