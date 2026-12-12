"""Rollback dual write of a finalized day (passive, behind an internal flag).

While ``STORAGE_LAYOUT_COMPAT`` is on, the finalized day record, the sealed day
and the runtime fields go to the new stores first and then the old ``.learning``
is saved through its existing delayed writer, so beta.59 can still read current
data after a rollback. The flag is off by default and is not an option, so with
it off every function here returns before touching any store. Nothing in the
integration calls this module yet.

The stores are passed in and used by duck typing; this module opens no Store.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import const

#: Runtime sections mirrored to the new runtime store (same keys as ``.learning``).
_RUNTIME_KEYS = ("balance", "open_integration", "last_finalized", "execution")


def compat_enabled() -> bool:
    """Whether the internal dual-write flag is on (read at call time)."""
    return bool(const.STORAGE_LAYOUT_COMPAT)


def dual_write_day(
    *,
    day: str,
    day_record: Mapping[str, Any],
    sealed_row: Mapping[str, Any] | None,
    runtime: Mapping[str, Any],
    quarter_store: Any,
    flow_store: Any,
    runtime_store: Any,
    learning: Any,
) -> bool:
    """Write one finalized day to the new stores, then to the old learning store.

    Returns False without touching anything while the flag is off. The old
    ``.learning`` write is the existing ``LearningStore.schedule_save`` (a
    delayed save of the same document shape and version), so no new Store call
    exists here. A new-store write refused by its store (read-only, too old) does
    not stop the old write: the rollback copy must stay current.
    """
    if not compat_enabled():
        return False
    quarter_store.put_day(day, dict(day_record))
    if sealed_row is not None and flow_store.seal_daily_day(day, sealed_row):
        flow_store.schedule_save(dict(flow_store.loaded or {}))
    for key in _RUNTIME_KEYS:
        if key in runtime:
            runtime_store.set_section(key, runtime[key])
    learning.schedule_save()
    return True
