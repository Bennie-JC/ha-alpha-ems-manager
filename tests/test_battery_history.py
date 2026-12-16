"""Tests for the DayRecord -> QuarterSample mapper (synthetic records only)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.battery_history import (
    IDLE_NET_KWH,
    samples_from_records,
)
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import estimate
from custom_components.alpha_ems_manager.storage import DayRecord

TZ = "Europe/Amsterdam"


def _record(day, n, **over):
    base = {
        "measured": [0.1] * n,
        "soc": [50.0] * n,
        "pv": [0.0] * n,
        "grid_import": [0.1] * n,
        "grid_export": [0.0] * n,
    }
    base.update(over)
    return DayRecord(day=day, tz_key=TZ, interval_count=n, **base)


def test_energy_balance_and_percent_conversion():
    rec = _record(
        date(2027, 1, 5),
        4,
        measured=[0.5, 0.5, 0.1, 0.1],
        pv=[0.0, 0.0, 0.0, 0.0],
        grid_import=[0.0, 1.5, 0.1, 0.1],
        grid_export=[0.0, 0.0, 0.0, 0.0],
        soc=[40.0, 50.0, 50.0, 50.0],
    )
    s = samples_from_records([rec], 10.0)
    assert [x.soc_kwh for x in s] == [4.0, 5.0, 5.0, 5.0]
    assert (s[0].charge_ac_kwh, s[0].discharge_ac_kwh) == (0.0, 0.5)
    assert (s[1].charge_ac_kwh, s[1].discharge_ac_kwh) == (1.0, 0.0)
    assert s[0].start == datetime(2027, 1, 4, 23, 0, tzinfo=UTC)
    assert s[1].start - s[0].start == timedelta(minutes=15)
    assert [x.idle for x in s] == [False, False, True, True]
    assert IDLE_NET_KWH == 0.025


@pytest.mark.parametrize(
    "field", ["measured", "soc", "pv", "grid_import", "grid_export"]
)
def test_quarter_with_a_missing_series_is_dropped(field):
    rec = _record(date(2027, 1, 5), 4)
    getattr(rec, field)[1] = None
    s = samples_from_records([rec], 10.0)
    assert len(s) == 3
    starts = {x.start for x in s}
    assert datetime(2027, 1, 4, 23, 15, tzinfo=UTC) not in starts


def test_idle_needs_soc_at_both_ends():
    rec = _record(date(2027, 1, 5), 3, soc=[None, 50.0, 50.0])
    assert [x.idle for x in samples_from_records([rec], 10.0)] == [False, True]


@pytest.mark.parametrize(
    ("day", "n"), [(date(2027, 3, 28), 92), (date(2027, 10, 31), 100)]
)
def test_dst_days_use_their_real_length(day, n):
    s = samples_from_records([_record(day, n)], 10.0)
    assert len(s) == n
    assert s[-1].start + timedelta(minutes=15) - s[0].start == timedelta(minutes=15 * n)


def test_consecutive_days_are_gapless_and_unknown_tz_is_skipped():
    a, b = _record(date(2027, 1, 5), 96), _record(date(2027, 1, 6), 96)
    s = samples_from_records([b, a], 10.0)
    assert s[96].start - s[95].start == timedelta(minutes=15)
    assert s[96].idle  # soc known across midnight
    bad = DayRecord(day=date(2027, 1, 7), tz_key="Nope/Nowhere")
    assert len(samples_from_records([a, bad], 10.0)) == 96


def _tagged(day, fp, single_device=True):
    tag = None if fp is None else {"fingerprint": fp, "single_device": single_device}
    return _record(day, 96, source_tag=tag)


def _days(fps, start=date(2027, 1, 1)):
    return [_tagged(start + timedelta(days=i), fp) for i, fp in enumerate(fps)]


@pytest.mark.parametrize(
    ("fps", "used", "skipped", "legacy", "match"),
    [
        # Two fingerprints: only the current one feeds the estimate (AC-1).
        (["a"] * 8 + ["b"] * 5, 8, 5, 0, "matched"),
        # Untagged days are ignored while the matching ones are enough.
        (["a"] * 7 + [None] * 4 + ["b"] * 2, 7, 6, 0, "matched"),
        # Too few matching days: untagged ones join, other-source ones never do (AC-3).
        (["a"] * 3 + [None] * 4 + ["b"] * 5, 7, 5, 4, "legacy_fallback"),
        # Too few matching days and no untagged ones: nothing is invented.
        (["a"] * 3 + ["b"] * 5, 3, 5, 0, "matched"),
        ([], 0, 0, 0, "matched"),
    ],
)
def test_select_consistent_days(fps, used, skipped, legacy, match):
    from custom_components.alpha_ems_manager.battery_history import (
        select_consistent_days,
    )

    records = _days(fps)
    kept, info = select_consistent_days(records, "a")
    assert len(kept) == used
    assert all(r.source_tag is None or r.source_tag["fingerprint"] == "a" for r in kept)
    assert kept == [r for r in records if r in kept]  # order preserved
    assert info["days_used"] == used
    assert info["days_skipped"] == skipped
    assert info["legacy_days_used"] == legacy
    assert info["match"] == match
    assert info["fingerprint"] == "a"
    assert info["mixed_meter_devices"] is False


def test_select_consistent_days_without_current_fingerprint_keeps_everything():
    from custom_components.alpha_ems_manager.battery_history import (
        select_consistent_days,
    )

    records = _days(["a", None, "b"])
    kept, info = select_consistent_days(records, None)
    assert kept == records
    assert info["match"] == "no_fingerprint"
    assert info["days_skipped"] == 0


@pytest.mark.parametrize(
    ("single_device", "flag"), [(False, True), (True, False), (None, False)]
)
def test_mixed_meter_devices_flag_only_for_explicit_false(single_device, flag):
    from custom_components.alpha_ems_manager.battery_history import (
        select_consistent_days,
    )

    _, info = select_consistent_days(_days(["a"] * 8), "a", single_device=single_device)
    assert info["mixed_meter_devices"] is flag


def _balance_days(fp, start, count, *, offset=0.0, rt=0.88, standby_w=40.0):
    """Days from a known loss model: idle, charge, idle, discharge, idle.

    ``offset`` adds a constant grid-meter bias (kWh per quarter), as a second
    meter would.
    """
    cap, eff = 9.0, rt**0.5
    soc, out = 0.5 * cap, []
    for d in range(count):
        grid, measured, socs = [], [], []
        for k in range(96):
            ch = 0.8 if 30 <= k < 40 else 0.0
            dis = 0.62 if 70 <= k < 80 else 0.0
            soc = min(max(soc + ch * eff - dis / eff - standby_w / 4000, 0.0), cap)
            grid.append(ch + offset)
            measured.append(dis)
            socs.append(soc / 10.0 * 100.0)
        out.append(
            _record(
                start + timedelta(days=d),
                96,
                grid_import=grid,
                measured=measured,
                soc=socs,
                source_tag={"fingerprint": fp, "single_device": True},
            )
        )
    return out


def test_consistent_set_gives_expected_estimate_and_offset_set_is_excluded():
    from custom_components.alpha_ems_manager.battery_history import (
        select_consistent_days,
    )

    clean = _balance_days("a", date(2027, 1, 1), 30)
    biased = _balance_days("b", date(2027, 1, 31), 30, offset=0.03)
    mixed = clean + biased

    kept, info = select_consistent_days(mixed, "a")
    assert kept == clean and info["days_skipped"] == 30
    good = estimate(samples_from_records(kept, 10.0), 10.0)
    assert good.round_trip == pytest.approx(0.88, rel=0.03)
    assert good.standby_w == pytest.approx(40.0, rel=0.1)

    # The unfiltered mix is shifted by the meter offset.
    raw = estimate(samples_from_records(mixed, 10.0), 10.0)
    assert raw.round_trip is None or abs(raw.round_trip - 0.88) > abs(
        good.round_trip - 0.88
    )
