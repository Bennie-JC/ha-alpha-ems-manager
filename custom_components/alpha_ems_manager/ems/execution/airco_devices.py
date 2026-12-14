"""Configured airco units (pure): the list, with the single-unit fallback.

No Home Assistant imports. Read-only: the options mapping is never written.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...const import CONF_AIRCO_DEVICE, CONF_AIRCO_DEVICES


def read_airco_devices(options: Mapping[str, Any]) -> list[str]:
    """Return the configured airco entity ids.

    A non-empty list wins; otherwise the old single ``airco_device`` value
    becomes a one-entry list; otherwise the list is empty.
    """
    raw = options.get(CONF_AIRCO_DEVICES)
    if isinstance(raw, (list, tuple)):
        devices = [d for d in raw if isinstance(d, str) and d]
        if devices:
            return devices
    single = options.get(CONF_AIRCO_DEVICE)
    if isinstance(single, str) and single:
        return [single]
    return []
