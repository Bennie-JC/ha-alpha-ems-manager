"""Map stored quarter history to ``QuarterSample`` input for the battery learner.

The history holds no battery AC series, so the net battery flow of a quarter is
derived from the energy balance ``net = pv + grid_import - measured -
grid_export`` (positive = charging). Pure: no Home Assistant imports, no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .ems.forecast.battery_learn import QuarterSample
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
