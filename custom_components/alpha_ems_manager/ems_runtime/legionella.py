"""Persisted legionella run recogniser, fed from the per-sample tick.

The tracker lives on the coordinator (``legionella_tracker``), is restored from
the runtime store section ``legionella`` and is fed whether or not boiler
planning is on. Read only towards devices: nothing is written to them.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from ..const import BOILER_TEMP_RANGE_C, CONF_BOILER_TEMPERATURE_ENTITY
from ..ems.assets.boiler_legionella import LegionellaTracker
from ..ems_runner import _temperature, ev_options
from .roles import read_role_w

_LOGGER = logging.getLogger(__name__)

LEGIONELLA_KEY = "legionella"


def restore_legionella(coord: Any) -> LegionellaTracker:
    """The coordinator's tracker, restored from the runtime store once."""
    tracker = getattr(coord, "legionella_tracker", None)
    store = getattr(coord, "runtime_store", None)
    if store is not None:
        tracker = LegionellaTracker.from_dict(store.get(LEGIONELLA_KEY))
    elif not isinstance(tracker, LegionellaTracker):
        tracker = LegionellaTracker()
    coord.legionella_tracker = tracker
    return tracker


def persist_legionella(coord: Any) -> None:
    """Hand the tracker to the runtime store (debounced); never raises."""
    store = getattr(coord, "runtime_store", None)
    tracker = getattr(coord, "legionella_tracker", None)
    if store is None or tracker is None:
        return
    try:
        store.set_section(LEGIONELLA_KEY, tracker.to_dict())
    except Exception as err:
        _LOGGER.warning(
            "EMS legionella state could not be saved (%s: %s)", type(err).__name__, err
        )


def feed_legionella(coord: Any, now: datetime) -> None:
    """Feed one tank sample to the tracker; persist when a run closes. Never raises."""
    try:
        tracker = getattr(coord, "legionella_tracker", None)
        if tracker is None:
            return
        temp = _temperature(
            coord,
            ev_options(coord).get(CONF_BOILER_TEMPERATURE_ENTITY),
            bounds=BOILER_TEMP_RANGE_C,
        )
        if temp is None:
            return
        entities = getattr(coord, "_role_entities", {}).get("boiler")
        power = read_role_w(coord.hass, entities) if entities else None
        if tracker.observe(now, temp, power):
            persist_legionella(coord)
    except Exception as err:
        _LOGGER.debug("EMS legionella feed skipped (%s)", type(err).__name__)
