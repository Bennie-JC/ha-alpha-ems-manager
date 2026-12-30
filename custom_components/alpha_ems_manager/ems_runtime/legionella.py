"""Persisted legionella run recogniser, fed from the per-sample tick.

The tracker lives on the coordinator (``legionella_tracker``), is restored from
the runtime store section ``legionella`` and is fed whether or not boiler
planning is on. Read only towards devices: nothing is written to them.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from ..const import BOILER_TEMP_RANGE_C, CONF_BOILER_TEMPERATURE_ENTITY
from ..ems.assets.boiler_legionella import (
    LEGIONELLA_MAX_WINDOWS,
    LEGIONELLA_MIN_C,
    LegionellaTracker,
)
from ..ems_runner import (
    MAX_STEPS,
    _boiler_build,
    _legionella_due_steps,
    _temperature,
    ev_options,
)
from ..year_stats import read_hourly_statistics
from .roles import read_role_w

_LOGGER = logging.getLogger(__name__)

LEGIONELLA_KEY = "legionella"
BACKFILL_DAYS = 28
BACKFILL_MIN_HOURS = 1
BACKFILL_MIN_MEAN_C = 58.0
BACKFILL_MIN_PEAK_C = 61.0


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


def plan_holds_legionella(coord: Any, now: datetime) -> bool | None:
    """Whether the boiler plan holds the legionella due day now; None if no plan.

    Same condition as the ``heat_up_reason == legionella`` attribute. Attribution
    by plan content, not proof of causation. Never raises.
    """
    try:
        inputs = _boiler_build(coord, ev_options(coord), MAX_STEPS, now, False)[1]
        if inputs is None:
            return None
        tracker = coord.legionella_tracker
        return len(_legionella_due_steps(tracker.last_cycle, now, MAX_STEPS)) > 0
    except Exception:
        return None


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
        planned: bool | None = None
        if not tracker.run_open and temp > LEGIONELLA_MIN_C:
            planned = plan_holds_legionella(coord, now)  # only at a run's start
        if tracker.observe(now, temp, power, planned):
            persist_legionella(coord)
    except Exception as err:
        _LOGGER.debug("EMS legionella feed skipped (%s)", type(err).__name__)


def _row_start(row: Any) -> datetime | None:
    start = row.get("start")
    if isinstance(start, datetime):
        return start.astimezone(UTC)
    if isinstance(start, (int, float)):
        return datetime.fromtimestamp(float(start), UTC)
    return None


def windows_from_hourly_rows(rows: Any) -> list[dict[str, object]]:
    """Run windows in hourly statistic rows.

    A row qualifies with max >= 61 C and mean > 58 C; one qualifying hour is
    enough, consecutive rows merge into one window.
    """
    hours: list[tuple[datetime, float]] = []
    for row in sorted(
        (r for r in rows or () if _row_start(r) is not None), key=_row_start
    ):
        mean, peak = row.get("mean"), row.get("max")
        if (
            mean is None
            or peak is None
            or not (
                float(mean) > BACKFILL_MIN_MEAN_C and float(peak) >= BACKFILL_MIN_PEAK_C
            )
        ):
            hours.append((_row_start(row), float("nan")))  # type: ignore[arg-type]
            continue
        hours.append((_row_start(row), float(peak)))  # type: ignore[arg-type]
    windows: list[dict[str, object]] = []
    run: list[tuple[datetime, float]] = []

    def close() -> None:
        peaks = [p for _, p in run]
        if len(run) >= BACKFILL_MIN_HOURS and max(peaks) >= BACKFILL_MIN_PEAK_C:
            windows.append(
                {
                    "start": run[0][0].isoformat(),
                    "end": (run[-1][0] + timedelta(hours=1)).isoformat(),
                    "peak_c": max(peaks),
                    "source": "stats",
                }
            )

    for start, peak in hours:
        if peak != peak:  # not above 60 this hour
            close()
            run = []
            continue
        if run and start - run[-1][0] != timedelta(hours=1):
            close()
            run = []
        run.append((start, peak))
    close()
    return windows


async def async_backfill_legionella(coord: Any, now: datetime | None = None) -> None:
    """Rebuild the run windows from recorder statistics when nothing is stored.

    Read only and never raises (except cancellation): a recorder error is logged
    once and the tracker stays empty.
    """
    try:
        entity = ev_options(coord).get(CONF_BOILER_TEMPERATURE_ENTITY)
        tracker = getattr(coord, "legionella_tracker", None)
        if not entity or tracker is None:
            return
        if tracker.last_cycle is not None or tracker.windows:
            return
        from homeassistant.components.recorder import get_instance

        end = now or datetime.now(UTC)
        start = end - timedelta(days=BACKFILL_DAYS)
        rows = await get_instance(coord.hass).async_add_executor_job(
            read_hourly_statistics, coord.hass, {entity}, start, end, {"mean", "max"}
        )
        if tracker.last_cycle is not None or tracker.windows:
            return  # a live run closed while the read was pending
        found = windows_from_hourly_rows((rows or {}).get(entity))
        if not found:
            return
        tracker.windows = found[-LEGIONELLA_MAX_WINDOWS:]
        newest = found[-1]
        tracker.last_cycle = datetime.fromisoformat(str(newest["start"]))
        tracker.peak_c = float(newest["peak_c"])  # type: ignore[arg-type]
        persist_legionella(coord)
    except asyncio.CancelledError:
        raise
    except Exception as err:
        _LOGGER.warning(
            "EMS legionella backfill skipped (%s: %s)", type(err).__name__, err
        )
