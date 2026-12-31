"""Legionella run recogniser: persistence, restore and feeding (synthetic)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    BOILER_SETPOINT_MAX_C,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems_runtime.legionella import (
    async_backfill_legionella,
    feed_legionella,
    persist_legionella,
    restore_legionella,
    windows_from_hourly_rows,
)

UTC = UTC
T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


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


class _Store:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, key):
        return self.data.get(key)

    def set_section(self, key, value):
        self.data[key] = value
        return True


def _hass(states):
    def get(eid):
        if eid not in states:
            return None
        return SimpleNamespace(
            state=str(states[eid]), attributes={"unit_of_measurement": "W"}
        )

    return SimpleNamespace(states=SimpleNamespace(get=get))


def _coord(states, options, store=None, role=True):
    return SimpleNamespace(
        hass=_hass(states),
        entry=SimpleNamespace(data={}, options=options),
        runtime_store=store,
        _role_entities={"boiler": ("sensor.boiler_w",)} if role else {},
        legionella_tracker=LegionellaTracker(),
    )


def _drive(coord, states, hours=4.0, temp=62.0):
    for k in range(int(hours * 4) + 1):
        states["sensor.tank"] = temp if k == 8 else 60.5
        feed_legionella(coord, T0 + timedelta(minutes=15 * k))
    states["sensor.tank"] = 55.0
    feed_legionella(coord, T0 + timedelta(hours=hours + 0.25))
    feed_legionella(coord, T0 + timedelta(hours=hours + 0.5))


def test_persist_then_restore_into_new_coordinator() -> None:
    store = _Store()
    states = {"sensor.boiler_w": 2000}
    first = _coord(states, {CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}, store)
    _drive(first, states)
    assert "legionella" in store.data  # persisted when the run closed
    second = _coord({}, {}, store)
    second.legionella_tracker = None
    restored = restore_legionella(second)
    assert restored.last_cycle == T0
    assert restored.peak_c == 62.0
    assert restored.windows == first.legionella_tracker.windows
    assert restored.next_due == T0 + timedelta(days=7)


def test_corrupt_section_restores_empty_tracker() -> None:
    for junk in ("corrupt", 5, {"windows": [None, "x"]}, {"last_cycle": 7}):
        coord = _coord({}, {}, _Store({"legionella": junk}))
        tracker = restore_legionella(coord)
        assert tracker.last_cycle is None
        assert tracker.windows == []


def test_persist_without_store_is_silent() -> None:
    persist_legionella(_coord({}, {}, None))


def test_feed_records_a_run_with_planning_off() -> None:
    states = {"sensor.boiler_w": 2000}
    opts = {
        CONF_BOILER_PLANNING_ENABLED: False,
        CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
    }
    coord = _coord(states, opts, _Store())
    _drive(coord, states)
    assert coord.legionella_tracker.last_cycle == T0


def test_feed_without_temperature_entity_or_power_role_records_nothing() -> None:
    states = {"sensor.boiler_w": 2000}
    no_entity = _coord(states, {}, _Store())
    _drive(no_entity, states)
    assert no_entity.legionella_tracker.last_cycle is None
    no_role = _coord(
        states, {CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}, _Store(), role=False
    )
    _drive(no_role, states)
    assert no_role.legionella_tracker.last_cycle is None


def test_feed_never_raises_on_broken_hass() -> None:
    coord = SimpleNamespace(legionella_tracker=LegionellaTracker())
    feed_legionella(coord, T0)


def test_setpoint_cap_stays_60_and_clamps_a_65_option() -> None:
    assert BOILER_SETPOINT_MAX_C == 60
    opts = {
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
        CONF_BOILER_T_MAX_C: 65.0,
    }
    coord = _coord({"sensor.tank": 48.0}, opts)
    inp = r.boiler_from_options(coord, opts, now=T0)
    assert inp is not None
    assert inp.t_max_c == 60.0


# --- backfill from recorder statistics (#3236) -------------------------------

NOW = datetime(2027, 1, 20, 12, 0, tzinfo=UTC)
ENTITY = "sensor.tank"


def _rows(means, start=NOW - timedelta(days=3), peak_bonus=1.5):
    return [
        {"start": start + timedelta(hours=i), "mean": m, "max": m + peak_bonus}
        for i, m in enumerate(means)
    ]


class _Recorder:
    def __init__(self, rows=None, error=None, gate=None):
        self.rows, self.error, self.gate, self.calls = rows, error, gate, []

    async def async_add_executor_job(self, func, *args):
        self.calls.append(args)
        if self.gate is not None:
            await self.gate.wait()
        if self.error:
            raise self.error
        return {ENTITY: self.rows}


def _backfill(coord, recorder):
    with patch("homeassistant.components.recorder.get_instance", return_value=recorder):
        asyncio.run(async_backfill_legionella(coord, NOW))


def _bcoord(store=None, entity=ENTITY):
    options = {CONF_BOILER_TEMPERATURE_ENTITY: entity} if entity else {}
    return _coord({}, options, store=store)


def test_backfill_one_qualifying_window_sets_tracker_and_persists_once() -> None:
    store = _Store()
    coord = _bcoord(store)
    rec = _Recorder(_rows([50, 60.5, 61, 60.8, 55]))
    _backfill(coord, rec)
    t = coord.legionella_tracker
    start = NOW - timedelta(days=3) + timedelta(hours=1)
    assert t.last_cycle == start
    assert t.peak_c == 62.5
    assert len(t.windows) == 1 and t.windows[0]["source"] == "stats"
    assert t.windows[0]["end"] == (start + timedelta(hours=3)).isoformat()
    assert store.data["legionella"]["windows"][0]["source"] == "stats"
    assert rec.calls[0][4] == {"mean", "max"}
    assert rec.calls[0][2] == NOW - timedelta(days=28)


def test_backfill_survives_restore_with_source() -> None:
    store = _Store()
    coord = _bcoord(store)
    _backfill(coord, _Recorder(_rows([61, 61, 61])))
    assert restore_legionella(coord).windows[0]["source"] == "stats"


def test_backfill_rejects_spike_plateau_short_and_gap() -> None:
    cases = {
        "none": [],
        "plateau_at_60": [60, 60, 60, 60, 60],
        "cold": [50, 50, 50],
    }
    for name, means in cases.items():
        coord = _bcoord(_Store())
        _backfill(coord, _Recorder(_rows(means, peak_bonus=0.0)))
        assert coord.legionella_tracker.last_cycle is None, name
        assert coord.legionella_tracker.windows == [], name


def test_backfill_needs_a_peak_of_61_and_mean_above_58() -> None:
    low = _bcoord(_Store())
    _backfill(low, _Recorder(_rows([60.2, 60.2, 60.2], peak_bonus=0.5)))
    assert low.legionella_tracker.last_cycle is None
    edge = _bcoord(_Store())
    _backfill(edge, _Recorder(_rows([60.2, 60.2, 60.2], peak_bonus=0.8)))
    assert edge.legionella_tracker.last_cycle is not None  # max exactly 61.0


def test_windows_from_hourly_rows_single_row_rules() -> None:
    def row(mean, peak):
        return {"start": NOW, "mean": mean, "max": peak}

    assert len(windows_from_hourly_rows([row(59.0, 62.0)])) == 1
    assert windows_from_hourly_rows([row(59.0, 60.5)]) == []
    assert windows_from_hourly_rows([row(50.0, 62.0)]) == []
    assert windows_from_hourly_rows([row(58.0, 62.0)]) == []  # mean must exceed 58
    assert windows_from_hourly_rows([row(None, 62.0), row(59.0, None)]) == []
    assert windows_from_hourly_rows([{"start": NOW}]) == []


def test_backfill_hour_missing_from_rows_breaks_the_run() -> None:
    rows = _rows([61, 61, 61, 61])
    del rows[2]
    coord = _bcoord(_Store())
    _backfill(coord, _Recorder(rows))
    assert len(coord.legionella_tracker.windows) == 2  # not merged over the gap


def test_backfill_newest_window_wins() -> None:
    coord = _bcoord(_Store())
    _backfill(coord, _Recorder(_rows([61, 61, 61, 50, 62, 62, 62, 62])))
    t = coord.legionella_tracker
    assert len(t.windows) == 2
    assert t.last_cycle == datetime.fromisoformat(t.windows[1]["start"])


def test_backfill_never_overwrites_a_stored_tracker() -> None:
    coord = _bcoord(_Store())
    coord.legionella_tracker.last_cycle = T0
    coord.legionella_tracker.peak_c = 61.5
    rec = _Recorder(_rows([61, 61, 61]))
    _backfill(coord, rec)
    assert coord.legionella_tracker.last_cycle == T0
    assert coord.legionella_tracker.windows == [] and rec.calls == []
    only_windows = _bcoord(_Store())
    only_windows.legionella_tracker.windows = [
        {"start": T0.isoformat(), "end": T0.isoformat(), "peak_c": 61.0}
    ]
    _backfill(only_windows, rec)
    assert len(only_windows.legionella_tracker.windows) == 1 and rec.calls == []


def test_backfill_without_entity_returns_at_once() -> None:
    coord = _bcoord(_Store(), entity=None)
    rec = _Recorder(_rows([61, 61, 61]))
    _backfill(coord, rec)
    assert rec.calls == [] and coord.legionella_tracker.last_cycle is None


def test_backfill_recorder_error_is_logged_once(caplog) -> None:
    store = _Store()
    coord = _bcoord(store)
    with caplog.at_level(logging.WARNING):
        _backfill(coord, _Recorder(error=RuntimeError("db locked")))
    warnings = [x for x in caplog.records if x.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert coord.legionella_tracker.last_cycle is None and store.data == {}


def test_backfill_cancellation_is_not_swallowed() -> None:
    coord = _bcoord(_Store())
    try:
        _backfill(coord, _Recorder(error=asyncio.CancelledError()))
    except asyncio.CancelledError:
        return
    raise AssertionError("CancelledError was swallowed")


def test_setup_schedules_the_backfill_and_returns_while_the_read_is_pending() -> None:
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

    def _bg(hass, coro, name):
        scheduled.append((coro, name))

    gate_holder = {}

    async def _go():
        gate = asyncio.Event()
        gate_holder["gate"] = gate
        rec = _Recorder(_rows([61, 61, 61]), gate=gate)
        coord = SimpleNamespace(
            store=SimpleNamespace(async_load=_A().async_load, execution_revisions={}),
            history=_A(),
            runtime_store=_RS(),
            evidence_store=_A(),
            # The overlay file load runs on the hass background task (setup).
            hass=SimpleNamespace(
                async_create_background_task=lambda coro, name: coro.close()
            ),
            entry=SimpleNamespace(
                entry_id="e",
                data={},
                options={CONF_BOILER_TEMPERATURE_ENTITY: ENTITY},
                async_create_background_task=_bg,
            ),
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
            ),
            _restore_floor_hold=lambda now: None,
            _restore_diagnostics_counters=lambda: None,
            _async_load_correction_overlay=lambda: asyncio.sleep(0),
            _async_role_backfill_overlay=lambda: asyncio.sleep(0),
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
            assert "alpha_ems_legionella_backfill" in names
            coro = next(c for c, n in scheduled if n == "alpha_ems_legionella_backfill")
            task = asyncio.ensure_future(coro)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not task.done() and coord.legionella_tracker.last_cycle is None
            gate.set()
            await task
        for c, n in scheduled:
            if n != "alpha_ems_legionella_backfill":
                c.close()
        return coord

    coord = asyncio.run(_go())
    assert coord.legionella_tracker.last_cycle is not None


def test_backfill_uses_learned_peak_threshold_else_constants() -> None:
    def row(mean, peak):
        return {"start": NOW, "mean": mean, "max": peak}

    assert windows_from_hourly_rows([row(57.0, 59.8)]) == []
    assert windows_from_hourly_rows([row(57.0, 59.8)], None) == []
    assert len(windows_from_hourly_rows([row(57.0, 59.8)], 59.5)) == 1
    assert windows_from_hourly_rows([row(56.0, 59.8)], 59.5) == []  # mean <= 56.5
    assert windows_from_hourly_rows([row(57.0, 59.0)], 59.5) == []


def test_restore_applies_learned_thresholds_from_history() -> None:
    from custom_components.alpha_ems_manager.ems_runtime.legionella import (
        restore_legionella,
    )

    windows = [
        {
            "start": f"2026-12-0{d}T03:00:00+00:00",
            "end": f"2026-12-0{d}T04:00:00+00:00",
            "peak_c": 62.0,
        }
        for d in (1, 2, 3)
    ]
    store = _Store()
    store.set_section(
        "legionella",
        {"last_cycle": windows[-1]["start"], "peak_c": 62.0, "windows": windows},
    )
    tracker = restore_legionella(SimpleNamespace(runtime_store=store))
    assert (tracker.min_c, tracker.min_peak_c) == (59.0, 60.0)


def _feed_run(coord, states, t0, peak, first=None):
    """One hour at ``peak`` with power through feed_legionella, then cold."""
    for k in range(5):
        states["sensor.tank"] = first if (k == 0 and first) else peak
        feed_legionella(coord, t0 + timedelta(minutes=15 * k))
    for minute in (75, 90):
        states["sensor.tank"] = 50.0
        feed_legionella(coord, t0 + timedelta(minutes=minute))


def test_feed_learns_thresholds_and_gates_attribution_at_the_learned_c() -> None:
    states = {"sensor.boiler_w": 2000}
    opts = {CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}
    coord = _coord(states, opts, _Store())
    asked: list[float] = []

    def fake_plan(c, now):
        asked.append(states["sensor.tank"])
        return None

    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.legionella."
        "plan_holds_legionella",
        fake_plan,
    ):
        for i in range(3):
            _feed_run(coord, states, T0 + timedelta(days=7 * i), 62.0)
        tracker = coord.legionella_tracker
        assert len(tracker.windows) == 3
        assert (tracker.min_c, tracker.min_peak_c) == (59.0, 60.0)
        assert coord.runtime_store.data["legionella"]["min_peak_c"] == 60.0
        asked.clear()
        _feed_run(coord, states, T0 + timedelta(days=30), 60.4, first=59.5)
    assert len(tracker.windows) == 4  # recognised at the learned threshold
    assert asked == [59.5]  # opens above 59 C, not above the old 60 C
    _feed_run(coord, states, T0 + timedelta(days=40), 58.0)  # comfort heat-up
    assert len(tracker.windows) == 4
