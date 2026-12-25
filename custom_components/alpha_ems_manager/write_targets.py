"""Test-only write-target seam for the EMS control writes.

``resolve_step`` is applied at the two places that send a service call (the
battery dispatch loop and the legacy EV charger write). In production it
returns its input unchanged.

The e2e harness can redirect a write to the simulated inverter. This needs
BOTH environment markers:

* ``ALPHA_EMS_E2E_MODE=1``
* ``ALPHA_EMS_E2E_WRITE_TARGETS``: a JSON object. Keys are the original
  ``entity_id`` of a battery step, or ``"<domain>.<service>"`` for a call
  without an entity id (the charger). Values are objects with ``domain``,
  ``service`` and (battery steps only) ``entity_id``. A switch write keeps
  its own direction (``turn_on`` or ``turn_off``) when redirected to a switch
  service.

Fail closed: a missing marker, invalid JSON or a malformed entry gives the
identity mapping. An entry is honoured only when the replacement domain is
exactly ``sim_inverter``, the replacement entity id (if any) is
``<platform>.sim_inverter_<key>`` and the replacement service is one of
``ALLOWED_SERVICES``. This is never an option, never stored in config entry
data or options, and never targets a non-simulated entity.

No Home Assistant import: the module stays pure.
"""

from __future__ import annotations

import json
import os
from typing import Any

MODE_ENV = "ALPHA_EMS_E2E_MODE"
TARGETS_ENV = "ALPHA_EMS_E2E_WRITE_TARGETS"
SIM_DOMAIN = "sim_inverter"
#: Same value as OBJECT_PREFIX of the simulated inverter stub (pinned by a test).
SIM_OBJECT_PREFIX = "sim_inverter_"
ALLOWED_SERVICES = frozenset(
    {
        "set_value",
        "select_option",
        "turn_on",
        "turn_off",
        "set_charger_dynamic_limit",
        "action_command",
    }
)

Step = tuple[str, str, str | None]

#: The two directions of a switch write. The mapping names one service per
#: original entity, but the EMS switches its Dispatch enable both on and off: a
#: redirected switch write keeps the direction it was sent with, so a stop is
#: never turned into a start on the simulated inverter.
SWITCH_SERVICES = frozenset({"turn_on", "turn_off"})


def _load_mapping() -> dict[str, Any]:
    if os.environ.get(MODE_ENV) != "1":
        return {}
    raw = os.environ.get(TARGETS_ENV)
    if not raw:
        return {}
    try:
        mapping = json.loads(raw)
    except ValueError:
        return {}
    return mapping if isinstance(mapping, dict) else {}


def _valid_entity_id(entity_id: Any) -> bool:
    if not isinstance(entity_id, str):
        return False
    platform, dot, object_id = entity_id.partition(".")
    return bool(
        platform
        and dot
        and "." not in object_id
        and object_id.startswith(SIM_OBJECT_PREFIX)
        and len(object_id) > len(SIM_OBJECT_PREFIX)
    )


def resolve_step(domain: str, service: str, entity_id: str | None) -> Step:
    """Return the (domain, service, entity_id) to send; identity by default."""
    mapping = _load_mapping()
    if not mapping:
        return domain, service, entity_id
    key = entity_id if entity_id is not None else f"{domain}.{service}"
    entry = mapping.get(key)
    if not isinstance(entry, dict):
        return domain, service, entity_id
    new_domain = entry.get("domain")
    new_service = entry.get("service")
    new_entity = entry.get("entity_id")
    if new_domain != SIM_DOMAIN or new_service not in ALLOWED_SERVICES:
        return domain, service, entity_id
    if entity_id is None:
        if new_entity is not None:
            return domain, service, entity_id
        return new_domain, new_service, None
    if not _valid_entity_id(new_entity):
        return domain, service, entity_id
    if service in SWITCH_SERVICES and new_service in SWITCH_SERVICES:
        new_service = service
    return new_domain, new_service, new_entity
