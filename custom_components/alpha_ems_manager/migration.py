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
