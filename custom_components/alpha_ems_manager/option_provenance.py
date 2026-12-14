"""Report where an option value came from: auto, learned, user or unconfirmed.

Pure helper: plain mappings in, one ``Origin`` out. No Home Assistant imports,
no I/O and no side effects.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

VALUE_ORIGIN_KEY = "value_origin"


class Origin(StrEnum):
    """Origin of one option value."""

    AUTO = "auto"
    LEARNED = "learned"
    USER = "user"
    UNCONFIRMED = "unconfirmed"


def _recorded_origin(options: Mapping[str, Any], key: str) -> Origin | None:
    record = options.get(VALUE_ORIGIN_KEY)
    if not isinstance(record, Mapping):
        return None
    try:
        return Origin(record.get(key))
    except ValueError:
        return None


def origin_for(
    key: str,
    options: Mapping[str, Any] | None,
    data: Mapping[str, Any] | None,
    suggestions: Mapping[str, Any] | None,
    learned: Mapping[str, Any] | None,
) -> Origin | None:
    """Return the origin of ``key``, or None when it is unknown everywhere.

    Precedence, first match wins: a valid stored origin record for a key that
    still has a stored value; a stored value (user); a learned value; an
    unsaved suggestion (unconfirmed).
    """
    options = options if isinstance(options, Mapping) else {}
    data = data if isinstance(data, Mapping) else {}
    stored = key in options or key in data
    if stored:
        return _recorded_origin(options, key) or Origin.USER
    if learned and key in learned:
        return Origin.LEARNED
    if suggestions and key in suggestions:
        return Origin.UNCONFIRMED
    return None
