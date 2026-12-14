"""Shared behaviour of the fake devices."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError

_ROUTES = "fake_device_routes"


def _router(table: dict):
    async def handler(call: ServiceCall) -> None:
        data = dict(call.data)
        target = data.get("entity_id")
        if target is None:
            ids = [None]
        else:
            ids = [target] if isinstance(target, str) else list(target)
        for entity_id in ids:
            device, apply = table[entity_id]
            await device._write(call, data, apply)

    return handler


class FakeDevice:
    """A device whose services write into its own state and record each call.

    Injection knobs (plain attributes, set per test):

    * ``fail_writes``: every write raises ``HomeAssistantError`` (state unchanged).
    * ``delay``: seconds every write waits before it lands.
    * ``ignore_writes``: the call succeeds and is recorded, state does not change.
    * ``manual_change(entity_id, state, **attrs)``: a change made outside the EMS.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.fail_writes = False
        self.delay = 0.0
        self.ignore_writes = False

    def _set(self, entity_id: str, state: Any, **attrs: Any) -> None:
        self.hass.states.async_set(entity_id, state, attrs)

    def _attrs(self, entity_id: str) -> dict[str, Any]:
        current = self.hass.states.get(entity_id)
        return dict(current.attributes) if current else {}

    def manual_change(self, entity_id: str, state: Any, **attrs: Any) -> None:
        """Change state without a service call, as a user at the device would."""
        self._set(entity_id, state, **{**self._attrs(entity_id), **attrs})

    def register(
        self, domain: str, service: str, apply, entity_id: str | None = None
    ) -> None:
        """Route ``domain.service`` for ``entity_id`` (None: no entity in the call).

        Several fakes may share one service (``number.set_value``); the handler is
        registered once per service and routes by ``entity_id``.
        """
        routes = self.hass.data.setdefault(_ROUTES, {})
        table = routes.get((domain, service))
        if table is None:
            table = routes[(domain, service)] = {}
            self.hass.services.async_register(domain, service, _router(table))
        table[entity_id] = (self, apply)

    async def _write(self, call: ServiceCall, data: dict, apply) -> None:
        self.calls.append((call.domain, call.service, data))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail_writes:
            raise HomeAssistantError(f"{call.domain}.{call.service} failed")
        if self.ignore_writes:
            return
        apply(data)

    def calls_for(self, domain: str, service: str) -> list[dict[str, Any]]:
        return [d for dom, svc, d in self.calls if (dom, svc) == (domain, service)]
