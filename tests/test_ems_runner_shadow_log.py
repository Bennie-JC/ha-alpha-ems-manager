"""Four simulated quarters through ShadowRunner._record_closed_quarter."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from custom_components.alpha_ems_manager.ems_shadow_log_store import ShadowLogStore
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.ems.insight.test_evidence_sections import _trace

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
DAY = date(2030, 1, 1)
FIRST = 40  # chronological index of 10:00 UTC on a 96-quarter UTC day


def _coordinator(store: Any, log: Any, **kw: Any) -> SimpleNamespace:
    record = DayRecord(day=DAY, tz_key="UTC", interval_count=96)
    planned: list[float | None] = [None] * 96
    boiler: list[float | None] = [None] * 96
    for n in range(4):
        planned[FIRST + n] = 0.5 + n * 0.1
        boiler[FIRST + n] = 0.4 + n * 0.1
    record.boiler_planned_kwh = kw.get("planned", planned)
    record.role_kwh = {"boiler": kw.get("boiler", boiler)}
    prices = kw.get("prices", ([0.2] * 96, [0.1] * 96, "live"))
    return SimpleNamespace(
        evidence_store=store,
        shadow_log_store=log,
        store=SimpleNamespace(days={DAY: record}),
        _prices_for_day=lambda day, count: prices,
    )


async def _run(hass: Any, quarters: int = 4, **kw: Any) -> ShadowLogStore:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    log = ShadowLogStore(hass, "e")
    await log.async_load()
    coordinator = _coordinator(store, log, **kw)
    for n in range(quarters):
        trace = _trace(slot_start=T0 + timedelta(minutes=15 * n))
        ShadowRunner()._record_closed_quarter(coordinator, trace, UTC)
    return log


async def test_four_quarters_give_four_filled_boiler_rows(hass: Any) -> None:
    log = await _run(hass)
    assert len(log.rows) == 4
    summary = log.summary()
    assert summary["entries"] == 4 and summary["unknown"] == {}
    for n, row in enumerate(summary["recent"]):
        assert row["component"] == "boiler"
        assert row["would_kwh"] == pytest.approx(0.5 + n * 0.1)
        assert row["actual_kwh"] == pytest.approx(0.4 + n * 0.1)
        assert row["delta_kwh"] == pytest.approx(-0.1)
        assert row["delta_eur"] == pytest.approx(-0.02)


async def test_missing_plan_meter_and_price_are_none_with_reason(hass: Any) -> None:
    for kw, reason in (
        ({"planned": None}, "no_plan"),
        ({"boiler": [None] * 96}, "no_measured_series"),
        ({"prices": None}, "no_prices"),
    ):
        log = await _run(hass, quarters=1, **kw)
        (row,) = log.rows
        assert row["r"] == reason
        assert [row["wk"], row["ak"], row["p"]].count(None) == 1
        assert log.summary()["unknown"] == {reason: 1}


async def test_missing_day_record_gives_all_reasons(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    log = ShadowLogStore(hass, "e")
    await log.async_load()
    coordinator = _coordinator(store, log)
    coordinator.store.days.clear()
    ShadowRunner()._record_closed_quarter(coordinator, _trace(), UTC)
    (row,) = log.rows
    assert row["r"] == "no_plan,no_measured_series,no_prices"
    assert row["wk"] is row["ak"] is row["p"] is None


# --- climate rows (#4093) ---------------------------------------------------

ROOM_OPTIONS = {
    "airco_planning_enabled": True,
    "rooms": [
        {"id": "a", "airco_entity": "climate.a", "energy_meter": "sensor.a_kwh"},
        {"id": "b", "airco_entity": "climate.b"},
    ],
}


class _States:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.writes = 0

    def get(self, entity_id: str) -> Any:
        if entity_id not in self.values:
            return None
        return SimpleNamespace(state=self.values[entity_id], attributes={})


def _room_coordinator(log: Any, options: dict[str, Any], states: _States) -> Any:
    coordinator = _coordinator(None, log)
    coordinator.entry = SimpleNamespace(data={}, options=options)
    coordinator.hass = SimpleNamespace(states=states)
    return coordinator


async def _climate_run(hass: Any, options: dict[str, Any], planned_kw: float | None):
    log = ShadowLogStore(hass, "e")
    await log.async_load()
    states = _States()
    coordinator = _room_coordinator(log, options, states)
    runner = ShadowRunner()
    for n in range(49):
        slot = T0 + timedelta(minutes=15 * n)
        if planned_kw is not None:
            runner._room_planned_kwh.setdefault("a", {})[
                int(slot.timestamp() // 60)
            ] = planned_kw * 0.25
        states.values["sensor.a_kwh"] = str(10 + 0.3 * n)
        runner._record_shadow_climate_rows(coordinator, _trace(slot_start=slot), UTC)
    return log, states


async def test_climate_rows_per_room_with_plan_meter_and_price(hass: Any) -> None:
    from custom_components.alpha_ems_manager.diagnostics import _climate_rooms_report

    log, _ = await _climate_run(hass, ROOM_OPTIONS, planned_kw=1.2)
    rows = [r for r in log.rows if r["c"] == "climate"]
    assert {r["rm"] for r in rows} == {"a", "b"}
    assert len(rows) == 98  # one row per room and quarter, none overwritten
    last_a = [r for r in rows if r["rm"] == "a"][-1]
    assert last_a["wk"] == pytest.approx(0.3) and last_a["ak"] == pytest.approx(0.3)
    assert last_a["p"] == 0.2 and last_a["r"] is None
    first_a = next(r for r in rows if r["rm"] == "a")
    assert first_a["ak"] is None  # no previous meter reading yet
    room_b = [r for r in rows if r["rm"] == "b"][-1]
    assert room_b["ak"] is None and "no_energy_meter" in room_b["r"]
    assert room_b["wk"] is None  # no plan quarter recorded for room b

    coordinator = _room_coordinator(log, ROOM_OPTIONS, _States())
    coordinator.ems_shadow = SimpleNamespace(
        _room_shadow=tuple(
            SimpleNamespace(
                room_id=i,
                source="configured",
                stage="shadow",
                start_temp_c=20.0,
                band_min_c=19.0,
                band_max_c=23.0,
                planned_kw=1.2,
                reason=None,
            )
            for i in ("a", "b")
        )
    )
    a, b = _climate_rooms_report(coordinator)
    assert a["settlement_7d"]["measured_kwh"] == pytest.approx(48 * 0.3)
    assert a["settlement_7d"]["planned_kwh"] == pytest.approx(49 * 0.3)
    assert a["settlement_7d"]["days_with_coverage"] >= 1
    assert a["settlement_7d"]["measured_eur"] == pytest.approx(48 * 0.3 * 0.2)
    assert b["settlement_7d"]["measured_kwh"] is None
    assert "no_energy_meter" in b["settlement_7d"]["reasons"]
    assert a["writes_sent"] == 0 and a["would_write"] is False


async def test_climate_rows_without_planning_have_measured_side_only(
    hass: Any,
) -> None:
    log, _ = await _climate_run(
        hass, {**ROOM_OPTIONS, "airco_planning_enabled": False}, None
    )
    last_a = [r for r in log.rows if r.get("rm") == "a"][-1]
    assert last_a["wk"] is None and last_a["ak"] == pytest.approx(0.3)
    assert last_a["r"] == "planning_off"


async def test_closed_ev_session_gives_one_row_and_no_duplicate(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    log = ShadowLogStore(hass, "e")
    await log.async_load()
    coordinator = _coordinator(store, log)
    start = datetime(2030, 1, 1, 8, 5, tzinfo=UTC)
    coordinator.ev_sessions = [
        SimpleNamespace(
            start=start,
            run_end=start + timedelta(minutes=30),
            kwh=6.0,
            charging_min=30.0,
            quarter_kwh=(4.0, 2.0),
            plan={"kwh": 7.0},
        )
    ]
    coordinator.price_history = {
        start: 0.2,
        start + timedelta(minutes=15): 0.4,
    }
    for _ in range(2):
        ShadowRunner()._record_closed_quarter(coordinator, _trace(slot_start=T0), UTC)
    ev = [r for r in log.rows if r["c"] == "ev"]
    assert len(ev) == 1
    assert ev[0]["wk"] == 7.0 and ev[0]["ak"] == 6.0
    assert ev[0]["p"] == pytest.approx((4.0 * 0.2 + 2.0 * 0.4) / 6.0, abs=1e-5)
    assert ev[0]["r"] is None
    # an open session (no run_end) gives no row
    coordinator.ev_sessions[0].run_end = None
    coordinator.ev_sessions[0].start = start + timedelta(hours=3)
    ShadowRunner()._record_closed_quarter(coordinator, _trace(slot_start=T0), UTC)
    assert len([r for r in log.rows if r["c"] == "ev"]) == 1


async def test_closed_quarter_hook_writes_the_climate_rows(hass: Any) -> None:
    """The real quarter-close path (not the helper) puts one row per room."""
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    log = ShadowLogStore(hass, "e")
    await log.async_load()
    states = _States()
    states.values["sensor.a_kwh"] = "10"
    coordinator = _room_coordinator(log, ROOM_OPTIONS, states)
    coordinator.evidence_store = store
    ShadowRunner()._record_closed_quarter(coordinator, _trace(slot_start=T0), UTC)
    assert {r["rm"] for r in log.rows if r["c"] == "climate"} == {"a", "b"}


def _open_run(plan: Any, quarter_kwh: tuple[float, ...]) -> SimpleNamespace:
    start = datetime(2030, 1, 1, 8, 0, tzinfo=UTC)
    return SimpleNamespace(
        start=start,
        run_end=start + timedelta(minutes=15 * len(quarter_kwh)),
        kwh=sum(quarter_kwh),
        quarter_kwh=quarter_kwh,
        plan=plan,
    )


async def _ev_q_coordinator(hass: Any, run: Any) -> tuple[Any, Any]:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    log = ShadowLogStore(hass, "e")
    await log.async_load()
    coordinator = _coordinator(store, log)
    coordinator.ev_sessions = []
    coordinator.ev_open_run = lambda: run
    return coordinator, log


def _record(coordinator: Any) -> None:
    ShadowRunner()._record_closed_quarter(coordinator, _trace(slot_start=T0), UTC)


async def test_open_run_gives_one_ev_q_row_per_quarter_no_duplicate(
    hass: Any,
) -> None:
    start_plan = [
        {"slot": "2030-01-01T08:00:00+00:00", "kwh": 1.0},
        {"slot": "2030-01-01T08:15:00+00:00", "kwh": 1.0},
    ]
    run = _open_run({"start_plan": start_plan}, (1.0, 0.5, 0.25))
    coordinator, log = await _ev_q_coordinator(hass, run)
    coordinator.price_history = {run.start: 0.2}
    for _ in range(3):
        _record(coordinator)
    rows = sorted((r for r in log.rows if r["c"] == "ev_q"), key=lambda r: r["q"])
    assert len(rows) == 3
    q0 = int(run.start.timestamp() // 60)
    assert [r["q"] for r in rows] == [q0, q0 + 15, q0 + 30]
    assert [r["ak"] for r in rows] == [1.0, 0.5, 0.25]
    assert [r["wk"] for r in rows] == [1.0, 1.0, None]
    assert rows[0]["p"] == 0.2 and rows[0]["r"] is None
    assert rows[2]["r"] == "no_plan,no_prices"
    # the run grows by one quarter: only the new quarter is added
    run.quarter_kwh = (1.0, 0.5, 0.25, 0.75)
    _record(coordinator)
    assert len([r for r in log.rows if r["c"] == "ev_q"]) == 4
    assert [r["c"] for r in log.rows if r["c"] == "ev"] == []


async def test_open_run_without_plan_or_measurement_stays_none(hass: Any) -> None:
    run = _open_run(None, (1.0,))
    coordinator, log = await _ev_q_coordinator(hass, run)
    _record(coordinator)
    (row,) = [r for r in log.rows if r["c"] == "ev_q"]
    assert row["wk"] is None and "no_plan" in row["r"]
    # a run without quarter kWh writes nothing rather than a zero
    run.quarter_kwh = None
    run.start += timedelta(hours=2)
    _record(coordinator)
    assert len([r for r in log.rows if r["c"] == "ev_q"]) == 1


async def test_closing_run_keeps_ev_q_rows_and_writes_ev_row_once(hass: Any) -> None:
    run = _open_run({"kwh": 2.0}, (1.0, 0.5))
    coordinator, log = await _ev_q_coordinator(hass, run)
    _record(coordinator)
    assert [r["c"] for r in log.rows].count("ev_q") == 2
    closed = SimpleNamespace(
        start=run.start,
        run_end=run.run_end,
        kwh=1.5,
        charging_min=30.0,
        quarter_kwh=run.quarter_kwh,
        plan={"kwh": 2.0},
    )
    coordinator.ev_sessions = [closed]
    coordinator.ev_open_run = lambda: None
    for _ in range(2):
        _record(coordinator)
    cs = [r["c"] for r in log.rows]
    assert cs.count("ev") == 1 and cs.count("ev_q") == 2
    keys = [(r["q"], r["c"]) for r in log.rows]
    assert len(keys) == len(set(keys))


async def test_failing_open_run_accessor_never_raises(hass: Any) -> None:
    coordinator, log = await _ev_q_coordinator(hass, None)

    def _boom() -> None:
        raise RuntimeError("boom")

    coordinator.ev_open_run = _boom
    _record(coordinator)
    assert not [r for r in log.rows if r["c"] == "ev_q"]


# --- simultaneity fields (#4906) ---------------------------------------------


async def _sim_row(hass: Any, options: dict[str, Any], **trace_kw: Any) -> Any:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    log = ShadowLogStore(hass, "e")
    await log.async_load()
    coordinator = _coordinator(store, log)
    record = coordinator.store.days[DAY]
    record.ev = [None] * 96
    record.grid_import = [None] * 96
    record.ev[FIRST] = 1.0
    record.grid_import[FIRST] = 3.0  # kWh in a quarter = 12 kW
    coordinator.entry = SimpleNamespace(data={}, options=options)
    ShadowRunner()._record_closed_quarter(coordinator, _trace(**trace_kw), UTC)
    (row,) = log.rows
    return row


async def test_boiler_row_gets_flags_and_peak_over_the_connection_limit(
    hass: Any,
) -> None:
    # 16 A x 3 phases x 230 V = 11.04 kW; 12 kW peak is over it.
    row = await _sim_row(hass, {"grid_connection_a_per_phase": 16})
    assert (row["ev"], row["bgc"], row["gp"], row["ocl"]) == (True, True, 12.0, True)
    row = await _sim_row(hass, {"grid_connection_a_per_phase": 25})
    assert row["ocl"] is False and row["gp"] == 12.0


async def test_option_unset_gives_null_over_connection_limit(hass: Any) -> None:
    row = await _sim_row(hass, {})
    assert row["ocl"] is None and row["gp"] == 12.0 and row["ev"] is True


async def test_discharging_battery_is_not_grid_charging(hass: Any) -> None:
    row = await _sim_row(hass, {}, measured_battery_kwh=-0.4)
    assert row["bgc"] is False
    row = await _sim_row(hass, {}, measured_battery_kwh=None)
    assert row["bgc"] is None
