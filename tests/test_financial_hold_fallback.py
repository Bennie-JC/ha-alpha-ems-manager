"""A live financial raise survives an LP fallback without plan rows (#3558).

Confirmed cause: ``_financial_reserve_handover`` found no rows, the target
function returned None and the release branch cleared the anchor and the
remembered target, so the writer picked KIND_FINANCIAL_END.
"""

from __future__ import annotations

import time
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_MAX_RAISE_S,
    KIND_FINANCIAL_END,
)
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem
from .test_backup_reserve_startup_path import setup  # noqa: F401
from .test_backup_reserve_writer import Driver, FakeHub, _fin, _writer
from .test_financial_reserve_handover import _HOLD_LONG, _Handover, _rows

TARGET = 60.0


def _coord(*, anchor_age=timedelta(minutes=30), end_in=timedelta(hours=1), **kw):
    coord = SimpleNamespace(
        control_mode=kw.get("mode", CONTROL_MODE_ACTIVE),
        config=SimpleNamespace(
            control_execution_enabled=kw.get("enabled", True),
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        _outage_gate_open=lambda: kw.get("outage", False),
        lp_plan_view=lambda: kw.get("view"),
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=None,
        _financial_anchor=START - anchor_age,
        _financial_last=(TARGET, START + end_in),
        _financial_anchor_restored=False,
    )
    return coord, mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)


def test_live_raise_is_kept_without_plan_rows() -> None:
    coord, handover = _coord()
    before = time.monotonic()
    out = handover(START)
    assert out["financial_target"] == TARGET
    assert out["financial_until"] - before == pytest.approx(3600.0, abs=5.0)
    assert coord._financial_last is not None
    assert coord._financial_anchor == START - timedelta(minutes=30)


def test_the_keep_never_passes_the_twelve_hour_cap() -> None:
    cap = timedelta(seconds=FINANCIAL_MAX_RAISE_S)
    _, handover = _coord(
        anchor_age=cap - timedelta(minutes=10), end_in=timedelta(hours=5)
    )
    before = time.monotonic()
    out = handover(START)
    assert out["financial_until"] - before == pytest.approx(600.0, abs=5.0)


def test_the_keep_ends_at_the_cap_and_at_the_original_end() -> None:
    cap = timedelta(seconds=FINANCIAL_MAX_RAISE_S)
    coord, handover = _coord(anchor_age=cap)
    assert handover(START) == {}
    assert coord._financial_anchor is None
    coord, handover = _coord(end_in=timedelta(0))
    assert handover(START) == {}
    assert coord._financial_last is None


@pytest.mark.parametrize(
    "kw", [{"mode": "shadow"}, {"enabled": False}, {"outage": True}]
)
def test_no_keep_when_control_is_off_or_outage(kw) -> None:
    coord, handover = _coord(**kw)
    assert handover(START) == {}
    assert coord._financial_anchor is None
    assert coord._financial_last is None


def test_a_restored_anchor_without_plan_still_waits() -> None:
    coord, handover = _coord()
    coord._financial_last = None
    coord._financial_anchor_restored = True
    assert handover(START) == {}
    assert coord._financial_anchor is not None


def test_no_raise_in_place_hands_over_nothing() -> None:
    coord, handover = _coord()
    coord._financial_last = None
    assert handover(START) == {}


@requires_solver
def test_a_valid_plan_without_a_hold_row_ends_the_keep() -> None:
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord, handover = _coord(view=view)
    # The charge row: rows exist, no hold-worthy row, so the normal release runs.
    assert handover(START + timedelta(minutes=30)) == {}
    assert coord._financial_anchor is None
    assert coord._financial_last is None


async def test_the_writer_writes_no_financial_end_during_the_fallback() -> None:
    hub = FakeHub()
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, TARGET, soc=90.0)
    raised = list(hub.writes)
    assert raised
    _, handover = _coord()
    out = handover(START)
    assert out
    await _fin(
        driver,
        float(raised[-1][1]),
        out["financial_target"],
        soc=out["soc_pct"],
        until=driver.t + 3600.0,
    )
    assert hub.writes == raised
    assert driver.writer.snapshot().get("last_kind") != KIND_FINANCIAL_END


def test_a_plan_with_a_discharge_row_ends_the_keep(monkeypatch) -> None:
    """AC-4: rows present (discharge now) release; empty rows keep (same time)."""
    h = _Handover(monkeypatch, soc=55.5, rows=_rows(*_HOLD_LONG))
    assert h.run(START)
    now = START + timedelta(minutes=5)  # before the remembered end (45 min)
    h.rows = []
    assert h.run(now)["financial_target"] == h.coord._financial_last[0]
    h.rows = _rows((0, "discharge", -3.0), (15, "discharge", -3.0))
    assert h.run(now) == {}
    assert h.coord._financial_anchor is None
    assert h.coord._financial_last is None


async def test_a_higher_emergency_level_wins_over_the_kept_target() -> None:
    """AC-7: the kept target (60) is only a floor; emergency 80 is written."""
    hub = FakeHub()
    driver = Driver(_writer(hub))
    _, handover = _coord()
    out = handover(START)
    assert out["financial_target"] == TARGET
    await _fin(
        driver,
        80.0,
        out["financial_target"],
        soc=90.0,
        until=driver.t + 3600.0,
    )
    assert driver.writer.target_pct == 80
    assert all(level != int(TARGET) for _, level in hub.writes)
    assert all(level >= 80 for _, level in hub.writes)
