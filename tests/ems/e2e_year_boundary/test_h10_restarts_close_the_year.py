"""Year-boundary e2e proof H10: both restarts in one run, then the books close.

H4 restarts once per run and H6/H9 check the reports without a restart. This test
runs one continuous scenario on the P-2226 harness (synthetic inputs): Home
Assistant restarts at 23:55 on 31-12 and at 00:05 on 1-1, and the run goes on to
2-1 00:00. Afterwards the books must close together, without a gap or a double
count:

* the 31-12 finance day row exists once, sealed once at the 00:00 round, keeps the
  ``netting_2026`` regime and is never rewritten (not by either restart);
* the net return seals each local day once, and the second day starts at the SoC
  the first one ended on;
* the finance day rows sum to the period aggregates;
* the netting headroom (the year-to-date import and export counters of the
  ledger) is the same before and after each restart and is not counted again,
  neither at 00:05 nor in 2027, where nothing is netted any more.

Scope: the fake inverter models no reboot, so this is no live proof of a restart.
Nothing in ``custom_components/`` is patched.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import math
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight.day_history import (
    NUMERIC_FIELDS,
    aggregate,
    decode_row,
)
from custom_components.alpha_ems_manager.ems.tariffs.gate import (
    REGIME_NETTING,
    REGIME_POST_NETTING,
)
from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator
from custom_components.alpha_ems_manager.normalization import PowerFlows

from . import harness as h

NYE = dt.date(2026, 12, 31)
NEW_YEAR = dt.date(2027, 1, 1)


def _local(day: dt.date, hour: int, minute: int) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=h.AMS)


async def _restart_between_rounds(rig: h.YearBoundaryHarness, local: dt.datetime):
    """Restart at ``local`` (not a quarter boundary); the clock stands still.

    The sensors and prices are those of the last finished quarter, as at that
    moment in real life; a refresh follows the restart, as the first one after a
    real start.
    """
    next_now = rig.now
    rig.now = next_now - h.ROUND
    rig.freezer.move_to(local)
    try:
        await rig.restart_ha()
        rig.publish_all()
        await rig.coordinator.async_refresh()
        await rig.hass.async_block_till_done()
    finally:
        rig.now = next_now


def _books(rig: h.YearBoundaryHarness) -> dict:
    """The figures that must not move over a restart."""
    c = rig.coordinator
    ytd = c.ledger.netting_ytd
    return {
        "days": c.finance_day_store.days(),
        "rows": copy.deepcopy(c.finance_day_store.rows()),
        "sealed_net_return": [
            s.to_dict() for s in c.ems_shadow.net_return.sealed_days()
        ],
        "ytd": dataclasses.asdict(ytd),
        "headroom_kwh": ytd.import_kwh - ytd.export_kwh,
    }


async def test_h10_two_restarts_in_one_run_close_the_year_without_gap(harness):
    rig = harness
    # Rounds up to and including 23:45 are done; the clock stands before 00:00.
    await rig.advance_to(_local(NYE, 23, 45) + h.ROUND)
    assert rig.now == _local(NEW_YEAR, 0, 0)
    assert rig.coordinator.finance_day_store.days() == []

    # Restart 1 at 23:55: nothing is sealed yet, and the headroom survives.
    before_1 = _books(rig)
    assert before_1["ytd"]["year"] == 2026 and before_1["headroom_kwh"] > 0
    await _restart_between_rounds(rig, _local(NYE, 23, 55))
    after_1 = _books(rig)
    assert after_1["days"] == []
    assert after_1["ytd"] == before_1["ytd"]

    # Through midnight: the 00:00 round seals 31-12, once, under the netting regime.
    (midnight,) = await rig.run_rounds(1)
    assert midnight.local == _local(NEW_YEAR, 0, 0)
    store = rig.coordinator.finance_day_store
    assert store.days() == [NYE.isoformat()]
    nye_sealed = copy.deepcopy(store.get_row(NYE.isoformat()))
    assert nye_sealed["regime"] == REGIME_NETTING

    # Restart 2 at 00:05: the sealed row, the net return and the headroom are
    # exactly as before, and the restart seals nothing a second time.
    before_2 = _books(rig)
    assert before_2["days"] == [NYE.isoformat()]
    await _restart_between_rounds(rig, _local(NEW_YEAR, 0, 5))
    after_2 = _books(rig)
    assert after_2["ytd"] == before_2["ytd"]
    assert after_2["headroom_kwh"] == before_2["headroom_kwh"]
    assert after_2["days"] == before_2["days"]
    assert after_2["rows"] == before_2["rows"]
    assert after_2["sealed_net_return"] == before_2["sealed_net_return"]

    # On to 2-1 00:00: 1-1 is sealed too.
    remaining = h.ROUNDS + 2 - len(rig.log)
    await rig.run_rounds(remaining)
    assert rig.restarts and len(rig.restarts) == 2
    store = rig.coordinator.finance_day_store
    assert store.days() == [NYE.isoformat(), NEW_YEAR.isoformat()]
    assert store.get_row(NYE.isoformat()) == nye_sealed  # AC-2: sealed once
    assert store.get_row(NYE.isoformat())["regime"] == REGIME_NETTING
    assert store.get_row(NEW_YEAR.isoformat())["regime"] == REGIME_POST_NETTING
    assert [r["date"] for r in store.rows()] == [NYE.isoformat(), NEW_YEAR.isoformat()]

    # AC-3: finance day rows sum to the period aggregates, nothing doubled. A
    # restart in the middle of a day cannot restore the day's in-memory price
    # coverage, so a row may be sealed with honest ``None`` figures and a reason
    # (never a guessed number); the sums then run over the days that have a value.
    rows = [decode_row(r) for r in store.rows()]
    assert all(r is not None for r in rows)
    for row in rows:
        assert row.priced_quarters in (None, 96)
        if row.priced_quarters is None:
            assert row.reasons["cost_without_battery_eur"] == "incomplete_quarters"
    by_year = aggregate(rows, "year")
    assert {k: v["days"] for k, v in by_year.items()} == {"2026": 1, "2027": 1}
    by_month = aggregate(rows, "month")
    assert {k: v["days"] for k, v in by_month.items()} == {"2026-12": 1, "2027-01": 1}
    for name in NUMERIC_FIELDS:
        values = [v for v in (getattr(r, name) for r in rows) if v is not None]
        total = math.fsum(values)
        for grouped in (by_year, by_month):
            parts = [g[name] for g in grouped.values() if g[name] is not None]
            assert math.fsum(parts) == pytest.approx(total)
    assert aggregate(rows + rows, "year")["2026"]["days"] == 2  # the guard is real

    # AC-3: the net return of the run seals each day at most once. (The harness
    # feeds no measured flows, so it seals none; the accumulator itself is proven
    # across the same two restarts in the test below.)
    dates = [s.date for s in rig.coordinator.ems_shadow.net_return.sealed_days()]
    assert len(dates) == len(set(dates))
    assert set(dates) <= {NYE.isoformat(), NEW_YEAR.isoformat()}

    # AC-4: nothing is netted or counted from 2027 on, so the headroom of 00:05
    # is still the headroom at the end of the run (no double count).
    final = _books(rig)
    assert final["ytd"] == after_2["ytd"]
    assert final["headroom_kwh"] == before_2["headroom_kwh"]


# ----------------------------------------------- net return across both restarts
_FLOWS = PowerFlows(
    house_load_w=1000.0,
    pv_w=0.0,
    grid_import_w=500.0,
    grid_export_w=0.0,
    battery_charge_w=0.0,
    battery_discharge_w=500.0,
)
_PRICE = (0.30, 0.20)
_WEAR = 0.1


def _feed(acc, moment, soc, prices):
    acc.add(moment, _FLOWS, soc, _PRICE, UTC, _WEAR, prices)


def _quarters_from(first):
    return {first + timedelta(minutes=15 * i): _PRICE for i in range(8)}


def _restart(acc, at):
    """Save and restore the accumulator as a Home Assistant restart at ``at`` does."""
    fresh = NetReturnAccumulator()
    assert fresh.restore(acc.to_dict(at, UTC), at, UTC) is True
    return fresh


def test_h10_net_return_is_continuous_over_both_restarts():
    prices = _quarters_from(datetime(2026, 12, 31, 22, 45, tzinfo=UTC))
    prices.update(_quarters_from(datetime(2027, 1, 1, 0, 0, tzinfo=UTC)))
    steps = [
        (datetime(2026, 12, 31, 22, 45, tzinfo=UTC), 5.0),
        (datetime(2026, 12, 31, 23, 0, tzinfo=UTC), 4.9),
        (datetime(2026, 12, 31, 23, 30, tzinfo=UTC), 4.7),
        (datetime(2026, 12, 31, 23, 45, tzinfo=UTC), 4.6),
        (datetime(2027, 1, 1, 0, 0, tzinfo=UTC), 4.5),
        (datetime(2027, 1, 1, 0, 15, tzinfo=UTC), 4.4),
        (datetime(2027, 1, 1, 0, 30, tzinfo=UTC), 4.3),
    ]
    straight = NetReturnAccumulator()
    for moment, soc in steps:
        _feed(straight, moment, soc, prices)

    restarted = NetReturnAccumulator()
    for moment, soc in steps:
        if moment == datetime(2026, 12, 31, 23, 45, tzinfo=UTC):
            _feed(restarted, moment, soc, prices)
            restarted = _restart(restarted, moment + timedelta(minutes=10))  # 23:55
            continue
        if moment == datetime(2027, 1, 1, 0, 15, tzinfo=UTC):
            restarted = _restart(restarted, moment - timedelta(minutes=10))  # 00:05
        _feed(restarted, moment, soc, prices)

    want = [d.to_dict() for d in straight.sealed_days()]
    got = [d.to_dict() for d in restarted.sealed_days()]
    assert [d["date"] for d in want] == ["2026-12-31"]
    assert got == want
