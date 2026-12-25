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
