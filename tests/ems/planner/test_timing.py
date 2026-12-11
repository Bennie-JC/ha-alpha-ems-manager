"""Tests for the solve-time statistics (synthetic timings only)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.planner.timing import SolveTimings


def test_one_to_hundred() -> None:
    t = SolveTimings()
    for ms in range(100, 0, -1):
        t.record(ms)
    s = t.summary()
    assert (s["count"], s["p50_ms"], s["p95_ms"], s["max_ms"]) == (100, 50, 95, 100)


def test_buffer_drops_oldest() -> None:
    t = SolveTimings(maxlen=5)
    t.record(1000, "timeout")
    for ms in (1, 2, 3, 4, 5):
        t.record(ms)
    s = t.summary()
    assert s["count"] == 5
    assert s["max_ms"] == 5
    assert s["timeouts"] == 0  # the old timeout fell out of the window


def test_empty() -> None:
    assert SolveTimings().summary() == {
        "count": 0,
        "p50_ms": None,
        "p95_ms": None,
        "max_ms": None,
        "timeouts": 0,
        "errors": 0,
    }


def test_status_counts_exact() -> None:
    t = SolveTimings()
    for status in ["ok"] * 3 + ["timeout"] * 2 + ["error"] * 4:
        t.record(10, status)
    s = t.summary()
    assert (s["count"], s["timeouts"], s["errors"]) == (9, 2, 4)


def test_single_entry() -> None:
    t = SolveTimings()
    t.record(7)
    s = t.summary()
    assert s["p50_ms"] == s["p95_ms"] == s["max_ms"] == 7


@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf")])
def test_rejects_bad_ms(bad: float) -> None:
    with pytest.raises(ValueError, match="ms must be"):
        SolveTimings().record(bad)


def test_rejects_unknown_status() -> None:
    with pytest.raises(ValueError, match="unknown status"):
        SolveTimings().record(1, "weird")


def test_rejects_bad_maxlen() -> None:
    with pytest.raises(ValueError, match="maxlen"):
        SolveTimings(maxlen=0)
