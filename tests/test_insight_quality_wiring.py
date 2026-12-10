"""Forecast quality per closed local day lands in ``insight_reports``."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.insight.quality import QualityReport
from custom_components.alpha_ems_manager.ems.insight.report import insight_report
from custom_components.alpha_ems_manager.ems_history import history_from_days
from custom_components.alpha_ems_manager.ems_runtime import quality as quality_mod
from custom_components.alpha_ems_manager.storage import (
    DayRecord,
    expected_quarters_for,
    interval_start_utc,
)

TZ = ZoneInfo("Europe/Amsterdam")


def _record(day: date, *, measured: float = 0.5, pv: float | None = None) -> DayRecord:
    record = DayRecord(
        day=day, tz_key=str(TZ), interval_count=expected_quarters_for(day, TZ)
    )
    for index in range(record.interval_count):
        record.record_interval(
            index, measured_kwh=measured, ev_kwh=None, ev_expected=False, pv_kwh=pv
        )
    return record


def _coord(*days: DayRecord, issued: bool = True) -> Any:
    """A stand-in carrying only attributes the real coordinator defines."""
    issued_load: dict[datetime, float] = {}
    for record in days:
        for index in range(record.interval_count):
            issued_load[interval_start_utc(record.day, index, TZ)] = 0.4
    return SimpleNamespace(
        insight_reports={},
        _insight_day=None,
        store=SimpleNamespace(days={record.day: record for record in days}),
        _ems_issued_load=issued_load if issued else {},
    )


def test_day_close_stores_a_quality_report_object() -> None:
    day = date(2026, 6, 1)
    coord = _coord(_record(day))
    quality_mod.on_ingest(coord, day, TZ)
    assert coord.insight_reports == {}  # first ingest only sets the day
    quality_mod.on_ingest(coord, day + timedelta(days=1), TZ)
    report = coord.insight_reports["quality"]
    assert isinstance(report, QualityReport)
    assert report.n == 96
    assert report.bias == pytest.approx(-0.1)  # forecast 0.4 vs actual 0.5
    block = insight_report(None, None, report, None)["forecast_quality"]
    assert block == {
        "coverage": report.coverage,
        "bias": report.bias,
        "n": report.n,
        "calibrated": report.calibrated,
    }
    assert "quality_pv" not in coord.insight_reports


def test_nothing_before_a_day_closes() -> None:
    coord = _coord()
    assert coord.insight_reports == {}
    block = insight_report(None, None, None, None)["forecast_quality"]
    assert block == {"coverage": None, "bias": None, "n": None, "calibrated": None}


def test_no_actuals_keeps_the_previous_report() -> None:
    day = date(2026, 6, 1)
    coord = _coord(_record(day))
    sentinel = QualityReport(coverage=None, bias=1.0, n=1)
    coord.insight_reports["quality"] = sentinel
    coord.store.days.clear()
    coord._insight_day = day
    quality_mod.on_ingest(coord, day + timedelta(days=1), TZ)
    assert coord.insight_reports["quality"] is sentinel


def test_raising_quality_report_warns_and_keeps_previous(
    caplog: pytest.LogCaptureFixture,
) -> None:
    day = date(2026, 6, 1)
    coord = _coord(_record(day))
    sentinel = QualityReport(coverage=None, bias=1.0, n=1)
    coord.insight_reports["quality"] = sentinel
    coord._insight_day = day
    with (
        patch.object(quality_mod, "quality_report", side_effect=ValueError("boom")),
        caplog.at_level(logging.WARNING),
    ):
        quality_mod.on_ingest(coord, day + timedelta(days=1), TZ)
    assert coord.insight_reports["quality"] is sentinel
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    assert coord._insight_day == day + timedelta(days=1)


def test_pv_report_only_with_a_pv_issued_buffer() -> None:
    day = date(2026, 6, 1)
    coord = _coord(_record(day, pv=0.2))
    coord._ems_issued_pv = {
        interval_start_utc(day, i, TZ): 0.1 for i in range(96)
    }
    coord._insight_day = day
    quality_mod.on_ingest(coord, day + timedelta(days=1), TZ)
    assert isinstance(coord.insight_reports["quality_pv"], QualityReport)
    assert coord.insight_reports["quality_pv"].bias == pytest.approx(-0.1)


def test_quality_day_close_across_dst_and_midnight() -> None:
    spring, fall = date(2026, 3, 29), date(2026, 10, 25)
    assert expected_quarters_for(spring, TZ) == 92
    assert expected_quarters_for(fall, TZ) == 100
    for day, quarters in ((spring, 92), (fall, 100)):
        record = _record(day)
        history = history_from_days([record], day + timedelta(days=1), TZ)
        assert len(history) == quarters
        stamps = [stamp for stamp, _ in history]
        assert all(a < b for a, b in zip(stamps, stamps[1:], strict=False))

        coord = _coord(record)
        # Last quarter of the day: same local date, nothing closes.
        last = max(stamps).astimezone(TZ).date()
        assert last == day
        quality_mod.on_ingest(coord, last, TZ)
        quality_mod.on_ingest(coord, last, TZ)
        assert coord.insight_reports == {}
        # First quarter of the next day closes exactly this day, once.
        nxt = (interval_start_utc(day + timedelta(days=1), 0, TZ)).astimezone(TZ)
        quality_mod.on_ingest(coord, nxt.date(), TZ)
        report = coord.insight_reports["quality"]
        assert report.n == quarters
        quality_mod.on_ingest(coord, nxt.date(), TZ)
        assert coord.insight_reports["quality"] is report


def test_block_has_no_entity_ids() -> None:
    day = date(2026, 6, 1)
    coord = _coord(_record(day))
    quality_mod.on_ingest(coord, day, TZ)
    quality_mod.on_ingest(coord, day + timedelta(days=1), TZ)
    block = insight_report(None, None, coord.insight_reports["quality"], None)

    def strings(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            return [s for v in value.values() for s in strings(v)]
        if isinstance(value, (list, tuple)):
            return [s for v in value for s in strings(v)]
        return []

    assert not [s for s in strings(block) if re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", s)]
