"""Option-key mapping used by the config entry minor-version steps.

``KEY_MAPPING`` is the single extension point for renamed or retired option
keys: ``old_key -> new_key`` writes the value to the new key, ``old_key -> None``
drops the key. It is filled from ``config_keymap.RENAMED_KEYS`` (#1089).
The mapping is pure: it never touches Home Assistant, ``data`` or any store.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .config_keymap import RENAMED_KEYS
from .const import (
    CONF_AIRCO_CONTROL_ENABLED,
    CONF_AIRCO_DEVICE,
    CONF_AIRCO_DEVICES,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_CONTROL_EXECUTION_ENABLED,
    CONF_CONTROL_MODE,
    CONF_EV_CONTROL_ENABLED,
    CONF_EV_CONTROL_STAGE,
    CONF_PERMIT_AIRCO,
    CONF_PERMIT_BATTERY,
    CONF_PERMIT_BOILER,
    CONF_PERMIT_EV,
    CONF_PERMIT_PV_CURTAIL,
    CONTROL_MODE_ACTIVE,
    CONTROL_MODE_OFF,
    CONTROL_MODE_OPTIONS,
    CONTROL_MODE_SHADOW,
    CONTROL_MODE_TRIAL,
    DEFAULT_EV_CONTROL_STAGE,
)

#: Option key written by the 2.5 -> 2.6 step before it changes anything.
MIGRATION_BACKUP_KEY = "migration_backup"

#: ``old_key -> new_key`` (value moved) or ``old_key -> None`` (value dropped).
KEY_MAPPING: dict[str, str | None] = dict(RENAMED_KEYS)


def apply_mapping(
    options: Mapping[str, Any],
    mapping: Mapping[str, str | None] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return ``(new_options, dropped)`` for ``options`` under ``mapping``.

    A mapped value is written to its target first and the source key is removed
    afterwards. An explicit value already stored under the target wins and is
    never overwritten. ``dropped`` lists every removed source key with its
    value and target (``None`` when the key was dropped). A mapping that is already
    applied (no source key left) changes nothing, so the call is idempotent.
    """
    table = KEY_MAPPING if mapping is None else mapping
    new_options = dict(options)
    dropped: list[dict[str, Any]] = []
    for source, target in table.items():
        if source not in new_options or source == target:
            continue
        value = new_options[source]
        if target is not None:
            new_options.setdefault(target, value)
        del new_options[source]
        dropped.append({"key": source, "value": value, "target": target})
    return new_options, dropped


#: ``old flag -> permit option``. The old keys stay readable and are not removed.
PERMIT_FROM_FLAG: dict[str, str] = {
    CONF_CONTROL_EXECUTION_ENABLED: CONF_PERMIT_BATTERY,
    CONF_EV_CONTROL_ENABLED: CONF_PERMIT_EV,
    CONF_BOILER_CONTROL_ENABLED: CONF_PERMIT_BOILER,
    CONF_AIRCO_CONTROL_ENABLED: CONF_PERMIT_AIRCO,
}


def map_permit_options(options: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``options`` with the ``permit_*`` keys added from the old flags.

    Each permit is true only when its old flag is exactly ``True``; a missing
    flag maps to false. ``permit_pv_curtail`` always starts false. A permit
    already stored is kept, so the call is idempotent. No other key changes.
    """
    new_options = dict(options)
    for flag, permit in PERMIT_FROM_FLAG.items():
        new_options.setdefault(permit, options.get(flag) is True)
    new_options.setdefault(CONF_PERMIT_PV_CURTAIL, False)
    return new_options


def map_ev_control_stage(options: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``options`` with ``ev_control_stage`` defaulted to ``shadow``.

    An existing value (for example ``live``) is kept, so the call is
    idempotent. No other key changes.
    """
    new_options = dict(options)
    new_options.setdefault(CONF_EV_CONTROL_STAGE, DEFAULT_EV_CONTROL_STAGE)
    return new_options


def map_airco_devices(options: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``options`` with ``airco_devices`` filled from ``airco_device``.

    A non-empty single value becomes a one-entry list. The old key stays
    readable and is not removed. A list already stored is kept, so the call is
    idempotent. A missing or empty single value adds nothing.
    """
    new_options = dict(options)
    single = options.get(CONF_AIRCO_DEVICE)
    if isinstance(single, str) and single.strip():
        new_options.setdefault(CONF_AIRCO_DEVICES, [single.strip()])
    return new_options


def map_control_mode(
    options: Mapping[str, Any], restored: str | None = None
) -> dict[str, Any]:
    """Return ``options`` with ``control_mode`` set once from the old state.

    A stored ``control_mode`` option wins (a stored ``shadow`` becomes ``trial``,
    an unknown value ``off``). Without one, the restored select state of
    beta.63/64 is mapped: ``shadow`` becomes ``trial``; ``active`` stays
    ``active`` only when ``control_execution_enabled`` is exactly ``True``,
    otherwise it becomes ``trial``; anything else is ``off``. Nothing ever
    migrates toward ``active`` implicitly and no other key changes.
    """
    new_options = dict(options)
    if CONF_CONTROL_MODE in options:
        stored = options[CONF_CONTROL_MODE]
        if stored == CONTROL_MODE_SHADOW:
            stored = CONTROL_MODE_TRIAL
        new_options[CONF_CONTROL_MODE] = (
            stored if stored in CONTROL_MODE_OPTIONS else CONTROL_MODE_OFF
        )
        return new_options
    if restored in (CONTROL_MODE_SHADOW, CONTROL_MODE_TRIAL):
        mode = CONTROL_MODE_TRIAL
    elif restored == CONTROL_MODE_ACTIVE:
        executed = options.get(CONF_CONTROL_EXECUTION_ENABLED) is True
        mode = CONTROL_MODE_ACTIVE if executed else CONTROL_MODE_TRIAL
    else:
        mode = CONTROL_MODE_OFF
    new_options[CONF_CONTROL_MODE] = mode
    return new_options
