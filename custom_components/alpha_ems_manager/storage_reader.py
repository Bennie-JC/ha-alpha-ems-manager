"""Reader adapter: the one place that knows which storage layout is live.

The new layout (S1 quarter partitions, S2 daily rows) is active only for a
migration marker that is ``verified`` and neither ``failed`` nor
``rolled_back``. Setup loads
the marker onto the coordinator; until the new stores are attached every reader
keeps using the old ``LearningStore``.
Internal: no option, no config field, no write site, no service caller.

Where the in-memory copies live on the coordinator:

* ``storage_marker``: the migration marker document (None = no migration),
  loaded at setup;
* ``quarter_store``: the ``EmsQuarterStore`` holding the S1 partitions;
* ``daily_rows``: optional S2 rows ``{day: row}``; ``bf`` and ``ov`` are merged
  back into the day record so the record equals the old one.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from . import const
from .storage import BalanceStats, DayRecord
from .storage_migration import is_failed, is_verified

_FALLBACK_TZ = "UTC"


def new_layout_active(coord: Any) -> bool:
    """True only for a verified, not failed marker and attached new stores.

    A marker alone never switches reads: ``quarter_store`` must be attached too.
    """
    if getattr(coord, "quarter_store", None) is None:
        return False
    marker = getattr(coord, "storage_marker", None)
    return is_verified(marker) and not is_failed(marker)


def _new_days(coord: Any) -> list[DayRecord]:
    quarter = coord.quarter_store
    rows = getattr(coord, "daily_rows", None) or {}
    records: list[DayRecord] = []
    for iso in quarter.days():
        raw = dict(quarter.get_day(iso) or {})
        row = rows.get(iso)
        if isinstance(row, dict):
            for key in ("bf", "ov"):
                if key in row:
                    raw[key] = row[key]
        record = DayRecord.from_dict(date.fromisoformat(iso), raw, _FALLBACK_TZ)
        if record is not None:
            records.append(record)
    return records


def learned_days(coord: Any, before: date | None = None) -> list[DayRecord]:
    """Same records as ``coord.store.learned_days(before)``, oldest first."""
    if not new_layout_active(coord):
        return coord.store.learned_days(before=before)
    return [
        record
        for record in _new_days(coord)
        if record.is_learned and (before is None or record.day < before)
    ]


def all_days(coord: Any) -> list[DayRecord]:
    """Same records as ``list(coord.store.days.values())``, in-progress day included."""
    if not new_layout_active(coord):
        return list(coord.store.days.values())
    return _new_days(coord)


def balance_stats(coord: Any) -> BalanceStats:
    """Same tally as ``coord.store.balance``, read from the runtime store.

    Falls back to the old store while the new layout is inactive or when no
    runtime store is attached or its ``balance`` section is absent.
    """
    if new_layout_active(coord):
        runtime = getattr(coord, "runtime_store", None)
        raw = runtime.get("balance") if runtime is not None else None
        if raw is not None:
            return BalanceStats.from_dict(raw)
    return coord.store.balance


def decision_records(coord: Any) -> list[Any]:
    """Decision records of the old store while the dual-write flag is on, else empty."""
    if not const.STORAGE_LAYOUT_COMPAT:
        return []
    return list(coord.store.decisions)
