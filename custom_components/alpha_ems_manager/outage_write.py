"""Generic Home Assistant service actuators for outage management.

Home Assistant adapter, kept outside the pure ``ems/`` core (the write-site
guard forbids service calls there). It applies gate-approved actions
(:class:`ApprovedAction`) through a fixed table of service calls: ``switch``
turn on/off, ``climate`` set temperature or hvac mode, ``number`` set value and
``select`` select option. The domain comes from the target entity id and must
match the action; anything else is refused before a call is made.

Only an :class:`ApprovedAction` is accepted (it can only be built by the gate).
A failing or timed-out call returns a failed :class:`ActionResult` with an
error code, is logged at warning level and is never retried here.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .ems.outage.actuators import ActionResult, ApprovedAction

_LOGGER = logging.getLogger(__name__)

#: Seconds a single service call may take.
WRITE_TIMEOUT_S = 10

ERR_UNSUPPORTED = "unsupported_action"
ERR_TIMEOUT = "timeout"
ERR_INVALID_VALUE = "invalid_value"

#: action -> (entity domain, service, payload key for the value or None).
_SERVICES: dict[str, tuple[str, str, str | None]] = {
    "turn_on": ("switch", "turn_on", None),
    "turn_off": ("switch", "turn_off", None),
    "set_temperature": ("climate", "set_temperature", "temperature"),
    "set_hvac_mode": ("climate", "set_hvac_mode", "hvac_mode"),
    "set_value": ("number", "set_value", "value"),
    "select_option": ("select", "select_option", "option"),
}


def _failed(code: str) -> ActionResult:
    return ActionResult(ok=False, dry_run=False, error=code)


class HassServiceActuator:
    """Actuator that applies and restores actions through HA services."""

    def __init__(self, hass: Any) -> None:
        self._hass = hass

    async def apply(self, action: ApprovedAction) -> ActionResult:
        return await self._execute(action)

    async def restore(self, action: ApprovedAction) -> ActionResult:
        # The caller passes the action that returns the device to its earlier
        # state; it goes through the same gate-approved path.
        return await self._execute(action)

    async def _execute(self, action: ApprovedAction) -> ActionResult:
        if not isinstance(action, ApprovedAction):
            raise PermissionError("only gate-approved actions can be applied")
        spec = _SERVICES.get(action.action)
        entity_id = action.target_id
        if spec is None or entity_id.partition(".")[0] != spec[0]:
            return _failed(ERR_UNSUPPORTED)
        domain, service, key = spec
        data: dict[str, Any] = {"entity_id": entity_id}
        if key is not None:
            if action.value is None:
                return _failed(ERR_INVALID_VALUE)
            data[key] = action.value
        try:
            async with asyncio.timeout(WRITE_TIMEOUT_S):
                await self._hass.services.async_call(
                    domain, service, data, blocking=True
                )
        except TimeoutError:
            _LOGGER.warning("Outage write %s on %s timed out", service, entity_id)
            return _failed(ERR_TIMEOUT)
        except Exception as err:  # reported as a failed result, never raised
            _LOGGER.warning(
                "Outage write %s on %s failed: %s",
                service,
                entity_id,
                type(err).__name__,
            )
            return _failed(type(err).__name__)
        return ActionResult(ok=True, dry_run=False)
