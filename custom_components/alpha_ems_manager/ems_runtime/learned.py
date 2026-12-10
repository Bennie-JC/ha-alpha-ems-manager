"""Learned-state persistence and battery learning for the coordinator."""

from __future__ import annotations

import dataclasses
import logging
from datetime import tzinfo
from typing import Any

from homeassistant.util import dt as dt_util

from ..battery_history import samples_from_records
from ..const import EMS_STORE_DATA_KEY
from ..ems.forecast.battery_learn import BatteryEstimate, estimate
from ..ems.forecast.load import BiasCorrectedLoadForecaster
from ..ems_history import FixedSeriesForecaster, teach_pv_quarter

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


def teach_load(
    coord: Any,
    result: Any,
    ev_kwh: float | None,
    ev_expected: bool,
    tz: tzinfo,
) -> None:
    """Teach the EMS-NG load learner one realised quarter; never raises."""
    try:
        issued = coord._ems_issued_load.get(result.start_utc)
        if issued is None or result.energy_kwh is None:
            return
        if ev_expected and ev_kwh is None:
            return
        actual = max(result.energy_kwh - (ev_kwh or 0.0), 0.0)
        state = coord.ems_learned.load
        if state:
            learner = BiasCorrectedLoadForecaster.from_state(
                state, FixedSeriesForecaster(None)
            )
        else:
            learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
        learner.record(result.start_utc.astimezone(tz), actual, issued)
        coord.ems_learned = dataclasses.replace(
            coord.ems_learned, load=learner.to_state()
        )
    except Exception as err:
        _LOGGER.warning(
            "EMS load learner update failed (%s: %s)", type(err).__name__, err
        )


def teach_pv(coord: Any, result: Any, pv_kwh: float | None, tz: tzinfo) -> None:
    """Teach the EMS-NG PV correction one realised quarter; never raises."""
    try:
        issued = coord._ems_issued_pv.get(result.start_utc)
        if issued is None or pv_kwh is None:
            return
        state = teach_pv_quarter(
            coord.ems_learned.pv, result.start_utc.astimezone(tz), pv_kwh, issued
        )
        coord.ems_learned = dataclasses.replace(coord.ems_learned, pv=state)
    except Exception as err:
        _LOGGER.warning(
            "EMS PV correction update failed (%s: %s)", type(err).__name__, err
        )
