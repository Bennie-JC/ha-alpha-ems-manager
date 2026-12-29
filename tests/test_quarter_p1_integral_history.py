"""P1 quarter integrals reach quarter_history (#4872). Invented data only."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    history_entry,
    merge_quarter,
    no_plan_history_entry,
    no_trace_history_entry,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    UnplannedQuarter,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from tests.ems.insight.test_evidence_sections import _trace

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _problem

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
DAY = "2030-01-01"


async def _store(hass: Any) -> EmsEvidenceStore:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    return store


def test_import_check_reads_a_list_of_quarters() -> None:
    rows = [history_entry(_trace(), grid_p1_net_kwh=0.4)]
    out = diag._import_check_quarters({"quarter_history": {"quarters": rows}})
    assert out["quarters_total"] == 1
    assert out["quarters_reason"] is None
    assert out["quarters_below_coverage"] == 0


async def test_import_check_reads_real_merge_and_recent_output(hass: Any) -> None:
    store = await _store(hass)
    entry = history_entry(_trace(measured_grid_kw=0.1), grid_p1_net_kwh=0.4)
    merged = merge_quarter(None, "10:00", entry)
    assert store.merge_section(DAY, "quarter_history", merged)
    from_day = diag._import_check_quarters(store.get_day(DAY))
    from_list = diag._import_check_quarters(
        {"quarter_history": {"quarters": store.recent_quarter_history(96)}}
    )
    for out in (from_day, from_list):
        assert out["quarters_total"] == 1
        assert out["quarters_below_coverage"] == 0
        assert out["quarters_reason"] is None
        assert out["largest_gap_quarter_index"] == 0


def test_import_check_empty_history_stays_none() -> None:
    for sections in (None, {"quarter_history": {"quarters": []}}, {}):
        out = diag._import_check_quarters(sections)
        assert out["quarters_reason"] == "no_quarter_history"


async def test_no_plan_quarter_takes_the_p1_integral(hass: Any) -> None:
    """Failing before: no_plan rows always had an empty grid_net_source."""
    store = await _store(hass)
    coordinator = SimpleNamespace(
        evidence_store=store, grid_p1_net_for=lambda slot: 0.31
    )
    entry = UnplannedQuarter(T0, 1.0, 5, None, "lp", None)
    ShadowRunner()._record_unplanned_history(coordinator, entry, UTC)
    row = store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]
    assert row["measured_reason"] == "no_plan"
    assert row["grid_net_kwh"] == pytest.approx(0.31)
    assert row["grid_net_source"] == "p1_integral"


@pytest.mark.parametrize("net", [None, "x", float("nan")])
def test_quarter_without_p1_coverage_never_becomes_zero(net: Any) -> None:
    for row in (
        no_plan_history_entry(T0, 1.0, grid_p1_net_kwh=net),
        no_trace_history_entry(T0, grid_p1_net_kwh=net),
    ):
        assert row["grid_net_kwh"] is None
        assert row["grid_net_source"] is None
    traced = history_entry(_trace(measured_grid_kw=0.1), grid_p1_net_kwh=net)
    assert traced["grid_net_source"] == "sample_mean"
    assert traced["grid_net_kwh"] == pytest.approx(0.025)


def test_traced_quarter_with_p1_keeps_source_and_samples() -> None:
    row = history_entry(
        _trace(measured_grid_kw=0.1, grid_samples=9), grid_p1_net_kwh=0.2
    )
    assert row["grid_net_source"] == "p1_integral"
    assert row["grid_net_samples"] == 9


@requires_solver
async def test_night_battery_rows_are_identical_with_p1_recording(hass: Any) -> None:
    """Record-only: the same night problem gives the same battery rows."""
    imp = [0.10] * 4 + [0.40] * 4
    before = solve_plan(_problem(imp, soc0=5.0, load=[0.5] * 8)).steps
    store = await _store(hass)
    coordinator = SimpleNamespace(
        evidence_store=store, grid_p1_net_for=lambda slot: 0.31
    )
    ShadowRunner()._record_unplanned_history(
        coordinator, UnplannedQuarter(T0, 1.0, 5, None, "lp", None), UTC
    )
    after = solve_plan(_problem(imp, soc0=5.0, load=[0.5] * 8)).steps
    assert after == before


def _boom(slot: Any) -> float | None:
    raise AttributeError("no _grid_p1_net")


@pytest.mark.parametrize("kind", ["missing", "raises", "bare_coordinator"])
async def test_no_plan_row_is_kept_without_a_usable_p1_lookup(
    hass: Any, kind: str
) -> None:
    """A coordinator without (or with a failing) grid_p1_net_for keeps the row."""
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    store = await _store(hass)
    if kind == "missing":
        coordinator: Any = SimpleNamespace(evidence_store=store)
    elif kind == "raises":
        coordinator = SimpleNamespace(evidence_store=store, grid_p1_net_for=_boom)
    else:
        coordinator = object.__new__(AlphaEmsCoordinator)
        coordinator.evidence_store = store
    entry = UnplannedQuarter(T0, 1.0, 5, None, "lp", None)
    ShadowRunner()._record_unplanned_history(coordinator, entry, UTC)
    row = store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]
    assert row["measured_reason"] == "no_plan"
    assert row["measured_battery_kw"] == pytest.approx(1.0)
    assert row["grid_net_kwh"] is None
    assert row["grid_net_source"] is None


async def test_traced_row_is_kept_when_the_p1_lookup_raises(hass: Any) -> None:
    store = await _store(hass)
    coordinator = SimpleNamespace(evidence_store=store, grid_p1_net_for=_boom)
    ShadowRunner()._record_closed_quarter(
        coordinator, _trace(measured_grid_kw=0.1), UTC
    )
    row = store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]
    assert row["grid_net_source"] == "sample_mean"
    assert row["grid_net_kwh"] == pytest.approx(0.025)
