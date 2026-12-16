"""Year totals on the runner snapshot: the call site of the resolver."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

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
