"""Tests for ems/ev/health.py."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.ev.health import assess_reading

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
FRESH = NOW - timedelta(seconds=30)


def test_ok_and_stale():
    assert assess_reading(50, FRESH, NOW, kind="soc", max_age_s=600) == "ok"
    old = NOW - timedelta(seconds=601)
    assert assess_reading(50, old, NOW, kind="soc", max_age_s=600) == "stale"
    assert assess_reading(50, None, NOW, kind="soc") == "ok"


@pytest.mark.parametrize("value", [None, "unknown", "unavailable", " Unavailable ", ""])
def test_unavailable(value):
    assert assess_reading(value, FRESH, NOW, kind="soc") == "unavailable"


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("soc", 140),
        ("soc", -1),
        ("soc", "abc"),
        ("soc", float("nan")),
        ("power", -2.0),
        ("power", 500),
        ("energy", -1),
        ("bool", "maybe"),
        ("nope", 1),
    ],
)
def test_implausible(kind, value):
    assert assess_reading(value, FRESH, NOW, kind=kind) == "implausible"


def test_energy_monotonic():
    kw = {"kind": "energy", "previous": 100.0}
    assert assess_reading(99.8, FRESH, NOW, **kw) == "ok"  # rounding drop
    assert assess_reading(120, FRESH, NOW, **kw) == "ok"
    assert assess_reading(10, FRESH, NOW, **kw) == "implausible"


def test_bool_and_boundaries():
    assert assess_reading("on", FRESH, NOW, kind="bool") == "ok"
    assert assess_reading(False, FRESH, NOW, kind="bool") == "ok"
    assert assess_reading(0, FRESH, NOW, kind="soc") == "ok"
    assert assess_reading(100, FRESH, NOW, kind="soc") == "ok"
    assert assess_reading(7.4, FRESH, NOW, kind="power") == "ok"


def test_never_raises_on_bad_time():
    assert assess_reading(50, "x", NOW, kind="soc") == "implausible"  # type: ignore[arg-type]
