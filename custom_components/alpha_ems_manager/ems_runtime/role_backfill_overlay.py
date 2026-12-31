"""In-memory overlay of back-filled airco/boiler role quarters (diagnostics only).

At setup the recorder statistics fill role quarters that a restart lost. The
result is an overlay ``{(role, start_utc): kwh}`` that is recomputed at every
setup and never written back: the stored ``ra``/``rb`` series keep their
``None`` quarters, so every plan-side reader still sees the gap. Only three
diagnostics read points take the overlay through an explicit parameter:
``learned_base_airco_shadow``, the diagnostics-only ``heating_fit_backfill_shadow``
and ``double_count_verdict`` (through its inputs). Nothing else may import this
module; ``tests/test_role_backfill_wiring.py`` scans for that.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

from ..storage import DayRecord, interval_start_utc
from .role_backfill import RECORDER_BACKFILL, backfill_role_quarters

_LOGGER = logging.getLogger(__name__)

OVERLAY_ROLES = ("airco", "boiler")
OVERLAY_MAX_DAYS = 30

Overlay = Mapping[tuple[str, datetime], float]


def _tz_of(record: DayRecord) -> Any:
    return record.tz


def missing_role_quarters(
    records: Sequence[DayRecord], today: date
) -> list[tuple[str, date, int, datetime]]:
    """Closed-day quarters whose stored role series holds ``None``.

    Only roles that have a series that day count (a day without the series is
    not a restart gap). The newest ``OVERLAY_MAX_DAYS`` days are kept.
    """
    days = sorted((r for r in records if r.day < today), key=lambda r: r.day)
    out: list[tuple[str, date, int, datetime]] = []
    for record in days[-OVERLAY_MAX_DAYS:]:
        for role in OVERLAY_ROLES:
            series = record.role_kwh.get(role)
            if series is None:
                continue
            for i in range(record.interval_count):
                if i >= len(series) or series[i] is None:
                    out.append(
                        (
                            role,
                            record.day,
                            i,
                            interval_start_utc(record.day, i, _tz_of(record)),
                        )
                    )
    return out


async def build_overlay(
    hass: Any,
    records: Sequence[DayRecord],
    entities_by_role: Mapping[str, Sequence[str]],
    today: date,
) -> dict[tuple[str, datetime], float]:
    """Back-fill the missing quarters; keep only quarters with a statistic."""
    roles = {r: e for r, e in entities_by_role.items() if r in OVERLAY_ROLES and e}
    missing = [m for m in missing_role_quarters(records, today) if m[0] in roles]
    if not missing:
        return {}
    starts = sorted({m[3] for m in missing})
    filled = await backfill_role_quarters(hass, roles, starts)
    wanted = {(m[0], m[3]) for m in missing}
    return {
        key: item.kwh
        for key, item in filled.items()
        if key in wanted and item.kwh is not None
    }


def merge_overlay(
    records: Sequence[DayRecord], overlay: Overlay | None
) -> list[DayRecord]:
    """Copies of ``records`` with overlay quarters filled; inputs never mutate."""
    if not overlay:
        return list(records)
    out: list[DayRecord] = []
    for record in records:
        role_kwh = {role: list(series) for role, series in record.role_kwh.items()}
        changed = False
        for role, series in role_kwh.items():
            for i in range(min(record.interval_count, len(series))):
                if series[i] is not None:
                    continue
                value = overlay.get(
                    (role, interval_start_utc(record.day, i, _tz_of(record)))
                )
                if value is not None:
                    series[i] = value
                    changed = True
        out.append(
            dataclasses.replace(record, role_kwh=role_kwh) if changed else record
        )
    return out


def overlay_diagnostics(overlay: Overlay | None) -> dict[str, Any]:
    """Back-filled quarters with their provenance (diagnostics block)."""
    items = sorted((overlay or {}).items(), key=lambda kv: (kv[0][1], kv[0][0]))
    return {
        "provenance": RECORDER_BACKFILL,
        "quarters_filled": len(items),
        "quarters": [
            {
                "role": role,
                "start_utc": start.isoformat(),
                "kwh": round(kwh, 4),
                "provenance": RECORDER_BACKFILL,
            }
            for (role, start), kwh in items
        ],
    }
