"""No flex-role add-back on quarters whose learner bucket is immature (#3641)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
from custom_components.alpha_ems_manager.ems.forecast.load import (
    N_BUCKETS,
    N_DOW_BUCKETS,
    BiasCorrectedLoadForecaster,
)
from custom_components.alpha_ems_manager.ems_history import FixedSeriesForecaster
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from tests.test_ems_load_base_basis import _role_days
from tests.test_ems_load_wiring import _coord, _run, _trained_state
from tests.test_ems_runtime_learned import _FakeRuntimeStore
from tests.test_ems_shadow_runner import _view

TZ = ZoneInfo("Europe/Amsterdam")
ROLES = {CONF_DEVICE_ROLES: {"a": "airco", "b": "boiler"}}
ADDBACK = 0.15  # airco 0.05 + boiler 0.1


def _forecaster(**kwargs) -> BiasCorrectedLoadForecaster:
    return BiasCorrectedLoadForecaster(FixedSeriesForecaster(None), **kwargs)


def _young_state(mature_hours: range, samples: int = 10) -> dict:
    """A learner that only knows the given local hours (all days of the week)."""
    learner = _forecaster()
    for hour in mature_hours:
        for day in range(7):  # 2027-01-04 is a Monday
            ts = datetime(2027, 1, 4 + day, hour, 0, tzinfo=TZ)
            for _ in range(samples):
                learner.record(ts, 1.5, 1.0)
    return learner.to_state()


def _flex_coord(state: dict):
    coord = _coord(state)
    coord.entry = SimpleNamespace(data={}, options=ROLES)
    coord.store.learned_days.return_value = _role_days({"airco": 0.05, "boiler": 0.1})
    return coord


def _hours(snapshot_series) -> list[int]:
    start = snapshot_series.start
    return [
        (start + timedelta(minutes=15 * i)).astimezone(TZ).hour
        for i in range(len(snapshot_series.p50))
    ]


# ---- is_mature unit boundary (7 / 8 samples) -------------------------------


@pytest.mark.parametrize(("samples", "expected"), [(7, False), (8, True), (9, True)])
@pytest.mark.parametrize("weekend", [False, True])
def test_is_mature_48_bucket_boundary(samples: int, expected: bool, weekend) -> None:
    learner = _forecaster()
    ts = datetime(2027, 1, 9 if weekend else 6, 10, 0, tzinfo=TZ)  # Sat / Wed
    bucket = 10 + (24 if weekend else 0)
    learner._count[bucket] = samples
    assert learner.is_mature(ts) is expected


@pytest.mark.parametrize(("samples", "expected"), [(7, False), (8, True)])
def test_is_mature_day_of_week_bucket_boundary(samples: int, expected: bool) -> None:
    learner = _forecaster()
    ts = datetime(2027, 1, 6, 10, 0, tzinfo=TZ)  # Wednesday
    learner._dow_count[2 * 24 + 10] = samples  # 48-bucket count stays 0
    assert learner.is_mature(ts) is expected
    other_day = ts + timedelta(days=1)
    assert learner.is_mature(other_day) is False


def test_is_mature_matches_effective_for_every_bucket() -> None:
    learner = _forecaster()
    learner._count = [8 if b % 3 == 0 else 7 for b in range(N_BUCKETS)]
    learner._ratio = [1.3] * N_BUCKETS
    learner._dow_count = [8 if d % 5 == 0 else 0 for d in range(N_DOW_BUCKETS)]
    learner._dow_ratio = [1.2] * N_DOW_BUCKETS
    for hours in range(0, 24 * 7):
        ts = datetime(2027, 1, 4, tzinfo=TZ) + timedelta(hours=hours)
        assert learner.is_mature(ts) is (learner.correction_for(ts) != 1.0)


def test_is_mature_holiday_uses_the_weekend_bucket_only() -> None:
    learner = _forecaster(is_holiday=lambda d: True)
    ts = datetime(2027, 1, 6, 10, 0, tzinfo=TZ)
    learner._dow_count[2 * 24 + 10] = 8
    assert learner.is_mature(ts) is False
    learner._count[24 + 10] = 8
    assert learner.is_mature(ts) is True


# ---- runner path ------------------------------------------------------------


def test_immature_quarters_get_no_addback_mature_ones_keep_it() -> None:
    """AC-1 / AC-5a: through _load_series_unscaled via the shadow runner."""
    view = _view()
    state = _young_state(range(0, 12))
    base = _run(_coord(state), view).load_forecast
    coord = _flex_coord(state)
    lifted = _run(coord, view).load_forecast
    hours = _hours(lifted)
    assert any(h < 12 for h in hours) and any(h >= 12 for h in hours)
    for h, b, s in zip(hours, base.p50, lifted.p50, strict=True):
        assert s == pytest.approx(b + ADDBACK if h < 12 else b)
    for h, b, s in zip(hours, base.p90, lifted.p90, strict=True):
        assert s == pytest.approx(b + ADDBACK if h < 12 else b)
    skipped = coord._ems_addback_skipped
    immature = sum(1 for h in hours if h >= 12)
    assert len(skipped) == immature


def test_skipped_counter_reports_the_add_back_that_was_not_added() -> None:
    view = _view()
    state = _young_state(range(0, 12))
    coord = _flex_coord(state)
    _run(coord, view)
    skipped = coord._ems_addback_skipped
    assert skipped
    # The reported kWh is what the add-back would have added (non-default 0.15).
    assert all(v == pytest.approx(ADDBACK) for v in skipped.values())


def test_mature_learner_is_identical_to_the_full_add_back() -> None:
    """AC-3 / AC-5b: every bucket mature, series = base + role means."""
    view = _view()
    base = _run(_coord(_trained_state()), view).load_forecast
    coord = _flex_coord(_trained_state())
    lifted = _run(coord, view).load_forecast
    assert lifted.p50 == pytest.approx([v + ADDBACK for v in base.p50])
    assert lifted.p10 == pytest.approx([v + ADDBACK for v in base.p10])
    assert lifted.p90 == pytest.approx([v + ADDBACK for v in base.p90])
    assert coord._ems_addback_skipped == {}


def test_without_flex_roles_nothing_changes_or_is_counted() -> None:
    """AC-4 / AC-5b."""
    view = _view()
    state = _young_state(range(0, 12))
    plain = _coord(state)
    plain.entry = SimpleNamespace(data={}, options={})
    plain.store.learned_days.return_value = _role_days({"airco": 0.5})
    reference = _run(_coord(state), view).load_forecast
    assert _run(plain, view).load_forecast == reference
    assert not getattr(plain, "_ems_addback_skipped", None)


def test_day_of_week_maturity_alone_keeps_the_add_back() -> None:
    """A quarter whose 48-bucket is young but whose day-of-week bucket is mature."""
    view = _view()
    state = _young_state(range(0, 12))
    # Make every hour >= 12 mature through the day-of-week table only.
    state["dow_count"] = [
        8 if d % 24 >= 12 else c for d, c in enumerate(state["dow_count"])
    ]
    base = _run(_coord(state), view).load_forecast
    lifted = _run(_flex_coord(state), view).load_forecast
    assert lifted.p50 == pytest.approx([v + ADDBACK for v in base.p50])


def test_immature_series_equals_total_without_the_extra_role_means() -> None:
    """AC-2: young learner after a basis change: LP load = legacy total."""
    view = _view()
    state = _young_state(range(0, 1))  # one mature hour, the rest immature
    legacy = _run(_coord(None), view).load_forecast
    lifted = _run(_flex_coord(state), view).load_forecast
    for h, lp, leg in zip(_hours(lifted), lifted.p50, legacy.p50, strict=True):
        if h != 0:
            assert lp == pytest.approx(leg)


# ---- persistent counter -----------------------------------------------------


def test_daily_counter_survives_a_rebuilt_coordinator_and_a_basis_change() -> None:
    view = _view()
    state = _young_state(range(0, 12))
    store = _FakeRuntimeStore()
    coord = _flex_coord(state)
    coord.runtime_store = store
    _run(coord, view)
    n = len(coord._ems_addback_skipped)
    assert n and "addback_skipped" in store.doc["load_alignment"]

    rebuilt = _flex_coord(state)  # a restart: nothing in memory
    rebuilt.runtime_store = _FakeRuntimeStore(store.doc)
    days = learned_mod.addback_skipped_per_day(rebuilt, TZ)
    assert sum(d["quarters"] for d in days.values()) == n
    assert sum(d["kwh"] for d in days.values()) == pytest.approx(n * ADDBACK, abs=1e-3)

    # A second plan overwrites the same quarters: no inflation.
    _run(rebuilt, view)
    again = learned_mod.addback_skipped_per_day(rebuilt, TZ)
    assert sum(d["quarters"] for d in again.values()) == n

    # A basis change clears the alignment state but keeps the counter.
    learned_mod._alignment_for_basis(rebuilt, "base:other")
    kept = learned_mod.addback_skipped_per_day(rebuilt, TZ)
    assert kept == again
