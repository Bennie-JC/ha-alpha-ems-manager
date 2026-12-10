"""The one reviewed write path for the EV charger (opt-in, default off).

Home Assistant adapter, kept outside the pure ``ems/`` core. It turns an
:class:`EvIntent` into exactly one service call, ``easee.set_circuit_dynamic_limit``,
and only when ALL of these hold:

* the release constant ``EV_CONTROL_EXECUTION_AVAILABLE`` is true (shipped false);
* the option ``ev_control_enabled`` is true (default false);
* the control mode is ``active``.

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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .const import (
    CONF_EV_CHARGER_DEVICE,
    CONF_EV_CONTROL_ENABLED,
    CONF_EV_MAX_CURRENT_A,
    CONTROL_MODE_ACTIVE,
    DEFAULT_EV_MAX_CURRENT_A,
    EV_CONTROL_EXECUTION_AVAILABLE,
    EV_WRITE_TIME_TO_LIVE_MINUTES,
)
from .ems.execution.ev import EvIntent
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

_PHASE_KEYS = ("current_p1", "current_p2", "current_p3")


@dataclass(frozen=True)
class WriteResult:
    """What one call of :func:`async_write_ev_limit` did."""

    status: str
    detail: str | None = None
    payload: dict[str, Any] | None = None


_TTL = timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES)


@dataclass
class EvWriteState:
    """The last successfully written payload; owned by the runner."""

    last_written: tuple[float, float, float] | None = None
    last_result: WriteResult | None = None
    #: When ``last_written`` was written; ``None`` when unknown.
    written_at: datetime | None = None
    #: Write time of the entry restored after a restart, for diagnostics.
    restored_at: datetime | None = None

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


async def async_write_ev_limit(
    hass: Any,
    intent: EvIntent | None,
    options: Any,
    *,
    control_mode: str,
    state: EvWriteState,
    context_registry: OwnContextRegistry | None = None,
    now: datetime | None = None,
) -> WriteResult:
    """Send ``intent`` to the configured charger device when every gate allows."""
    if (
        not EV_CONTROL_EXECUTION_AVAILABLE
        or not options.get(CONF_EV_CONTROL_ENABLED, False)
        or control_mode != CONTROL_MODE_ACTIVE
    ):
        return _result(state, WriteResult(SKIPPED, "gate_closed"))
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
    now = now if now is not None else datetime.now(UTC)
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
    data: dict[str, Any] = {"device_id": device_id.strip()}
    data.update(zip(_PHASE_KEYS, currents, strict=True))
    data["time_to_live"] = EV_WRITE_TIME_TO_LIVE_MINUTES
    extra: dict[str, Any] = (
        {} if context_registry is None else {"context": context_registry.new_context()}
    )
    try:
        async with asyncio.timeout(WRITE_TIMEOUT_S):
            await hass.services.async_call(
                "easee", "set_circuit_dynamic_limit", data, blocking=True, **extra
            )
    except TimeoutError:
        _LOGGER.warning("EV charger limit write timed out")
        return _result(state, WriteResult(TIMEOUT, "timeout", data))
    except Exception as err:  # never raise out of the cycle
        _LOGGER.warning("EV charger limit write failed: %s", type(err).__name__)
        return _result(state, WriteResult(FAILED, type(err).__name__, data))
    state.last_written = currents
    state.written_at = now
    return _result(state, WriteResult(WRITTEN, None, data))
