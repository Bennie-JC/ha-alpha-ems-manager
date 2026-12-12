"""Pure write gate for the boiler setpoint.

``boiler_write_decision`` is the pure gate. ``async_write_boiler_setpoint`` is the
one reviewed service call behind it: it writes on change only, and when no fresh
intent arrives for ``BOILER_WRITE_TTL_S`` it falls back to the owner's base
setpoint. The service is named with string literals so that
``tests/test_boiler_write_site.py`` can check the call site by AST. The service
contract is unconfirmed; the owner confirms it before any live use.

Units: setpoint in degrees Celsius.
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import const
from .const import (
    BOILER_SETPOINT_MAX_C,
    BOILER_SETPOINT_MIN_C,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_BOILER_DEVICE,
    CONTROL_MODE_ACTIVE,
)
from .ems.execution.ownership import Decision

SKIPPED = "skipped"
INVALID = "invalid"
YIELD = "yield"
WRITE = "write"
UNCHANGED = "unchanged"
WRITTEN = "written"
FAILED = "failed"
TIMEOUT = "timeout"

_LOGGER = logging.getLogger(__name__)

WRITE_TIMEOUT_S = 10
BOILER_WRITE_TTL_S = 3600.0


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
) -> BoilerWriteDecision:
    """Return SKIPPED, INVALID, YIELD or WRITE; the first matching rule wins."""
    if not const.BOILER_CONTROL_EXECUTION_AVAILABLE:
        return BoilerWriteDecision(SKIPPED, "gate_closed")
    if options.get(CONF_BOILER_CONTROL_ENABLED) is not True:
        return BoilerWriteDecision(SKIPPED, "gate_closed")
    if control_mode != CONTROL_MODE_ACTIVE:
        return BoilerWriteDecision(SKIPPED, "mode_not_active")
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

    def snapshot(self) -> dict[str, Any]:
        """The persisted form: the last written setpoint and when it was written."""
        if self.last_written_c is None or self.last_written_at is None:
            return {}
        return {
            "last_written_c": self.last_written_c,
            "last_written_at": self.last_written_at.isoformat(),
        }

    def restore(self, data: Any, now: datetime) -> bool:
        """Restore a persisted write; never writes.

        The entry is kept even when stale, so the fallback can still clear it.
        Returns whether an entry is now held; anything malformed leaves the
        state empty.
        """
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


def _result(state: BoilerWriteState, result: WriteResult) -> WriteResult:
    state.last_result = result
    return result


def _fallback_due(state: BoilerWriteState, now: datetime, base_c: Any) -> bool:
    """True when the last write is stale and differs from the base setpoint."""
    if state.last_written_c is None or state.last_written_at is None:
        return False
    if state.last_written_c == base_c:
        return False
    return (now - state.last_written_at).total_seconds() >= BOILER_WRITE_TTL_S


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
) -> WriteResult:
    """Send the boiler setpoint when every gate allows; never raises.

    ``value_c`` is ``None`` when no fresh intent arrived: the setpoint then falls
    back to ``base_c`` once ``BOILER_WRITE_TTL_S`` has passed since the last write.
    ``violations`` is the (truthy when blocking) result of ``check_boiler``.
    """
    fallback = value_c is None
    due = fallback and _fallback_due(state, now, base_c)
    target = base_c if fallback else value_c
    decision = boiler_write_decision(
        target, options, control_mode=control_mode, ownership=ownership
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
    data: dict[str, Any] = {
        "device_id": options[CONF_BOILER_DEVICE].strip(),
        "temperature": rounded,
    }
    try:
        async with asyncio.timeout(WRITE_TIMEOUT_S):
            await hass.services.async_call(
                "water_heater", "set_temperature", data, blocking=True
            )
    except TimeoutError:
        _LOGGER.warning("Boiler setpoint write timed out")
        return _result(state, WriteResult(TIMEOUT, "timeout", data))
    except Exception as err:  # never raise out of the cycle
        _LOGGER.warning("Boiler setpoint write failed: %s", type(err).__name__)
        return _result(state, WriteResult(FAILED, type(err).__name__, data))
    state.last_written_c = rounded
    state.last_written_at = now
    return _result(state, WriteResult(WRITTEN, None, data))
