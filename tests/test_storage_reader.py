"""Storage reader adapter and the four runner readers (invented data only)."""

from __future__ import annotations

import dataclasses
import math
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import const, ems_runner, storage_reader
from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
from custom_components.alpha_ems_manager.storage import (
    BalanceStats,
    DayRecord,
    LearningStore,
)
from custom_components.alpha_ems_manager.storage_layout import convert_learning
from custom_components.alpha_ems_manager.storage_migration import (
    STATE_FAILED,
    STATE_ROLLED_BACK,
    STATE_STEPS_DONE,
    STEP_COMPLETE,
    STEP_VERIFIED,
)
from tests.test_ems_load_wiring import _coord, _trained_state
from tests.test_ems_shadow_runner import NOW, _view

TZ = ZoneInfo("Europe/Amsterdam")
D0 = date(2027, 1, 1)
DST_SPRING = date(2026, 3, 29)  # 92 quarters
DST_AUTUMN = date(2026, 10, 25)  # 100 quarters


def _record(day: date, count: int = 96, filled: int | None = None, seed: int = 0):
    record = DayRecord(day=day, tz_key=str(TZ), interval_count=count)
    for i in range(count if filled is None else filled):
        record.record_interval(
            i,
            measured_kwh=round(0.1 + 0.01 * ((i + seed) % 7), 3),
            ev_kwh=0.25 if i % 11 == 0 else None,
            ev_expected=i % 11 == 0,
            pv_kwh=round(0.02 * (i % 5), 3),
            grid_import_kwh=0.125,
            grid_export_kwh=0.0625,
            role_kwh={"airco": 0.05, "boiler": 0.025},
        )
    return record


class _OldStore:
    """The old store's ``days`` dict with its real ``learned_days``."""

    def __init__(self, records):
        self.days = {r.day: r for r in records}

    learned_days = LearningStore.learned_days


class _QuarterStore:
    """Same read interface as ``EmsQuarterStore`` over S1 partitions."""

    def __init__(self, s1):
        self._days = {d: v for part in s1.values() for d, v in part["days"].items()}

    def days(self):
        return sorted(self._days)

    def get_day(self, day):
        return self._days.get(day)


def _marker(*steps, state=STATE_STEPS_DONE):
    return {"layout": 1, "state": state, "steps": list(steps)}


VERIFIED = _marker("s1", "s2", STEP_VERIFIED)


def _healthy(today: date = D0 + timedelta(days=6)):
    """Full days, both DST days, a partial day and a full in-progress day."""
    records = [_record(D0 + timedelta(days=n), seed=n) for n in range(5)]
    records.append(_record(DST_SPRING, 92, seed=1))
    records.append(_record(DST_AUTUMN, 100, seed=2))
    records.append(_record(D0 + timedelta(days=5), 96, filled=12))  # not learned
    records.append(_record(today, seed=3))  # in progress, complete
    records[0].final_benefit = {"at": "2027-01-02T00:00:00+00:00", "bv": "b1", "v": 0.5}
    return sorted(records, key=lambda r: r.day)


def _coord_for(records, marker=None, old=True):
    legacy = {"days": {r.day.isoformat(): r.to_dict() for r in records}}
    converted = convert_learning(legacy)
    return SimpleNamespace(
        store=_OldStore(records),
        storage_marker=marker,
        quarter_store=_QuarterStore(converted["s1"]),
        daily_rows=converted["s2"]["days"],
    )


def _both(records):
    return _coord_for(records, None), _coord_for(records, VERIFIED)


# --- new_layout_active ---------------------------------------------------------


@pytest.mark.parametrize(
    "marker",
    [
        None,
        {},
        "verified",
        _marker(),
        _marker("s1", "s2"),
        _marker(STEP_COMPLETE),
        _marker("s1", state=STATE_FAILED),
        _marker("s1", STEP_VERIFIED, state=STATE_FAILED),
        _marker("s1", STEP_VERIFIED, state=STATE_ROLLED_BACK),
        _marker("s1", state=STATE_ROLLED_BACK),
    ],
)
def test_layout_inactive_without_a_verified_marker(marker) -> None:
    assert (
        storage_reader.new_layout_active(
            SimpleNamespace(storage_marker=marker, quarter_store=object())
        )
        is False
    )


def test_layout_inactive_when_the_coordinator_has_no_marker_at_all() -> None:
    assert storage_reader.new_layout_active(SimpleNamespace()) is False


def test_layout_active_only_for_a_verified_marker() -> None:
    assert storage_reader.new_layout_active(
        SimpleNamespace(storage_marker=VERIFIED, quarter_store=object())
    )


