"""Shadow hold-peak tracker wiring in the coordinator and diagnostics (#4886).

Mode: shadow. Record only: no write, no dispatch or plan change.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
from custom_components.alpha_ems_manager.ems.execution.hold_peak_shadow import (
    HoldPeakAggregator,
    HoldPeakTracker,
)

from .test_mid_peak_shadow import T0, drive, make, tick, timer  # noqa: F401


def rig(option=True, soc=60.0, reserve=58.5, pv=300.0):
    c = make(option=option)
    c._hold_peak = HoldPeakTracker()
    c._hold_peak_agg = HoldPeakAggregator()
    c._hold_peaks = []
    c._read_soc_percent = lambda: soc
    c._bind_backup_reserve_writer = lambda: type(
        "W", (), {"fresh_readback_pct": lambda s: reserve}
    )()
    c._read_pv_power_w = lambda: pv
    return c


def drive_peak(c, start=0, battery=5000.0):
    for s in range(40):
        tick(c, start + s, battery if s < 6 else 0.0, 0.0)


def test_peak_at_small_margin_is_recorded_and_summarised(timer) -> None:  # noqa: F811
    c = rig()
    drive_peak(c)
    [rec] = c.hold_peak
    assert rec["kind"] == "hold" and rec["margin_bucket"] == "ge_1_2"
    assert rec["soc_reserve_margin_pp"] == 1.5
    assert rec["pv_w"] == 300.0 and rec["discharge_wh"] > 0
    assert "charged_back_wh" in rec and "export_wh" in rec
    summ = c.hold_peak_summary
    day = next(iter(summ["days"].values()))
    assert day["peak_count"] == 1 and day["hold_seconds_pv_gt_50w"] > 0
    assert day["gross_discharge_kwh"] > 0 and "net_export_kwh" in day
    assert next(iter(summ["hours"].values()))["peak_count"] == 1
    assert day["by_bucket"]["ge_1_2"]["peak_count"] == 1
    assert day["by_bucket"]["lt_1_0"]["peak_count"] == 0
    block = diagnostics_module._execution_block(
        type(
            "S",
            (),
            {
                "control_report": None,
                "hold_peak": c.hold_peak,
                "hold_peak_summary": summ,
            },
        )()
    )
    assert block["hold_peak"][0]["kind"] == "hold"
    assert block["hold_peak_summary"]["days"]


def test_margin_above_five_pp_is_plain_idle_not_a_hold(timer) -> None:  # noqa: F811
    c = rig()
    c._read_soc_percent = lambda: 119.0
    drive_peak(c)
    assert c.hold_peak == []
    day = c.hold_peak_summary["days"]
    assert all(d["hold_seconds_pv_gt_50w"] == 0 for d in day.values())


@pytest.mark.parametrize("reserve", [None])
def test_unknown_margin_is_not_recorded(timer, reserve) -> None:  # noqa: F811
    c = rig(reserve=reserve)
    drive_peak(c)
    assert c.hold_peak == []
    assert all(
        d["hold_seconds_pv_gt_50w"] == 0 for d in c.hold_peak_summary["days"].values()
    )


def test_option_off_records_nothing_and_does_not_want_the_sampler(timer) -> None:  # noqa: F811
    c = rig(option=False)
    drive_peak(c)
    assert c.hold_peak == [] and c.hold_peak_summary["days"] == {}
    c._hold_peak.step(T0, 5000.0, 0.0, 0.0, 0.4, True)
    assert c._hold_peak.is_open and c._mid_sampler_wanted() is False


def test_open_hold_record_keeps_the_sampler_wanted(timer) -> None:  # noqa: F811
    c = rig()
    c._applied_setpoint_kw = 1.0
    assert c._mid_sampler_wanted() is False
    c._hold_peak.step(T0, 5000.0, 0.0, 0.0, 0.4, True)
    assert c._mid_sampler_wanted() is True


def test_own_dispatch_gate_blocks_the_hold_tracker(timer) -> None:  # noqa: F811
    c = rig()
    c._applied_setpoint_kw = 2.0
    drive_peak(c)
    assert c.hold_peak == [] and not c._hold_peak.is_open


def test_failing_sample_never_breaks_the_tick(timer) -> None:  # noqa: F811
    c = rig()
    c._read_pv_power_w = MagicMock(side_effect=RuntimeError("boom"))
    drive(c)  # no raise
    assert c.hold_peak == []
    assert len(c.post_stop_peak) == 1  # the mid record is unchanged


def test_mid_record_and_day_unchanged_by_the_hold_tracker(timer, monkeypatch) -> None:  # noqa: F811
    c = rig()
    monkeypatch.setattr(coordinator_module.dt_util, "now", lambda: T0)
    drive(c)
    [mid] = c.post_stop_peak
    assert mid["kind"] == "mid" and mid["flag"] == "mid_discharge_spike"
    assert c.mid_peak_day["count"] == 1


def test_hour_and_day_keys_are_local_not_utc(timer) -> None:  # noqa: F811
    tz = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(dt_util.get_time_zone("Pacific/Honolulu"))
    try:
        c = rig()
        drive_peak(c)  # 2026-12-28 09:41 UTC is 2026-12-27 23:41 local
        summ = c.hold_peak_summary
        assert list(summ["days"]) == ["2026-12-27"]
        assert list(summ["hours"]) == ["2026-12-27T23"]
        assert summ["days"]["2026-12-27"]["peak_count"] == 1
        assert summ["days"]["2026-12-27"]["hold_seconds_pv_gt_50w"] > 0
    finally:
        dt_util.set_default_time_zone(tz)
