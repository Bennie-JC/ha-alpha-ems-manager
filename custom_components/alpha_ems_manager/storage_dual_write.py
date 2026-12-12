"""Rollback dual write of a finalized day (passive, behind an internal flag).

While ``STORAGE_LAYOUT_COMPAT`` is on, the finalized day record, the sealed day
and the runtime fields go to the new stores first and then the old ``.learning``
is saved through its existing delayed writer, so beta.59 can still read current
data after a rollback. The flag is off by default and is not an option, so with
it off every function here returns before touching any store. The sealing pass
and the startup activation call it; the flag is also on at runtime while the
storage marker is verified.

The stores are passed in and used by duck typing; this module opens no Store.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from . import const
from .storage_reader import new_layout_active

#: Runtime sections mirrored to the new runtime store (same keys as ``.learning``).
_RUNTIME_KEYS = ("balance", "open_integration", "last_finalized", "execution")


def compat_enabled(coord: Any = None) -> bool:
    """Whether dual write is on, decided at call time.

    On when the internal constant is on, or when ``coord`` has a verified, not
    failed storage marker with the new stores attached.
    """
    if const.STORAGE_LAYOUT_COMPAT:
        return True
    return coord is not None and new_layout_active(coord)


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
    coord: Any = None,
) -> bool:
    """Write one finalized day to the new stores, then to the old learning store.

    Returns False without touching anything while the flag is off. The old
    ``.learning`` write is the existing ``LearningStore.schedule_save`` (a
    delayed save of the same document shape and version), so no new Store call
    exists here. A new-store write refused by its store (read-only, too old) does
    not stop the old write: the rollback copy must stay current.
    """
    if not compat_enabled(coord):
        return False
    quarter_store.put_day(day, dict(day_record))
    if sealed_row is not None and flow_store.seal_daily_day(day, sealed_row):
        flow_store.schedule_save(dict(flow_store.loaded or {}))
    for key in _RUNTIME_KEYS:
        if key in runtime:
            runtime_store.set_section(key, runtime[key])
    learning.schedule_save()
    return True


def old_document_consistent(document: Mapping[str, Any]) -> bool:
    """Whether ``sealed.through`` of an old document is covered by its ``bf`` rows.

    A cursor ahead of the newest day that carries ``bf`` would drop days from the
    lifetime ROI after a rollback to beta.59.
    """
    sealed = document.get("sealed")
    if not isinstance(sealed, Mapping) or sealed.get("through") is None:
        return True
    days = document.get("days")
    if not isinstance(days, Mapping):
        return False
    covered = [
        day for day, rec in days.items() if isinstance(rec, Mapping) and "bf" in rec
    ]
    return bool(covered) and str(sealed["through"]) <= max(covered)


class _NoSave:
    """Stand-in: the old store was already saved in one step."""

    def schedule_save(self) -> None:
        return None


async def dual_write_sealed_day(
    *,
    day: str,
    day_record: Mapping[str, Any],
    sealed_row: Mapping[str, Any],
    runtime: Mapping[str, Any],
    quarter_store: Any,
    flow_store: Any,
    runtime_store: Any,
    learning: Any,
    coord: Any = None,
) -> bool:
    """Advance the sealed cursor in the old and the new stores, old first.

    The caller has already sealed ``day`` in ``learning`` (its ``bf`` row and the
    cursor live in the same document). The old document is checked and saved once,
    with ``LearningStore.async_save_now``, so its ``bf`` rows and cursor land in a
    single write; only after that are the new stores updated in memory and their
    delayed saves scheduled. A crash before the old save leaves both stores on
    disk unchanged; a crash after it leaves the new stores behind, which
    :func:`converge_sealed_cursor` repairs on the next start. The old cursor is
    therefore never ahead of its ``bf`` rows. Returns False, writing nothing, when
    the flag is off, the old store is unusable or its document is inconsistent.
    """
    if not compat_enabled(coord) or getattr(learning, "corrupt", False):
        return False
    if not old_document_consistent(learning.to_dict()):
        return False
    await learning.async_save_now()
    dual_write_day(
        day=day,
        day_record=day_record,
        sealed_row=sealed_row,
        runtime=runtime,
        quarter_store=quarter_store,
        flow_store=flow_store,
        runtime_store=runtime_store,
        learning=_NoSave(),
        coord=coord,
    )
    return True


def converge_sealed_cursor(*, learning: Any, flow_store: Any, coord: Any = None) -> int:
    """After a restart, bring the new cursor up to the old one; returns days added.

    The old document is the authority (it is written first), so the new store is
    only ever moved forward, in order, from the old ``bf`` rows. Never touches the
    old store. Does nothing while the flag is off.
    """
    if not compat_enabled(coord):
        return 0
    through: date | None = getattr(learning, "sealed_through", None)
    if through is None:
        return 0
    added = 0
    for day, record in sorted(learning.days.items()):
        bf = getattr(record, "final_benefit", None)
        if day > through or bf is None:
            continue
        if flow_store.seal_daily_day(day.isoformat(), {"bf": dict(bf)}):
            added += 1
    if added:
        flow_store.schedule_save(dict(flow_store.loaded or {}))
    return added
