"""Day counter pairs from HA long-term statistics: synthetic data only."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY,
)
from custom_components.alpha_ems_manager.ems_runtime.finance_backfill import (
    day_counter_pairs,
)

P1I, P1E, INVI, INVE = "sensor.p1i", "sensor.p1e", "sensor.invi", "sensor.inve"
OPTIONS = {
    CONF_GRID_IMPORT_ENERGY_ENTITY: P1I,
    CONF_GRID_EXPORT_ENERGY_ENTITY: P1E,
    CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY: INVI,
    CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY: INVE,
}
DAY = date(2027, 3, 5)
MIDNIGHT = datetime(2027, 3, 5, 0, 0, tzinfo=UTC)
START_HOUR = MIDNIGHT - timedelta(hours=1)
END_HOUR = MIDNIGHT + timedelta(hours=23)


@pytest.fixture(autouse=True)
def _utc_days():
    from homeassistant.util import dt as dt_util

    before = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(UTC)
    yield
    dt_util.set_default_time_zone(before)


def _rows(start, end, mid=None):
    rows = [{"start": START_HOUR, "sum": start}, {"start": END_HOUR, "sum": end}]
    if mid is not None:
        rows.insert(1, {"start": MIDNIGHT + timedelta(hours=5), "sum": mid})
    return rows


class _Recorder:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    async def async_add_executor_job(self, func, *args):
        self.calls.append(args)
        return {e: v for e, v in self.rows.items() if e in args[1]}


def _hass(unit="kWh"):
    return SimpleNamespace(
        config=SimpleNamespace(components={"recorder"}),
        states=SimpleNamespace(
            get=lambda e: SimpleNamespace(attributes={"unit_of_measurement": unit})
        ),
        services=None,
    )


def _coord(options=OPTIONS):
    return SimpleNamespace(entry=SimpleNamespace(data={}, options=options))


async def _run(rows, hass=None, options=OPTIONS):
    rec = _Recorder(rows)
    with patch("homeassistant.components.recorder.get_instance", return_value=rec):
        return await day_counter_pairs(hass or _hass(), _coord(options), DAY), rec


async def test_all_four_pairs() -> None:  # AC-1
    rows = {
        P1I: _rows(100.0, 110.0),
        P1E: _rows(50.0, 52.5),
        INVI: _rows(200.0, 209.0),
        INVE: _rows(70.0, 73.0),
    }
    out, rec = await _run(rows)
    assert out["p1_import"] == (100.0, 110.0)
    assert out["p1_export"] == (50.0, 52.5)
    assert out["inv_import"] == (200.0, 209.0)
    assert out["inv_export"] == (70.0, 73.0)
    assert out["reasons"] == {}
    assert len(rec.calls) == 1


async def test_wh_is_converted() -> None:  # AC-1
    rows = {e: _rows(1000.0, 2500.0) for e in (P1I, P1E, INVI, INVE)}
    out, _ = await _run(rows, hass=_hass("Wh"))
    assert out["p1_import"] == pytest.approx((1.0, 2.5))


async def test_unconfigured_counter_is_no_sensor() -> None:  # AC-2
    options = {k: v for k, v in OPTIONS.items() if v != INVI}
    out, _ = await _run({P1I: _rows(1.0, 2.0)}, options=options)
    assert out["inv_import"] is None
    assert out["reasons"]["inv_import"] == "no_sensor"
    assert out["p1_import"] == (1.0, 2.0)


@pytest.mark.parametrize("missing", ["start", "end"])
async def test_missing_boundary_hour_is_gap(missing) -> None:  # AC-2
    rows = _rows(1.0, 2.0)
    rows = rows[1:] if missing == "start" else rows[:1]
    out, _ = await _run({P1I: rows})
    assert out["p1_import"] is None
    assert out["reasons"]["p1_import"] == "statistics_gap"


async def test_decreasing_sum_is_reset() -> None:  # AC-2
    out, _ = await _run({P1I: _rows(100.0, 120.0, mid=90.0)})
    assert out["p1_import"] is None
    assert out["reasons"]["p1_import"] == "counter_reset"


async def test_unsupported_unit_and_no_series_are_none() -> None:  # AC-2
    out, _ = await _run({}, hass=_hass("MJ"))
    assert all(out[n] is None for n in ("p1_import", "inv_export"))
    assert out["reasons"]["p1_import"] == "statistics_gap"
    out, _ = await _run({})
    assert out["reasons"]["p1_export"] == "statistics_gap"


async def test_one_gap_keeps_the_other_pairs() -> None:  # AC-3
    rows = {
        P1I: _rows(100.0, 110.0),
        P1E: _rows(5.0, 6.0, mid=4.0),
        INVI: _rows(200.0, 209.0)[:1],
        INVE: _rows(70.0, 73.0),
    }
    out, _ = await _run(rows)
    assert out["p1_import"] == (100.0, 110.0)
    assert out["inv_export"] == (70.0, 73.0)
    assert out["p1_export"] is None and out["inv_import"] is None
    assert out["reasons"] == {
        "p1_export": "counter_reset",
        "inv_import": "statistics_gap",
    }


async def test_no_recorder_is_all_none() -> None:  # AC-2
    hass = _hass()
    hass.config.components = set()
    out, rec = await _run({P1I: _rows(1.0, 2.0)}, hass=hass)
    assert out["p1_import"] is None
    assert rec.calls == []
