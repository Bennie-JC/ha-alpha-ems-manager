"""Day rows of the hold-gate comparison across 31-12-2026 to 1-1-2027 (#5432).

Pure helpers plus the real store on an in-memory backend, fixed datetimes only:
the local day key, the two rows side by side, a restart at 00:05 local and the
60-day bound. Synthetic numbers only.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.insight import hold_gate_comparison as hgc
from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
    HoldGateComparisonStore,
)

TZ = ZoneInfo("Europe/Amsterdam")
DEC_31 = "2026-12-31"
JAN_1 = "2027-01-01"
T_DEC_31 = datetime(2026, 12, 31, 23, 55, tzinfo=TZ)
T_JAN_1 = datetime(2027, 1, 1, 0, 5, tzinfo=TZ)


class _MemStore:
    def __init__(self, data=None) -> None:
        self.data = data

    async def async_load(self):
        return self.data

    async def async_save(self, data) -> None:
        self.data = data


def _store(mem=None) -> HoldGateComparisonStore:
    store = HoldGateComparisonStore.__new__(HoldGateComparisonStore)
    store._store = mem or _MemStore()
    store.days = {}
    return store


def _decision(now: datetime, window: str = "w1"):
    return hgc.make_decision(
        now,
        plan_benefit=1.0,
        value_old=1.0,
        value_new=1.0,
        threshold=0.5,
        worthy_threshold=0.5,
        window_ok=True,
        protects=False,
        actual_write=True,
        window_key=window,
    )


def _record(store: HoldGateComparisonStore, now: datetime, window: str = "w1") -> None:
    key = hgc.day_key(now, TZ)
    row = store.days.get(key) or hgc.new_day(key)
    store.days[key] = hgc.fold_decision(row, _decision(now, window))


def _two_days() -> HoldGateComparisonStore:
    store = _store()
    _record(store, T_DEC_31)
    _record(store, T_JAN_1)
    return store


def test_decisions_land_under_their_local_day_side_by_side() -> None:
    store = _two_days()
    assert sorted(store.days) == [DEC_31, JAN_1]
    assert store.days[DEC_31]["recent"][0]["ts"] == T_DEC_31.isoformat()
    assert store.days[JAN_1]["recent"][0]["ts"] == T_JAN_1.isoformat()
    assert store.days[DEC_31]["decisions"] == store.days[JAN_1]["decisions"] == 1


def test_day_key_follows_the_local_zone_not_utc() -> None:
    # 00:05 local on 1-1 is still 31-12 in UTC: the key must be local.
    assert T_JAN_1.astimezone(ZoneInfo("UTC")).date().isoformat() == DEC_31
    assert hgc.day_key(T_JAN_1, TZ) == JAN_1
    assert hgc.day_key(T_DEC_31, TZ) == DEC_31


def test_restart_keeps_both_rows_and_extends_only_the_new_day() -> None:
    store = _two_days()
    asyncio.run(store._store.async_save(store._data()))
    before = {k: hgc.encode_day(v) for k, v in store.days.items()}

    reloaded = _store(_MemStore(store._store.data))
    asyncio.run(reloaded.async_load())
    assert sorted(reloaded.days) == [DEC_31, JAN_1]
    for key in (DEC_31, JAN_1):
        assert hgc.encode_day(reloaded.days[key]) == before[key]

    # After the restart at 00:05 a further sample and decision extend 1-1 only.
    sample = datetime(2027, 1, 1, 0, 5, 1, tzinfo=TZ)
    reloaded.days[JAN_1] = hgc.fold_sample(
        reloaded.days[JAN_1], sample, 500.0, 50.0, 10.0, True
    )
    _record(reloaded, sample, "w2")
    assert reloaded.days[JAN_1]["decisions"] == 2
    assert reloaded.days[JAN_1]["last_sample_ts"] == sample.isoformat()
    assert reloaded.days[JAN_1]["recent"][0]["samples"] == 1
    assert hgc.encode_day(reloaded.days[DEC_31]) == before[DEC_31]


def _days_ending_on_jan_1(count: int) -> dict:
    days = {JAN_1: hgc.new_day(JAN_1)}
    ordinal = datetime(2027, 1, 1).toordinal()
    for back in range(1, count):
        key = datetime.fromordinal(ordinal - back).date().isoformat()
        days[key] = hgc.new_day(key)
    return days


def test_prune_keeps_both_rows_at_60_days() -> None:
    days = _days_ending_on_jan_1(60)
    assert len(days) == 60
    kept = hgc.prune_days(days)
    assert len(kept) == 60
    assert DEC_31 in kept and JAN_1 in kept


def test_prune_drops_the_oldest_never_the_newest_at_61_days() -> None:
    days = _days_ending_on_jan_1(61)
    oldest = min(days)
    kept = hgc.prune_days(days)
    assert len(kept) == 60
    assert oldest not in kept
    assert DEC_31 in kept and JAN_1 in kept
    assert max(kept) == JAN_1
