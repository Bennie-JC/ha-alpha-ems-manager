"""financial_reserve_target: pure target and end time of a financial raise."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.backup_reserve import (
    FINANCIAL_MAX_RAISE_S,
    BackupReserveWriter,
)
from custom_components.alpha_ems_manager.ems.execution import (
    financial_reserve_target as module,
)
from custom_components.alpha_ems_manager.ems.execution.financial_reserve_target import (
    charge_ahead,
    financial_reserve_target,
    hold_window_protects_charge,
    hold_window_seconds,
    next_hold_window,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import (
    build_plan_view,
    lp_series_rows,
)

from ..integration.conftest import requires_solver
from ..test_hold_quarter_end_to_end import _PREFER_KEEP, _problem

START = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)

# The three emergency-reserve states [7f243f0f]: off, on, on and raised.
EMERGENCY_STATES = [
    pytest.param(None, id="off"),
    pytest.param(20.0, id="on-not-raised"),
    pytest.param(60.0, id="on-raised"),
]


def _row(k: int, action: str, kw: float = 0.0) -> dict:
    start = START + timedelta(minutes=15 * k)
    return {"start": start.isoformat(), "action": action, "battery_kw": kw}


ROWS = [
    _row(0, "hold"),
    _row(1, "hold"),
    _row(2, "hold"),
    _row(3, "self_consume", -3.0),
    _row(4, "discharge", -3.0),
]


def test_target_is_the_soc_rounded_down_and_ends_at_the_next_value_discharge() -> None:
    result = financial_reserve_target(ROWS, 55.9, None, START, 12 * 3600.0)
    assert result == (55, START + timedelta(minutes=45))


@pytest.mark.parametrize("emergency", [e.values[0] for e in EMERGENCY_STATES])
@pytest.mark.parametrize("soc", [5.0, 20.0, 45.5, 60.0, 61.2, 100.0])
def test_target_is_never_above_soc_and_never_below_the_emergency_level(
    emergency, soc
) -> None:
    result = financial_reserve_target(ROWS, soc, emergency, START, 12 * 3600.0)
    if result is None:
        assert emergency is not None and soc < (emergency or 0) + 1
        return
    target, _ = result
    assert target <= soc
    assert emergency is None or target > emergency


def test_the_raised_reserve_wins_over_a_lower_soc_based_target() -> None:
    assert financial_reserve_target(ROWS, 55.0, 60.0, START, 3600.0) is None
    assert financial_reserve_target(ROWS, 80.0, 60.0, START, 3600.0)[0] == 80


def test_until_is_bounded_by_the_maximum_raise() -> None:
    result = financial_reserve_target(ROWS, 50.0, None, START, 600.0)
    assert result == (50, START + timedelta(seconds=600))


def test_without_a_later_discharge_the_raise_ends_with_the_plan() -> None:
    rows = [_row(0, "hold"), _row(1, "hold")]
    result = financial_reserve_target(rows, 50.0, None, START, 12 * 3600.0)
    assert result == (50, START + timedelta(minutes=30))


@pytest.mark.parametrize(
    ("rows", "soc", "now"),
    [
        ([], 50.0, START),
        ([_row(0, "charge", 2.0), _row(1, "hold")], 50.0, START),
        ([_row(0, "discharge", -2.0)], 50.0, START),
        ([_row(0, "self_consume", -1.0)], 50.0, START),
        (ROWS, None, START),
        (ROWS, float("nan"), START),
        (ROWS, 50.0, START - timedelta(minutes=1)),  # before the plan
        (ROWS, 50.0, START + timedelta(hours=3)),  # after the plan
        (ROWS, 50.0, datetime(2027, 1, 5, 10, 0)),  # naive clock
        ([{"start": "garbage", "action": "hold", "battery_kw": 0.0}], 50.0, START),
    ],
)
def test_nothing_without_a_hold_row_now_or_usable_input(rows, soc, now) -> None:
    assert financial_reserve_target(rows, soc, None, now, 3600.0) is None


def test_a_plan_with_no_hold_worthy_hours_yields_no_target() -> None:
    rows = [_row(k, "charge", 2.0) for k in range(4)]
    assert financial_reserve_target(rows, 50.0, None, START, 3600.0) is None


@requires_solver
def test_real_lp_series_rows_output_feeds_the_target() -> None:
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    rows = lp_series_rows(build_plan_view(solve_plan(problem), problem, START), None)
    assert [r["action"] for r in rows][:2] == ["hold", "hold"]
    first = financial_reserve_target(rows, 55.5, 20.0, START, FINANCIAL_MAX_RAISE_S)
    assert first == (55, START + timedelta(hours=1))  # first value-discharge row
    # the charge row in between is not a hold: no raise while it runs
    during_charge = START + timedelta(minutes=30)
    assert financial_reserve_target(rows, 55.5, 20.0, during_charge, 3600.0) is None
    after = START + timedelta(minutes=45)
    assert financial_reserve_target(rows, 55.5, 20.0, after, 3600.0) == (
        55,
        START + timedelta(hours=1),
    )


@pytest.mark.parametrize("reserve", [e.values[0] for e in EMERGENCY_STATES])
async def test_a_falling_soc_over_hold_rows_stays_within_the_writer_budget(
    reserve,
) -> None:
    """Recomputed every cycle, handed to async_step: hysteresis absorbs drift."""
    from ...test_backup_reserve_writer import FakeHub

    hub = FakeHub()
    hub.value = 50
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    rows = [_row(k, "hold") for k in range(16)] + [_row(16, "discharge", -3.0)]
    mono = 1000.0
    soc = 90.0
    for k in range(16):
        now = START + timedelta(minutes=15 * k)
        result = financial_reserve_target(rows, soc, reserve, now, 12 * 3600.0)
        extra = {}
        if result is not None:
            target, until = result
            extra = {
                "financial_target": float(target),
                "financial_until": mono + (until - now).total_seconds(),
                "soc_pct": soc,
            }
        await writer.async_step(
            now=mono,
            day="2027-01-05",
            now_iso=now.isoformat(),
            option_on=True,
            hub_set=True,
            reserve_pct=reserve,
            cutoff_pct=10.0,
            outage_suspected=False,
            **extra,
        )
        mono += 900.0
        soc -= 0.4  # slow drift while the battery idles
    snap = writer.snapshot()
    assert snap["writes_today_financial"] <= 4
    assert snap["writes_today_emergency"] <= 6
    assert all(level >= (reserve or 10) for _, level in hub.writes)


def test_the_module_imports_no_floor_hold_module() -> None:
    tree = ast.parse(Path(module.__file__).read_text())
    names = {
        n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
    } | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any("lp_floor_hold" in n or "hold_execution" in n for n in names)


def _hold_rows(*kinds):
    """Rows 15 min apart from START: ``h`` is a hold, ``c`` a charge."""
    return [
        {
            "start": (START + timedelta(minutes=15 * k)).isoformat(),
            "action": "hold" if kind == "h" else "charge",
            "battery_kw": 0.0 if kind == "h" else 5.0,
        }
        for k, kind in enumerate(kinds)
    ]


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        ("chc", 900.0),
        ("hhc", 1800.0),
        ("hhhc", 2700.0),
        ("chh", 1800.0),
        ("hhh", 2700.0),
    ],
)
def test_hold_window_seconds_counts_consecutive_hold_rows(kinds, expected) -> None:
    rows = _hold_rows(*kinds)
    now = START + timedelta(minutes=15 * kinds.index("h"))
    assert hold_window_seconds(rows, now) == expected


def test_hold_window_seconds_is_zero_without_a_covering_hold_row() -> None:
    rows = _hold_rows(*"hhc")
    assert hold_window_seconds(rows, START + timedelta(minutes=30)) == 0.0
    assert hold_window_seconds(rows, START - timedelta(minutes=1)) == 0.0
    assert hold_window_seconds(rows, datetime(2027, 1, 5, 10, 0)) == 0.0


def test_hold_window_seconds_runs_from_the_row_covering_now() -> None:
    rows = _hold_rows(*"hhh")
    assert hold_window_seconds(rows, START + timedelta(minutes=20)) == 1800.0


def _plan(*specs):
    return [_row(k, a, kw) for k, a, kw in specs]


def test_charge_ahead_horizon_boundary() -> None:
    horizon = 4 * 900.0
    exactly = _plan((0, "hold", 0.0), (4, "charge", 3.0))
    beyond = _plan((0, "hold", 0.0), (5, "charge", 3.0))
    assert charge_ahead(exactly, START, horizon) is True
    assert charge_ahead(beyond, START, horizon) is False


def test_charge_ahead_ignores_a_charge_row_already_started() -> None:
    past = _plan((0, "charge", 3.0), (1, "hold", 0.0))
    assert charge_ahead(past, START, 24 * 3600.0) is False
    assert charge_ahead(past, START - timedelta(minutes=1), 24 * 3600.0) is True


def test_charge_ahead_needs_a_charging_power() -> None:
    rows = _plan((0, "hold", 0.0), (1, "discharge", -3.0), (2, "hold", 0.005))
    assert charge_ahead(rows, START, 24 * 3600.0) is False


def test_hold_window_protects_charge_only_when_it_ends_at_a_charge() -> None:
    to_charge = _plan((0, "hold", 0.0), (1, "hold", 0.0), (2, "charge", 3.0))
    to_discharge = _plan((0, "hold", 0.0), (1, "discharge", -3.0), (2, "charge", 3.0))
    open_end = _plan((0, "hold", 0.0), (1, "hold", 0.0))
    not_hold = _plan((0, "charge", 3.0), (1, "hold", 0.0))
    assert hold_window_protects_charge(to_charge, START) is True
    assert hold_window_protects_charge(to_discharge, START) is False
    assert hold_window_protects_charge(open_end, START) is False
    assert hold_window_protects_charge(not_hold, START) is False


@requires_solver
def test_real_lp_series_rows_classify_protection_and_intraday_holds() -> None:
    """Lesson dba1b7e5: the charge helpers read real ``lp_series_rows`` output."""
    keep = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    rows = lp_series_rows(build_plan_view(solve_plan(keep), keep, START), None, True)
    # hold, hold, charge, hold, discharge...: the window at START ends at the charge
    assert [r["action"] for r in rows][:3] == ["hold", "hold", "charge"]
    assert charge_ahead(rows, START, 24 * 3600.0) is True
    assert hold_window_protects_charge(rows, START) is True
    # the hold after the charge ends at a discharge, and no charge lies ahead
    last_hold = START + timedelta(minutes=45)
    assert hold_window_protects_charge(rows, last_hold) is False
    assert charge_ahead(rows, last_hold, 24 * 3600.0) is False
    # a plan with a later charge: the hold now is an intraday hold
    prices = [0.10, 0.10, 0.60, 0.60, 0.60, 0.05, 0.05, 0.60]
    later = _problem(prices, soc0=5.0, load=1.0)
    rows = lp_series_rows(build_plan_view(solve_plan(later), later, START), None, True)
    now = START + timedelta(minutes=15)
    assert rows[1]["action"] == "hold"
    assert rows[2]["action"] == "self_consume"
    assert charge_ahead(rows, now, 24 * 3600.0) is True
    assert hold_window_protects_charge(rows, now) is False


# -- next_hold_window (#3469) -------------------------------------------------

_CAP = 12 * 3600.0


def test_next_hold_window_finds_the_hold_ahead_and_cuts_at_value_discharge() -> None:
    rows = [
        _row(0, "hold"),
        _row(1, "charge", 5.0),
        _row(2, "hold"),
        _row(3, "hold"),
        _row(4, "discharge", -3.0),
        _row(5, "hold"),
    ]
    now = START + timedelta(minutes=15)
    assert next_hold_window(rows, now, _CAP) == (
        START + timedelta(minutes=30),
        START + timedelta(minutes=60),
    )


def test_next_hold_window_runs_to_the_end_of_the_plan_without_discharge() -> None:
    rows = [_row(0, "charge", 5.0), _row(1, "hold"), _row(2, "hold")]
    assert next_hold_window(rows, START, _CAP) == (
        START + timedelta(minutes=15),
        START + timedelta(minutes=45),
    )


def test_next_hold_window_none_when_no_hold_ahead() -> None:
    rows = [_row(0, "hold"), _row(1, "charge", 5.0), _row(2, "charge", 5.0)]
    assert next_hold_window(rows, START + timedelta(minutes=15), _CAP) is None
    # the row covering now is not "ahead"
    assert next_hold_window(rows, START, _CAP) is None


def test_next_hold_window_none_without_usable_start_or_clock() -> None:
    rows = [{"start": None, "action": "hold", "battery_kw": 0.0}]
    assert next_hold_window(rows, START, _CAP) is None
    assert next_hold_window([_row(1, "hold")], START.replace(tzinfo=None), _CAP) is None
    assert next_hold_window([_row(1, "hold")], START, 0.0) is None


def test_next_hold_window_is_bounded_by_the_raise_cap() -> None:
    rows = [_row(1, "hold"), _row(2, "hold")]
    assert next_hold_window(rows, START, 20 * 60.0) == (
        START + timedelta(minutes=15),
        START + timedelta(minutes=20),
    )
    assert next_hold_window(rows, START, 15 * 60.0) is None  # starts at the bound


def test_next_hold_window_none_when_a_discharge_comes_before_the_hold() -> None:
    rows = [
        _row(0, "charge", 5.0),
        _row(1, "discharge", -3.0),
        _row(2, "discharge", -3.0),
        _row(3, "hold"),
    ]
    assert next_hold_window(rows, START, _CAP) is None
    rows[1] = _row(1, "self_consume", -1.0)
    assert next_hold_window(rows, START, _CAP) is None


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
