"""Tests for the observed outdoor temperature ring buffer."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

from custom_components.alpha_ems_manager.ems.forecast import weather_obs
from custom_components.alpha_ems_manager.ems.forecast.weather_obs import (
    CAPACITY_HOURS,
    ObsBuffer,
)

T0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)


def _fill(buf: ObsBuffer, hours: int, value: float | None = 5.0, start=T0) -> None:
    for q in range(hours * 4):
        buf.add(start + timedelta(minutes=15 * q), value)


def test_ring_capacity() -> None:
    buf = ObsBuffer()
    _fill(buf, CAPACITY_HOURS + 50 + 1)  # the last hour stays open
    rows = buf.hourly()
    assert CAPACITY_HOURS == 840
    assert len(rows) == 840
    assert rows[0][0] == T0 + timedelta(hours=50)
    assert rows[-1][0] == T0 + timedelta(hours=CAPACITY_HOURS + 49)


def test_gap_stays_none() -> None:
    buf = ObsBuffer()
    _fill(buf, 1, 4.0)
    _fill(buf, 1, None, start=T0 + timedelta(hours=1))
    # hour 2 has no samples at all, hour 3 closes the others
    _fill(buf, 1, 6.0, start=T0 + timedelta(hours=3))
    buf.add(T0 + timedelta(hours=4), 1.0)
    assert [v for _, v in buf.hourly()] == [4.0, None, None, 6.0]


def test_hour_needs_two_samples() -> None:
    buf = ObsBuffer()
    buf.add(T0, 1.0)
    buf.add(T0 + timedelta(minutes=15), None)
    buf.add(T0 + timedelta(hours=1), 2.0)
    buf.add(T0 + timedelta(hours=1, minutes=15), 4.0)
    buf.add(T0 + timedelta(hours=2), 0.0)
    assert [v for _, v in buf.hourly()] == [None, 3.0]


def test_obs_roundtrip() -> None:
    buf = ObsBuffer()
    _fill(buf, 3, 2.5)
    buf.add(T0 + timedelta(hours=3), 9.0)
    state = buf.to_state()
    back = ObsBuffer.from_state(state)
    assert back.hourly() == buf.hourly()
    back.add(T0 + timedelta(hours=3, minutes=15), 11.0)
    back.add(T0 + timedelta(hours=4), 0.0)
    assert back.hourly()[-1] == (T0 + timedelta(hours=3), 10.0)
    for bad in (
        None,
        {},
        "x",
        {"start": "nope", "hourly": []},
        {"start": T0.isoformat()},
    ):
        assert ObsBuffer.from_state(bad).hourly() == []


def test_late_sample_is_ignored() -> None:
    buf = ObsBuffer()
    buf.add(T0 + timedelta(hours=1), 1.0)
    buf.add(T0, 1.0)
    assert buf.hourly() == []


def test_weather_obs_is_pure() -> None:
    tree = ast.parse(Path(weather_obs.__file__).read_text())
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
