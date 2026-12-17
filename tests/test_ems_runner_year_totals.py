"""Year totals on the runner snapshot: the call site of the resolver."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_bridge as bridge
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems_ledger_store import NettingYtd

from .test_ems_shadow_runner import NOW, _coordinator, _view

IMP = "sensor.test_import_total"
EXP = "sensor.test_export_total"
START = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)  # local 1 Jan 2027 (Amsterdam)


def _points(*sums: float) -> list[tuple[datetime, float]]:
    return [(START + timedelta(hours=i), s) for i, s in enumerate(sums)]


def _coord(**cfg: Any) -> Any:
    coord = _coordinator()
    coord.config = SimpleNamespace(**{**vars(coord.config), **cfg})
    coord.ledger = SimpleNamespace(
        netting_ytd=NettingYtd(
            year=NOW.year, import_kwh=7.0, export_kwh=3.0, partial_year=False
        )
    )
    return coord


def test_statistics_win_when_both_meters_have_rows() -> None:
    snap = ems_runner.snapshot_from_refresh(
        _coord(), NOW, _view(), None, (_points(100.0, 104.0), _points(50.0, 51.0))
    )
    totals = snap.year_totals
    assert totals is not None
    assert (totals.source, totals.partial_year) == ("statistics", False)
    assert (totals.import_kwh, totals.export_kwh) == (4.0, 1.0)


def test_without_points_the_ledger_counters_are_carried() -> None:
    snap = ems_runner.snapshot_from_refresh(_coord(), NOW, _view())
    totals = snap.year_totals
    assert totals is not None and totals.source == "ledger"
    assert (totals.import_kwh, totals.export_kwh) == (7.0, 3.0)


def test_one_meter_only_falls_back_to_the_ledger() -> None:
    snap = ems_runner.snapshot_from_refresh(
        _coord(), NOW, _view(), None, ([], _points(50.0, 51.0))
    )
    assert snap.year_totals is not None and snap.year_totals.source == "ledger"


def test_ledger_of_another_year_is_partial() -> None:
    coord = _coord()
    coord.ledger = SimpleNamespace(netting_ytd=NettingYtd())
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.year_totals is not None
    assert snap.year_totals.partial_year is True


def test_async_run_reads_the_helper_before_the_snapshot() -> None:
    coord = _coord(grid_import_energy_entity=IMP, grid_export_energy_entity=EXP)
    order: list[str] = []
    seen: dict[str, Any] = {}
    real = ems_runner.snapshot_from_refresh

    async def helper(hass: Any, imp: Any, exp: Any, start: Any, end: Any) -> Any:
        order.append("helper")
        seen["args"] = (imp, exp, start, end)
        return _points(10.0, 12.0), _points(1.0, 2.0)

    def snapshot(*args: Any, **kw: Any) -> Any:
        order.append("snapshot")
        return real(*args, **kw)

    with (
        patch.object(ems_runner, "async_read_year_points", helper),
        patch.object(ems_runner, "snapshot_from_refresh", snapshot),
    ):
        asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    assert order == ["helper", "snapshot"]
    assert seen["args"][:2] == (IMP, EXP)
    assert seen["args"][3] == NOW
    totals = coord.ems_shadow.year_totals
    assert totals is not None and totals.source == "statistics"
    assert totals.import_kwh == 2.0


def test_async_run_with_a_failing_recorder_uses_the_ledger() -> None:
    coord = _coord(grid_import_energy_entity=IMP, grid_export_energy_entity=EXP)

    async def helper(*args: Any) -> Any:
        return [], []

    with patch.object(ems_runner, "async_read_year_points", helper):
        asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    totals = coord.ems_shadow.year_totals
    assert totals is not None and totals.source == "ledger"


def test_flags_are_wired_from_the_config_entities() -> None:
    snap = ems_runner.snapshot_from_refresh(_coord(), NOW, _view(), None, ([], []))
    totals = snap.year_totals
    assert totals is not None
    assert (totals.import_reason, totals.export_reason) == (
        "not_configured",
        "not_configured",
    )


def test_only_the_configured_meter_gets_a_statistics_reason() -> None:
    coord = _coord(grid_import_energy_entity=IMP)
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view(), None, ([], []))
    totals = snap.year_totals
    assert totals is not None
    assert (totals.import_reason, totals.export_reason) == (
        "no_statistics",
        "not_configured",
    )


def test_configured_meters_with_rows_report_ok() -> None:
    coord = _coord(grid_import_energy_entity=IMP, grid_export_energy_entity=EXP)
    snap = ems_runner.snapshot_from_refresh(
        coord, NOW, _view(), None, (_points(100.0, 104.0), _points(50.0, 51.0))
    )
    totals = snap.year_totals
    assert totals is not None
    assert (totals.import_reason, totals.export_reason) == ("ok", "ok")


NOW_2026 = NOW.replace(year=2026)


def _partial_coord(**cfg: Any) -> Any:
    coord = _coord(**cfg)
    coord.ledger = SimpleNamespace(
        netting_ytd=NettingYtd(
            year=2026, import_kwh=12.3, export_kwh=0.0, partial_year=True
        )
    )
    return coord


def test_manual_balance_from_the_config_reaches_the_resolver() -> None:
    coord = _partial_coord(netting_ytd_balance_kwh=250.0)
    snap = ems_runner.snapshot_from_refresh(coord, NOW_2026, _view())
    totals = snap.year_totals
    assert totals is not None
    assert (totals.source, totals.partial_year) == ("manual", False)
    assert (totals.import_kwh, totals.export_kwh) == (250.0, 0.0)


def test_unset_manual_balance_keeps_the_partial_ledger() -> None:
    snap = ems_runner.snapshot_from_refresh(
        _partial_coord(netting_ytd_balance_kwh=None), NOW_2026, _view()
    )
    totals = snap.year_totals
    assert totals is not None
    assert (totals.source, totals.partial_year) == ("ledger", True)


def test_manual_balance_is_ignored_in_another_local_year() -> None:
    snap = ems_runner.snapshot_from_refresh(
        _coord(netting_ytd_balance_kwh=250.0), NOW, _view()
    )
    assert snap.year_totals is not None
    assert snap.year_totals.source == "ledger"


# --- netting headroom wired into the snapshot and the prices (#2669) ----------

TZ = ZoneInfo("Europe/Amsterdam")
START_2026 = datetime(2025, 12, 31, 23, 0, tzinfo=UTC)  # local 1 Jan 2026
IMP_STEP, EXP_STEP = 1.0, 0.25


def _series(start, hours, step, base=100.0, drop_at=None, flat_at=None):
    out, value = [], base
    for i in range(hours + 1):
        if i == drop_at:
            value -= 40.0  # a meter reset: one negative sum delta
        out.append((start + timedelta(hours=i), value))
        value += 0.0 if i + 1 == flat_at else step
    return out


def _snap_for(points, now, **cfg):
    coord = _coord(**cfg)
    coord.ledger = SimpleNamespace(netting_ytd=NettingYtd())
    return ems_runner.snapshot_from_refresh(coord, now, _view(), None, points)


def _prices(snap, quarters=16):
    snap = replace(
        snap,
        feed_in_prices=(0.05,) * quarters,
        netting_quarters=(True,) * quarters,
        planned_export_kwh=(2.0,) * quarters,
    )
    report: dict = {}
    prices = bridge._netting_exports(
        snap, [0.30] * quarters, [0.25] * quarters, 0, 8.0, report
    )
    return prices, report


def _complete_points(**kw):
    return (
        _series(START_2026, 47, IMP_STEP, **kw),
        _series(START_2026, 47, EXP_STEP, **kw),
    )


NOW_COMPLETE = (START_2026 + timedelta(hours=47, minutes=30)).astimezone(TZ)
LONG_HEADROOM = 47 * (IMP_STEP - EXP_STEP)


def test_long_history_gives_the_real_headroom_and_import_priced_quarters():
    # AC-1: complete statistics, headroom H, quarters within H at import price.
    snap = _snap_for(_complete_points(), NOW_COMPLETE)
    nh = snap.netting_headroom
    assert nh is not None and nh.source == "statistics"
    assert nh.headroom_kwh == pytest.approx(LONG_HEADROOM)
    prices, report = _prices(snap)
    # 2 kWh per quarter, H = 35.25: 17 quarters fit, so all 16 are at import.
    assert report["headroom_kwh"] == pytest.approx(LONG_HEADROOM)
    assert report["quarters_at_import"] == 16
    assert all(p >= 0.30 - bridge.NETTING_EXPORT_HAIRCUT_EUR_KWH - 1e-9 for p in prices)
    # The partial-year ledger fallback stays in the diagnostics totals.
    assert snap.year_totals is not None


def test_cumulative_planned_export_above_the_headroom_is_feed_in():
    # AC-8: 8 kWh of headroom, 2 kWh per quarter: 4 quarters at import.
    pts = (_series(START_2026, 47, 0.5 + 0.25), _series(START_2026, 47, 0.25))
    # net per hour 0.5 -> headroom 47 * 0.5 = 23.5; shrink it via a short window.
    snap = _snap_for(pts, NOW_COMPLETE)
    snap = replace(
        snap, netting_headroom=replace(snap.netting_headroom, headroom_kwh=8.0)
    )
    prices, report = _prices(snap)
    assert report["price_basis"][:4] == ["import"] * 4
    assert report["price_basis"][4:] == ["feed_in"] * 12
    assert prices[-1] == pytest.approx(0.05)


def test_short_history_uses_the_lower_bound_not_zero():
    # AC-2: 20 covered days, no basis row.
    start = datetime(2026, 1, 9, 23, 0, tzinfo=UTC)
    pts = (_series(start, 24 * 20, IMP_STEP), _series(start, 24 * 20, EXP_STEP))
    now = (start + timedelta(hours=24 * 20, minutes=30)).astimezone(TZ)
    snap = _snap_for(pts, now)
    nh = snap.netting_headroom
    assert nh is not None and nh.source == "statistics_lower_bound"
    net = 24 * 20 * (IMP_STEP - EXP_STEP)
    assert 0.0 < nh.headroom_kwh < net
    _, report = _prices(snap)
    assert report["headroom_kwh"] == pytest.approx(nh.headroom_kwh)


def test_fewer_than_fourteen_covered_days_gives_zero():
    # AC-2 second half.
    start = datetime(2026, 1, 9, 23, 0, tzinfo=UTC)
    pts = (_series(start, 24 * 10, IMP_STEP), _series(start, 24 * 10, EXP_STEP))
    now = (start + timedelta(hours=24 * 10, minutes=30)).astimezone(TZ)
    snap = _snap_for(pts, now)
    assert snap.netting_headroom is not None
    assert snap.netting_headroom.headroom_kwh == 0.0


def test_stale_statistics_give_zero_headroom_and_feed_in_prices():
    # AC-3: covered long enough, but the last row is far older than 6 hours.
    start = datetime(2026, 1, 9, 23, 0, tzinfo=UTC)
    pts = (_series(start, 24 * 20, IMP_STEP), _series(start, 24 * 20, EXP_STEP))
    now = (start + timedelta(hours=24 * 20 + 12)).astimezone(TZ)
    snap = _snap_for(pts, now)
    assert snap.netting_headroom is not None
    assert snap.netting_headroom.headroom_kwh == 0.0
    prices, report = _prices(snap)
    assert report["headroom_kwh"] == 0.0
    assert report["quarters_at_import"] == 0
    assert prices == pytest.approx([0.05] * 16)


def test_no_source_gives_zero_headroom_and_feed_in_prices():
    # AC-3: no points, no manual balance, no usable ledger.
    snap = _snap_for(([], []), NOW_COMPLETE)
    assert snap.netting_headroom is not None
    assert snap.netting_headroom.reliability == "unreliable"
    prices, _ = _prices(snap)
    assert prices == pytest.approx([0.05] * 16)


def test_complete_statistics_beat_the_manual_balance():
    # AC-4
    snap = _snap_for(_complete_points(), NOW_COMPLETE, netting_ytd_balance_kwh=900.0)
    nh = snap.netting_headroom
    assert nh is not None and nh.source == "statistics"
    assert nh.headroom_kwh == pytest.approx(LONG_HEADROOM)


def test_manual_balance_is_used_when_statistics_are_missing():
    snap = _snap_for(([], []), NOW_COMPLETE, netting_ytd_balance_kwh=12.0)
    nh = snap.netting_headroom
    assert nh is not None and (nh.source, nh.headroom_kwh) == ("manual", 12.0)


def test_period_start_one_july_moves_the_read_and_the_headroom():
    # AC-5: the read starts at local 1 July minus one hour; older data is ignored.
    cfg = {
        "grid_import_energy_entity": IMP,
        "grid_export_energy_entity": EXP,
        "netting_period_start_month": 7,
        "netting_period_start_day": 1,
    }
    coord = _coord(**cfg)
    coord.ledger = SimpleNamespace(netting_ytd=NettingYtd())
    july = datetime(2026, 6, 30, 22, 0, tzinfo=UTC)  # local 1 July 2026
    now = (july + timedelta(hours=47, minutes=30)).astimezone(TZ)
    seen: dict[str, Any] = {}

    async def helper(hass: Any, imp: Any, exp: Any, start: Any, end: Any) -> Any:
        seen["start"] = start
        # A big pre-period balance that must not leak into the headroom.
        old = _series(july - timedelta(hours=100), 100, 5.0, base=0.0)
        base_i, base_e = old[-1][1], old[-1][1] - 400.0
        return (
            old + _series(july, 47, IMP_STEP, base=base_i)[1:],
            [(t, v - 400.0) for t, v in old]
            + _series(july, 47, EXP_STEP, base=base_e)[1:],
        )

    with patch.object(ems_runner, "async_read_year_points", helper):
        asyncio.run(coord.ems_shadow.async_run(coord, now, _view()))
    assert seen["start"] == july - timedelta(hours=1)
    nh = coord.ems_shadow.netting_headroom
    assert nh is not None and nh.source == "statistics"
    assert nh.period_start == july
    assert nh.headroom_kwh == pytest.approx(47 * (IMP_STEP - EXP_STEP))


def test_default_period_start_reads_from_local_new_year():
    coord = _coord(grid_import_energy_entity=IMP, grid_export_energy_entity=EXP)
    seen: dict[str, Any] = {}

    async def helper(hass: Any, imp: Any, exp: Any, start: Any, end: Any) -> Any:
        seen["start"] = start
        return [], []

    with patch.object(ems_runner, "async_read_year_points", helper):
        asyncio.run(coord.ems_shadow.async_run(coord, NOW_2026, _view()))
    assert seen["start"] == START_2026 - timedelta(hours=1)


def test_from_the_first_of_january_2027_there_is_no_headroom_and_no_carry_over():
    # AC-6: statistics are complete, but the netting period has ended.
    start = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    now = NOW  # local 5 Jan 2027
    pts = (_series(start, 100, IMP_STEP), _series(start, 100, EXP_STEP))
    snap = _snap_for(pts, now)
    nh = snap.netting_headroom
    assert nh is not None and nh.headroom_kwh == 0.0
    assert nh.fallback_reason == "period_ended"
    prices, _ = _prices(snap)
    assert prices == pytest.approx([0.05] * 16)


def test_a_negative_sum_delta_leaves_headroom_and_prices_unchanged():
    # AC-7
    # Same positive increments: the reset interval counts as no consumption.
    clean = _snap_for(_complete_points(flat_at=20), NOW_COMPLETE)
    reset = _snap_for(_complete_points(drop_at=20), NOW_COMPLETE)
    assert reset.netting_headroom is not None and clean.netting_headroom is not None
    assert reset.netting_headroom.reset_events > 0
    assert reset.netting_headroom.headroom_kwh == pytest.approx(
        clean.netting_headroom.headroom_kwh
    )
    assert _prices(reset)[0] == pytest.approx(_prices(clean)[0])


def _seen_baseline(**cfg):
    seen: dict[str, Any] = {}
    real = ems_runner.resolve_netting_headroom

    def spy(*args, **kwargs):
        seen["args"] = args
        seen["kwargs"] = kwargs
        return real(*args, **kwargs)

    with patch.object(ems_runner, "resolve_netting_headroom", spy):
        _snap_for(([], []), NOW_COMPLETE, **cfg)
    return seen["args"][7] if len(seen["args"]) > 7 else seen["kwargs"].get("baseline")


def test_runner_passes_baseline_when_both_set():
    baseline = _seen_baseline(
        netting_baseline_kwh=120.5, netting_baseline_date=date(2026, 1, 1)
    )
    assert baseline == ems_runner.NettingBaseline(120.5, date(2026, 1, 1))


@pytest.mark.parametrize(
    "cfg",
    [
        {},
        {"netting_baseline_kwh": 120.5},
        {"netting_baseline_date": date(2026, 1, 1)},
        {"netting_baseline_kwh": None, "netting_baseline_date": date(2026, 1, 1)},
        {"netting_baseline_kwh": 1.0, "netting_baseline_date": "2026-01-01"},
        {
            "netting_baseline_kwh": float("nan"),
            "netting_baseline_date": date(2026, 1, 1),
        },
        {"netting_baseline_kwh": True, "netting_baseline_date": date(2026, 1, 1)},
    ],
)
def test_runner_ignores_half_set_baseline(cfg):
    assert _seen_baseline(**cfg) is None


@pytest.mark.parametrize(
    ("raw_kwh", "raw_date", "kwh", "on"),
    [
        (120.5, "2026-01-01", 120.5, date(2026, 1, 1)),
        (None, None, None, None),
        ("abc", "not-a-date", None, None),
        (True, 20260101, None, None),
    ],
)
def test_source_config_reads_baseline_options(raw_kwh, raw_date, kwh, on):
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    entry = SimpleNamespace(
        data={},
        options={
            "netting_baseline_kwh": raw_kwh,
            "netting_baseline_date": raw_date,
        },
    )
    cfg = SourceConfig.from_entry(entry)
    assert (cfg.netting_baseline_kwh, cfg.netting_baseline_date) == (kwh, on)
