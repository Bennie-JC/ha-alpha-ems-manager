"""The one reviewed write path for the airco (opt-in, default off).

Home Assistant adapter, kept outside the pure ``ems/`` core. It turns an
:class:`AircoIntent` into exactly one service call, ``climate.set_temperature``,
and only when ALL of these hold:

* the option ``airco_control_enabled`` is true (default false);
* the control mode is ``active``;
* the room of the unit is at stage ``active`` (a unit without a room counts as
  ``shadow``) and is not blocked (central off, permanent off, override or
  excluded from auto). A blocked room gets no write and no TTL fallback write.

The payload carries the device, the temperature (the owner's base setpoint plus
the intent offset) and, for a heat or cool intent, the ``hvac_mode``. An ``off``
intent writes only the base setpoint and leaves ``hvac_mode`` alone. A value is
written only when it differs from the last successfully written one. A device
that was changed by someone else is left alone (ownership yield). Without a fresh
intent for ``AIRCO_WRITE_TTL_S`` the setpoint falls back to the base setpoint.
A failing or timed-out call is logged and recorded and never raises.

The service contract and the ``hvac_mode`` semantics of a real unit are the open
point that the owner confirms before any live use. This module is the only place
that may name the service, and it names it with string literals so that
``tests/test_airco_write_site.py`` can check the call site by AST.
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .const import (
    CONF_AIRCO_CONTROL_ENABLED,
    CONTROL_MODE_ACTIVE,
    ROOM_STAGE_ACTIVE,
    ROOM_STAGE_OFF,
    ROOM_STAGE_SHADOW,
)
from .ems.execution.airco import (
    AIRCO_MAX_OFFSET_C,
    BASE_SETPOINT_MAX_C,
    BASE_SETPOINT_MIN_C,
    AircoIntent,
)
from .ems.execution.airco_devices import read_airco_devices
from .ems.execution.ownership import Decision

SKIPPED = "skipped"
INVALID = "invalid"
YIELD = "yield"
WRITE = "write"
UNCHANGED = "unchanged"
WRITTEN = "written"
FAILED = "failed"
TIMEOUT = "timeout"
#: Detail of an INVALID result: the unit has no climate setpoint support.
CAPABILITY_NOT_AVAILABLE = "capability_not_available"
#: Detail of a FAILED result: the unit did not report the written setpoint.
VERIFY_FAILED = "verify_failed"

_LOGGER = logging.getLogger(__name__)

#: Seconds a single service call may take.
WRITE_TIMEOUT_S = 10
#: Invented: seconds without a fresh intent before the base setpoint is restored.
AIRCO_WRITE_TTL_S = 3600.0
#: Allowed distance between a written and a read-back setpoint, in degrees C.
VERIFY_TOLERANCE_C = 0.5
#: Bit of the climate ``supported_features`` that means "target temperature".
_CLIMATE_TARGET_TEMPERATURE = 1

_MODES = ("heat", "cool", "off")


@dataclass(frozen=True)
class AircoWriteDecision:
    status: str
    reason: str | None = None


@dataclass(frozen=True)
class WriteResult:
    status: str
    detail: str | None = None
    payload: dict[str, Any] | None = None


@dataclass
class AircoWriteState:
    """The last successfully written (mode, temperature); owned by the runner."""

    last_written: tuple[str, float] | None = None
    last_written_at: datetime | None = None
    last_result: WriteResult | None = None

    def snapshot(self) -> dict[str, Any]:
        """The persisted form: the last written (mode, temperature) and its time."""
        if self.last_written is None or self.last_written_at is None:
            return {}
        return {
            "last_written": list(self.last_written),
            "last_written_at": self.last_written_at.isoformat(),
        }

    def restore(self, data: Any, now: datetime) -> bool:
        """Restore a persisted write; never writes.

        Returns whether an entry is now held; anything malformed leaves the
        state empty.
        """
        try:
            mode, temp = data["last_written"]
            temp = float(temp)
            written_at = datetime.fromisoformat(data["last_written_at"])
        except (KeyError, TypeError, ValueError):
            return False
        if mode not in _MODES or not math.isfinite(temp):
            return False
        if written_at.tzinfo is None:
            written_at = written_at.replace(tzinfo=now.tzinfo)
        if written_at > now:
            return False
        self.last_written = (mode, temp)
        self.last_written_at = written_at
        return True


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _intent_valid(intent: AircoIntent) -> bool:
    return (
        intent.mode in _MODES
        and _is_number(intent.offset_c)
        and abs(intent.offset_c) <= AIRCO_MAX_OFFSET_C
    )


def airco_write_decision(
    intent: AircoIntent | None,
    options: Any,
    *,
    control_mode: str,
    ownership: Decision,
    base_c: Any,
    violations: Any = (),
    device: str | None = None,
    room_stage: str | None = ROOM_STAGE_SHADOW,
    room_block: str | None = None,
) -> AircoWriteDecision:
    """Return SKIPPED, INVALID, YIELD or WRITE; the first matching rule wins.

    ``room_stage`` is the stage of the unit's room (``None`` or anything but
    ``active``: no write); ``room_block`` is the block reason of that room or
    ``None`` when it is not blocked.
    """
    if room_stage == ROOM_STAGE_OFF:
        return AircoWriteDecision(SKIPPED, "room_stage_off")
    if room_stage != ROOM_STAGE_ACTIVE:
        return AircoWriteDecision(SKIPPED, "room_stage_shadow")
    if room_block:
        return AircoWriteDecision(SKIPPED, f"room_blocked_{room_block}")
    if options.get(CONF_AIRCO_CONTROL_ENABLED) is not True:
        return AircoWriteDecision(SKIPPED, "gate_closed")
    if control_mode != CONTROL_MODE_ACTIVE:
        return AircoWriteDecision(SKIPPED, "mode_not_active")
    if device is None:
        devices = read_airco_devices(options)
        device = devices[0] if devices else None
    if not isinstance(device, str) or not device.strip():
        return AircoWriteDecision(INVALID, "no_device")
    if intent is not None and not _intent_valid(intent):
        return AircoWriteDecision(INVALID, "bad_offset")
    if (
        not _is_number(base_c)
        or not BASE_SETPOINT_MIN_C <= base_c <= BASE_SETPOINT_MAX_C
    ):
        return AircoWriteDecision(INVALID, "bad_base")
    if ownership is Decision.YIELD:
        return AircoWriteDecision(YIELD, "external_change")
    if violations:
        return AircoWriteDecision(INVALID, "not_executable")
    return AircoWriteDecision(WRITE)


def observed_setpoint(hass: Any, device: str) -> float | None:
    """The setpoint the unit reports now, or None when it reports none."""
    try:
        value = hass.states.get(device).attributes.get("temperature")
    except Exception:
        return None
    return float(value) if _is_number(value) else None


def _lacks_setpoint(hass: Any, device: str) -> bool:
    """True only when the unit reports features and lacks target temperature."""
    try:
        features = hass.states.get(device).attributes.get("supported_features")
    except Exception:
        return False
    return (
        isinstance(features, int)
        and not isinstance(features, bool)
        and not features & _CLIMATE_TARGET_TEMPERATURE
    )


def _result(state: AircoWriteState, result: WriteResult) -> WriteResult:
    state.last_result = result
    return result


def _round_half(value: float) -> float:
    return round(float(value) * 2.0) / 2.0


async def async_write_airco_setpoint(
    hass: Any,
    intent: AircoIntent | None,
    options: Any,
    *,
    control_mode: str,
    ownership: Decision,
    state: AircoWriteState,
    now: datetime,
    base_c: Any,
    violations: Any = (),
    device: str | None = None,
    room_stage: str | None = ROOM_STAGE_SHADOW,
    room_block: str | None = None,
) -> WriteResult:
    """Send the airco setpoint when every gate allows; never raises.

    ``intent`` is ``None`` when no fresh intent arrived: the airco then falls back
    to the base setpoint (an ``off`` payload) once ``AIRCO_WRITE_TTL_S`` has passed
    since the last write. ``violations`` is the (truthy when blocking) result of
    ``check_airco``, computed by the caller. ``device`` is the unit to write
    (default: the first configured one); ``state`` belongs to that unit only.
    ``room_stage`` and ``room_block`` come from the unit's room; the defaults
    (shadow) never write.
    """
    if device is None:
        devices = read_airco_devices(options)
        device = devices[0] if devices else None
    decision = airco_write_decision(
        intent,
        options,
        control_mode=control_mode,
        ownership=ownership,
        base_c=base_c,
        violations=violations,
        device=device,
        room_stage=room_stage,
        room_block=room_block,
    )
    if decision.status != WRITE:
        return _result(state, WriteResult(decision.status, decision.reason))
    device = device.strip()
    if _lacks_setpoint(hass, device):
        return _result(state, WriteResult(INVALID, CAPABILITY_NOT_AVAILABLE))
    base = _round_half(base_c)
    if intent is None:
        due = (
            state.last_written is not None
            and state.last_written_at is not None
            and state.last_written != ("off", base)
            and (now - state.last_written_at).total_seconds() >= AIRCO_WRITE_TTL_S
        )
        if not due:
            return _result(state, WriteResult(UNCHANGED, "no_intent"))
        mode, temperature = "off", base
    elif intent.mode == "off":
        mode, temperature = "off", base
    else:
        mode, temperature = intent.mode, _round_half(base_c + intent.offset_c)
    if state.last_written == (mode, temperature):
        return _result(state, WriteResult(UNCHANGED))
    if state.last_written is None and mode == "off":
        # Nothing was ever written: an off intent leaves the airco alone.
        return _result(state, WriteResult(UNCHANGED, "never_written"))
    data: dict[str, Any] = {
        "device_id": device,
        "temperature": temperature,
    }
    if mode != "off":
        data["hvac_mode"] = mode
    try:
        async with asyncio.timeout(WRITE_TIMEOUT_S):
            await hass.services.async_call(
                "climate", "set_temperature", data, blocking=True
            )
    except TimeoutError:
        _LOGGER.warning("Airco setpoint write timed out")
        return _result(state, WriteResult(TIMEOUT, "timeout", data))
    except Exception as err:  # never raise out of the cycle
        _LOGGER.warning("Airco setpoint write failed: %s", type(err).__name__)
        return _result(state, WriteResult(FAILED, type(err).__name__, data))
    seen = observed_setpoint(hass, device)
    if seen is not None and abs(seen - temperature) > VERIFY_TOLERANCE_C:
        # The unit does not report what was written: do not remember it as
        # written, so the next cycle tries again.
        return _result(state, WriteResult(FAILED, VERIFY_FAILED, data))
    state.last_written = (mode, temperature)
    state.last_written_at = now
    return _result(state, WriteResult(WRITTEN, None, data))


def snapshot_airco_units(
    units: dict[str, AircoWriteState], primary: AircoWriteState
) -> dict[str, Any]:
    """Persisted form: the primary unit flat (old format) plus the other units."""
    out = primary.snapshot()
    extra = {
        d: snap for d, s in units.items() if s is not primary and (snap := s.snapshot())
    }
    if extra:
        out["units"] = extra
    return out


def restore_airco_units(
    units: dict[str, AircoWriteState], data: Any, now: datetime
) -> None:
    """Restore the other units of ``snapshot_airco_units``; never writes."""
    extra = data.get("units") if isinstance(data, dict) else None
    if not isinstance(extra, dict):
        return
    for device, snap in extra.items():
        state = AircoWriteState()
        if isinstance(device, str) and state.restore(snap, now):
            units[device] = state
