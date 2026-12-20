"""The coordinator hands the financial target and its end to the reserve writer."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_MAX_WRITES_PER_DAY,
    BackupReserveWriter,
)
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.execution.financial_reserve_target import (
    financial_reserve_target,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import (
    HoldExecutionRecord,
    build_plan_view,
    lp_series_rows,
)

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem
from .test_backup_reserve_writer import Driver, FakeHub, _fin, _writer


def _coord(
    *, active=True, outage=False, steering=True, soc=55.5, reserve=20.0, writer=None
):
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE if active else "shadow",
        config=SimpleNamespace(
            control_execution_enabled=True, allow_grid_charging=True
        ),
        _outage_gate_open=lambda: outage,
        lp_plan_view=lambda: view if steering else None,
        _read_soc_percent=lambda: soc,
        _reserve_percent_now=lambda: reserve,
        backup_reserve=writer,
    )
    return mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)


@requires_solver
def test_handover_carries_target_end_and_soc() -> None:
    handover = _coord()
    before = time.monotonic()
    out = handover(START)
    assert out["financial_target"] == 55.0
    assert out["soc_pct"] == 55.5
    assert out["financial_until"] - before == pytest.approx(3600.0, abs=5.0)


@requires_solver
async def test_handover_at_a_fractional_soc_writes_at_most_floor_soc() -> None:
    hub = FakeHub()
    writer = _writer(hub)
    out = _coord(soc=60.8, writer=writer)(START)
    assert out["financial_target"] <= 60.0
    await writer.async_step(
        now=time.monotonic(),
        day="d0",
        now_iso="2026-12-20T12:00:00+00:00",
        option_on=True,
        hub_set=True,
        reserve_pct=20.0,
        cutoff_pct=10.0,
        outage_suspected=False,
        financial_target=out["financial_target"],
        financial_until=out["financial_until"],
        soc_pct=out["soc_pct"],
    )
    assert hub.writes
    assert all(level <= 60 for _, level in hub.writes)
    assert writer.snapshot()["financial_target_capped"] <= 60


@requires_solver
@pytest.mark.parametrize(
    "kwargs",
    [
        {"active": False},
        {"outage": True},
        {"steering": False},
        {"soc": None},
        {"reserve": 80.0},
    ],
)
def test_nothing_is_handed_over_when_not_allowed(kwargs) -> None:
    handover = _coord(**kwargs)
    assert handover(START) == {}


@requires_solver
def test_nothing_is_handed_over_outside_a_hold_row() -> None:
    handover = _coord()
    assert handover(START + timedelta(minutes=30)) == {}  # the charge row
    assert handover(datetime(2027, 2, 1, tzinfo=UTC)) == {}  # beyond the plan


@requires_solver
def test_the_handover_path_makes_no_dispatch_write() -> None:
    import inspect

    src = inspect.getsource(mod.AlphaEmsCoordinator._financial_reserve_handover)
    assert "dispatch" not in src.lower()
    assert "services" not in src


@requires_solver
@pytest.mark.parametrize(
    "kwargs", [{"active": False}, {"outage": True}, {"steering": False}]
)
def test_a_restored_anchor_is_kept_on_the_stand_in_and_never_moved(kwargs) -> None:
    anchor = START - timedelta(hours=1)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE if kwargs.get("active", True) else "shadow",
        config=SimpleNamespace(
            control_execution_enabled=True, allow_grid_charging=True
        ),
        _outage_gate_open=lambda: kwargs.get("outage", False),
        lp_plan_view=lambda: None,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        _financial_anchor=anchor,
        _financial_anchor_restored=True,
    )
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    assert handover(START) == {}
    assert coord._financial_anchor == anchor
    assert coord._financial_anchor_restored


# -- a spent daily financial write budget (#3202) -----------------------------


def _spend_budget(writer: BackupReserveWriter) -> None:
    """Pretend today's financial writes are used up (the writer's own ledger)."""
    writer._real.financial_today = FINANCIAL_MAX_WRITES_PER_DAY
    assert writer.financial_hold_available is False


@requires_solver
def test_spent_budget_and_no_raise_hands_over_nothing() -> None:
    writer = BackupReserveWriter()
    _spend_budget(writer)
    handover = _coord(writer=writer)
    assert writer.financial_raised_level is None
    assert handover(START) == {}


@requires_solver
async def test_spent_budget_keeps_a_raise_already_at_target() -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    writer = driver.writer
    handover = _coord(writer=writer)
    await _fin(driver, 20.0, 55.0, soc=55.5)  # raise in place (one write)
    assert writer.financial_raised_level == 55
    _spend_budget(writer)
    writes = list(hub.writes)
    snap = writer.snapshot()
    out = handover(START)
    assert out["financial_target"] == 55.0
    await _fin(driver, 20.0, out["financial_target"], soc=55.5)
    after = writer.snapshot()
    assert hub.writes == writes
    assert after["writes_today_financial_end"] == snap["writes_today_financial_end"]
    assert writer.financial_raised_level == 55


@requires_solver
async def test_spent_budget_ends_a_raise_whose_target_needs_a_new_write() -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    writer = driver.writer
    await _fin(driver, 20.0, 55.0, soc=55.5)
    _spend_budget(writer)
    before = writer.snapshot()
    # SoC moved up: the hold row now asks for level 60, a changed raise write.
    handover = _coord(writer=writer, soc=60.5)
    assert handover(START) == {}
    await driver.writer.async_step(
        now=driver.t,
        day="d0",
        now_iso=f"t{int(driver.t)}",
        option_on=True,
        hub_set=True,
        reserve_pct=20.0,
        cutoff_pct=10.0,
        outage_suspected=False,
    )
    after = writer.snapshot()
    assert after["writes_today_financial"] == before["writes_today_financial"]
    assert (
        after["writes_today_financial_end"] == before["writes_today_financial_end"] + 1
    )
    assert hub.writes[-1][1] == 20
    assert writer.financial_raised_level is None


@requires_solver
def test_available_budget_hands_over_as_before() -> None:
    writer = BackupReserveWriter()
    assert writer.financial_hold_available is True
    assert _coord(writer=writer)(START)["financial_target"] == 55.0


@requires_solver
async def test_executed_plan_rows_carry_no_hold_and_the_reserve_stays_emergency() -> (
    None
):
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    raw = lp_series_rows(view, None, True)
    assert raw[0]["action"] == "hold"
    record = HoldExecutionRecord(
        quarter_start=raw[0]["start"],
        decision="model_self_consume",
        reason="not_live",
    )
    rows = lp_series_rows(view, None, True, hold_execution=record, max_discharge_kw=3.0)
    assert rows[0]["action"] != "hold"
    assert financial_reserve_target(rows, 55.5, 20.0, START, 43200.0) is None
    # The budget-spent handover on the raw plan hands over nothing either, so
    # the writer keeps the emergency level.
    hub = FakeHub()
    driver = Driver(_writer(hub))
    _spend_budget(driver.writer)
    assert _coord(writer=driver.writer)(START) == {}
    await _fin(driver, 20.0, None, soc=55.5, until=None)
    assert driver.writer.target_pct == 20
    assert driver.writer.financial_raised_level is None
