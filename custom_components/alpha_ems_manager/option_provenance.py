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


# Fallback texts; the live ones come from ``selector.value_origin`` in the
# translations (en and nl).
DEFAULT_ORIGIN_LABELS: dict[str, str] = {
    Origin.AUTO.value: "automatically found",
    Origin.LEARNED.value: "learned",
    Origin.UNCONFIRMED.value: "unconfirmed",
    Origin.USER.value: "set by you",
}
ORIGINS_TEXT_MAX = 120


def origins_text(
    origins: Mapping[str, Origin | None],
    labels: Mapping[str, str] | None = None,
    limit: int = ORIGINS_TEXT_MAX,
) -> str:
    """Return a compact ``label: key, key; label: key`` text of at most ``limit``."""
    labels = labels or DEFAULT_ORIGIN_LABELS
    parts = []
    for origin in (Origin.AUTO, Origin.LEARNED, Origin.UNCONFIRMED, Origin.USER):
        keys = [k for k, o in origins.items() if o == origin]
        if keys:
            name = labels.get(origin.value) or DEFAULT_ORIGIN_LABELS[origin.value]
            parts.append(f"{name}: {', '.join(keys)}")
    text = "; ".join(parts) or "-"
    if len(text) > limit:
        text = text[: limit - 1].rstrip(" ,;:") + "…"
    return text


def record_user_origins(
    old_options: Mapping[str, Any],
    new_data: Mapping[str, Any],
    shown_defaults: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return ``new_data`` with ``value_origin`` updated for changed keys only.

    A key whose value differs from the stored one (or is new) becomes ``user``;
    a key that was removed loses its record; every other record is kept. A new
    key whose value is just the default the form showed was not chosen by the
    user and gets no record.
    """
    old_record = old_options.get(VALUE_ORIGIN_KEY)
    record = dict(old_record) if isinstance(old_record, Mapping) else {}
    for key, value in new_data.items():
        if key == VALUE_ORIGIN_KEY:
            continue
        if key in old_options:
            changed = old_options[key] != value
        else:
            defaults = shown_defaults or {}
            changed = key not in defaults or defaults[key] != value
        if changed:
            record[key] = Origin.USER.value
    for key in list(record):
        if key not in new_data:
            del record[key]
    return {**new_data, VALUE_ORIGIN_KEY: record}
