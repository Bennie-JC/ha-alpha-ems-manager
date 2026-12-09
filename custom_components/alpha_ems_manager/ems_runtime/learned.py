"""Learned-state persistence and battery learning for the coordinator."""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

from homeassistant.util import dt as dt_util

from ..battery_history import samples_from_records
from ..const import EMS_STORE_DATA_KEY
from ..ems.forecast.battery_learn import BatteryEstimate, estimate

_LOGGER = logging.getLogger(__name__)


def persist_learned(coord: Any) -> None:
    """Hand the learned state to its store (debounced); never raises."""
    if coord.ems_store is None:
        return
    try:
        coord.ems_store.async_save(coord.ems_learned)
    except Exception as err:
        _LOGGER.warning(
            "EMS learned state could not be saved (%s: %s)",
            type(err).__name__,
            err,
        )


def schedule_battery_learning(coord: Any) -> None:
    """Start the daily battery learning job when the local date changed."""
    today = dt_util.now().date()
    if coord._battery_learn_day == today:
        return
    coord._battery_learn_day = today
    coord.hass.async_create_task(coord.async_learn_battery())


async def learn_battery(coord: Any) -> None:
    """Estimate the battery model and persist it; never raises."""
    try:
        store = coord.hass.data.get(EMS_STORE_DATA_KEY, {}).get(coord.entry.entry_id)
        capacity = getattr(coord.config, "battery_capacity_kwh", None)
        if store is None or not capacity or capacity <= 0:
            return
        records = list(coord.store.days.values())

        def _learn() -> BatteryEstimate:
            return estimate(samples_from_records(records, capacity), capacity)

        result = await coord.hass.async_add_executor_job(_learn)
        # ``ems_learned`` is the single in-memory state shared with the
        # per-quarter save, so neither path can overwrite the other.
        learned = dataclasses.replace(
            coord.ems_learned, battery=dataclasses.asdict(result)
        )
        store.async_save(learned)
        coord.ems_learned = learned
        coord.learned_battery = result
    except Exception as err:
        _LOGGER.debug("battery learning skipped: %s", err)
