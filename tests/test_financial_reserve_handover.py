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


# -- keep the raise while the planned charge has no SoC headroom (#3222) ------


def _rows(*specs):
    """Plan rows from ``(minutes, action, battery_kw)`` tuples, 15 min apart."""
    return [
        {
            "start": (START + timedelta(minutes=m)).isoformat(),
            "action": a,
            "battery_kw": kw,
        }
        for m, a, kw in specs
    ]


class _Handover:
    def __init__(self, monkeypatch, *, soc=96.4, capacity=10.0, rows=None) -> None:
        self.rows = rows
        self.soc = soc
        monkeypatch.setattr(mod, "lp_series_rows", lambda *a, **k: self.rows)
        self.coord = SimpleNamespace(
            control_mode=CONTROL_MODE_ACTIVE,
            config=SimpleNamespace(
                control_execution_enabled=True,
                allow_grid_charging=True,
                battery_capacity_kwh=capacity,
            ),
            _outage_gate_open=lambda: False,
            lp_plan_view=lambda: None,
            _read_soc_percent=lambda: self.soc,
            _reserve_percent_now=lambda: 20.0,
            backup_reserve=None,
            _dispatch_gap_records=[],
        )
        cls = mod.AlphaEmsCoordinator
        self.coord._note_dispatch_gap = lambda r: (
            self.coord._dispatch_gap_records.insert(0, r)
        )
        self.coord._note_charge_not_started = cls._note_charge_not_started.__get__(
            self.coord
        )
        self.run = cls._financial_reserve_handover.__get__(self.coord)


_HOLD_THEN_CHARGE = [(0, "hold", 0.0), (15, "charge", 5.12), (30, "charge", 5.12)]
_HOLD_LONG = [
    (0, "hold", 0.0),
    (15, "hold", 0.0),
    (30, "charge", 5.12),
    (45, "discharge", -3.0),
]


def test_raise_is_kept_through_a_charge_row_without_headroom(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    first = h.run(START)
    assert first["financial_target"] == 96.0
    h.rows = _rows(*_HOLD_LONG)
    # 96.4 % of 10 kWh: 0.36 kWh headroom < min(1.28, 1.0)
    out = h.run(START + timedelta(minutes=30))
    assert out["financial_target"] == 96.0
    assert out["soc_pct"] == 96.4
    assert h.coord._financial_anchor == START
    assert out["financial_until"] > time.monotonic()
    records = h.coord._dispatch_gap_records
    assert len(records) == 1
    assert records[0]["kind"] == "charge_not_started"
    assert records[0]["reason"] == "no_soc_headroom"
    assert records[0]["soc_pct"] == 96.4
    assert records[0]["quarter_start"] == (START + timedelta(minutes=30)).isoformat()
    # Repeated cycle in the same quarter: still kept, no second record.
    h.run(START + timedelta(minutes=31))
    assert len(h.coord._dispatch_gap_records) == 1


def test_raise_is_released_once_the_charge_is_startable(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.soc = 80.0  # 2 kWh headroom
    assert h.run(START + timedelta(minutes=30)) == {}
    assert h.coord._financial_anchor is None
    assert h.coord._financial_last is None
    assert h.coord._dispatch_gap_records == []


def test_raise_is_released_when_the_remembered_end_has_passed(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    first = h.run(START)
    assert first
    # The remembered end is the start of the discharge row (45 min).
    assert h.run(START + timedelta(minutes=46)) == {}
    assert h.coord._financial_anchor is None


@pytest.mark.parametrize("capacity", [None, 0.0])
def test_unknown_capacity_counts_as_startable(monkeypatch, capacity) -> None:
    h = _Handover(monkeypatch, capacity=capacity, rows=_rows(*_HOLD_LONG))
    h.run(START)
    assert h.run(START + timedelta(minutes=30)) == {}


def test_unknown_soc_counts_as_startable(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.soc = None
    assert h.run(START + timedelta(minutes=30)) == {}


def test_no_keep_without_a_remembered_raise(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_THEN_CHARGE))
    assert h.run(START + timedelta(minutes=15)) == {}
    assert h.coord._dispatch_gap_records == []


def test_keep_stops_at_the_twelve_hour_cap(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.coord._financial_anchor = START - timedelta(hours=11, minutes=50)
    h.coord._financial_last = (96, START + timedelta(hours=5))
    assert h.run(START + timedelta(minutes=30)) == {}


def test_a_non_charge_row_after_a_hold_releases(monkeypatch) -> None:
    h = _Handover(monkeypatch, rows=_rows(*_HOLD_LONG))
    h.run(START)
    h.rows = _rows((0, "hold", 0.0), (15, "self_consume", -1.0), (60, "hold", 0.0))
    assert h.run(START + timedelta(minutes=20)) == {}


# -- boundary of the startability rule and the real writer (#3222) ------------


def _rows_kw(kw: float):
    return _rows(
        (0, "hold", 0.0), (15, "hold", 0.0), (30, "charge", kw), (45, "discharge", -3.0)
    )


@pytest.mark.parametrize(
    ("kw", "soc", "kept"),
    [
        # Row of 1.28 kWh: the 1.0 kWh floor is the bound (capacity 10 kWh).
        (5.12, 90.0, False),  # headroom 1.0 == bound: startable
        (5.12, 90.1, True),  # just below
        # Row of 0.5 kWh (smaller than 1.0): the row energy is the bound.
        (2.0, 95.0, False),  # headroom 0.5 == bound: startable
        (2.0, 95.1, True),  # just below
        (2.0, 92.0, False),  # 0.8 kWh headroom is enough for a 0.5 kWh row
    ],
)
def test_startability_boundary(monkeypatch, kw, soc, kept) -> None:
    h = _Handover(monkeypatch, soc=soc, rows=_rows_kw(kw))
    assert h.run(START)
    out = h.run(START + timedelta(minutes=30))
    assert bool(out) is kept


async def test_kept_raise_is_a_no_op_for_the_real_writer(
    monkeypatch,
) -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    h = _Handover(monkeypatch, soc=96.4, rows=_rows_kw(5.12))

    async def feed(out) -> None:
        until = driver.t + (out["financial_until"] - time.monotonic())
        await _fin(driver, 20.0, out["financial_target"], out["soc_pct"], until=until)

    await feed(h.run(START))
    ledger = driver.writer._real
    writes = list(hub.writes)
    counters = (ledger.financial_today, ledger.financial_reassert_today)
    assert writes and writes[-1][1] == 96  # the hold raised the reserve
    assert driver.writer.financial_raised_level == 96

    kept = h.run(START + timedelta(minutes=30))
    assert kept["financial_target"] == 96.0
    await feed(kept)
    await feed(h.run(START + timedelta(minutes=31)))
    assert hub.writes == writes  # no release, no new write
    assert (ledger.financial_today, ledger.financial_reassert_today) == counters
    level = driver.writer.financial_raised_level
    assert level is not None and 20 <= level <= 96  # [emergency, floor(SoC)]
