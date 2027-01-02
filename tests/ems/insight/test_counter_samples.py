"""CounterSamples: dedupe, bounds, rejects and round trip (#5701)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.alpha_ems_manager.ems.insight import counter_samples as cs
from custom_components.alpha_ems_manager.ems.insight.counter_samples import (
    CounterSamples,
)

T0 = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
C = "sensor.alphaess_total_energy_charge_battery"
D = "sensor.alphaess_total_energy_discharge_battery"


def test_utc_timestamps_and_both_counters() -> None:
    buf = CounterSamples()
    local = timezone(timedelta(hours=1))
    assert buf.add(C, T0.astimezone(local), 1.5)
    assert buf.add(D, T0, 2.5)
    assert buf.samples(C) == [(T0, 1.5)]
    assert buf.samples(C)[0][0].utcoffset() == timedelta(0)
    assert buf.samples(D) == [(T0, 2.5)]


def test_dedupe_unchanged_value_until_interval() -> None:
    buf = CounterSamples()
    assert buf.add(C, T0, 1.0)
    assert not buf.add(C, T0 + timedelta(minutes=5), 1.0)
    assert buf.add(C, T0 + timedelta(minutes=5), 1.1)
    assert buf.add(C, T0 + timedelta(minutes=5) + cs.DEDUPE_INTERVAL, 1.1)
    assert len(buf.samples(C)) == 3


def test_out_of_order_and_naive_ignored() -> None:
    buf = CounterSamples()
    buf.add(C, T0, 1.0)
    assert not buf.add(C, T0 - timedelta(minutes=1), 2.0)
    assert not buf.add(C, datetime(2027, 1, 2, 11, 0), 2.0)


@pytest.mark.parametrize(
    "bad",
    ["unavailable", "unknown", "abc", None, -0.1, float("nan"), float("inf"), True],
)
def test_rejects_never_stored(bad) -> None:
    buf = CounterSamples()
    assert not buf.add(C, T0, bad)
    assert buf.samples(C) == []


def test_bounded_in_time() -> None:
    buf = CounterSamples()
    for i in range(0, 20):
        buf.add(C, T0 + timedelta(hours=i), float(i))
    rows = buf.samples(C)
    assert rows[-1][0] - rows[0][0] <= cs.MAX_AGE
    assert rows[-1][1] == 19.0


def test_bounded_in_count() -> None:
    buf = CounterSamples()
    for i in range(cs.MAX_SAMPLES + 50):
        buf.add(C, T0 + timedelta(seconds=i), float(i))
    rows = buf.samples(C)
    assert len(rows) <= cs.MAX_SAMPLES
    assert rows[-1][1] == float(cs.MAX_SAMPLES + 49)


def test_round_trip_keeps_samples() -> None:
    buf = CounterSamples()
    buf.add(C, T0, 1.0)
    buf.add(C, T0 + timedelta(minutes=20), 1.2)
    buf.add(D, T0, 3.0)
    again = CounterSamples.from_dict(buf.to_dict())
    assert again.samples(C) == buf.samples(C)
    assert again.samples(D) == buf.samples(D)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "x",
        [],
        {},
        {"v": 2},
        {"v": 1, "counters": "x"},
        {"v": 1, "counters": {C: 5}},
    ],
)
def test_malformed_gives_empty(raw) -> None:
    assert CounterSamples.from_dict(raw).samples(C) == []


def test_malformed_rows_skipped() -> None:
    raw = {
        "v": 1,
        "counters": {C: [["bad", 1], [T0.isoformat(), -3], [T0.isoformat(), 2.0], 7]},
    }
    assert CounterSamples.from_dict(raw).samples(C) == [(T0, 2.0)]


def test_unchanged_value_kept_across_quarter_boundary() -> None:  # AC-1
    buf = CounterSamples()
    assert buf.add(C, T0 + timedelta(minutes=14), 1.0)
    # Earlier quarter, unchanged, only 2 minutes later: anchor is stored.
    assert buf.add(C, T0 + timedelta(minutes=16), 1.0)
    # Same quarter again within the dedupe interval: dropped.
    assert not buf.add(C, T0 + timedelta(minutes=20), 1.0)
    assert len(buf.samples(C)) == 2


def test_from_dict_current_format_loads_unchanged() -> None:  # AC-6
    buf = CounterSamples()
    buf.add(C, T0, 1.0)
    buf.add(C, T0 + timedelta(minutes=16), 1.0)
    buf.add(D, T0, 2.5)
    doc = buf.to_dict()
    again = CounterSamples.from_dict(doc)
    assert again.samples(C) == buf.samples(C)
    assert again.samples(D) == buf.samples(D)
    assert again.to_dict() == doc


@pytest.mark.parametrize(
    "raw",
    [
        {"v": 1, "counters": {C: "x"}},
        {"v": 1, "counters": {C: [["not-a-time", 1.0]]}},
        {"v": 1, "counters": {C: [[T0.isoformat(), -1.0]]}},
    ],
)
def test_from_dict_malformed_document_gives_empty_buffer(raw) -> None:  # AC-6
    assert CounterSamples.from_dict(raw).samples(C) == []
