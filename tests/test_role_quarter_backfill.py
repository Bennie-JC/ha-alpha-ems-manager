"""Back-fill of missing role quarters from recorder statistics (pure helper)."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager.ems_runtime import role_backfill as rb

T0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=15)
ENT = {"ra": ("sensor.airco",)}


def _run(rows, meta, starts, entities=ENT):
    instance = MagicMock()

    async def _exec(fn, *args):
        return fn(*args)

    instance.async_add_executor_job = _exec
    with (
        patch("homeassistant.components.recorder.get_instance", return_value=instance),
        patch.object(rb, "_read_statistics", return_value=(rows, meta)),
    ):
        return asyncio.run(rb.backfill_role_quarters(MagicMock(), entities, starts))


def _power(start, value):
    return [
        {"start": start + timedelta(minutes=5 * i), "mean": value} for i in range(3)
    ]


def _energy(start, before, after):
    return [
        {"start": start - timedelta(minutes=5), "sum": before},
        {"start": start, "sum": before},
        {"start": start + timedelta(minutes=5), "sum": before},
        {"start": start + timedelta(minutes=10), "sum": after},
    ]


def _meta(unit):
    return {"sensor.airco": ("sensor.airco", {"unit_of_measurement": unit})}


def test_two_quarter_gap_filled_with_provenance():
    rows = {"sensor.airco": _power(T0, 1200.0) + _power(T1, 600.0)}
    out = _run(rows, _meta("W"), [T0, T1])
    assert out[("ra", T0)].kwh == pytest.approx(0.3)
    assert out[("ra", T1)].kwh == pytest.approx(0.15)
    assert all(v.provenance == "recorder_backfill" for v in out.values())


def test_quarter_without_statistics_is_none():
    rows = {"sensor.airco": _power(T0, 1200.0)}
    out = _run(rows, _meta("W"), [T0, T1])
    assert out[("ra", T0)].kwh == pytest.approx(0.3)
    assert out[("ra", T1)].kwh is None
    assert out[("ra", T1)].provenance == "recorder_backfill"


def test_partial_bucket_coverage_is_none():
    rows = {"sensor.airco": _power(T0, 1200.0)[:2]}
    assert _run(rows, _meta("W"), [T0])[("ra", T0)].kwh is None


@pytest.mark.parametrize(
    ("unit", "rows"),
    [
        ("W", _power(T0, 2000.0)),
        ("kW", _power(T0, 2.0)),
        ("kWh", _energy(T0, 100.0, 100.5)),
        ("Wh", _energy(T0, 100000.0, 100500.0)),
    ],
)
def test_units_give_same_kwh(unit, rows):
    out = _run({"sensor.airco": rows}, _meta(unit), [T0])
    assert out[("ra", T0)].kwh == pytest.approx(0.5)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), None])
def test_non_finite_is_none(bad):
    out = _run({"sensor.airco": _power(T0, bad)}, _meta("W"), [T0])
    assert out[("ra", T0)].kwh is None
    out = _run({"sensor.airco": _energy(T0, 1.0, bad)}, _meta("kWh"), [T0])
    assert out[("ra", T0)].kwh is None


def test_unknown_unit_and_decreasing_sum_are_none():
    assert (
        _run({"sensor.airco": _power(T0, 5.0)}, _meta("A"), [T0])[("ra", T0)].kwh
        is None
    )
    rows = {"sensor.airco": _energy(T0, 10.0, 9.0)}
    assert _run(rows, _meta("kWh"), [T0])[("ra", T0)].kwh is None


def test_unaligned_start_and_recorder_failure_are_none():
    odd = T0 + timedelta(minutes=7)
    rows = {"sensor.airco": _power(T0, 1200.0)}
    assert _run(rows, _meta("W"), [odd])[("ra", odd)].kwh is None
    with patch(
        "homeassistant.components.recorder.get_instance", side_effect=RuntimeError
    ):
        out = asyncio.run(rb.backfill_role_quarters(MagicMock(), ENT, [T0]))
    assert out[("ra", T0)].kwh is None


def test_role_sums_its_entities_and_any_gap_gives_none():
    ents = {"rb": ("sensor.airco", "sensor.b")}
    meta = {
        "sensor.airco": ("x", {"unit_of_measurement": "W"}),
        "sensor.b": ("x", {"unit_of_measurement": "W"}),
    }
    rows = {"sensor.airco": _power(T0, 1200.0), "sensor.b": _power(T0, 1200.0)}
    assert _run(rows, meta, [T0], ents)[("rb", T0)].kwh == pytest.approx(0.6)
    rows = {"sensor.airco": _power(T0, 1200.0)}
    assert _run(rows, meta, [T0], ents)[("rb", T0)].kwh is None


def test_source_scan_not_wired_and_read_only():
    root = Path(rb.__file__).parents[1]
    for path in root.rglob("*.py"):
        # The diagnostics-only overlay (#5418) is the one allowed importer.
        if path.name in (
            "role_backfill.py",
            "role_backfill_overlay.py",
            "diagnostics.py",  # only the report key
        ):
            continue
        assert not re.search(r"\brole_backfill\b", path.read_text()), path
    text = Path(rb.__file__).read_text()
    for banned in ("async_save", "async_update_entry", "services.async_call"):
        assert banned not in text
