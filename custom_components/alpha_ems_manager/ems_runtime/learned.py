"""Learned-state persistence and battery learning for the coordinator."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Any

from homeassistant.util import dt as dt_util

from ..battery_history import samples_from_records
from ..const import EMS_STORE_DATA_KEY
from ..ems.forecast.battery_learn import BatteryEstimate, estimate
from ..ems.forecast.cop_learn import fit_cop, gate_cop
from ..ems.forecast.device_roles import resolve_device_roles
from ..ems.forecast.load import BiasCorrectedLoadForecaster
from ..ems.forecast.thermal import DEFAULT_COP_COOLING, DEFAULT_COP_HEATING
from ..ems.forecast.weather_errors import learn_error_table
from ..ems.forecast.weather_obs import ObsBuffer
from ..ems_bridge import entry_options
from ..ems_history import (
    FixedSeriesForecaster,
    base_quarter_kwh,
    ensure_load_basis,
    flex_roles,
    load_basis,
    teach_pv_quarter,
)
from ..storage_reader import all_days
from .quality import store_weather_quality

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


def apply_cop_gate(coord: Any) -> None:
    """Gate the learned COP, store it under ``thermal["cop"]`` and persist once.

    Rows come from ``coord.ems_cop_samples`` (empty when absent: every mode
    keeps its prior). Replaces the frozen state, so ``load`` and ``pv`` carry
    over untouched. Never raises.
    """
    try:
        rows = tuple(getattr(coord, "ems_cop_samples", None) or ())
        prior = (DEFAULT_COP_HEATING, DEFAULT_COP_COOLING)
        result = gate_cop(rows, fit_cop(rows, *prior), prior)
        state = coord.ems_learned
        coord.ems_learned = dataclasses.replace(
            state, thermal={**state.thermal, "cop": result}
        )
    except Exception as err:
        _LOGGER.warning("EMS COP gate failed (%s: %s)", type(err).__name__, err)
    persist_learned(coord)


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
        records = all_days(coord)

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
    role_kwh: Mapping[str, float | None] | None = None,
) -> None:
    """Teach the EMS-NG load learner one realised quarter; never raises.

    With classified flexible sub-meters the learner trains on base load (the
    roles' energy is taken out); a changed basis first drops the learned bias.
    """
    try:
        flex = flex_roles(resolve_device_roles(entry_options(coord)))
        coord.ems_learned = ensure_load_basis(coord.ems_learned, load_basis(flex))
        issued = coord._ems_issued_load.get(result.start_utc)
        if issued is None or result.energy_kwh is None:
            return
        actual = base_quarter_kwh(
            result.energy_kwh, ev_kwh, ev_expected, role_kwh, flex
        )
        if actual is None:
            return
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


def record_outdoor(coord: Any, now: datetime, temperature_c: float | None) -> None:
    """Record one outdoor sample; persist only when an hour closed; never raises."""
    try:
        weather = coord.ems_learned.weather
        buf = ObsBuffer.from_state(weather.get("obs"))
        closed_before = buf.hours_closed
        buf.add(now, temperature_c)
        coord.ems_learned = dataclasses.replace(
            coord.ems_learned, weather={**weather, "obs": buf.to_state()}
        )
        if buf.hours_closed != closed_before:
            apply_cop_gate(coord)  # persists once
    except Exception as err:
        _LOGGER.warning(
            "EMS outdoor temperature record failed (%s: %s)", type(err).__name__, err
        )


def teach_weather_errors(coord: Any, tz: tzinfo) -> None:
    """Learn the weather bias and sigma per lead bucket and persist once.

    ``tz`` is the local zone of the daily trigger; pairing itself is in UTC.
    Never raises.
    """
    try:
        weather = coord.ems_learned.weather
        obs = {
            int(hour.timestamp()): value
            for hour, value in ObsBuffer.from_state(weather.get("obs")).hourly()
            if value is not None
        }
        issues = weather.get("issues")
        table = learn_error_table(
            issues if isinstance(issues, list) else [],
            obs,
            dt_util.utcnow().timestamp(),
        )
        coord.ems_learned = dataclasses.replace(
            coord.ems_learned, weather={**weather, "error_table": table}
        )
        persist_learned(coord)
    except Exception as err:
        _LOGGER.warning(
            "EMS weather error learning failed (%s: %s)", type(err).__name__, err
        )


def schedule_weather_learning(coord: Any, now: datetime, tz: tzinfo) -> None:
    """Run the weather learning inline once per local day."""
    today = now.astimezone(tz).date()
    if coord._weather_learn_day == today:
        return
    coord._weather_learn_day = today
    teach_weather_errors(coord, tz)
    store_weather_quality(coord, now, tz)
