"""Outage hard protected set: what outage management never actuates.

Pure function, no Home Assistant imports. The protected categories live in
code. Options may add categories (union), never remove one. Matching is by
category/role metadata on the device reference, never by real entity names.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum


class ProtectedCategory(StrEnum):
    """Categories that outage management must never actuate."""

    OWN_ENTITY = "own_entity"
    UPS_OUTLET = "ups_outlet"
    UPS_RESTART = "ups_restart"
    NETWORK_PLUG = "network_plug"
    GATEWAY_RESTART = "gateway_restart"
    SWITCH_RESTART = "switch_restart"
    HA_HOST = "ha_host"
    INVERTER_PORT = "inverter_port"
    UPLINK = "uplink"
    BACKUP_INTERNET = "backup_internet"
    FIREWALL_RULE = "firewall_rule"
    ESSENTIAL_CONTROL = "essential_control"


# Frozen: the code-level set. Options can only extend it.
CODE_PROTECTED: frozenset[str] = frozenset(c.value for c in ProtectedCategory)


@dataclass(frozen=True)
class DeviceRef:
    """Category/role metadata of a device or entity (no names)."""

    categories: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "categories", frozenset(self.categories))


def protected_categories(extra_categories: Iterable[str] = ()) -> frozenset[str]:
    """Return the code set united with the option-added categories."""
    return CODE_PROTECTED | frozenset(extra_categories)


def is_protected(
    device_ref: DeviceRef | Iterable[str], extra_categories: Iterable[str] = ()
) -> bool:
    """True when any category of the device is protected."""
    if isinstance(device_ref, DeviceRef):
        categories = device_ref.categories
    elif isinstance(device_ref, str):
        categories = frozenset((device_ref,))
    else:
        categories = frozenset(device_ref)
    return bool(categories & protected_categories(extra_categories))