def test_layout_inactive_for_a_verified_marker_without_the_stores() -> None:
    assert not storage_reader.new_layout_active(
        SimpleNamespace(storage_marker=VERIFIED)
    )
    assert not storage_reader.new_layout_active(
        SimpleNamespace(storage_marker=VERIFIED, quarter_store=None)
    )


@pytest.mark.parametrize(
    "marker",
    [
        None,
        _marker(),
        _marker("s1", "s2"),
        _marker("s1", STEP_VERIFIED, state=STATE_FAILED),
        _marker("s1", STEP_VERIFIED, state=STATE_ROLLED_BACK),
    ],
)
def test_adapter_calls_the_old_store_unless_verified(marker) -> None:
    store = MagicMock()
    store.learned_days.return_value = ["old"]
    store.days = {D0: "old-day"}
    boom = MagicMock()
    boom.days.side_effect = AssertionError("new store read")
    coord = SimpleNamespace(store=store, storage_marker=marker, quarter_store=boom)
    assert storage_reader.learned_days(coord, before=D0) == ["old"]
    store.learned_days.assert_called_once_with(before=D0)
    assert storage_reader.all_days(coord) == ["old-day"]
    boom.days.assert_not_called()


# --- adapter on the healthy set ----------------------------------------------


def test_learned_days_new_equals_old_record_for_record() -> None:
    records = _healthy()
    old, new = _both(records)
    assert len(storage_reader.learned_days(old)) == len(records) - 1  # partial day out
    assert storage_reader.learned_days(new) == storage_reader.learned_days(old)
    before = D0 + timedelta(days=6)
    assert storage_reader.learned_days(
        new, before=before
    ) == storage_reader.learned_days(old, before=before)
    assert (
        new.quarter_store is not None and old.store.days[D0].final_benefit is not None
    )


def test_all_days_equals_the_old_dict_values_and_has_the_in_progress_day() -> None:
    records = _healthy()
    today = records[-1].day
    old, new = _both(records)
    expected = list(old.store.days.values())
    assert storage_reader.all_days(old) == expected
    assert storage_reader.all_days(new) == expected
    assert today in {r.day for r in storage_reader.all_days(new)}
    assert today in {r.day for r in storage_reader.all_days(old)}
    for coord in (old, new):
        assert today not in {
            r.day for r in storage_reader.learned_days(coord, before=today)
        }
        assert today in {r.day for r in storage_reader.learned_days(coord)}


def test_dst_days_are_kept_with_their_quarter_count_on_both_paths() -> None:
    old, new = _both(_healthy())
    for coord in (old, new):
        counts = {r.day: r.interval_count for r in storage_reader.all_days(coord)}
        assert counts[DST_SPRING] == 92
        assert counts[DST_AUTUMN] == 100


# --- the four runner readers --------------------------------------------------

FLEX = frozenset({"airco", "boiler"})
OPTIONS = {CONF_DEVICE_ROLES: {"a": "airco", "b": "boiler"}}


def _runner_coord(records, marker):
    coord = _coord(_trained_state())
    coord.entry = SimpleNamespace(entry_id="entry-1", data={}, options=OPTIONS)
    source = _coord_for(records, marker)
    coord.store = source.store
    coord.storage_marker = source.storage_marker
    coord.quarter_store = source.quarter_store
    coord.daily_rows = source.daily_rows
    return coord


def _nan_equal(a, b) -> bool:
    return all(
        (math.isnan(x) and math.isnan(y)) or x == y for x, y in zip(a, b, strict=True)
    )


def test_base_profile_equal_on_both_paths_and_skips_both_dst_days() -> None:
    records = _healthy()
    view = _view()
    view = dataclasses.replace(view, today=records[-1].day)
    old = ems_runner._base_profile(_runner_coord(records, None), view, FLEX)
    new = ems_runner._base_profile(_runner_coord(records, VERIFIED), view, FLEX)
    assert _nan_equal(list(old), list(new))
    only_dst = [r for r in records if r.day in (DST_SPRING, DST_AUTUMN)]
    view = dataclasses.replace(view, today=D0 + timedelta(days=30))
    for marker in (None, VERIFIED):
        profile = ems_runner._base_profile(_runner_coord(only_dst, marker), view, FLEX)
        assert all(math.isnan(v) for v in profile)  # both DST days skipped


def _legacy_series():
    from tests.test_ems_load_wiring import _coord as plain

    return ems_runner.snapshot_from_refresh(plain(None), NOW, _view()).load_forecast


