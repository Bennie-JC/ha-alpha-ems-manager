"""Wear rate stored per sealed day, and its documented rule."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.net_return import (
    NetReturnAccumulator,
    SealedDay,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = ZoneInfo("Europe/Amsterdam")
DOCS = Path(__file__).resolve().parent.parent / "docs"


def _day(rate):
    return SealedDay("2026-03-01", 1.0, 0.5, -0.1, 0.0, 1.4, 96, 0.0, True,
                     wear_rate_eur_per_dc_kwh=rate)  # fmt: skip


def test_round_trip_and_old_documents():
    day = _day(0.053)
    assert SealedDay.from_dict(day.to_dict()) == day
    old = _day(None)
    assert "wear_rate_eur_per_dc_kwh" not in old.to_dict()
    assert SealedDay.from_dict(old.to_dict()).wear_rate_eur_per_dc_kwh is None
    for bad in (float("nan"), float("inf"), -0.1):
        with pytest.raises(ValueError, match="wear rate"):
            SealedDay.from_dict({**day.to_dict(), "wear_rate_eur_per_dc_kwh": bad})


def _seal(acc, start, wear):
    now = start
    flows = PowerFlows(
        house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
        battery_discharge_w=0.0, grid_import_w=1000.0, grid_export_w=0.0,
    )  # fmt: skip
    for _ in range(4 * 30):
        acc.add(now, flows, 5.0, (0.30, 0.10), TZ, wear, None, None)
        now += timedelta(minutes=15)


def test_each_sealed_day_stores_the_rate_of_its_sealing_refresh():
    acc = NetReturnAccumulator()
    _seal(acc, datetime(2026, 3, 10, 22, 0, tzinfo=UTC), 0.053)
    first = {d.date: d.wear_rate_eur_per_dc_kwh for d in acc.sealed_days()}
    assert first
    assert set(first.values()) == {0.053}
    _seal(
        acc, datetime(2026, 3, 10, 22, 0, tzinfo=UTC) + timedelta(hours=30 * 6), 0.021
    )
    rates = {d.date: d.wear_rate_eur_per_dc_kwh for d in acc.sealed_days()}
    assert {rates[k] for k in first} == {0.053}
    assert 0.021 in rates.values()


@pytest.mark.parametrize(
    ("lang", "marker"), [("en", "sealed rate"), ("nl", "vastgelegd tarief")]
)
def test_docs_state_the_rule(lang, marker):
    assert marker in (DOCS / lang / "economics.md").read_text(encoding="utf-8")
