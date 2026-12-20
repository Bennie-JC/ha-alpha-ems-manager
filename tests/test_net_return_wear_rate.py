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


# --- Reconciliation with the finance_days rows (#3198) -----------------------

from custom_components.alpha_ems_manager.ems.insight.day_history import (  # noqa: E402
    aggregate,
    build_day_row,
    decode_row,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.returns import (  # noqa: E402
    net_return_after_wear,
)
from custom_components.alpha_ems_manager.sensor_provider import (  # noqa: E402
    _summed_net,
)


def _discharge_days(rates):
    """Accumulator with one sealed day per rate; every day discharges."""
    acc = NetReturnAccumulator()
    flows = PowerFlows(
        house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
        battery_discharge_w=1000.0, grid_import_w=0.0, grid_export_w=0.0,
    )  # fmt: skip
    start = datetime(2026, 3, 1, 0, 0, tzinfo=TZ)
    for index, rate in enumerate(rates):
        now = start + timedelta(days=index)
        for _ in range(96):
            acc.add(now, flows, 5.0, (0.30, 0.10), TZ, rate, None, None)
            now += timedelta(minutes=15)
    # One refresh on the day after the last one seals them all.
    acc.add(now, flows, 5.0, (0.30, 0.10), TZ, rates[-1], None, None)
    return acc


def _finance_rows(sealed_days, skip=()):
    """Rows as the coordinator builds them: wear is the sealed cost, positive."""
    rows = []
    for day in sealed_days:
        wear = None if day.date in skip else -day.wear_eur
        rows.append(
            decode_row(
                encode_row(
                    build_day_row(day.date, "v", None, None, "x", None, wear, None)
                )
            )
        )
    return rows


def test_net_return_wear_equals_finance_days_wear_same_days_and_rates():
    acc = _discharge_days([0.05, 0.05, 0.02, 0.07])
    days = acc.sealed_days()
    assert len(days) >= 3
    net = _summed_net(tuple(days))
    reading = net_return_after_wear(net, period=f"{days[0].date}/{days[-1].date}")
    wear_basis = reading.basis["wear_eur"]
    assert wear_basis < 0  # the net-return side stores wear as a negative return
    week = sum(
        group["wear_eur"] for group in aggregate(_finance_rows(days), "week").values()
    )
    assert week > 0  # the finance side carries a positive cost
    assert week == pytest.approx(-wear_basis)
    assert week == pytest.approx(sum(-d.wear_eur for d in days))
    # identical rates: the sealed rate times the sealed discharge, per day
    for day in days:
        assert day.wear_rate_eur_per_dc_kwh is not None


def test_a_day_sealed_twice_counts_its_wear_once():
    acc = _discharge_days([0.05, 0.05])
    once = acc.sealed_days()
    live = [SealedDay.from_dict({**once[0].to_dict(), "wear_eur": once[0].wear_eur})]
    merged = acc._merge_sealed(once, live)
    assert [d.date for d in merged] == sorted({d.date for d in merged})
    assert sum(d.wear_eur for d in merged) == pytest.approx(
        sum(d.wear_eur for d in once)
    )
    rows = _finance_rows(merged)
    assert len({r.date for r in rows}) == len(rows)


def test_a_day_without_wear_is_left_out_of_the_finance_sum_not_zeroed():
    acc = _discharge_days([0.05, 0.05, 0.05])
    days = acc.sealed_days()
    skipped = days[0].date
    rows = _finance_rows(days, skip={skipped})
    assert rows[0].wear_eur is None
    assert rows[0].reasons["wear_eur"] == "no_input"
    total = sum(g["wear_eur"] for g in aggregate(rows, "month").values())
    # the finance sum covers exactly the days that carry wear
    assert total == pytest.approx(-sum(d.wear_eur for d in days if d.date != skipped))
    only_none = aggregate(rows[:1], "month")
    assert next(iter(only_none.values()))["wear_eur"] is None
