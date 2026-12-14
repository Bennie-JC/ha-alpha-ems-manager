"""The day-close hook stores the missed-value report and runs it in the executor."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager import diagnostics
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
)
from custom_components.alpha_ems_manager.ems.insight.missed import (
    CurtailValue,
    MissedReport,
)
from custom_components.alpha_ems_manager.ems_insight_inputs import PRICE_CAPTURE_DAYS
from custom_components.alpha_ems_manager.ems_runtime import missed as missed_mod
from custom_components.alpha_ems_manager.storage import DayRecord, interval_start_utc

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2026, 6, 1)
IMP = [0.10, 0.10, 0.30, 0.30, 0.10, 0.20]
LOAD = [0.5, 0.0, 0.5, 0.5, 0.0, 0.5]


class _Hass:
    """Runs executor jobs in a worker thread and records the job functions."""

    def __init__(self) -> None:
        self.jobs: list[Any] = []
        self.tasks: list[Any] = []

    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        self.jobs.append(func)
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)

    def async_create_task(self, coro: Any) -> Any:
        self.tasks.append(coro)
        return coro


def _record(**gap: Any) -> DayRecord:
    record = DayRecord(day=DAY, tz_key=str(TZ), interval_count=6)
    for i in range(6):
        values = {
            "measured_kwh": LOAD[i],
            "ev_kwh": None,
            "ev_expected": False,
            "soc_percent": 50.0,
            "pv_kwh": 0.0,
            "grid_import_kwh": LOAD[i],
            "grid_export_kwh": 0.0,
        }
        if i == 3:
            values.update(gap)
        record.record_interval(i, **values)
    return record


def _coord(record: DayRecord, *, export_price=0.0, skip=None, options=None) -> Any:
    prices = {
        interval_start_utc(DAY, i, TZ): (IMP[i], export_price)
        for i in range(6)
        if i != skip
    }
    return SimpleNamespace(
        hass=_Hass(),
        insight_reports={},
        _day_prices={DAY: prices},
        store=SimpleNamespace(days={DAY: record}),
        entry=SimpleNamespace(entry_id="entry-1", data={}, options=options or {}),
        config=SimpleNamespace(
            battery_capacity_kwh=2.0,
            battery_min_soc_percent=0.0,
            battery_max_charge_kw=2.0,
            battery_max_discharge_kw=2.0,
            battery_round_trip_efficiency_percent=100.0,
        ),
    )


def _run(coord: Any) -> None:
    asyncio.run(missed_mod.async_close_day(coord, DAY, TZ))


def test_day_close_stores_the_report_object_and_diagnostics_show_it() -> None:
    # The expected 0.25 EUR is the wear-free value: switch the wear off explicitly.
    coord = _coord(_record(), options={CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})
    coord.insight_reports["quality"] = sentinel = object()
    _run(coord)
    report = coord.insight_reports["missed"]
    assert isinstance(report, MissedReport)
    assert coord.insight_reports["quality"] is sentinel
    assert "curtailment" not in coord.insight_reports
    block = diagnostics._insight_report(coord)
    assert block["missed"]["lost_eur"] == pytest.approx(0.25, abs=0.01)
    assert block["missed"]["bound_label"] == "near-upper-bound"
    assert block["curtailment"] is None


def test_the_solve_goes_through_the_executor() -> None:
    coord = _coord(_record())
    _run(coord)
    assert coord.hass.jobs == [missed_mod.missed_value]


def test_the_lp_solve_runs_off_the_event_loop() -> None:
    from custom_components.alpha_ems_manager.ems.insight import missed as core

    seen: list[threading.Thread] = []
    real = core.solve_plan

    def spy(problem: Any) -> Any:
        seen.append(threading.current_thread())
        return real(problem)

    coord = _coord(_record())
    with patch.object(core, "solve_plan", spy):
        _run(coord)
    assert seen and all(t is not threading.main_thread() for t in seen)


@pytest.mark.parametrize(
    "case",
    [
        {"export_price": None},  # never filled by the import price
        {"skip": 2},
    ],
)
def test_a_missing_price_keeps_the_previous_report(case: dict[str, Any]) -> None:
    coord = _coord(_record(), skip=case.get("skip"))
    if "export_price" in case:
        coord._day_prices[DAY] = {
            start: (imp, None) for start, (imp, _) in coord._day_prices[DAY].items()
        }
    previous = coord.insight_reports["missed"] = object()
    with patch.object(missed_mod, "missed_value") as spy:
        _run(coord)
    spy.assert_not_called()
    assert coord.insight_reports["missed"] is previous


@pytest.mark.parametrize(
    "gap",
    [
        {"measured_kwh": None},
        {"pv_kwh": None},
        {"grid_import_kwh": None},
        {"grid_export_kwh": None},
    ],
)
def test_a_gap_in_the_day_keeps_the_previous_report(gap: dict[str, Any]) -> None:
    coord = _coord(_record(**gap))
    previous = coord.insight_reports["missed"] = object()
    with patch.object(missed_mod, "missed_value") as spy:
        _run(coord)
    spy.assert_not_called()
    assert coord.insight_reports["missed"] is previous


def test_a_raising_solve_warns_and_keeps_the_previous_report(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = _coord(_record())
    previous = coord.insight_reports["missed"] = object()
    with (
        patch.object(missed_mod, "missed_value", side_effect=ValueError("boom")),
        caplog.at_level(logging.WARNING),
    ):
        _run(coord)
    assert coord.insight_reports["missed"] is previous
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_curtailment_only_with_the_option_and_via_the_executor() -> None:
    coord = _coord(_record(), options={"pv_curtail_supported": True})
    _run(coord)
    assert coord.hass.jobs == [missed_mod.missed_value, missed_mod.curtailment_value]
    value = coord.insight_reports["curtailment"]
    assert isinstance(value, CurtailValue) and value.executable is False
    block = diagnostics._insight_report(coord)
    assert block["curtailment"]["executable"] is False


def test_a_failing_curtailment_keeps_missed_and_the_previous_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = _coord(_record(), options={"pv_curtail_supported": True})
    previous = coord.insight_reports["curtailment"] = object()
    with (
        patch.object(missed_mod, "curtailment_value", side_effect=ValueError("x")),
        caplog.at_level(logging.WARNING),
    ):
        _run(coord)
    assert isinstance(coord.insight_reports["missed"], MissedReport)
    assert coord.insight_reports["curtailment"] is previous
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_on_day_close_schedules_a_task_and_never_raises() -> None:
    coord = _coord(_record())
    missed_mod.on_day_close(coord, DAY, TZ)
    assert len(coord.hass.tasks) == 1
    coord.hass.tasks[0].close()
    coord.hass = None  # no scheduler: swallowed
    missed_mod.on_day_close(coord, DAY, TZ)


def test_price_capture_cap_constant() -> None:
    assert PRICE_CAPTURE_DAYS == 3
