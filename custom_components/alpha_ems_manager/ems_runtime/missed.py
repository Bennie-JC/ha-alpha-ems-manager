"""Missed value and shadow curtailment per closed local day (insight only).

The LP solves run in the executor, never in the event loop. Nothing here writes
to the inverter. A day with a gap in its inputs is skipped and the previous
report is kept.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date, timedelta
from functools import partial
from typing import Any

from homeassistant.util import dt as dt_util

from ..const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_PV_CURTAIL_SUPPORTED,
    DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
)
from ..ems.assets.pv import InverterSpec
from ..ems.insight.missed import curtailment_value, missed_value
from ..ems.optimizer.margins import wear_dc_from_ac_option
from ..ems_bridge import _battery, entry_options, snapshot_from_coordinator
from ..ems_insight_inputs import (
    MISSED_STORED_VALUE_EUR_KWH,
    build_day_inputs,
    build_missed_problem,
)

_LOGGER = logging.getLogger(__name__)


def _wear(options: Any) -> float:
    value = options.get(
        CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
        DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    )
    if isinstance(value, bool) or not isinstance(value, int | float):
        return DEFAULT_BATTERY_THROUGHPUT_COST_EUR_PER_KWH
    return max(0.0, float(value))


def on_day_close(coord: Any, day: date, tz: Any) -> None:
    """Schedule the replay of the closed ``day``; never raises."""
    try:
        coord.hass.async_create_task(async_close_day(coord, day, tz))
    except Exception as err:
        _LOGGER.warning(
            "Missed value for %s not scheduled (%s: %s)", day, type(err).__name__, err
        )


async def async_close_day(coord: Any, day: date, tz: Any) -> None:
    """Compute and store the reports of one closed day; never raises."""
    try:
        record = coord.store.days.get(day)
        if record is None:
            return
        capacity = getattr(coord.config, "battery_capacity_kwh", None)
        previous = coord.store.days.get(day - timedelta(days=1))
        prev_soc = None
        if previous is not None and previous.interval_count > 0:
            prev_soc = previous.soc_at(previous.interval_count - 1)
        inputs = (
            build_day_inputs(
                record, coord._day_prices.get(day, {}), float(capacity), prev_soc, tz
            )
            if capacity
            else None
        )
        if inputs is None:
            _LOGGER.debug("Missed value for %s skipped: incomplete inputs", day)
            return
        options = entry_options(coord)
        snapshot = snapshot_from_coordinator(coord, dt_util.utcnow())
        battery = _battery(snapshot)
        if battery is None:
            _LOGGER.debug("Missed value for %s skipped: no battery model", day)
            return
        band = battery.bands[0]
        wear = wear_dc_from_ac_option(
            _wear(options), band.eta_charge, band.eta_discharge
        )
        battery = replace(battery, wear_eur_per_dc_kwh=wear)
        ac = snapshot.inverter_max_ac_kw
        if ac is None:
            ac = battery.max_charge_kw + battery.max_discharge_kw
        make_problem = partial(
            build_missed_problem,
            battery=battery,
            inverter=InverterSpec(max_ac_kw=ac, curtail_supported=False),
            max_export_kw=snapshot.max_export_kw,
        )
        report = await coord.hass.async_add_executor_job(
            missed_value,
            inputs.run,
            inputs.actuals,
            make_problem,
            wear,
            MISSED_STORED_VALUE_EUR_KWH,
            False,
        )
        coord.insight_reports["missed"] = report
        if options.get(CONF_PV_CURTAIL_SUPPORTED, False) is True:
            try:
                coord.insight_reports[
                    "curtailment"
                ] = await coord.hass.async_add_executor_job(
                    curtailment_value,
                    inputs.actuals,
                    inputs.run.soc_start_kwh,
                    inputs.run.end_soc_kwh,
                    make_problem,
                )
            except Exception as err:
                _LOGGER.warning(
                    "Curtailment value for %s failed (%s: %s)",
                    day,
                    type(err).__name__,
                    err,
                )
    except Exception as err:
        _LOGGER.warning(
            "Missed value for %s failed (%s: %s)", day, type(err).__name__, err
        )
