"""Shadow hold-peak tracker and aggregator (#4885).

Mode: shadow. Synthetic second-by-second series; no household data.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

from custom_components.alpha_ems_manager.ems.execution import hold_peak_shadow as mod
from custom_components.alpha_ems_manager.ems.execution.hold_peak_shadow import (
    HoldPeakAggregator,
    HoldPeakTracker,
    margin_bucket,
)
from custom_components.alpha_ems_manager.ems.execution.mid_peak_shadow import (
    MidPeakTracker,
)

T0 = datetime(2026, 12, 28, 9, 41, 4, tzinfo=UTC)


def run(tracker, series, *, margin=0.5, pv=100.0, hold=True, start=T0):
    """series: (battery_discharge_w, export_w) per second; returns the events."""
    events = []
    for s, (dis, exp) in enumerate(series):
        events += tracker.step(start + timedelta(seconds=s), dis, exp, pv, margin, hold)
    return events


def closes(events):
    return [r for kind, r in events if kind == "close"]


def test_five_kw_peak_of_three_seconds_gives_one_record() -> None:
    series = [(0, 0)] * 2 + [(5000, 1000)] * 3 + [(0, 0)] * 12
    events = run(HoldPeakTracker(), series)
    assert [k for k, _ in events] == ["open", "close"]
    rec = closes(events)[0]
    assert rec["duration_s"] == 3.0
    assert rec["max_battery_discharge_w"] == 5000.0


def test_threshold_is_exclusive_and_low_samples_open_nothing() -> None:
    assert run(HoldPeakTracker(), [(1500, 0)] * 5) == []
    assert run(HoldPeakTracker(), [(2000, 0)] * 5) == []
    assert run(HoldPeakTracker(), [(None, 0)] * 5) == []
    assert run(HoldPeakTracker(), [(5000, 0)] * 5, hold=False) == []


def test_record_fields_and_sample_and_hold_energy() -> None:
    # t=0..2 discharge 3600 W (held until the next sample), export 1800 W;
    # t=3 charge 1800 W held 2 s; then idle.
    series = [(3600, 1800)] * 3 + [(-1800, 0)] * 2 + [(0, 0)] * 12
    rec = closes(run(HoldPeakTracker(), series, margin=1.1, pv=300.0))[0]
    assert rec["soc_reserve_margin_pp"] == 1.1
    assert rec["margin_bucket"] == "mid"
    assert rec["pv_w"] == 300.0
    # 3600 W held 3 s (t0..t3) = 3 Wh; 1800 W charge held 2 s = 1 Wh
    assert rec["discharge_wh"] == 3.0
    assert rec["charged_back_wh"] == 1.0
    assert rec["export_wh"] == 1.5
    assert rec["charge_pulses"] == 1
    assert rec["duration_s"] == 3.0


def test_window_closes_a_long_peak() -> None:
    events = run(HoldPeakTracker(), [(5000, 0)] * 40)
    rec = closes(events)[0]
    assert rec["duration_s"] == 30.0
    assert rec["discharge_wh"] == round(5000 * 30 / 3600, 4)


def test_open_record_survives_hold_end_and_none_samples() -> None:
    t = HoldPeakTracker()
    t.step(T0, 5000, 0, 0, None, True)
    t.step(T0 + timedelta(seconds=1), None, None, None, None, False)
    assert t.is_open
    t.reset()
    assert not t.is_open


def test_bucket_edges_and_missing_margin() -> None:
    assert margin_bucket(0.9) == "lt_1_0"
    assert margin_bucket(1.0) == "mid"
    assert margin_bucket(1.1) == "mid"
    assert margin_bucket(1.2) == "ge_1_2"
    assert margin_bucket(7.0) == "ge_1_2"
    assert margin_bucket(None) == "unknown"
    assert margin_bucket("x") == "unknown"
    rec = closes(run(HoldPeakTracker(), [(5000, 0)] * 3 + [(0, 0)] * 12, margin=None))
    assert rec[0]["margin_bucket"] == "unknown"
    assert rec[0]["soc_reserve_margin_pp"] is None


def test_nine_peaks_hold_tracker_sees_all_mid_tracker_none() -> None:
    hold, mid = HoldPeakTracker(), MidPeakTracker()
    n_hold = n_mid = 0
    s = 0
    for i in range(9):
        power = 5000 + i * 562.5  # 5.0 .. 9.5 kW
        series = [(power, 500)] * 3 + [(-1500, 0)] * 2 + [(0, 0)] * 12
        for dis, exp in series:
            now = T0 + timedelta(seconds=s)
            s += 1
            n_hold += len(closes(hold.step(now, dis, exp, 100.0, 0.5, True)))
            ev = mid.step(now, dis, exp, 0.0, 93.4, 93.0, 10000.0, None)
            n_mid += sum(1 for k, _ in ev if k == "open")
    assert n_hold == 9
    assert n_mid == 0


def test_aggregator_hold_seconds_only_with_hold_and_pv() -> None:
    agg = HoldPeakAggregator()
    for s, (hold, pv) in enumerate(
        [(True, 100), (True, 100), (True, 50), (False, 100), (True, 100), (True, None)]
    ):
        agg.step(T0 + timedelta(seconds=s), hold, pv, 1.3)
    day = agg.days["2026-12-28"]
    # counted: step 1 (1 s) and step 4 (hold on again after the gap sample)
    assert day["hold_seconds_pv_gt_50w"] == 2.0
    assert day["by_bucket"]["ge_1_2"]["hold_seconds_pv_gt_50w"] == 2.0
    assert day["by_bucket"]["lt_1_0"]["hold_seconds_pv_gt_50w"] == 0.0


def test_aggregator_peaks_per_hour_day_and_bucket_with_rollover() -> None:
    agg = HoldPeakAggregator()
    t = HoldPeakTracker()
    start = datetime(2026, 12, 28, 23, 59, 50, tzinfo=UTC)
    series = ([(3600, 1800)] * 3 + [(0, 0)] * 12) * 2
    for rec in closes(run(t, series, margin=0.9, start=start)):
        agg.add_peak(rec)
    assert agg.hours["2026-12-28T23"]["peak_count"] == 1
    assert agg.hours["2026-12-29T00"]["peak_count"] == 1
    assert agg.days["2026-12-28"]["gross_discharge_kwh"] == 0.003
    assert agg.days["2026-12-28"]["net_export_kwh"] == 0.0015
    assert agg.days["2026-12-28"]["by_bucket"]["lt_1_0"]["peak_count"] == 1
    assert agg.days["2026-12-28"]["by_bucket"]["mid"]["peak_count"] == 0
    agg.add_peak({"started_at": "garbage"})
    assert len(agg.days) == 2


def test_retention_is_bounded() -> None:
    agg = HoldPeakAggregator()
    for h in range(100):
        agg.add_peak({"started_at": (T0 + timedelta(hours=h * 7)).isoformat()})
    assert len(agg.hours) == mod.MAX_HOUR_ENTRIES
    assert len(agg.days) == mod.MAX_DAY_ENTRIES
    assert "2026-12-28T09" not in agg.hours


def test_module_has_no_io_or_ha_imports() -> None:
    tree = ast.parse(Path(mod.__file__).read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    assert names <= {"__future__", "dataclasses", "datetime", "typing"}
