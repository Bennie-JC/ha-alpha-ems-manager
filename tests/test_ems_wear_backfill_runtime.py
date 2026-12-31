"""Wear exposure backfill: recorder read, clamps and startup wiring (synthetic)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
)
from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    WearExposureState,
)
from custom_components.alpha_ems_manager.ems_runtime.wear_backfill import (
    async_backfill_wear_exposure,
)

CHG, DIS = "sensor.chg", "sensor.dis"
NOW = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
FIRST = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
OPTIONS = {
    CONF_BATTERY_CHARGE_ENERGY_ENTITY: CHG,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY: DIS,
}


@pytest.fixture(autouse=True)
def _utc_days():
    from homeassistant.util import dt as dt_util

    before = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(UTC)
    yield
    dt_util.set_default_time_zone(before)


async def _no_ev_sessions():
    """The EV session store of a fresh install (#3572): no sessions, no snapshot."""
    return [], None


async def _no_plan_snapshots():
    """The plan snapshots of a fresh install (#3829): none stored."""
    return {}


async def _no_registered_kwh(*_args):
    """The registered kWh of a fresh install (#4212): nothing stored."""
    return {}


async def _no_open_run(*_args):
    """The open session build-up of a fresh install: nothing stored."""
    return [], [], None


def _rows(days, per_hour=0.5, skip=(), reset_at=None, start=FIRST):
    """Cumulative hourly sums, 0.5 kWh per hour by default."""
    rows, total = [], 0.0
    for i in range(days * 24):
        if i in skip:
            total += per_hour
            continue
        total = per_hour if i == reset_at else total + per_hour
        rows.append({"start": start + timedelta(hours=i), "sum": total})
    return rows


class _Recorder:
    def __init__(self, rows=None, error=None):
        self.rows, self.error, self.calls = rows or {}, error, []

    async def async_add_executor_job(self, func, *args):
        self.calls.append(args)
        if self.error:
            raise self.error
        return self.rows


def _coord(units=("kWh", "kWh"), store=None, state=None, options=OPTIONS):
    unit = {CHG: units[0], DIS: units[1]}
    return SimpleNamespace(
        hass=SimpleNamespace(
            states=SimpleNamespace(
                get=lambda e: SimpleNamespace(
                    state="0", attributes={"unit_of_measurement": unit.get(e)}
                )
            )
        ),
        entry=SimpleNamespace(data={}, options=options),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        runtime_store=store if store is not None else _Store(),
        wear_exposure=state if state is not None else WearExposureState(),
    )


class _Store:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set_section(self, key, value):
        self.data[key] = json.loads(json.dumps(value))
        return True


def _run(coord, rec):
    with patch("homeassistant.components.recorder.get_instance", return_value=rec):
        asyncio.run(async_backfill_wear_exposure(coord, NOW))


def _both(days=3, **kw):
    return {CHG: _rows(days, **kw), DIS: _rows(days, **kw)}


def test_seeds_days_persists_and_skips_with_marker() -> None:  # AC-2, AC-4
    coord = _coord()
    rec = _Recorder(_both(3))
    _run(coord, rec)
    state = coord.wear_exposure
    # 23 deltas on the first day (the first hour has no predecessor), 24 after.
    assert sorted(state.days) == ["2027-01-01", "2027-01-02", "2027-01-03"]
    assert state.days["2027-01-02"]["throughput_kwh"] == 24.0
    assert state.days["2027-01-02"]["source"] == "backfill"
    assert state.backfill_marker == "2027-01-03"
    assert coord.runtime_store.data["wear_exposure"]["backfill_marker"] == "2027-01-03"
    assert rec.calls[0][4] == {"sum"}
    before = json.dumps(state.to_dict(), sort_keys=True)
    rec2 = _Recorder(_both(3))
    _run(coord, rec2)
    assert rec2.calls == []
    assert json.dumps(state.to_dict(), sort_keys=True) == before
    restored = WearExposureState.from_dict(coord.runtime_store.get("wear_exposure"))
    _run(_coord(state=restored), rec2)
    assert rec2.calls == []


def test_counter_reset_gives_no_negative_throughput() -> None:  # AC-5
    coord = _coord()
    _run(coord, _Recorder({CHG: _rows(3, reset_at=30), DIS: _rows(3)}))
    days = coord.wear_exposure.days
    assert all(d["throughput_kwh"] >= 0 for d in days.values())
    # hour 30 of the charge counter dropped: that hour adds 0 (discharge 0.5 only)
    assert days["2027-01-02"]["throughput_kwh"] == 24.0 - 0.5


def test_hour_gap_leaves_day_uncounted() -> None:  # AC-5
    coord = _coord()
    gap = set(range(24, 24 + 8))  # 8 missing hours on day 2 (>= 7 hours lost)
    _run(coord, _Recorder({CHG: _rows(3, skip=gap), DIS: _rows(3, skip=gap)}))
    day = coord.wear_exposure.days["2027-01-02"]
    assert day["step_quarters"] < 72


def test_wh_equals_kwh() -> None:  # AC-5
    kwh = _coord()
    _run(kwh, _Recorder(_both(3)))
    wh = _coord(units=("Wh", "Wh"))
    scaled = {k: [dict(r, sum=r["sum"] * 1000) for r in v] for k, v in _both(3).items()}
    _run(wh, _Recorder(scaled))
    assert wh.wear_exposure.days == kwh.wear_exposure.days


def test_unknown_unit_skips_that_entity(caplog) -> None:  # AC-5
    coord = _coord(units=("kWh", "MJ"))
    _run(coord, _Recorder(_both(3)))
    assert coord.wear_exposure.days["2027-01-02"]["throughput_kwh"] == 12.0
    assert "unsupported unit" in caplog.text


def test_day_above_four_cycles_is_skipped() -> None:  # AC-5
    coord = _coord()
    _run(coord, _Recorder({CHG: _rows(3, per_hour=2.0), DIS: _rows(3, per_hour=2.0)}))
    assert coord.wear_exposure.days == {}
    assert coord.wear_exposure.backfill_marker is None


def test_failed_empty_or_missing_source_changes_nothing() -> None:  # AC-7
    for rec in (
        _Recorder(error=RuntimeError("db")),
        _Recorder({}),
        _Recorder({CHG: [], DIS: []}),
    ):
        coord = _coord()
        _run(coord, rec)
        assert coord.wear_exposure.days == {}
        assert coord.wear_exposure.backfill_marker is None
        assert coord.runtime_store.data == {}
    coord = _coord(options={})
    rec = _Recorder(_both(3))
    _run(coord, rec)
    assert rec.calls == [] and coord.wear_exposure.backfill_marker is None
    # no recorder at all
    coord = _coord()
    with patch(
        "homeassistant.components.recorder.get_instance", side_effect=KeyError("x")
    ):
        asyncio.run(async_backfill_wear_exposure(coord, NOW))
    assert coord.wear_exposure.backfill_marker is None


def test_learned_live_day_survives_through_runtime() -> None:  # AC-3
    state = WearExposureState()
    for q in range(96):
        state.record_quarter("2027-01-02", 50.0 + q % 2, 1.0, 10.0)
    before = json.dumps(state.days["2027-01-02"], sort_keys=True)
    _run(_coord(state=state), _Recorder(_both(3)))
    assert json.dumps(state.days["2027-01-02"], sort_keys=True) == before
    assert "2027-01-03" in state.days


def test_startup_wiring_schedules_the_backfill() -> None:
    from custom_components.alpha_ems_manager import coordinator as cm
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    class _A:
        async def async_load(self, *a):
            return None

    class _RS(_A):
        def get(self, key):
            return None

        def set_section(self, key, value):
            return True

    class _Fake(_A):
        def __init__(self, *a, **kw):
            pass

        async def async_run(self):
            return None

    scheduled = []
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    rec = _Recorder(_both(3, start=today - timedelta(days=4)))

    async def _go():
        coord = SimpleNamespace(
            store=SimpleNamespace(async_load=_A().async_load, execution_revisions={}),
            history=_A(),
            runtime_store=_RS(),
            evidence_store=_A(),
            hass=SimpleNamespace(
                states=_coord().hass.states,
                # The overlay file load runs on the hass background task.
                async_create_background_task=lambda coro, name: coro.close(),
            ),
            entry=SimpleNamespace(
                entry_id="e",
                data={},
                options=OPTIONS,
                async_create_background_task=lambda h, c, n: scheduled.append((c, n)),
            ),
            _async_load_correction_overlay=lambda: asyncio.sleep(0),
            _async_role_backfill_overlay=lambda: asyncio.sleep(0),
            _backfill_entity_id=None,
            _backfill_blocked_reason=None,
            _seed_own_prices=lambda: None,
            _restore_pv_off_claim=lambda: None,
            forecast_error_trend=__import__(
                "custom_components.alpha_ems_manager.ems.forecast.error_trend",
                fromlist=["ErrorTrend"],
            ).ErrorTrend(),
            config=SimpleNamespace(
                own_price_source_order=(),
                entsoe_token="",
                has_pv=True,
                price_retention_days=1,
                battery_capacity_kwh=10.0,
            ),
            _restore_floor_hold=lambda now: None,
            _restore_diagnostics_counters=lambda: None,
            _start_register_probe=lambda: None,
            _ev_session_store=SimpleNamespace(
                async_load_state=_no_ev_sessions,
                async_load_plan_snapshots=_no_plan_snapshots,
                async_load_registered_kwh=_no_registered_kwh,
                async_load_open_run=_no_open_run,
            ),
            _ev_payload_key=lambda: (),
        )
        with (
            patch.object(cm, "PriceStore", _Fake),
            patch.object(cm, "PriceBackfill", _Fake),
            # The own price service is always built; this fake has no hass for it.
            patch.object(cm, "async_get_clientsession", MagicMock()),
            patch.object(cm, "PriceHttpClient", MagicMock()),
            patch.object(cm, "PriceService", MagicMock()),
            patch("homeassistant.components.recorder.get_instance", return_value=rec),
        ):
            await AlphaEmsCoordinator.async_prepare(coord)
            names = [n for _, n in scheduled]
            assert "alpha_ems_wear_backfill" in names
            coro = next(c for c, n in scheduled if n == "alpha_ems_wear_backfill")
            await coro
        for c, n in scheduled:
            if n != "alpha_ems_wear_backfill":
                c.close()
        return coord

    coord = asyncio.run(_go())
    assert len(rec.calls) == 1
    assert coord.wear_exposure.backfill_marker == (
        (today - timedelta(days=2)).date().isoformat()
    )
    assert len(coord.wear_exposure.days) == 3
