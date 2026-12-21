"""Pure resolver for the per-device role option. No Home Assistant imports."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...const import CONF_DEVICE_ROLES, DEVICE_ROLES


def resolve_device_roles(options: Mapping[str, Any]) -> dict[str, str]:
    """Return ``{statistic_id: role}``, keeping only valid ``str -> role`` pairs.

    An absent option, a non-dict value, unknown roles and non-string ids all
    resolve to nothing, so every such device stays unclassified.
    """
    raw = options.get(CONF_DEVICE_ROLES)
    if not isinstance(raw, dict):
        return {}
    return {
        key: role
        for key, role in raw.items()
        if isinstance(key, str) and isinstance(role, str) and role in DEVICE_ROLES
    }


def has_deferrable_device(options: Mapping[str, Any]) -> bool:
    """Whether at least one device has the deferrable role (as the start advice)."""
    try:
        roles = resolve_device_roles(options)
    except Exception:
        return False
    return "deferrable" in roles.values()
