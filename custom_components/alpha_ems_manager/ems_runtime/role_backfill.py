"""Read-only back-fill of missing airco/boiler role quarters (HA-facing).

A restart loses the role quarter that was open. The recorder keeps statistics
of the same device sensors, so this helper reads them afterwards and returns
per-quarter kWh with the provenance ``recorder_backfill``. A quarter without a
complete, aligned, finite statistic stays ``None``: nothing is interpolated.
Nothing calls this helper yet; it never writes to the recorder or a store.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from ..normalization import normalize_energy_kwh, normalize_power_w

_LOGGER = logging.getLogger(__name__)

RECORDER_BACKFILL = "recorder_backfill"
_QUARTER = timedelta(minutes=15)
_BUCKET = timedelta(minutes=5)
_BUCKETS_PER_QUARTER = 3


@dataclass(frozen=True)
class RoleBackfill:
    """One back-filled role quarter; ``kwh`` is ``None`` without usable data."""

    kwh: float | None
    provenance: str = RECORDER_BACKFILL


def _read_statistics(
    hass: Any, ids: set[str], start: datetime, end: datetime
) -> tuple[Any, Any]:
    """Blocking 5 minute read plus units; call it through the recorder executor."""
    # Imported here: the recorder is only needed (and guaranteed) when loaded.
    from homeassistant.components.recorder.statistics import (
        get_metadata,
        statistics_during_period,
    )

    rows = statistics_during_period(
        hass, start, end, ids, "5minute", None, {"mean", "sum"}
    )
    return rows, get_metadata(hass, statistic_ids=ids)


def _row_start(row: Mapping[str, Any]) -> datetime | None:
    start = row.get("start")
    if isinstance(start, datetime):
        return start.astimezone(UTC)
    if isinstance(start, (int, float)) and math.isfinite(start):
        return datetime.fromtimestamp(float(start), UTC)
    return None


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _unit(meta: Any) -> str | None:
    """Unit from a ``get_metadata`` value ``(id, {..})`` or a plain dict."""
    if isinstance(meta, (tuple, list)) and len(meta) > 1:
        meta = meta[1]
    if isinstance(meta, Mapping):
        unit = meta.get("unit_of_measurement")
        return unit if isinstance(unit, str) else None
    return None


def _entity_quarter_kwh(
    rows: Sequence[Mapping[str, Any]], unit: str | None, start_utc: datetime
) -> float | None:
    """kWh of one sensor in one quarter, or ``None`` without aligned data."""
    by_start: dict[datetime, Mapping[str, Any]] = {}
    for row in rows:
        row_start = _row_start(row)
        if row_start is not None:
            by_start[row_start] = row
    buckets = [start_utc + _BUCKET * i for i in range(_BUCKETS_PER_QUARTER)]
    if normalize_power_w(1, unit) is not None:
        total_w = 0.0
        for bucket in buckets:
            row = by_start.get(bucket)
            mean = _finite(row.get("mean")) if row is not None else None
            watts = normalize_power_w(mean, unit) if mean is not None else None
            if watts is None or not math.isfinite(watts):
                return None
            total_w += watts
        # Every bucket is a 5 minute mean: kWh = W * (5/60 h) / 1000.
        return total_w * (_BUCKET / timedelta(hours=1)) / 1000.0
    if normalize_energy_kwh(1, unit) is not None:
        before = by_start.get(start_utc - _BUCKET)
        last = by_start.get(buckets[-1])
        if before is None or last is None:
            return None
        if any(b not in by_start for b in buckets):
            return None
        first = _finite(before.get("sum"))
        final = _finite(last.get("sum"))
        if first is None or final is None:
            return None
        lo = normalize_energy_kwh(first, unit)
        hi = normalize_energy_kwh(final, unit)
        if lo is None or hi is None or hi < lo:
            return None
        return hi - lo
    return None


def _role_quarter_kwh(
    ids: Sequence[str],
    rows: Mapping[str, Any],
    metadata: Mapping[str, Any],
    start_utc: datetime,
) -> float | None:
    if not ids:
        return None
    total = 0.0
    for entity_id in ids:
        kwh = _entity_quarter_kwh(
            list(rows.get(entity_id) or ()), _unit(metadata.get(entity_id)), start_utc
        )
        if kwh is None or not math.isfinite(kwh):
            return None
        total += kwh
    return total


async def backfill_role_quarters(
    hass: Any,
    entities_by_role: Mapping[str, Sequence[str]],
    missing_starts: Sequence[datetime],
) -> dict[tuple[str, datetime], RoleBackfill]:
    """Return ``{(role, start_utc): RoleBackfill}`` for every role and quarter.

    ``start_utc`` must be quarter aligned (UTC); an unaligned start, an
    unreadable recorder or a missing statistic gives ``kwh=None``.
    """
    result: dict[tuple[str, datetime], RoleBackfill] = {}
    starts = [s.astimezone(UTC) for s in missing_starts]
    for role in entities_by_role:
        for start in starts:
            result[(role, start)] = RoleBackfill(None)
    ids = {e for entities in entities_by_role.values() for e in entities}
    aligned = [
        s for s in starts if s.minute % 15 == 0 and s.second == 0 and s.microsecond == 0
    ]
    if not ids or not aligned:
        return result
    window_start = min(aligned) - _BUCKET
    window_end = max(aligned) + _QUARTER
    try:
        from homeassistant.components.recorder import get_instance

        rows, metadata = await get_instance(hass).async_add_executor_job(
            _read_statistics, hass, ids, window_start, window_end
        )
    except Exception:
        _LOGGER.debug("Reading the role statistics failed", exc_info=True)
        return result
    for role, entities in entities_by_role.items():
        for start in aligned:
            result[(role, start)] = RoleBackfill(
                _role_quarter_kwh(tuple(entities), rows, metadata, start)
            )
    return result
