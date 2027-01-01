"""Bounded record of the boiler plan error per settled day (shadow, no reader).

One ``.storage`` document per entry: ``{"days": {iso_day: record}}``. A record
holds aggregates only, per quarter band of the day: planned and measured boiler
energy, their difference and the mean measured water temperature. Nothing here
reads back into the planner or any write path; the section is learned data for
a later reader. At most ``MAX_DAYS`` days are kept (the newest). A document that
cannot be read loads empty.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from datetime import date
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

BOILER_PLAN_ERROR_STORAGE_KEY = f"{DOMAIN}.{{entry_id}}.boiler_plan_error"
BOILER_PLAN_ERROR_STORAGE_VERSION = 1
BOILER_PLAN_ERROR_SAVE_DELAY = 60
#: Days kept; older records are dropped on every write and every load.
MAX_DAYS = 28
#: The day is cut into this many equal bands of quarters.
BANDS = 4


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _at(series: Sequence[Any] | None, i: int) -> float | None:
    if series is None or i >= len(series):
        return None
    return _num(series[i])


def build_day_record(
    day: date,
    planned_kwh: Sequence[Any] | None,
    measured_kwh: Sequence[Any] | None,
    temp_c: Sequence[Any] | None,
    quarters: int,
) -> dict[str, Any] | None:
    """Aggregate one day into ``BANDS`` bands; ``None`` when nothing is covered.

    Only quarters with a planned and a measured value count. ``delta_kwh`` is
    measured minus planned. A band without a covered quarter has ``None``
    figures (never 0). The temperature is the mean of the measured samples of
    the band (the plan carries no temperature series).
    """
    count = max(int(quarters), 0)
    if count <= 0:
        return None
    acc = [[0.0, 0.0, 0, 0.0, 0] for _ in range(BANDS)]
    covered = 0
    for i in range(count):
        band = acc[min(i * BANDS // count, BANDS - 1)]
        temp = _at(temp_c, i)
        if temp is not None:
            band[3] += temp
            band[4] += 1
        plan, meas = _at(planned_kwh, i), _at(measured_kwh, i)
        if plan is None or meas is None:
            continue
        covered += 1
        band[0] += plan
        band[1] += meas
        band[2] += 1
    if covered == 0:
        return None
    bands = []
    for plan, meas, n, temp_sum, temp_n in acc:
        bands.append(
            {
                "n": n,
                "planned_kwh": round(plan, 4) if n else None,
                "measured_kwh": round(meas, 4) if n else None,
                "delta_kwh": round(meas - plan, 4) if n else None,
                "temp_mean_c": round(temp_sum / temp_n, 1) if temp_n else None,
            }
        )
    return {
        "day": day.isoformat(),
        "coverage": round(covered / count, 4),
        "bands": bands,
    }


def decode_day(value: Any, key: str) -> dict[str, Any] | None:
    """A stored record or ``None`` when it is not a well-formed record."""
    if not isinstance(value, dict):
        return None
    try:
        date.fromisoformat(key)
    except ValueError:
        return None
    raw = value.get("bands")
    if not isinstance(raw, list) or len(raw) != BANDS:
        return None
    bands = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        n = item.get("n")
        bands.append(
            {
                "n": n if isinstance(n, int) and not isinstance(n, bool) else 0,
                "planned_kwh": _num(item.get("planned_kwh")),
                "measured_kwh": _num(item.get("measured_kwh")),
                "delta_kwh": _num(item.get("delta_kwh")),
                "temp_mean_c": _num(item.get("temp_mean_c")),
            }
        )
    return {"day": key, "coverage": _num(value.get("coverage")), "bands": bands}


def prune_days(days: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The newest ``MAX_DAYS`` records (ISO keys sort by date)."""
    return {k: days[k] for k in sorted(days)[-MAX_DAYS:]}


class BoilerPlanErrorStore:
    """Bounded plan-error day records of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            BOILER_PLAN_ERROR_STORAGE_VERSION,
            BOILER_PLAN_ERROR_STORAGE_KEY.format(entry_id=entry_id),
        )
        self.days: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Load the document; any problem leaves the store empty."""
        self.days = {}
        try:
            raw = await self._store.async_load()
            days = raw.get("days") if isinstance(raw, dict) else None
            if isinstance(days, dict):
                for key, value in days.items():
                    record = decode_day(value, str(key))
                    if record is not None:
                        self.days[record["day"]] = record
                self.days = prune_days(self.days)
        except Exception as err:  # learned data only: never block setup
            self.days = {}
            _LOGGER.warning(
                "Boiler plan error store could not be read (%s); starting empty",
                type(err).__name__,
            )

    def record_day(self, record: dict[str, Any] | None) -> None:
        """Add or replace one day (one record per day) and save soon."""
        if record is None:
            return
        self.days[record["day"]] = record
        self.days = prune_days(self.days)
        self.schedule_save()

    def _data(self) -> dict[str, Any]:
        return {"days": dict(prune_days(self.days))}

    def schedule_save(self) -> None:
        """Save soon (delayed, so a burst of settlements is one write)."""
        self._store.async_delay_save(self._data, BOILER_PLAN_ERROR_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the current days now (stop and unload)."""
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the stored file and drop the days (entry removal)."""
        self.days = {}
        await self._store.async_remove()
