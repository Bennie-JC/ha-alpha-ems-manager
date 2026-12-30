"""Why the entry was last torn down and set up again (names only, no values)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

REASON_OPTIONS_UPDATE: Final = "options_update"
REASON_ENTRY_RELOAD: Final = "entry_reload"
REASON_HA_STOP: Final = "ha_stop"
REASON_STARTUP: Final = "startup"
REASONS: Final = frozenset(
    {REASON_OPTIONS_UPDATE, REASON_ENTRY_RELOAD, REASON_HA_STOP, REASON_STARTUP}
)
START_WARM: Final = "warm"
START_COLD: Final = "cold"
#: Bookkeeping keys that are never named: the migration backup is deliberately
#: kept out of every export (its key name included).
_UNNAMED_KEYS: Final = frozenset({"migration_backup"})


def changed_keys(
    old: tuple[Mapping[str, Any], Mapping[str, Any]],
    new: tuple[Mapping[str, Any], Mapping[str, Any]],
) -> list[str]:
    """Sorted names of the option/data keys whose value differs; never values."""
    names: set[str] = set()
    for before, after in zip(old, new, strict=True):
        for key in set(before) | set(after):
            if key not in before or key not in after or before[key] != after[key]:
                names.add(str(key))
    return sorted(names - _UNNAMED_KEYS)


def build_record(
    reason: str,
    at: datetime,
    keys: list[str] | None = None,
    start: str = START_COLD,
) -> dict[str, Any]:
    """Build one record; ``changed_keys`` is empty unless options_update."""
    return {
        "reason": reason,
        "changed_keys": sorted(keys or []) if reason == REASON_OPTIONS_UPDATE else [],
        "at": at.isoformat(),
        "start": start,
    }


def valid_record(raw: Any) -> dict[str, Any] | None:
    """Return a clean copy of ``raw`` only when reason is known and ``at`` parses."""
    if not isinstance(raw, Mapping) or raw.get("reason") not in REASONS:
        return None
    at = raw.get("at")
    try:
        if not isinstance(at, str):
            return None
        datetime.fromisoformat(at)
    except ValueError:
        return None
    keys = raw.get("changed_keys")
    names = (
        sorted(str(k) for k in keys)
        if isinstance(keys, list) and raw["reason"] == REASON_OPTIONS_UPDATE
        else []
    )
    start = raw.get("start")
    return {
        "reason": raw["reason"],
        "changed_keys": names,
        "at": at,
        "start": start if start in (START_WARM, START_COLD) else START_COLD,
    }


def quarter_overlaps_restart(
    slot_start: datetime, begin: datetime | None, end: datetime | None = None
) -> bool:
    """Whether the quarter ``[slot_start, slot_start + 15 min)`` overlaps the window.

    The window is ``[begin, max(begin, end)]``. A restart exactly on a quarter
    boundary belongs to the quarter that starts there, not to the one that ends
    there. No ``begin`` means no restart known: never tagged.
    """
    if begin is None:
        return False
    last = begin if end is None or end < begin else end
    return slot_start <= last and begin < slot_start + timedelta(minutes=15)
