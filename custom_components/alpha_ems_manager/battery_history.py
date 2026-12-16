"""Map stored quarter history to ``QuarterSample`` input for the battery learner.

The history holds no battery AC series, so the net battery flow of a quarter is
derived from the energy balance ``net = pv + grid_import - measured -
grid_export`` (positive = charging). Pure: no Home Assistant imports, no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .ems.forecast.battery_learn import MIN_SPAN_DAYS, QuarterSample
from .storage import DayRecord, utc_midnight

#: Net flow below this (kWh per quarter) counts as idle: above sensor noise. A
#: 40 W standby is only 0.01 kWh per quarter, which the SoC decline measures.
IDLE_NET_KWH = 0.025
QUARTER = timedelta(minutes=15)
_QUARTER_H = 0.25


def _num(series: list[float | None], index: int) -> float | None:
    if index >= len(series):
        return None
    value = series[index]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


#: ``match`` values reported by ``select_consistent_days``.
MATCH_MATCHED = "matched"  # only days of the current fingerprint were used
MATCH_LEGACY_FALLBACK = "legacy_fallback"  # matching days too few: untagged added
MATCH_NO_FINGERPRINT = "no_fingerprint"  # current set unknown: nothing to compare


def select_consistent_days(
    records: Iterable[DayRecord],
    fingerprint: str | None,
    *,
    single_device: bool | None = None,
    min_days: int = MIN_SPAN_DAYS,
) -> tuple[list[DayRecord], dict[str, Any]]:
    """Keep only days recorded from the current energy-source set.

    Days tagged with another fingerprint are never used: the grid and the PV/load
    series may come from different meters, and mixing them shifts the derived
    round trip. Untagged legacy days are added only when the matching tagged days
    alone are fewer than ``min_days``. Without a current fingerprint nothing can
    be compared, so every day is kept and the result says so. Pure.
    """
    days = list(records)
    if not fingerprint:
        used, legacy, match = days, 0, MATCH_NO_FINGERPRINT
    else:
        matching: list[DayRecord] = []
        untagged: list[DayRecord] = []
        for rec in days:
            tag = getattr(rec, "source_tag", None)
            tag_fp = tag.get("fingerprint") if isinstance(tag, dict) else None
            if tag_fp is None:
                untagged.append(rec)
            elif tag_fp == fingerprint:
                matching.append(rec)
        if len(matching) >= min_days:
            used, legacy, match = matching, 0, MATCH_MATCHED
        else:
            keep = {id(r) for r in matching} | {id(r) for r in untagged}
            used = [r for r in days if id(r) in keep]
            legacy = len(untagged)
            match = MATCH_LEGACY_FALLBACK if untagged else MATCH_MATCHED
    info = {
        "match": match,
        "fingerprint": fingerprint or None,
        "days_used": len(used),
        "days_skipped": len(days) - len(used),
        "legacy_days_used": legacy,
        "mixed_meter_devices": single_device is False,
    }
    return used, info


def samples_from_records(
    records: Iterable[DayRecord], configured_capacity_kwh: float
) -> list[QuarterSample]:
    """Build chronological samples; quarters with a missing series are dropped."""
    out: list[QuarterSample] = []
    prev_soc: float | None = None
    prev_end: datetime | None = None
    for record in sorted(records, key=lambda r: r.day):
        try:
            midnight = utc_midnight(record.day, ZoneInfo(record.tz_key))
        except Exception:  # unknown timezone key: the day cannot be placed
            prev_soc = prev_end = None
            continue
        for i in range(len(record.measured)):
            start = midnight + i * QUARTER
            if prev_end != start:
                prev_soc = None
            prev_end = start + QUARTER
            soc = _num(record.soc, i)
            before, prev_soc = prev_soc, soc
            values = [
                _num(s, i)
                for s in (
                    record.measured,
                    record.soc,
                    record.pv,
                    record.grid_import,
                    record.grid_export,
                )
            ]
            if any(v is None for v in values):
                continue
            measured, soc_pct, pv, imp, exp = values
            net = pv + imp - measured - exp
            out.append(
                QuarterSample(
                    start=start,
                    dt_h=_QUARTER_H,
                    soc_kwh=soc_pct / 100.0 * configured_capacity_kwh,
                    charge_ac_kwh=max(net, 0.0),
                    discharge_ac_kwh=max(-net, 0.0),
                    idle=abs(net) < IDLE_NET_KWH and before is not None,
                )
            )
    return out