def test_add_back_equal_on_both_paths_incl_dst_days() -> None:
    records = _healthy()
    series = _legacy_series()
    old = ems_runner._add_back(_runner_coord(records, None), series, FLEX, TZ)
    new = ems_runner._add_back(_runner_coord(records, VERIFIED), series, FLEX, TZ)
    assert new == old
    assert old.p50 != series.p50
    dst = [r for r in records if r.day in (DST_SPRING, DST_AUTUMN)]
    assert ems_runner._add_back(
        _runner_coord(dst, VERIFIED), series, FLEX, TZ
    ) == ems_runner._add_back(_runner_coord(dst, None), series, FLEX, TZ)


def test_load_series_equal_on_both_paths_incl_dst_days() -> None:
    records = _healthy(today=_view().today)
    view = _view()
    legacy = _legacy_series()
    for subset in (records, [r for r in records if r.day in (DST_SPRING, DST_AUTUMN)]):
        old = ems_runner._load_series(_runner_coord(subset, None), NOW, view, legacy)
        new = ems_runner._load_series(
            _runner_coord(subset, VERIFIED), NOW, view, legacy
        )
        assert new == old
        assert old[1] == ems_runner.LOAD_SOURCE_LEARNED


@pytest.mark.parametrize(
    "marker", [None, _marker("s1"), _marker("s1", STEP_VERIFIED, state=STATE_FAILED)]
)
def test_runner_readers_call_the_old_store_unless_verified(marker) -> None:
    records = _healthy()
    view = _view()
    coord = _runner_coord(records, marker)
    coord.store = MagicMock()
    coord.store.learned_days.return_value = []
    coord.quarter_store = MagicMock()
    coord.quarter_store.days.side_effect = AssertionError("new store read")
    series = _legacy_series()
    ems_runner._base_profile(coord, view, FLEX)
    ems_runner._add_back(coord, series, FLEX, TZ)
    ems_runner._load_series(coord, NOW, view, series)
    assert coord.store.learned_days.call_count == 4
    coord.quarter_store.days.assert_not_called()


# --- diagnostics readers --------------------------------------------------------


class _RuntimeStore:
    def __init__(self, doc):
        self._doc = doc

    def get(self, key):
        return self._doc.get(key)


def _balance_coord(records, marker, balance, runtime=True):
    coord = _coord_for(records, marker)
    coord.store.balance = BalanceStats(ok_samples=balance[0], total_samples=balance[1])
    coord.runtime_store = (
        _RuntimeStore({"balance": {"ok": balance[0], "total": balance[1]}})
        if runtime
        else None
    )
    return coord


def test_balance_stats_equal_on_both_paths() -> None:
    records = _healthy()
    old = storage_reader.balance_stats(_balance_coord(records, None, (7, 9)))
    new = storage_reader.balance_stats(_balance_coord(records, VERIFIED, (7, 9)))
    assert (old.score, old.total_samples) == (new.score, new.total_samples)
    assert new.total_samples == 9


def test_balance_stats_reads_the_runtime_store_only_when_verified() -> None:
    records = _healthy()
    coord = _balance_coord(records, VERIFIED, (1, 2))
    coord.store.balance = BalanceStats(ok_samples=5, total_samples=5)
    assert storage_reader.balance_stats(coord).total_samples == 2
    coord.storage_marker = None  # not verified: old path wins
    assert storage_reader.balance_stats(coord).total_samples == 5


def test_balance_stats_falls_back_without_a_runtime_section() -> None:
    coord = _balance_coord(_healthy(), VERIFIED, (3, 4), runtime=False)
    assert storage_reader.balance_stats(coord).total_samples == 4


@pytest.mark.parametrize("compat", [False, True])
def test_decision_records_follow_the_compat_flag(monkeypatch, compat) -> None:
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", compat)
    coord = SimpleNamespace(store=SimpleNamespace(decisions=[{"a": 1}, {"a": 2}]))
    assert storage_reader.decision_records(coord) == (
        [{"a": 1}, {"a": 2}] if compat else []
    )


def test_learned_day_count_equal_on_both_paths_with_both_dst_days() -> None:
    records = _healthy()
    today = records[-1].day
    old, new = _both(records)
    old_days = storage_reader.learned_days(old, before=today)
    new_days = storage_reader.learned_days(new, before=today)
    assert [r.day for r in old_days] == [r.day for r in new_days]
    assert {DST_SPRING, DST_AUTUMN} <= {r.day for r in new_days}
