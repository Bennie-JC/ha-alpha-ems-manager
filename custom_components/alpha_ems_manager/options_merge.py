"""Keep-on-absent merge of submitted options-flow input into stored options.

Pure functions, no hass access. Semantics:

* A key absent from the submitted input keeps its stored value (the HA frontend
  omits an emptied entity/select field, so absence can never mean "clear").
* A value is cleared only explicitly: an empty string (text/secret fields) or a
  ``clear_<key>`` flag set to true (entity/select fields).
* A submitted value equal to ``REDACTED`` never overwrites a stored value.
* A key in ``flag_only`` ignores an empty string or ``None``; only the flag clears.
* A cleared key listed in ``none_on_clear`` becomes ``None`` (an explicit shadow
  of ``entry.data``); every other cleared key is removed.
* ``clear_*`` flags are never part of the result.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components.diagnostics import REDACTED

CLEAR_PREFIX = "clear_"


def clear_field_name(key: str) -> str:
    """Return the name of the clear checkbox for ``key``."""
    return f"{CLEAR_PREFIX}{key}"


def add_clear_fields(schema: vol.Schema, clearable: Collection[str]) -> vol.Schema:
    """Return ``schema`` extended with a ``clear_<key>`` checkbox per clearable key."""
    fields = dict(schema.schema)
    for key in clearable:
        fields[vol.Optional(clear_field_name(key), default=False)] = bool
    return vol.Schema(fields, extra=schema.extra)


def merge_options(
    stored: Mapping[str, Any],
    user_input: Mapping[str, Any],
    *,
    page_keys: Collection[str],
    clearable: Collection[str] = (),
    none_on_clear: Collection[str] = (),
    flag_only: Collection[str] = (),
) -> dict[str, Any]:
    """Return ``stored`` updated with ``user_input`` for the keys of one page.

    A key in ``flag_only`` (a dropdown) is cleared by its clear flag alone: an
    empty string or ``None`` submitted for it is treated as absent.
    """
    merged = dict(stored)
    clearable_keys = set(clearable)
    flag_only_keys = set(flag_only)
    for key in page_keys:
        flag = key in clearable_keys and user_input.get(clear_field_name(key)) is True
        value = user_input.get(key, vol.UNDEFINED)
        if key in flag_only_keys and not flag and (value is None or value == ""):
            continue
        if flag or (isinstance(value, str) and value == ""):
            if key in none_on_clear:
                merged[key] = None
            else:
                merged.pop(key, None)
        elif value is vol.UNDEFINED or _is_redacted(value):
            continue
        else:
            merged[key] = value
    return merged


def _is_redacted(value: Any) -> bool:
    return isinstance(value, str) and value == REDACTED
