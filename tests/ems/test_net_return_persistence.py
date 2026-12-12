"""Incomplete minutes of the net-return accumulator survive a restart."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems_runner import NetReturnAccumulator

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 3, 10, 9, 0, tzinfo=TZ)
OK = SimpleNamespace(
    house_load_w=1000.0,
    pv_w=0.0,
    grid_import_w=1000.0,
    grid_export_w=0.0,
    battery_charge_w=0.0,
    battery_discharge_w=0.0,
)


def _with_gap() -> tuple[NetReturnAccumulator, datetime]:
    acc = NetReturnAccumulator()
    acc.add(NOW, OK, 5.0, (0.3, 0.1), TZ, 0.0)
    later = NOW + timedelta(minutes=40)  # beyond the integration gap
    acc.add(later, OK, 5.0, (0.3, 0.1), TZ, 0.0)
    return acc, later


def test_incomplete_minutes_survive_a_restart() -> None:
    acc, later = _with_gap()
    doc = json.loads(json.dumps(acc.to_dict(later, TZ)))
    assert doc["incomplete_minutes"] == {"2027-03-10": 40.0}
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh.incomplete_minutes(later, TZ) == (40.0, 40.0)


def test_document_without_incomplete_minutes_still_restores() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    del doc["incomplete_minutes"]
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh.incomplete_minutes(later, TZ) == (0.0, 0.0)


def test_corrupt_incomplete_minutes_start_empty() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    doc["incomplete_minutes"] = {"2027-03-10": "x"}
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is False
    assert fresh.incomplete_minutes(later, TZ) == (0.0, 0.0)


def test_restored_accumulator_keeps_the_day_value_within_the_day() -> None:
    """Restart case: the day value does not fall below its pre-restart value."""
    pv = SimpleNamespace(**{**OK.__dict__, "pv_w": 1000.0, "grid_import_w": 0.0})
    acc = NetReturnAccumulator()
    for minutes in (0, 10, 20):
        before, _ = acc.add(
            NOW + timedelta(minutes=minutes), pv, 5.0, (0.3, 0.1), TZ, 0.0
        )
    at = NOW + timedelta(minutes=20)
    doc = json.loads(json.dumps(acc.to_dict(at, TZ)))
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, at, TZ) is True
    after, _ = fresh.add(at + timedelta(minutes=10), pv, 5.0, (0.3, 0.1), TZ, 0.0)
    assert before is not None and after is not None
    assert after >= before
