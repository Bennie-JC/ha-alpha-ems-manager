"""Tests for the counter-delta fill (made-up numbers only)."""

from __future__ import annotations

import ast
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import counter_fill
from custom_components.alpha_ems_manager.ems.insight.counter_fill import (
    CounterFill,
    fill_quarter,
)

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
START = T0 + timedelta(minutes=15)
END = T0 + timedelta(minutes=30)


def s(minute: int, value: float):
    return (T0 + timedelta(minutes=minute), value)


GOOD_C = [s(0, 10.0), s(45, 11.5)]  # 0.5 kWh per 15 min
GOOD_D = [s(0, 20.0), s(45, 20.6)]  # 0.2 kWh per 15 min
BAD = [s(0, 5.0)]


def test_bracketed_quarter_independent_directions():
    r = fill_quarter(GOOD_C, GOOD_D, START, END)
    assert r.charge_kwh == pytest.approx(0.5)
    assert r.discharge_kwh == pytest.approx(0.2)
    assert r.charge_reason is None and r.discharge_reason is None
    assert r.source == "counter_delta"


def test_restart_gap_inside_quarter():
    c = [s(10, 10.0), s(35, 11.0)]
    r = fill_quarter(c, c, START, END)
    assert r.charge_kwh == pytest.approx(0.6)


@pytest.mark.parametrize(
    ("samples", "reason"),
    [
        ([s(0, 10.0), s(20, 9.0), s(45, 10.0)], "counter_reset"),
        ([s(0, 10.0), s(20, math.nan), s(45, 10.0)], "counter_reset"),
        ([s(0, 10.0), s(20, math.inf), s(45, 10.0)], "counter_reset"),
        ([s(0, 10.0), s(60, 12.0)], "counter_gap"),
        ([s(0, 10.0), s(20, 10.5)], "counter_gap"),
        ([], "counter_missing"),
        (None, "counter_missing"),
    ],
)
def test_unusable_counter_gives_reason(samples, reason):
    r = fill_quarter(samples, GOOD_D, START, END)
    assert r.charge_kwh is None
    assert r.charge_reason == reason
    assert r.discharge_kwh == pytest.approx(0.2)


def test_one_direction_only_and_reverse():
    r = fill_quarter(GOOD_C, BAD, START, END)
    assert r.charge_kwh is not None and r.charge_reason is None
    assert r.discharge_kwh is None and r.discharge_reason == "counter_missing"
    r = fill_quarter(BAD, GOOD_D, START, END)
    assert r.charge_kwh is None and r.charge_reason == "counter_missing"
    assert r.discharge_kwh is not None


def test_neither_usable():
    r = fill_quarter(BAD, None, START, END)
    assert r.charge_kwh is None and r.discharge_kwh is None
    assert r.charge_reason and r.discharge_reason


def test_metered_partial_subtracted_and_floored():
    r = fill_quarter(
        GOOD_C, GOOD_D, START, END, metered_charge_kwh=0.2, metered_discharge_kwh=0.5
    )
    assert r.charge_kwh == pytest.approx(0.3)
    assert r.discharge_kwh == 0.0
    flat = [s(0, 3.0), s(45, 3.0)]
    r = fill_quarter(flat, flat, START, END, metered_charge_kwh=0.05)
    assert r.charge_kwh == 0.0 and math.copysign(1, r.charge_kwh) == 1.0


def test_small_decrease_is_noise():
    c = [s(0, 10.0), s(20, 9.96), s(45, 9.96)]
    r = fill_quarter(c, GOOD_D, START, END)
    assert r.charge_kwh == 0.0
    assert r.charge_reason is None


def test_frozen_dataclass():
    with pytest.raises(AttributeError):
        CounterFill(1.0, 1.0, None, None).charge_kwh = 2.0  # type: ignore[misc]


def test_no_home_assistant_import_or_service_call():
    tree = ast.parse(Path(counter_fill.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("homeassistant") for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("homeassistant")
    assert "async_call" not in Path(counter_fill.__file__).read_text()


@pytest.mark.parametrize(
    ("samples", "reason"),
    [
        ([s(0, 10.0), s(20, 9.0), s(45, 10.0)], "counter_reset"),
        ([s(0, 10.0), s(60, 12.0)], "counter_gap"),
        ([], "counter_missing"),
    ],
)
def test_detail_names_the_failed_direction_sub_reason(samples, reason):
    r = fill_quarter(samples, GOOD_D, START, END)
    assert r.detail == {"charge": reason}
    both = fill_quarter(samples, samples, START, END)
    assert both.detail == {"charge": reason, "discharge": reason}


def test_detail_is_none_when_both_directions_fill():
    assert fill_quarter(GOOD_C, GOOD_D, START, END).detail is None
